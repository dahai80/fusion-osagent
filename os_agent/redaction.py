from __future__ import annotations

import re
from enum import StrEnum
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fusion_core import get_logger

log = get_logger("os_agent.redaction")

_SENSITIVE_KEYS = {
    "text",
    "typedtext",
    "inputtext",
    "password",
    "passwd",
    "secret",
    "clientsecret",
    "apikey",
    "token",
    "accesstoken",
    "refreshtoken",
    "authorization",
    "signature",
    "approvaltoken",
    "credential",
    "privatekey",
    "cookie",
    "setcookie",
    "screenshot",
    "pngb64",
    "screenshotref",
}
_SENSITIVE_QUERY_KEYS = _SENSITIVE_KEYS | {"key", "code", "session"}
_SECRET_PATTERN = re.compile(
    r"(?i)\b(bearer\s+|sk-[a-z0-9_-]*|api[_-]?key[=:]\s*"
    r"|typed_text[=:]\s*|input_text[=:]\s*|password[=:]\s*|passwd[=:]\s*"
    r"|secret[=:]\s*|token[=:]\s*|authorization[=:]\s*|signature[=:]\s*|cookie[=:]\s*)[^\s,;]+"
)


def _normalized_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def _redact_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        if not parts.scheme or not parts.netloc:
            return value
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port is not None else ""
        if parts.username is not None or parts.password is not None:
            host = "[REDACTED_USERINFO]@" + host
        query = urlencode(
            [
                (key, "[REDACTED]" if _normalized_key(key) in _SENSITIVE_QUERY_KEYS else item)
                for key, item in parse_qsl(parts.query, keep_blank_values=True)
            ]
        )
        fragment = ""
        if parts.fragment:
            pairs = parse_qsl(parts.fragment, keep_blank_values=True)
            fragment = (
                urlencode([(key, "[REDACTED]") for key, _ in pairs])
                if pairs and all(key for key, _ in pairs)
                else "[REDACTED]"
            )
        return urlunsplit((parts.scheme, host + port, parts.path, query, fragment))
    except ValueError:
        log.warning("invalid URL redacted from evidence")
        return "[REDACTED_URL]"


def sanitize_trace(value: Any, key: str = "") -> Any:
    if _normalized_key(key) in _SENSITIVE_KEYS:
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(name): sanitize_trace(item, str(name)) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_trace(item) for item in value]
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, str):
        redacted = _SECRET_PATTERN.sub(lambda match: match.group(1) + "[REDACTED]", value)
        return _redact_url(redacted)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return "[REDACTED_UNSUPPORTED_VALUE]"
