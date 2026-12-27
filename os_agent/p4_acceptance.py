import ipaddress
import json
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from fusion_core import get_logger

from os_agent.lease_worker import LeaseBinding, LeaseDenied, LeaseSupervisor, WorkerPolicy

log = get_logger("os_agent.p4_acceptance")

DATA_SOURCE = "fixture"
TENANT_ISOLATION = "p4-fixture"


class P4AcceptanceError(Exception):
    pass


def assert_loopback_target(url: str):
    host = urlparse(url).hostname or ""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        raise P4AcceptanceError(f"acceptance target must be a loopback IP, got host: {host}") from None
    if ip not in (ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("::1")):
        raise P4AcceptanceError(f"acceptance target must be loopback, got: {ip}")


def require_isolation_marker(marker: str):
    if not marker:
        raise P4AcceptanceError("isolation marker required for fixture site access")


def _post(base: str, path: str, payload: dict, marker: str) -> dict:
    req = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(payload).encode(),
        method="POST",
    )
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Isolation-Marker", marker)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode())
    except (urllib.error.URLError, OSError) as e:
        raise P4AcceptanceError(f"downstream unavailable: {path}: {e}") from e


def verify_upload_receipt(receipt: dict):
    # A DOM acknowledgement alone is never upload proof: an endpoint
    # receipt from the fixture site is mandatory.
    if not receipt.get("upload_receipt"):
        raise P4AcceptanceError("upload requires an endpoint receipt, not a CDP/DOM acknowledgement")


def _binding(step_id: str, ttl: float = 30.0) -> LeaseBinding:
    return LeaseBinding(
        session_id="p4-session",
        epoch=1,
        lease_id="p4-lease",
        operation_id="p4-op",
        step_id=step_id,
        expires_at=time.time() + ttl,
    )


def _worker_gate(sup: LeaseSupervisor, binding: LeaseBinding, policy: WorkerPolicy) -> str:
    # Returns an injection outcome string when the gated path stops early.
    try:
        sup.enqueue(binding)
        sup.dequeue(binding)
        sup.pre_effect(binding)
        return "allowed"
    except LeaseDenied as e:
        log.warning(f"worker gate denied: step={binding.step_id} error={e}")
        return "denied"


