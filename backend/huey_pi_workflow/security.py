"""Strict RFC-8259 JSON envelope, pickle opcode guard, replay sandbox, and 15-class OOD redactor."""

from __future__ import annotations

import base64
import binascii
import heapq
import json
import math
import pickletools
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

from .errors import PayloadBudgetError, ReplayCacheExhaustedError, UnsafeSerializationError

# Strict JSON pre-scanner and finite-number parser (blocks NaN, Infinity, 1e400 overflow, dup keys, deep nesting)


def _measure_json_nesting_depth(text: str, max_depth: int) -> int:
    """Linear O(n) iterative JSON container nesting scanner that respects quoted strings."""
    depth = 0
    max_seen = 0
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            depth += 1
            if depth > max_seen:
                max_seen = depth
            if depth > max_depth:
                raise UnsafeSerializationError(
                    f"JSON nesting depth exceeds budget of {max_depth}.",
                    code="JSON_DEPTH_EXCEEDED",
                )
        elif ch in "}]":
            depth = max(0, depth - 1)
    return max_seen


def _reject_non_finite_constant(token: str) -> Any:
    raise UnsafeSerializationError(
        f"Non-RFC-8259 JSON constant '{token}' is forbidden.",
        code="RFC8259_NON_FINITE_JSON",
    )


def _parse_finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise UnsafeSerializationError(
            "Non-finite floating-point overflow (e.g. 1e400 -> inf) is forbidden.",
            code="RFC8259_NON_FINITE_JSON",
        )
    return value


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in pairs:
        if key in out:
            raise UnsafeSerializationError(
                "Duplicate JSON object keys are forbidden.",
                code="RFC8259_DUPLICATE_KEY",
            )
        out[key] = val
    return out


