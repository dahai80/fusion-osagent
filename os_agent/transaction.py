from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from fusion_core import get_logger

from os_agent.contracts import ActRequest, ActResult, ActStatus, ContractError, Observation, SideEffect
from os_agent.coordination import _FileLock
from os_agent.policy import parameter_digest, target_digest
from os_agent.redaction import sanitize_trace

log = get_logger("os_agent.transaction")


class TransactionState(StrEnum):
    CLAIMED = "CLAIMED"
    DISPATCHED = "DISPATCHED"
    COMPLETED = "COMPLETED"


@dataclass(frozen=True)
class TransactionRecord:
    action_id: str
    state: TransactionState
    task_id: str
    idempotency_key: str
    verb: str
    side_effect: str
    request_digest: str
    created_at: float
    updated_at: float
    result: dict[str, Any] | None = None


class TransactionJournal:
    def __init__(self, path: str | None) -> None:
        self.path = path
        self.lock_path = f"{path}.lock" if path else None
        self._records: dict[str, TransactionRecord] = {}
        if path:
            with self._locked():
                self._records = self._read()

    def _locked(self):
        if not self.lock_path:
            raise ContractError("a transaction journal path is required")
        return _FileLock(self.lock_path)

    def _read(self) -> dict[str, TransactionRecord]:
        try:
            raw = json.loads(Path(self.path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            log.error("transaction journal unreadable path=%s error=%s", self.path, type(exc).__name__)
            raise ContractError("ERR_TRANSACTION_JOURNAL: durable transaction state is unavailable") from exc
        if not isinstance(raw, dict):
            raise ContractError("ERR_TRANSACTION_JOURNAL: transaction journal must be an object")
        records = {}
        for action_id, item in raw.items():
            try:
                if not isinstance(item, dict) or item["action_id"] != action_id:
                    raise ValueError("action identity mismatch")
                item = {**item, "state": TransactionState(item["state"])}
                records[action_id] = TransactionRecord(**item)
            except (KeyError, TypeError, ValueError) as exc:
                log.error("transaction journal malformed action=%s error=%s", action_id, type(exc).__name__)
                raise ContractError("ERR_TRANSACTION_JOURNAL: malformed transaction record") from exc
        return records

    def _write(self, records: dict[str, TransactionRecord]) -> None:
        path = Path(self.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            for record in records.values():
                if record.result:
                    for value in record.result.values():
                        json.dumps(value, allow_nan=False)
            json.dump(
                {action_id: {**record.__dict__, "state": record.state.value} for action_id, record in records.items()},
                handle,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        self._records = records

    @staticmethod
    def request_digest(request: ActRequest) -> str:
        identity = {
            "task_id": request.task_id,
            "idempotency_key": request.idempotency_key,
            "verb": request.verb,
            "side_effect": request.side_effect_class.value,
            "parameters": parameter_digest(request),
            "target": target_digest(request.target) if request.target else "",
            "preconditions": [condition.to_dict() for condition in request.preconditions],
            "postconditions": [condition.to_dict() for condition in request.postconditions],
        }
        return hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @staticmethod
    def serialize_result(result: ActResult) -> dict[str, Any]:
        return {
            "status": result.status.value,
            "retryable": result.retryable,
            "error_code": result.error_code,
            "observed_effect": sanitize_trace(result.observed_effect),
            "postcondition_results": [
                {key: sanitize_trace(value) for key, value in item.items() if key != "evidence"}
                | ({"evidence": "redacted"} if "evidence" in item else {})
                for item in result.postcondition_results
            ],
            "evidence_ref": sanitize_trace(result.evidence_ref),
        }

    @staticmethod
    def _result(payload: dict[str, Any], *, duplicate: bool = False) -> ActResult:
        effect = dict(payload.get("observed_effect") or {})
        if duplicate:
            effect["duplicate"] = True
        return ActResult(
            status=ActStatus(payload["status"]),
            retryable=bool(payload.get("retryable", False)),
            error_code=payload.get("error_code"),
            observed_effect=effect,
            postcondition_results=tuple(payload.get("postcondition_results") or ()),
            evidence_ref=payload.get("evidence_ref"),
        )

    def begin(self, request: ActRequest, *, validated_target=None) -> ActResult | None:
        digest = self.request_digest(self._digest_request(request, validated_target))
        with self._locked():
            records = self._read()
            existing = records.get(request.action_id)
            if existing:
                if existing.request_digest != digest:
                    log.error("transaction identity conflict action=%s", request.action_id)
                    return ActResult(status=ActStatus.DENIED, error_code="ERR_TRANSACTION_ID_CONFLICT")
                if existing.state is TransactionState.COMPLETED and existing.result:
                    log.info("transaction duplicate action=%s status=%s", request.action_id, existing.result["status"])
                    return self._result(existing.result, duplicate=True)
                interrupted = (
                    existing.state is TransactionState.DISPATCHED
                    and request.side_effect_class is SideEffect.EXTERNAL_COMMIT
                )
                log.warning("transaction recovery required action=%s state=%s", request.action_id, existing.state)
                return ActResult(
                    status=ActStatus.UNKNOWN_OUTCOME if interrupted else ActStatus.HANDOFF_REQUIRED,
                    error_code="ERR_TRANSACTION_OUTCOME_UNKNOWN"
                    if interrupted
                    else "ERR_TRANSACTION_RECOVERY_REQUIRED",
                    observed_effect={"recovery_required": True, "transaction_state": existing.state.value},
                )
            now = time.time()
            records[request.action_id] = TransactionRecord(
                action_id=request.action_id,
                state=TransactionState.CLAIMED,
                task_id=request.task_id,
                idempotency_key=request.idempotency_key,
                verb=request.verb,
                side_effect=request.side_effect_class.value,
                request_digest=digest,
                created_at=now,
                updated_at=now,
            )
            self._write(records)
            log.info("transaction claimed action=%s verb=%s", request.action_id, request.verb)
        return None

    def dispatched(self, action_id: str) -> None:
        self._transition(action_id, TransactionState.DISPATCHED)

    def complete(self, action_id: str, *, result: ActResult | None = None, **fields) -> None:
        if result is not None:
            fields = self.serialize_result(result)
        with self._locked():
            records = self._read()
            record = records.get(action_id)
            if record is None:
                raise ContractError("ERR_TRANSACTION_JOURNAL: cannot complete an unclaimed action")
            now = time.time()
            records[action_id] = TransactionRecord(
                **{**record.__dict__, "state": TransactionState.COMPLETED, "updated_at": now, "result": fields}
            )
            self._write(records)
        log.info("transaction completed action=%s status=%s", action_id, fields.get("status"))

    def _transition(self, action_id: str, state: TransactionState) -> None:
        with self._locked():
            records = self._read()
            record = records.get(action_id)
            if record is None:
                raise ContractError("ERR_TRANSACTION_JOURNAL: cannot dispatch an unclaimed action")
            records[action_id] = TransactionRecord(**{**record.__dict__, "state": state, "updated_at": time.time()})
            self._write(records)
        log.info("transaction dispatched action=%s", action_id)

    def get(self, action_id: str) -> TransactionRecord | None:
        with self._locked():
            return self._read().get(action_id)

    @staticmethod
    def _digest_request(request: ActRequest, validated_target=None) -> ActRequest:
        if validated_target is None or validated_target is request.target:
            return request
        return ActRequest(
            task_id=request.task_id,
            action_id=request.action_id,
            idempotency_key=request.idempotency_key,
            verb=request.verb,
            deadline=request.deadline,
            target=validated_target,
            text=request.text,
            parameters=request.parameters,
            side_effect_class=request.side_effect_class,
            approval_token=request.approval_token,
            preconditions=request.preconditions,
            postconditions=request.postconditions,
        )

    def recover(
        self, request: ActRequest, decision: str, observation: Observation, *, validated_target=None
    ) -> ActResult | None:
        observation.assert_current()
        if decision != "approve_reexecution":
            raise ContractError("ERR_TRANSACTION_RECOVERY_REQUIRED: explicit recovery decision required")
        digest_request = self._digest_request(request, validated_target)
        digest = self.request_digest(digest_request)
        with self._locked():
            records = self._read()
            record = records.get(request.action_id)
            if record is None:
                return None
            if record.request_digest != digest:
                log.error("transaction recovery identity conflict action=%s", request.action_id)
                raise ContractError("ERR_TRANSACTION_ID_CONFLICT: interrupted transaction evidence preserved")
            now = time.time()
            records[request.action_id] = TransactionRecord(
                **{**record.__dict__, "state": TransactionState.CLAIMED, "updated_at": now, "result": None}
            )
            self._write(records)
        log.warning("transaction recovery approved action=%s", request.action_id)
        return None
