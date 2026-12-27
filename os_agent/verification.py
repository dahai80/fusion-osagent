from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from fusion_core import get_logger

from os_agent.action import FrameAsserter
from os_agent.contracts import Observation, Postcondition

log = get_logger("os_agent.verification")


class VerificationStatus(StrEnum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    ERROR = "ERROR"


@dataclass(frozen=True)
class VerificationResult:
    kind: str
    status: VerificationStatus
    matched: bool
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "status": self.status.value, "matched": self.matched, "evidence": self.evidence}


class PostconditionEvaluator:
    def __init__(self, asserter: FrameAsserter) -> None:
        self.asserter = asserter

    async def evaluate(
        self, condition: Postcondition, observation: Observation, *, before: Observation | None = None
    ) -> VerificationResult:
        try:
            if condition.kind == "pixel_changed":
                return await self._pixel_changed(condition, before, observation)
            document = self._document(observation)
            if condition.kind == "ax_equals":
                return self._ax(condition, document, exists=False)
            if condition.kind == "ax_exists":
                return self._ax(condition, document, exists=True)
            if condition.kind == "url_equals":
                return self._url(condition, document)
            if condition.kind == "document_equals":
                return self._document_equals(condition, document)
            if condition.kind == "visual_contains":
                return self._visual_contains(condition, document)
            return self._error(condition, "unsupported verifier")
        except (TypeError, ValueError, KeyError, json.JSONDecodeError) as exc:
            log.warning("postcondition malformed kind=%s error=%s", condition.kind, type(exc).__name__)
            return self._error(condition, "malformed evidence")
        except Exception as exc:
            log.warning("postcondition verification failed kind=%s error=%s", condition.kind, type(exc).__name__)
            return self._error(condition, "verification unavailable")

    def _document(self, observation: Observation) -> dict[str, Any]:
        raw = observation.screenshot.node_tree
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("missing structured evidence")
        document = json.loads(raw)
        if not isinstance(document, dict):
            raise TypeError("structured evidence must be an object")
        return document

    def _ax(self, condition: Postcondition, document: dict[str, Any], *, exists: bool) -> VerificationResult:
        if not condition.path or not isinstance(condition.expected, (str, int, float, bool)):
            raise ValueError("AX selector and scalar expectation are required")
        if condition.expected is None:
            raise ValueError("AX expectation cannot be null")
        selector, separator, attribute = condition.path.rpartition(":")
        if not separator:
            selector, attribute = condition.path, "label"
        fields = {"label", "title", "value", "text", "identifier"}
        node = self._find_node(document, selector if not exists or attribute in fields else condition.path)
        if exists:
            if attribute in fields:
                node = self._find_node(document, selector)
                matched = node is not None and node.get(attribute) is not None
            else:
                matched = node is not None
            if not isinstance(condition.expected, bool):
                raise ValueError("existence expectation must be boolean")
            return self._result(condition, matched == condition.expected, {"exists": matched})
        if attribute not in ("label", "title", "value", "role", "identifier", "text"):
            raise ValueError("unsupported AX field")
        actual = node.get(attribute) if node is not None else None
        if actual is not None and not isinstance(actual, (str, int, float, bool)):
            raise TypeError("AX field must be scalar")
        return self._result(condition, actual == condition.expected and actual is not None, {"actual": actual})

    def _find_node(self, document: dict[str, Any], selector: str) -> dict[str, Any] | None:
        role, separator, identity = selector.partition(":")
        if not role.startswith("AX"):
            raise ValueError("AX selector must begin with an AX role")
        stack = [document]
        while stack:
            node = stack.pop()
            if not isinstance(node, dict):
                raise TypeError("AX node must be an object")
            role_match = str(node.get("role", "")).lower() == role.lower()
            identity_match = not separator or identity in (
                node.get("identifier"),
                node.get("label"),
                node.get("title"),
                node.get("text"),
            )
            if role_match and identity_match:
                return node
            children = node.get("children", [])
            if not isinstance(children, list):
                raise TypeError("AX children must be an array")
            stack.extend(reversed(children))
        return None

    def _url(self, condition: Postcondition, document: dict[str, Any]) -> VerificationResult:
        if not isinstance(condition.expected, str) or not condition.expected:
            raise ValueError("URL expectation must be a non-empty string")
        actual = document.get("url")
        if actual is None and "document" in document:
            raise ValueError("URL must be top-level structured evidence")
        if not isinstance(actual, str):
            raise TypeError("URL evidence must be a string")
        return self._result(condition, actual == condition.expected, {"actual": actual})

    def _document_equals(self, condition: Postcondition, document: dict[str, Any]) -> VerificationResult:
        state = document.get("document", document.get("page_state"))
        if not isinstance(state, dict):
            raise TypeError("document evidence must be an object")
        if not condition.path:
            raise ValueError("document path is required")
        actual: Any = state
        for part in condition.path.split("."):
            if not isinstance(actual, dict) or part not in actual:
                return self._result(condition, False, {"path": condition.path, "actual": None})
            actual = actual[part]
        if not isinstance(actual, (str, int, float, bool, type(None))):
            raise TypeError("document value must be scalar")
        if isinstance(actual, bool) != isinstance(condition.expected, bool):
            return self._result(condition, False, {"actual": actual})
        return self._result(condition, actual == condition.expected, {"actual": actual})

    def _visual_contains(self, condition: Postcondition, document: dict[str, Any]) -> VerificationResult:
        if not isinstance(condition.expected, str) or not condition.expected:
            raise ValueError("visual expectation must be a non-empty string")
        evidence = document.get("visual")
        if not isinstance(evidence, dict) or not isinstance(evidence.get("contains"), list):
            raise TypeError("visual evidence requires a contains array")
        if not all(isinstance(item, str) for item in evidence["contains"]):
            raise TypeError("visual evidence entries must be strings")
        return self._result(condition, condition.expected in evidence["contains"], {"observed": evidence["contains"]})

    async def _pixel_changed(
        self, condition: Postcondition, before: Observation | None, after: Observation
    ) -> VerificationResult:
        if before is None or not isinstance(condition.expected, bool):
            return self._error(condition, "malformed evidence")
        ratio = await asyncio.to_thread(
            self.asserter._diff_ratio, before.screenshot.png_b64 or "", after.screenshot.png_b64 or ""
        )
        changed = ratio >= self.asserter.cfg.assert_diff_threshold
        return self._result(condition, changed is condition.expected, {"changed": changed, "changed_ratio": ratio})

    def _result(self, condition: Postcondition, matched: bool, evidence: dict[str, Any]) -> VerificationResult:
        log.info("postcondition evaluated kind=%s matched=%s", condition.kind, matched)
        return VerificationResult(
            kind=condition.kind,
            status=VerificationStatus.PASSED if matched else VerificationStatus.FAILED,
            matched=matched,
            evidence=evidence,
        )

    def _error(self, condition: Postcondition, reason: str) -> VerificationResult:
        return VerificationResult(
            kind=condition.kind, status=VerificationStatus.ERROR, matched=False, evidence={"reason": reason}
        )