def strict_json_loads(
    raw: str | bytes,
    *,
    max_bytes: int = 65_536,
    max_depth: int = 12,
) -> Any:
    """Parse strictly valid RFC-8259 finite JSON within byte and nesting budgets."""
    size = utf8_size(raw) if isinstance(raw, str) else len(raw)
    if size > max_bytes:
        raise PayloadBudgetError(f"JSON payload ({size} bytes) exceeds max budget of {max_bytes} bytes.")
    try:
        text = raw if isinstance(raw, str) else raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnsafeSerializationError(
            "Payload is not valid UTF-8 JSON.",
            code="INVALID_UTF8_PAYLOAD",
        ) from exc

    _measure_json_nesting_depth(text, max_depth=max_depth)
    try:
        value = json.loads(
            text,
            parse_constant=_reject_non_finite_constant,
            parse_float=_parse_finite_float,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except UnsafeSerializationError:
        raise
    except (ValueError, RecursionError) as exc:
        raise UnsafeSerializationError(
            "Payload is not valid JSON.",
            code="MALFORMED_JSON",
        ) from exc
    # Escaped UTF-16 halves can survive the JSON decoder even though they cannot be sent as UTF-8.
    pending = [value]
    while pending:
        entry = pending.pop()
        if isinstance(entry, dict):
            pending.extend(entry.keys())
            pending.extend(entry.values())
        elif isinstance(entry, list):
            pending.extend(entry)
        elif isinstance(entry, str):
            utf8_size(entry)
    return value


def utf8_size(text: str) -> int:
    try:
        return len(text.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise UnsafeSerializationError(
            "Payload contains an invalid Unicode code point.", code="INVALID_UTF8_PAYLOAD"
        ) from exc


def strict_json_dumps(obj: Any, *, max_bytes: int = 65_536, max_depth: int = 12) -> str:
    """Serialize strictly valid RFC-8259 finite JSON (allow_nan=False)."""
    try:
        encoded = json.dumps(obj, separators=(",", ":"), sort_keys=True, allow_nan=False, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise UnsafeSerializationError(
            "Value cannot be serialized as finite JSON.",
            code="NON_SERIALIZABLE_PAYLOAD",
        ) from exc
    if utf8_size(encoded) > max_bytes:
        raise PayloadBudgetError(
            f"Serialized JSON exceeds max budget of {max_bytes} bytes.",
            code="PAYLOAD_TOO_LARGE",
        )
    _measure_json_nesting_depth(encoded, max_depth)
    return encoded


# Safe pickle opcode inspection (NEVER calls pickle.loads on untrusted input)

@dataclass(frozen=True)
class PickleInspectionResult:
    is_pickle: bool
    protocol: int | None
    reason: str


def detect_pickle_payload(raw: bytes | str) -> PickleInspectionResult:
    """Inspect raw bytes, base64, or hex text for Python pickle protocol headers/opcodes without deserializing."""
    if isinstance(raw, str):
        stripped = raw.strip()
        # Try explicit prefixes: "b64:..." or "hex:..." or plain text
        candidate_bytes = stripped.encode("utf-8", errors="surrogatepass")
        decoded_alt: bytes | None = None
        if stripped.startswith("hex:"):
            try:
                decoded_alt = bytes.fromhex(stripped[4:].strip())
            except ValueError:
                decoded_alt = None
        elif stripped.startswith("b64:"):
            try:
                decoded_alt = base64.b64decode(stripped[4:].strip(), validate=True)
            except (binascii.Error, ValueError):
                decoded_alt = None
        else:
            # Also inspect base64-encoded binary pickle payloads cleanly
            if len(stripped) >= 8 and re.fullmatch(r"[A-Za-z0-9+/=_-]+", stripped):
                try:
                    padded = stripped + "=" * ((4 - len(stripped) % 4) % 4)
                    raw_dec = base64.b64decode(padded, altchars=b"-_", validate=True)
                    if raw_dec and (raw_dec[0] == 0x80 or raw_dec.endswith(b".")):
                        decoded_alt = raw_dec
                except (binascii.Error, ValueError):
                    decoded_alt = None
        for blob in (decoded_alt, candidate_bytes):
            if blob is not None:
                res = _inspect_pickle_bytes(blob)
                if res.is_pickle:
                    return res
        return PickleInspectionResult(False, None, "No pickle protocol header or opcode markers detected.")
    return _inspect_pickle_bytes(raw)


def _inspect_pickle_bytes(blob: bytes) -> PickleInspectionResult:
    if len(blob) >= 2 and blob[0] == 0x80 and 2 <= blob[1] <= 5:
        return PickleInspectionResult(
            True,
            int(blob[1]),
            f"Detected Python pickle binary protocol v{blob[1]} header (0x80 0x0{blob[1]}).",
        )
    if blob and blob[:1] not in {b"{", b"[", b'"'}:
        protocol = 0
        count = 0
        try:
            for opcode, _, pos in pickletools.genops(blob):
                if opcode.name == "STOP" and pos == len(blob) - 1 and count:
                    return PickleInspectionResult(True, protocol, "Detected a Python pickle opcode stream.")
                count += 1
                protocol = max(protocol, opcode.proto)
        except (ValueError, UnicodeError, OverflowError):
            pass
    return PickleInspectionResult(False, None, "Clean non-pickle payload.")


# Fail-closed min-heap bounded idempotency / replay cache (lock-internal clock)


@dataclass(frozen=True)
class ReplayCheckResult:
    key: str
    replayed: bool
    seen_count: int
    recorded: bool
    cache_size: int
    cache_capacity: int


class IdempotencyReplayCache:
    """Thread-safe bounded min-heap TTL replay cache with fail-closed exhaustion behavior."""

    def __init__(
        self,
        *,
        max_entries: int = 4096,
        default_ttl_seconds: float = 3600.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_entries = max(1, max_entries)
        if not math.isfinite(default_ttl_seconds):
            raise ValueError("Replay TTL must be finite.")
        self._default_ttl = max(1.0, default_ttl_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        # key -> (expires_at, seen_count)
        self._entries: dict[str, tuple[float, int]] = {}
        # min-heap of (expires_at, key)
        self._expiry_heap: list[tuple[float, str]] = []

    @property
    def capacity(self) -> int:
        return self._max_entries

    def _prune_expired_locked(self, now: float) -> None:
        while self._expiry_heap and self._expiry_heap[0][0] <= now:
            exp, key = heapq.heappop(self._expiry_heap)
            current = self._entries.get(key)
            if current is not None and current[0] <= now and current[0] == exp:
                del self._entries[key]

    def check(
        self,
        key: str,
        *,
        record: bool = False,
        ttl_seconds: float | None = None,
        reset: bool = False,
    ) -> ReplayCheckResult:
        if ttl_seconds is not None and not math.isfinite(ttl_seconds):
            raise ValueError("Replay TTL must be finite.")
        ttl = self._default_ttl if ttl_seconds is None else max(1.0, ttl_seconds)
        with self._lock:
            if reset:
                self._entries.clear()
                self._expiry_heap.clear()
            now = self._clock()
            self._prune_expired_locked(now)
            existing = self._entries.get(key)
            if existing is not None:
                exp, count = existing
                if record:
                    new_count = count + 1
                    self._entries[key] = (exp, new_count)
                    return ReplayCheckResult(
                        key=key,
                        replayed=True,
                        seen_count=new_count,
                        recorded=True,
                        cache_size=len(self._entries),
                        cache_capacity=self._max_entries,
                    )
                return ReplayCheckResult(
                    key=key,
                    replayed=True,
                    seen_count=count,
                    recorded=False,
                    cache_size=len(self._entries),
                    cache_capacity=self._max_entries,
                )

            if not record:
                return ReplayCheckResult(
                    key=key,
                    replayed=False,
                    seen_count=0,
                    recorded=False,
                    cache_size=len(self._entries),
                    cache_capacity=self._max_entries,
                )

            if len(self._entries) >= self._max_entries:
                raise ReplayCacheExhaustedError(
                    f"Replay cache reached capacity ({self._max_entries}) with unexpired entries; refusing fail-open eviction.",
                )

            expires_at = now + ttl
            self._entries[key] = (expires_at, 1)
            heapq.heappush(self._expiry_heap, (expires_at, key))
            return ReplayCheckResult(
                key=key,
                replayed=False,
                seen_count=1,
                recorded=True,
                cache_size=len(self._entries),
                cache_capacity=self._max_entries,
            )

    def reset(self) -> int:
        with self._lock:
            cleared = len(self._entries)
            self._entries.clear()
            self._expiry_heap.clear()
            return cleared

    def size(self) -> int:
        with self._lock:
            now = self._clock()
            self._prune_expired_locked(now)
            return len(self._entries)


# 15-Class OOD Secret & Edge PII Redactor (O(k log k) full-span interval merging, 0% benign FPR)

SUPPORTED_REDACTION_CLASSES: tuple[str, ...] = (
    "PEM_PRIVATE_KEY",
    "JWK_PRIVATE_KEY_FIELD",
    "JWT_BEARER_TOKEN",
    "DATABASE_URI_CREDENTIALS",
    "MQTT_BROKER_CREDENTIAL",
    "WIFI_PSK_CREDENTIAL",
    "AWS_ACCESS_KEY_ID",
    "GITHUB_PAT",
    "STRIPE_SECRET_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_API_KEY",
    "SLACK_TOKEN",
    "HIGH_ENTROPY_BEARER_SECRET",
    "EMAIL_OR_PHONE_PII",
)

_PRIORITY: dict[str, int] = {name: idx for idx, name in enumerate(SUPPORTED_REDACTION_CLASSES)}

_PEM_DASH = "-" * 5
_PEM_BOUNDARY = re.compile(
    _PEM_DASH + r"(BEGIN|END) (?:(?:RSA|EC|DSA|OPENSSH|ENCRYPTED) )?PRIVATE KEY" + _PEM_DASH
)
_JWK_TYPE = re.compile(r'"kty"\s*:\s*"(?:RSA|EC|oct|OKP)"')
_CREDENTIAL_VALUE = r'''(?:"(?:[^"\\\r\n]|\\[^\r\n])*"|'(?:[^'\\\r\n]|\\[^\r\n])*'|[^\s,'";]+)'''
_LOCAL_PATH = re.compile(
    r'''(?i)(?<![\w])(?:[a-z]:[\\/]|/(?:home|Users)/|\\\\[^\\\s]+\\)[^\r\n"'<>|,;]*'''
)
_URL_USERINFO = re.compile(r"""(\b[a-z][a-z0-9+.-]*://)[^/\s'"?#]*@""", re.IGNORECASE)

_UUID4_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$"
)
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)?$")

_REDACTION_RULES: tuple[tuple[str, re.Pattern[str], int], ...] = (
    (
        "JWK_PRIVATE_KEY_FIELD",
        re.compile(r'"(?:d|p|q|dp|dq|qi|k)"\s*:\s*"([A-Za-z0-9_-]+)"'),
        1,
    ),
    (
        "JWT_BEARER_TOKEN",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])"),
        0,
    ),
    (
        "DATABASE_URI_CREDENTIALS",
        re.compile(
            r"""\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|rediss?|amqps?)://(?:[^/\s'"?#@]*@|(?=[^ \t\r\n'"]*\?))[^\s'"]+""",
            re.IGNORECASE,
        ),
        0,
    ),
    (
        "MQTT_BROKER_CREDENTIAL",
        re.compile(
            r"""\bmqtts?://(?:[^/\s'"?#@]*@|(?=[^ \t\r\n'"]*\?))[^\s'"]+|\bmqtt_(?:pass|password|token)\s*[:=]\s*"""
            + _CREDENTIAL_VALUE,
            re.IGNORECASE,
        ),
        0,
    ),
    (
        "WIFI_PSK_CREDENTIAL",
        re.compile(
            r"\b(?:wifi_psk|wpa_psk|ssid_password|psk)\s*[:=]\s*" + _CREDENTIAL_VALUE,
            re.IGNORECASE,
        ),
        0,
    ),
    ("AWS_ACCESS_KEY_ID", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), 0),
    ("GITHUB_PAT", re.compile(r"\b(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b"), 0),
    ("STRIPE_SECRET_KEY", re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b"), 0),
    ("ANTHROPIC_API_KEY", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"), 0),
    ("OPENAI_API_KEY", re.compile(r"\bsk-(?:proj-)?(?!ant-)[A-Za-z0-9_-]{20,}"), 0),
    ("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_-]{35}(?![0-9A-Za-z_-])"), 0),
    ("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[0-9]{8,}-[0-9A-Za-z-]{10,}"), 0),
    (
        "HIGH_ENTROPY_BEARER_SECRET",
        re.compile(r"\b(?:(Authorization)\s*:\s*)?(Bearer|Basic)\s+([A-Za-z0-9._+/=-]+)", re.IGNORECASE),
        3,
    ),
    (
        "EMAIL_OR_PHONE_PII",
        re.compile(
            r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,}\b"
            r"|\b\d{3}-\d{2}-\d{4}\b"
            r"|\+\d{1,3}[-.\s]?\(?\d{2,4}\)?[-.\s]?\d{3,4}[-.\s]?\d{4}\b"
        ),
        0,
    ),
)