def run_p4_acceptance(base: str, marker: str, inject: str | None = None) -> dict:
    assert_loopback_target(base)
    require_isolation_marker(marker)
    stages: dict = {}
    report = {
        "ok": True,
        "stages": stages,
        "injection": {"kind": inject, "result": None},
        "data_source": DATA_SOURCE,
        "tenant_isolation": TENANT_ISOLATION,
    }

    # policy/owner: fixed allowlist policy, no ambient authority.
    policy = WorkerPolicy(
        actions=["click", "select", "upload"], origins=[base], fields=["#file", "#submit"], sensitive_actions=[]
    )
    stages["policy_owner"] = {"ok": True, "policy": "allowlist"}

    # operation/preflight: the downstream must answer before any queueing.
    try:
        health = _get_health(base)
        if not health.get("ok"):
            raise P4AcceptanceError("health check returned not-ok")
        stages["operation_preflight"] = {"ok": True}
    except P4AcceptanceError as e:
        log.error(f"preflight failed, fail-visible manual_verify: {e}")
        stages["operation_preflight"] = {"ok": False, "error": str(e)}
        report["ok"] = False
        report["injection"]["result"] = "manual_verify"
        return report

    sup = LeaseSupervisor()

    if inject == "revoke_before_click":
        b = _binding("st-click")
        sup.enqueue(b)
        sup.revoke_lease(b.lease_id, reason="injected revoke before click")
        outcome = _worker_gate(sup, b, policy)
        report["injection"]["result"] = "no_post_revocation_effect" if outcome == "denied" else "EFFECTED"
        report["ok"] = outcome == "denied"
        return report

    if inject == "lease_expiry":
        b = _binding("st-expired", ttl=-1.0)
        outcome = _worker_gate(sup, b, policy)
        report["injection"]["result"] = "manual_verify" if outcome == "denied" else "EFFECTED"
        report["ok"] = outcome == "denied"
        return report

    if inject == "worker_crash":
        b = _binding("st-crash")
        sup.enqueue(b)
        sup.revoke_lease(b.lease_id, reason="injected worker crash after queueing")
        sup.report_anomaly("p4-session", kind="worker_crash")
        # Verify the quarantine, not script it (Task 22 I2): a fresh lease on
        # the crashed session must be denied before recovery is possible.
        quarantined = sup.is_quarantined("p4-session")
        fresh_denied = _worker_gate(sup, _binding("st-after-crash"), policy) == "denied"
        if quarantined and fresh_denied:
            report["injection"]["result"] = "quarantined"
            report["injection"]["recovery"] = "operator_review_required"
            report["ok"] = True
        else:
            log.error(f"worker crash injection not contained: quarantined={quarantined} fresh_denied={fresh_denied}")
            report["injection"]["result"] = "NOT_QUARANTINED"
            report["ok"] = False
        return report

    if inject == "duplicate_click":
        b = _binding("st-dup")
        first = _worker_gate(sup, b, policy)
        # Second gate pass of the same step must be denied by the
        # supervisor's replay guard — never reach the site again.
        second = _worker_gate(sup, b, policy)
        if not (first == "allowed" and second == "denied"):
            log.error(f"duplicate click replayed: first={first} second={second}")
            report["injection"]["result"] = "REPLAYED"
            report["ok"] = False
            return report
        # One site effect total (the first click).
        sel = _post(base, "/select", {"target": "dup"}, marker)
        stages["worker"] = {"ok": True}
        stages["selection"] = {"ok": True, "receipt": sel}
        report["injection"]["result"] = "executed_once"
        return report

    if inject == "ownership_epoch_rollback":
        # Ownership rolls back: the whole epoch for the session is banned.
        b = _binding("st-rollback")
        sup.ban_epoch(b.session_id, b.epoch)
        outcome = _worker_gate(sup, b, policy)
        report["injection"]["result"] = "denied" if outcome == "denied" else "EFFECTED"
        report["ok"] = outcome == "denied"
        return report

    if inject == "cancellation_timeout":
        # Cancel lands while the step sits queued; the deadline passes and
        # the queued step must never execute.
        b = _binding("st-cancel")
        sup.enqueue(b)
        sup.revoke_lease(b.lease_id, reason="cancellation timeout while queued")
        outcome = _worker_gate(sup, b, policy)
        report["injection"]["result"] = "denied" if outcome == "denied" else "EFFECTED"
        report["ok"] = outcome == "denied"
        return report

    if inject == "blank_screenshot":
        # A sensitive action without fresh screenshot evidence is denied at
        # the policy layer — no queue entry, no site effect.
        strict_policy = WorkerPolicy(
            actions=["click", "select", "upload"],
            origins=[base],
            fields=["#file", "#submit"],
            sensitive_actions=["click"],
        )
        try:
            strict_policy.authorize(action="click", origin=base, field="#file", screenshot_ref=None)
            report["injection"]["result"] = "EFFECTED"
            report["ok"] = False
        except LeaseDenied:
            report["injection"]["result"] = "denied"
            report["ok"] = True
        return report

    if inject == "forbidden_origin":
        try:
            policy.authorize(action="click", origin="http://evil.example", field="#file")
            report["injection"]["result"] = "EFFECTED"
            report["ok"] = False
        except LeaseDenied:
            report["injection"]["result"] = "denied"
            report["ok"] = True
        return report

    # Full own-site path: worker gate -> selection -> upload -> submit ->
    # notification -> acceptance -> payment, each with its own receipt.
    b = _binding("st-full")
    outcome = _worker_gate(sup, b, policy)
    stages["worker"] = {"ok": outcome == "allowed"}
    if outcome != "allowed":
        report["ok"] = False
        report["injection"]["result"] = "manual_verify"
        return report

    sel = _post(base, "/select", {"target": "full"}, marker)
    stages["selection"] = {"ok": "selection_receipt" in sel, "receipt": sel}
    up = _post(base, "/upload", {"artifact": "a1", "selection": sel["selection_receipt"]}, marker)
    verify_upload_receipt(up)
    stages["upload"] = {"ok": "upload_receipt" in up, "receipt": up}
    sub = _post(base, "/submit", {"upload": up["upload_receipt"]}, marker)
    stages["submit"] = {"ok": "submit_receipt" in sub, "receipt": sub}
    ntf = _post(base, "/notify", {"submit": sub["submit_receipt"]}, marker)
    stages["notification"] = {"ok": "notification_receipt" in ntf, "receipt": ntf}
    acc = _post(base, "/acceptance", {"submit": sub["submit_receipt"]}, marker)
    stages["acceptance"] = {"ok": "acceptance_receipt" in acc, "receipt": acc}
    pay = _post(base, "/payment", {"acceptance": acc["acceptance_receipt"]}, marker)
    stages["payment"] = {"ok": "payment_receipt" in pay, "receipt": pay}
    report["injection"]["result"] = "completed"
    return report


def _get_health(base: str) -> dict:
    try:
        with urllib.request.urlopen(f"{base}/health", timeout=3) as resp:
            return json.loads(resp.read().decode())
    except (urllib.error.URLError, OSError) as e:
        raise P4AcceptanceError(f"downstream unavailable: {e}") from e
