"""Security, strict RFC-8259 JSON, anti-pickle, replay sandbox, and 15-class OOD redaction tests."""

from __future__ import annotations

import base64
import pickle

import pytest

from huey_pi_workflow.errors import PayloadBudgetError, ReplayCacheExhaustedError, UnsafeSerializationError
from huey_pi_workflow.security import (
    IdempotencyReplayCache,
    detect_pickle_payload,
    redact_text,
    sanitize_url,
    strict_json_dumps,
    strict_json_loads,
)


def test_strict_json_rejects_nan_infinity_overflow_1e400_duplicates_and_depth() -> None:
    for bad in (
        '{"v":NaN}',
        '{"v":Infinity}',
        '{"v":-Infinity}',
        '{"v":1e400}',
        '{"v":-1e400}',
        '{"a":1,"a":2}',
    ):
        with pytest.raises(UnsafeSerializationError):
            strict_json_loads(bad)

    with pytest.raises(UnsafeSerializationError):
        strict_json_loads("[" * 15 + "1" + "]" * 15, max_depth=12)

    with pytest.raises(PayloadBudgetError):
        strict_json_loads('{"x":"' + "a" * 500 + '"}', max_bytes=256)

    assert strict_json_loads('{"ok":true,"n":42}') == {"ok": True, "n": 42}


def test_pickle_detector_catches_binary_text_and_base64_without_deserializing() -> None:
    for protocol in (0, 1, 4, 5):
        sample = pickle.dumps(["inert fixture", 42], protocol=protocol)
        assert detect_pickle_payload(sample).is_pickle
        assert detect_pickle_payload("b64:" + base64.b64encode(sample).decode()).is_pickle
    assert not detect_pickle_payload('{"safe":"Literal __reduce__ and STACK_GLOBAL documentation"}').is_pickle


def test_replay_cache_lock_clock_readonly_peek_and_fail_closed_exhaustion() -> None:
    now = [100.0]
    cache = IdempotencyReplayCache(max_entries=2, default_ttl_seconds=10.0, clock=lambda: now[0])

    # Read-only check does not mutate cache
    r0 = cache.check("k1", record=False)
    assert r0.replayed is False and r0.recorded is False and r0.cache_size == 0

    r1 = cache.check("k1", record=True)
    assert r1.replayed is False and r1.recorded is True and r1.cache_size == 1

    r2 = cache.check("k1", record=False)
    assert r2.replayed is True and r2.recorded is False and r2.seen_count == 1

    cache.check("k2", record=True)
    with pytest.raises(ReplayCacheExhaustedError):
        cache.check("k3", record=True)

    # After TTL expires, min-heap pruning frees slots cleanly
    now[0] = 115.0
    r3 = cache.check("k3", record=True)
    assert r3.replayed is False and r3.cache_size == 1


def test_url_sanitization_strips_userinfo_and_query() -> None:
    clean = sanitize_url("mqtts://piuser:SuperSecret99@broker.edge.local:8883/cam?token=abc")
    assert "SuperSecret99" not in clean
    assert "token=abc" not in clean
    assert "[REDACTED_USERINFO]@broker.edge.local:8883/cam" in clean


def test_overlapping_redaction_and_bearer_hex_vs_standalone_sha256() -> None:
    # Bearer <64-hex> MUST be redacted
    bearer_hex = "Authorization: Bearer " + ("a1b2c3d4" * 8)
    r_bearer = redact_text(bearer_hex)
    assert r_bearer.total_redactions == 1
    assert ("a1b2c3d4" * 8) not in r_bearer.redacted_text

    # Standalone sha256=<64-hex> & UUID4 & ISO timestamp MUST have 0 false positives
    benign = "sha256=" + ("e3b0c442" * 8) + " req=550e8400-e29b-41d4-a716-446655440000 ts=2026-12-06T09:00:00Z"
    assert redact_text(benign).total_redactions == 0


def test_utf8_byte_budget_surrogates_and_serialized_depth_are_symmetric() -> None:
    assert strict_json_loads('"é"', max_bytes=4) == "é"
    with pytest.raises(PayloadBudgetError):
        strict_json_loads('"é"', max_bytes=3)
    for invalid in ('"\\uD800"', b'"\xFF"', '"' + chr(0xD800) + '"'):
        with pytest.raises(UnsafeSerializationError, match="UTF-8|Unicode"):
            strict_json_loads(invalid)
    assert strict_json_loads('"\\uD83D\\uDE00"') == chr(0x1F600)
    with pytest.raises(UnsafeSerializationError, match="depth"):
        strict_json_dumps({"one": {"two": {"three": {}}}}, max_depth=3)
    with pytest.raises(UnsafeSerializationError) as refusal:
        strict_json_loads('{"confidential-fixture-key":1,"confidential-fixture-key":2}')
    assert "confidential" not in str(refusal.value)


def test_redaction_covers_quoted_credentials_padding_and_private_jwk_context() -> None:
    credential = "fixture word phrase"
    basic = base64.b64encode(b"fixture:dummy").decode()
    log = f'wifi_psk="{credential}" Authorization: Basic {basic}'
    result = redact_text(log)
    assert credential not in result.redacted_text and basic not in result.redacted_text
    assert any(log[span.start:span.end] == basic for span in result.spans)
    assert redact_text('{"k":"workflow"}').total_redactions == 0
    assert redact_text('{"k":"mockMaterial","kty":"oct"}').categories_triggered == ["JWK_PRIVATE_KEY_FIELD"]
    benign = "The Bearer authentication specification uses GPIO BCM18. UUID=550e8400-e29b-41d4-a716-446655440000"
    assert redact_text(benign).redacted_text == benign


def test_broker_url_handles_ipv6_user_only_and_query_without_userinfo() -> None:
    assert sanitize_url("mqtts://fixture@[2001:db8::1]:8883/topic?token=fixture#secret") == (
        "mqtts://[REDACTED_USERINFO]@[2001:db8::1]:8883/topic?[REDACTED_QUERY]"
    )
    assert sanitize_url("mqtts://example.invalid:no") == "[REDACTED:MALFORMED_URL]"
    query = "mqtts://example.invalid/topic?token=dummy"
    assert "token=dummy" not in redact_text(query).redacted_text