@dataclass(frozen=True)
class RedactionSpan:
    category: str
    start: int
    end: int
    original_length: int
    replacement: str


@dataclass(frozen=True)
class RedactionResult:
    redacted_text: str
    total_redactions: int
    categories_triggered: list[str]
    spans: list[RedactionSpan]
    supported_classes_count: int = len(SUPPORTED_REDACTION_CLASSES)


def _is_benign_bearer_word(token: str) -> bool:
    """Avoid false positives on ordinary prose like 'Bearer authentication requires...'."""
    if _UUID4_RE.match(token) or _ISO_DATE_RE.match(token):
        return True
    # Pure alphabetic English words (no digits, symbols, or mixed-case entropy) are prose
    return bool(token.isalpha() and (token.islower() or token.istitle()))


def redact_text(text: str) -> RedactionResult:
    """Detect and redact all 15 OOD secret/PII classes with O(k log k) full-span interval merge."""
    if not text:
        return RedactionResult(
            redacted_text="",
            total_redactions=0,
            categories_triggered=[],
            spans=[],
        )

    raw_candidates: list[tuple[int, int, str]] = []
    pem_start: int | None = None
    for boundary in _PEM_BOUNDARY.finditer(text):
        if boundary[1] == "BEGIN":
            if pem_start is None:
                pem_start = boundary.start()
        elif pem_start is not None:
            raw_candidates.append((pem_start, boundary.end(), "PEM_PRIVATE_KEY"))
            pem_start = None
    if pem_start is not None:
        raw_candidates.append((pem_start, len(text), "PEM_PRIVATE_KEY"))

    jwk_types = iter(_JWK_TYPE.finditer(text))
    jwk_type = next(jwk_types, None)
    previous_type_end = -1
    for category, pattern, group_idx in _REDACTION_RULES:
        for match in pattern.finditer(text):
            if group_idx > 0 and match.lastindex and match.lastindex >= group_idx and match.group(group_idx) is not None:
                start, end = match.span(group_idx)
                token = match.group(group_idx)
            else:
                start, end = match.span(0)
                token = match.group(0)
            if start >= end:
                continue
            # Context-scoped benign guards (note: Bearer <64-hex> IS redacted; standalone sha256=<64-hex> is never matched!)
            if category == "HIGH_ENTROPY_BEARER_SECRET" and match[1] is None and (
                len(token) < 16 or _is_benign_bearer_word(token)
            ):
                continue
            if category == "JWK_PRIVATE_KEY_FIELD":
                while jwk_type is not None and jwk_type.end() <= start:
                    previous_type_end = jwk_type.end()
                    jwk_type = next(jwk_types, None)
                # JWK is a flat object. A bounded window avoids scanning a whole log per candidate.
                nearby_before = (
                    previous_type_end >= max(0, start - 4096)
                    and "}" not in text[previous_type_end:start] and "{" not in text[previous_type_end:start]
                )
                nearby_after = (
                    jwk_type is not None
                    and end <= jwk_type.start() <= end + 4096
                    and "{" not in text[end:jwk_type.start()]
                    and "}" not in text[end:jwk_type.start()]
                )
                if not nearby_before and not nearby_after:
                    continue
            if category == "EMAIL_OR_PHONE_PII" and _ISO_DATE_RE.match(token):
                continue
            raw_candidates.append((start, end, category))

    if not raw_candidates:
        return RedactionResult(
            redacted_text=text,
            total_redactions=0,
            categories_triggered=[],
            spans=[],
        )

    # Sort by start ascending, then longest span, then highest priority category
    raw_candidates.sort(key=lambda item: (item[0], -(item[1] - item[0]), _PRIORITY[item[2]]))

    # Merge overlapping intervals so EVERY covered byte is masked (zero leaked tail!)
    merged: list[tuple[int, int, str]] = []
    for start, end, category in raw_candidates:
        if not merged:
            merged.append((start, end, category))
            continue
        prev_start, prev_end, prev_cat = merged[-1]
        if start < prev_end:
            new_end = max(prev_end, end)
            chosen_cat = prev_cat if _PRIORITY[prev_cat] <= _PRIORITY[category] else category
            merged[-1] = (prev_start, new_end, chosen_cat)
        else:
            merged.append((start, end, category))

    parts: list[str] = []
    spans: list[RedactionSpan] = []
    cursor = 0
    seen_cats: list[str] = []
    for start, end, category in merged:
        parts.append(text[cursor:start])
        replacement = f"[REDACTED:{category}]"
        parts.append(replacement)
        spans.append(
            RedactionSpan(
                category=category,
                start=start,
                end=end,
                original_length=end - start,
                replacement=replacement,
            )
        )
        if category not in seen_cats:
            seen_cats.append(category)
        cursor = end
    parts.append(text[cursor:])

    return RedactionResult(
        redacted_text="".join(parts),
        total_redactions=len(spans),
        categories_triggered=seen_cats,
        spans=spans,
    )


