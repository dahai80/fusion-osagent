import json
import logging
import time
import urllib.error
import urllib.request

import pytest
from p4_fixture_site import FixtureSite

from os_agent.p4_acceptance import (
    P4AcceptanceError,
    assert_loopback_target,
    run_p4_acceptance,
)

logger = logging.getLogger(__name__)


@pytest.fixture
def site():
    s = FixtureSite()
    s.start()
    yield s
    s.stop()


def http_json(url: str, payload: dict | None = None, headers: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return {"http_status": e.code, "body": e.read().decode()}


class TestTargetGuards:
    def test_acceptance_refuses_non_loopback_target(self):
        for bad in ("https://real-freelancer-site.example/upload", "http://10.1.2.3/upload"):
            with pytest.raises(P4AcceptanceError) as ei:
                assert_loopback_target(bad)
        assert "loopback" in str(ei.value)
        assert_loopback_target("http://127.0.0.1:9999/upload")

    def test_site_binds_loopback_only(self, site):
        assert site.host == "127.0.0.1"

    def test_site_refuses_missing_isolation_marker(self, site):
        res = http_json(f"{site.base}/select", payload={"target": "case1"})
        assert res.get("http_status") == 403 or "isolation" in res.get("body", "")

    def test_site_accepts_isolation_marker(self, site):
        res = http_json(
            f"{site.base}/select",
            payload={"target": "case1"},
            headers={"X-Isolation-Marker": site.marker},
        )
        assert "selection_receipt" in res


class TestReceiptIndependence:
    def test_cdp_ack_without_endpoint_receipt_fails(self, site):
        # A DOM acknowledgement alone is never an upload receipt: the
        # receipt verifier demands an endpoint receipt id from the site.
        from os_agent.p4_acceptance import verify_upload_receipt

        with pytest.raises(P4AcceptanceError) as ei:
            verify_upload_receipt({"dom_ack": True})
        assert "endpoint receipt" in str(ei.value)

    def test_each_step_has_distinct_receipt_and_evidence_key(self, site):
        marker_headers = {"X-Isolation-Marker": site.marker}
        base = site.base
        sel = http_json(f"{base}/select", payload={"target": "case1"}, headers=marker_headers)
        up = http_json(
            f"{base}/upload", payload={"artifact": "a1", "selection": sel["selection_receipt"]}, headers=marker_headers
        )
        sub = http_json(f"{base}/submit", payload={"upload": up["upload_receipt"]}, headers=marker_headers)
        notify = http_json(f"{base}/notify", payload={"submit": sub["submit_receipt"]}, headers=marker_headers)
        accept = http_json(f"{base}/acceptance", payload={"submit": sub["submit_receipt"]}, headers=marker_headers)
        pay = http_json(f"{base}/payment", payload={"acceptance": accept["acceptance_receipt"]}, headers=marker_headers)
        keys = {
            sel["selection_receipt"],
            up["upload_receipt"],
            sub["submit_receipt"],
            notify["notification_receipt"],
            accept["acceptance_receipt"],
            pay["payment_receipt"],
        }
        assert len(keys) == 6
        for r in (sel, up, sub, notify, accept, pay):
            assert r.get("source") == "fixture"

    def test_upload_without_selection_receipt_refused(self, site):
        res = http_json(f"{site.base}/upload", payload={"artifact": "a1"}, headers={"X-Isolation-Marker": site.marker})
        assert res.get("http_status") == 409 or "selection" in res.get("body", "")

    def test_submit_after_revoked_upload_refused(self, site):
        marker = {"X-Isolation-Marker": site.marker}
        sel = http_json(f"{site.base}/select", payload={"target": "c"}, headers=marker)
        up = http_json(
            f"{site.base}/upload", payload={"artifact": "a", "selection": sel["selection_receipt"]}, headers=marker
        )
        site.revoke_upload(up["upload_receipt"])
        res = http_json(f"{site.base}/submit", payload={"upload": up["upload_receipt"]}, headers=marker)
        assert res.get("http_status") == 409


class TestAcceptanceRun:
    def test_full_own_site_path_produces_all_receipts(self, site):
        report = run_p4_acceptance(site.base, site.marker)
        assert report["ok"] is True
        stages = report["stages"]
        for name in (
            "policy_owner",
            "operation_preflight",
            "worker",
            "selection",
            "upload",
            "submit",
            "notification",
            "acceptance",
            "payment",
        ):
            assert stages[name]["ok"] is True, name
        assert stages["payment"]["receipt"]["source"] == "fixture"

    def test_fixture_facts_cannot_feed_live_dashboard(self, site):
        report = run_p4_acceptance(site.base, site.marker)
        assert report["data_source"] == "fixture"
        assert report["tenant_isolation"] == "p4-fixture"

    def test_revoked_lease_before_click_yields_zero_site_effects(self, site):
        report = run_p4_acceptance(site.base, site.marker, inject="revoke_before_click")
        assert report["ok"] is True
        assert site.effects_count() == 0
        assert report["injection"]["result"] == "no_post_revocation_effect"

    def test_lease_expiry_fails_visible_manual_verify(self, site):
        report = run_p4_acceptance(site.base, site.marker, inject="lease_expiry")
        assert report["ok"] is True
        assert report["injection"]["result"] == "manual_verify"
        assert site.effects_count() == 0

    def test_worker_crash_after_queueing_quarantines(self, site):
        report = run_p4_acceptance(site.base, site.marker, inject="worker_crash")
        assert report["injection"]["result"] == "quarantined"
        assert report["injection"]["recovery"] == "operator_review_required"

    def test_duplicate_click_executes_once(self, site):
        report = run_p4_acceptance(site.base, site.marker, inject="duplicate_click")
        assert report["ok"] is True
        assert site.effects_count() == 1

    def test_forbidden_origin_denied(self, site):
        report = run_p4_acceptance(site.base, site.marker, inject="forbidden_origin")
        assert report["injection"]["result"] == "denied"
        assert site.effects_count() == 0

    def test_downstream_unavailable_fails_visible(self, site):
        site.stop()
        report = run_p4_acceptance("http://127.0.0.1:1", "irrelevant", inject="downstream_unavailable")
        assert report["ok"] is False
        assert report["injection"]["result"] == "manual_verify"


class TestRecovery:
    def test_quarantined_session_blocks_until_explicit_unquarantine(self):
        from os_agent.lease_worker import LeaseBinding, LeaseDenied, LeaseSupervisor

        sup = LeaseSupervisor()
        b = LeaseBinding(
            session_id="s9", epoch=1, lease_id="l9", operation_id="o", step_id="s1", expires_at=time.time() + 30
        )
        sup.enqueue(b)
        sup.report_anomaly("s9", kind="unexpected_window")
        with pytest.raises(LeaseDenied):
            sup.dequeue(b)
        assert not sup.unquarantine("s9", operator_review=False, drained=False)
        assert not sup.unquarantine("s9", operator_review=True, drained=False)
        assert sup.unquarantine("s9", operator_review=True, drained=True)

    def test_old_commands_never_resume_after_recovery(self, site):
        report = run_p4_acceptance(site.base, site.marker, inject="worker_crash")
        assert report["injection"]["recovery"] == "operator_review_required"
        # Recovery flow: fresh ownership + policy + drained queues, then an
        # entirely new lease. The crashed run's binding stays dead.
        from os_agent.lease_worker import LeaseBinding, LeaseDenied, LeaseSupervisor

        sup = LeaseSupervisor()
        old = LeaseBinding(
            session_id="p4-session",
            epoch=1,
            lease_id="p4-lease",
            operation_id="p4-op",
            step_id="st-crash",
            expires_at=time.time() + 30,
        )
        sup.adopt_registry({old.lease_id: {"pgid": 1, "session": old.session_id}})
        sup.reconcile_startup()
        with pytest.raises(LeaseDenied):
            sup.dequeue(old)
        fresh = LeaseBinding(
            session_id="p4-session",
            epoch=2,
            lease_id="p4-lease-2",
            operation_id="p4-op-2",
            step_id="st-fresh",
            expires_at=time.time() + 30,
        )
        assert sup.unquarantine("p4-session", operator_review=True, drained=True)
        sup.enqueue(fresh)


class TestMissingInjections:
    def test_ownership_epoch_rollback_denied(self, site):
        report = run_p4_acceptance(site.base, site.marker, inject="ownership_epoch_rollback")
        assert report["ok"] is True
        assert report["injection"]["result"] == "denied"
        assert site.effects_count() == 0

    def test_cancellation_timeout_denied(self, site):
        report = run_p4_acceptance(site.base, site.marker, inject="cancellation_timeout")
        assert report["ok"] is True
        assert report["injection"]["result"] == "denied"
        assert site.effects_count() == 0

    def test_blank_screenshot_denied(self, site):
        report = run_p4_acceptance(site.base, site.marker, inject="blank_screenshot")
        assert report["ok"] is True
        assert report["injection"]["result"] == "denied"
        assert site.effects_count() == 0