async def verify_all(
    evaluator: PostconditionEvaluator,
    conditions: tuple[Postcondition, ...],
    capture,
    *,
    before: Observation,
    deadline: float | None = None,
) -> tuple[tuple[dict[str, Any], ...], Observation]:
    if not conditions:
        return (), before
    started = time.monotonic()
    limit = max(condition.timeout_s for condition in conditions)
    if deadline is not None:
        limit = min(limit, max(0.0, deadline - time.time()))
    attempts = 0
    while True:
        attempts += 1
        latest = await capture()
        results = [await evaluator.evaluate(condition, latest, before=before) for condition in conditions]
        if all(result.status is VerificationStatus.PASSED for result in results):
            return tuple(result.to_dict() for result in results), latest
        if any(result.status is VerificationStatus.ERROR for result in results):
            return tuple(result.to_dict() for result in results), latest
        elapsed = time.monotonic() - started
        if elapsed >= limit:
            log.info("postcondition timeout attempts=%d elapsed_ms=%d", attempts, int(elapsed * 1000))
            timed_out = []
            for condition, result in zip(conditions, results, strict=True):
                evidence = result.evidence
                if result.status is VerificationStatus.FAILED:
                    evidence = {**evidence, "timeout": True, "attempts": attempts}
                timed_out.append(VerificationResult(condition.kind, result.status, result.matched, evidence).to_dict())
            return tuple(timed_out), latest
        await asyncio.sleep(min(0.1, limit - elapsed))