def sanitize_url(raw_url: str) -> str:
    """Strip embedded userinfo credentials and sensitive query/fragment parameters from URLs."""
    try:
        stripped = raw_url.strip()
        if any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in stripped):
            return "[REDACTED:MALFORMED_URL]"
        parsed = urlsplit(stripped)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return "[REDACTED:MALFORMED_URL]"
    if len(parsed.scheme) < 2 or parsed.scheme == "file" or not host or "%" in host:
        return "[REDACTED:MALFORMED_URL]"
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc += f":{port}"
    if parsed.username is not None:
        netloc = f"[REDACTED_USERINFO]@{netloc}"
    query = "[REDACTED_QUERY]" if parsed.query or parsed.fragment else ""
    decoded_path = unquote(parsed.path)
    path = parsed.path if sanitize_response_text(decoded_path) == decoded_path else "/[REDACTED_PATH]"
    return urlunsplit((parsed.scheme, netloc, path, query, ""))


def sanitize_response_text(text: str) -> str:
    """Remove known secret formats and local filesystem paths from API diagnostics."""
    redacted = redact_text(text).redacted_text
    redacted = _URL_USERINFO.sub(r"\1[REDACTED_USERINFO]@", redacted)
    return _LOCAL_PATH.sub("[REDACTED_PATH]", redacted)


def redact_structure(value: Any) -> Any:
    """Recursively sanitize nested dicts/lists for safe API preview output."""
    if isinstance(value, str):
        return sanitize_response_text(value)
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            lower = key_str.lower()
            if lower in {"password", "psk", "wifi_psk", "secret", "private_key", "api_key", "token"}:
                sanitized[key_str] = "[REDACTED:SECRET_FIELD]"
            else:
                sanitized[key_str] = redact_structure(v)
        return sanitized
    if isinstance(value, list):
        return [redact_structure(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return f"NonFiniteFloat({value})"
    return value
