"""API contract, live OpenAPI byte parity, outermost CORS 413/500, and audit_sandbox isolation tests."""

from __future__ import annotations

import json
from threading import Event, Lock

import anyio
import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from starlette.types import Message, Scope

from huey_pi_workflow.api import create_app
from huey_pi_workflow.api_models import LabSimulateRequest, LabSimulateResponse
from huey_pi_workflow.config import Settings, get_backend_root
from huey_pi_workflow.presets import BUILTIN_PRESETS


def test_live_openapi_matches_exported_snapshot_byte_for_byte() -> None:
    app = create_app()
    snapshot_path = get_backend_root() / "docs" / "openapi.json"
    expected = snapshot_path.read_bytes()
    actual = (json.dumps(app.openapi(), indent=2, sort_keys=False) + "\n").encode("utf-8")
    assert actual == expected
    paths = set(app.openapi()["paths"].keys())
    assert paths == {
        "/health",
        "/api/v1/meta",
        "/api/v1/presets",
        "/api/v1/inspect/preset",
        "/api/v1/inspect/custom",
        "/api/v1/lab/simulate",
        "/api/v1/security/audit",
        "/api/v1/benchmarks",
    }


def test_health_meta_and_all_8_presets_match_expected_verdicts() -> None:
    client = TestClient(create_app())
    assert client.get("/health").json() == {"status": "ok"}

    meta = client.get("/api/v1/meta")
    assert meta.status_code == 200
    assert meta.json()["upstream"]["provenance_verified"] is True
    assert meta.json()["preset_count"] == 8

    plist = client.get("/api/v1/presets")
    assert plist.status_code == 200
    assert len(plist.json()["presets"]) == 8

    for preset in BUILTIN_PRESETS:
        resp = client.post("/api/v1/inspect/preset", json={"preset_id": preset.id})
        assert resp.status_code == 200
        body = resp.json()
        assert body["upstream"]["status"] == preset.expected_upstream_status, preset.id
        assert body["guard"]["status"] == preset.expected_guard_status, preset.id
        assert body["diff_summary"]["delta_classification"] in {
            "SECURITY_HARDENED",
            "RESILIENCE_RECOVERED",
            "POLICY_ENFORCED",
            "PARITY_PASS",
            "PARITY_BLOCK",
            "DIVERGED_REVIEW",
        }


def test_omitted_policy_fields_inherit_live_settings() -> None:
    custom_settings = Settings(max_ai_ram_mb=1536, thermal_warn_c=70.0, thermal_critical_c=76.0)
    client = TestClient(create_app(custom_settings))
    resp = client.post("/api/v1/inspect/preset", json={"preset_id": "clean_parity_flow"})
    assert resp.status_code == 200
    tel = resp.json()["hardware_telemetry"]
    assert tel["ram_budget_mb"] == 1536
    assert tel["thermal_warn_c"] == 70.0
    assert tel["thermal_critical_c"] == 76.0


def test_cors_headers_present_on_413_and_500_for_allowed_origin() -> None:
    app = create_app()

    @app.get("/_test_boom")
    async def _boom() -> dict[str, str]:
        raise RuntimeError("synthetic failure for CORS 500 check")

    client = TestClient(app, raise_server_exceptions=False)
    origin = "http://127.0.0.1:4173"

    # 413 PAYLOAD_TOO_LARGE
    huge_body = '{"log_text":"' + ("A" * 140_000) + '"}'
    r413 = client.post(
        "/api/v1/security/audit",
        content=huge_body,
        headers={"Content-Type": "application/json", "Origin": origin, "X-Request-ID": "req_valid_413"},
    )
    assert r413.status_code == 413
    assert r413.headers.get("access-control-allow-origin") == origin
    assert r413.headers.get("x-request-id") == "req_valid_413"
    assert r413.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

    # 500 INTERNAL_ERROR
    r500 = client.get("/_test_boom", headers={"Origin": origin})
    assert r500.status_code == 500
    assert r500.headers.get("access-control-allow-origin") == origin
    assert r500.headers.get("x-request-id", "").startswith("req_")
    assert r500.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "RuntimeError" not in r500.text


def test_strict_ascii_request_id_rejects_non_ascii_and_bad_chars() -> None:
    client = TestClient(create_app())
    r_bad = client.get("/health", headers={"X-Request-ID": "bad id;drop"})
    assert r_bad.headers["x-request-id"].startswith("req_")
    r_ok = client.get("/health", headers={"X-Request-ID": "trace-pi4b.01"})
    assert r_ok.headers["x-request-id"] == "trace-pi4b.01"


def test_audit_replay_sandbox_is_strictly_isolated_from_runtime_cache() -> None:
    app = create_app()
    svc = app.state.service
    assert svc.audit_replay_cache is not svc.runtime_replay_cache
    svc.runtime_replay_cache.check("runtime-live-key", record=True)

    client = TestClient(app)
    # Auto read-only audit does not mutate audit_sandbox
    r1 = client.post("/api/v1/security/audit", json={"idempotency_key": "demo-01", "record_replay": False})
    assert r1.status_code == 200
    assert r1.json()["replay_guard"]["recorded"] is False
    assert r1.json()["replay_guard"]["cache_size"] == 0
    assert r1.json()["replay_guard"]["cache_scope"] == "audit_sandbox"

    # Explicit record + second call triggers replay
    r2 = client.post("/api/v1/security/audit", json={"idempotency_key": "demo-01", "record_replay": True})
    assert r2.json()["replay_guard"]["recorded"] is True
    assert r2.json()["replay_guard"]["replayed"] is False
    r3 = client.post("/api/v1/security/audit", json={"idempotency_key": "demo-01", "record_replay": True})
    assert r3.json()["replay_guard"]["replayed"] is True
    assert r3.json()["replay_guard"]["status"] == "BLOCKED"

    # Reset clears ONLY audit_sandbox, leaving runtime_replay_cache intact!
    r4 = client.post("/api/v1/security/audit", json={"reset_replay_cache": True})
    assert r4.status_code == 200
    assert r4.json()["replay_guard"]["cache_size"] == 0
    assert svc.runtime_replay_cache.size() == 1


def test_lab_simulate_returns_both_axes_and_validates_thermal_bounds() -> None:
    client = TestClient(create_app())
    r_bad = client.post(
        "/api/v1/lab/simulate",
        json={"resource": {"thermal_warn_c": 82.0, "thermal_critical_c": 78.0}},
    )
    assert r_bad.status_code == 400
    assert r_bad.json()["error"]["code"] == "INVALID_POLICY_CONFIG"

    r_ok = client.post(
        "/api/v1/lab/simulate",
        json={"resource": {"workload_count": 12}, "wal_durability": {"batch_tasks": 60, "rounds": 2}},
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["resource_simulation"]["guard"]["oom_breaches"] == 0
    assert body["wal_durability_benchmark"]["guard"]["recovery_rate_pct"] == 100.0
    assert body["wal_durability_benchmark"]["clean_parity_ok"] is True


def test_custom_inspect_and_404_preset() -> None:
    client = TestClient(create_app())
    assert client.post("/api/v1/inspect/preset", json={"preset_id": "nonexistent"}).status_code == 404

    r_custom = client.post(
        "/api/v1/inspect/custom",
        json={
            "nodes": [
                {"id": "s1", "label": "Sensor", "ram_mb": 120, "priority": "high"},
                {"id": "s2", "label": "Infer", "ram_mb": 520, "priority": "normal", "depends_on": ["s1"]},
            ],
            "inject_power_loss_at_step": 1,
            "ambient_temp_c": 64.0,
        },
    )
    assert r_custom.status_code == 200
    data = r_custom.json()
    assert data["upstream"]["status"] == "VULNERABLE"
    assert data["guard"]["status"] == "PASSED"
    assert data["diff_summary"]["delta_classification"] == "RESILIENCE_RECOVERED"


def test_preflight_and_chunked_oversize_keep_cors_and_request_ids() -> None:
    app = create_app()
    origin = "http://localhost:5173"
    with TestClient(app) as client:
        preflight = client.options("/api/v1/security/audit", headers={
            "Origin": origin, "Access-Control-Request-Method": "POST", "X-Request-ID": "preflight.1",
        })
        assert preflight.status_code == 200 and preflight.headers["x-request-id"] == "preflight.1"
        denied = client.options("/api/v1/security/audit", headers={
            "Origin": "https://example.invalid", "Access-Control-Request-Method": "POST",
        })
        assert denied.status_code == 400 and "access-control-allow-origin" not in denied.headers
        assert denied.json()["error"]["request_id"] == denied.headers["x-request-id"]

    async def send_chunked() -> list[Message]:
        scope: Scope = {
            "type": "http", "http_version": "1.1", "method": "POST", "path": "/api/v1/security/audit",
            "scheme": "http", "query_string": b"", "headers": [
                (b"origin", origin.encode()), (b"x-request-id", b"good\xffid"),
                (b"content-type", b"application/json"),
            ],
        }
        chunks = iter([
            {"type": "http.request", "body": b"x" * 80_000, "more_body": True},
            {"type": "http.request", "body": b"x" * 60_000, "more_body": False},
        ])
        output: list[Message] = []

        async def receive() -> Message:
            return next(chunks)

        async def send(message: Message) -> None:
            output.append(message)

        await app(scope, receive, send)
        return output

    output = anyio.run(send_chunked)
    assert [message["type"] for message in output] == ["http.response.start", "http.response.body"]
    headers = dict(output[0]["headers"])
    assert output[0]["status"] == 413
    assert headers[b"access-control-allow-origin"] == origin.encode()
    assert headers[b"x-request-id"].startswith(b"req_")
    assert json.loads(output[1]["body"])["error"]["request_id"] == headers[b"x-request-id"].decode("ascii")


def test_http_strict_json_and_invalid_audit_do_not_mutate_cache() -> None:
    app = create_app()
    service = app.state.service
    service.audit_replay_cache.check("existing", record=True)
    with TestClient(app) as client:
        for invalid in (
            b'{"record_replay":false,"record_replay":true,"idempotency_key":"sample"}',
            b'{"idempotency_key":"\xFF"}',
            b'{"log_text":"\\ud800","reset_replay_cache":true}',
            b'{"log_text":1e400}',
        ):
            response = client.post("/api/v1/security/audit", content=invalid, headers={"Content-Type": "application/json"})
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "VALIDATION_ERROR"
        response = client.post("/api/v1/security/audit", json={"reset_replay_cache": True, "log_text": "é" * 32_769})
        assert response.status_code == 413
        assert service.audit_replay_cache.size() == 1


def test_custom_graph_domain_mapping_and_configured_node_cap() -> None:
    with TestClient(create_app(Settings(max_dag_nodes=65))) as client:
        nodes = [{"id": str(i), "label": "stage", "ram_mb": 32} for i in range(65)]
        passed = client.post("/api/v1/inspect/custom", json={"nodes": nodes})
        assert passed.status_code == 200 and len(passed.json()["dag_stages"]) == 65
        nodes[0]["depends_on"] = ["missing"]
        bad = client.post("/api/v1/inspect/custom", json={"nodes": nodes})
        assert bad.status_code == 400 and bad.json()["error"]["code"] == "INVALID_WORKFLOW_GRAPH"
        assert bad.json()["error"]["detail"]["reason_code"] == "UNKNOWN_DEPENDENCY"


def test_custom_payload_and_lifecycle_verdicts_report_the_actual_inputs() -> None:
    with TestClient(create_app()) as client:
        nodes = [{"id": "only", "label": "Single stage", "ram_mb": 3000}]
        payload = {"nodes": nodes, "inject_power_loss_at_step": 1}
        assert client.post("/api/v1/inspect/custom", json=payload).status_code == 400
        oversized = client.post("/api/v1/inspect/custom", json={"nodes": nodes}).json()
        assert oversized["upstream"]["status"] == "VULNERABLE"
        assert oversized["guard"]["status"] == "BLOCKED"
        payload = {"nodes": nodes, "raw_payload_override": "{", "payload_mode": "non_finite_json"}
        malformed = client.post("/api/v1/inspect/custom", json=payload)
        assert malformed.status_code == 200
        assert malformed.json()["diff_summary"]["delta_classification"] == "PARITY_BLOCK"


def test_malformed_broker_url_and_sensitive_diagnostics_are_sanitized() -> None:
    with TestClient(create_app()) as client:
        malformed = client.post("/api/v1/security/audit", json={"broker_url": "mqtt://example.invalid:invalid"})
        assert malformed.status_code == 200
        assert malformed.json()["redaction"]["sanitized_broker_url"] == "[REDACTED:MALFORMED_URL]"
        sensitive = "mqtt://fixture:dummy-password" + "@example.invalid"
        result = client.post("/api/v1/inspect/custom", json={"nodes": [{"id": "n", "label": sensitive}]})
        assert result.status_code == 200
        assert "dummy-password" not in result.text


def test_audit_at_capacity_keeps_passive_checks_and_rejects_new_writes() -> None:
    app = create_app(Settings(replay_cache_max_entries=16))
    for i in range(16):
        app.state.service.audit_replay_cache.check(str(i), record=True)
    with TestClient(app) as client:
        peek = client.post("/api/v1/security/audit", json={"idempotency_key": "16"})
        assert peek.json()["replay_guard"]["cache_size"] == 16
        denied = client.post("/api/v1/security/audit", json={"idempotency_key": "16", "record_replay": True})
        assert denied.status_code == 429 and denied.json()["error"]["code"] == "REPLAY_CACHE_EXHAUSTED"
        reset = client.post("/api/v1/security/audit", json={
            "idempotency_key": "16", "record_replay": True, "reset_replay_cache": True,
        })
        assert reset.json()["replay_guard"]["cache_size"] == 1


def test_simulation_limiter_bounds_workers_while_health_stays_responsive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    active = 0
    peak = 0
    lock = Lock()
    release = Event()

    async def probe() -> None:
        both_running = anyio.Event()

        def busy_worker(_: LabSimulateRequest) -> LabSimulateResponse:
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
                if active == 2:
                    anyio.from_thread.run_sync(both_running.set)
            try:
                if not release.wait(5):
                    raise RuntimeError("Fixture worker was not released.")
                return LabSimulateResponse(resource_simulation={}, wal_durability_benchmark={})
            finally:
                with lock:
                    active -= 1

        monkeypatch.setattr(app.state.service, "simulate_lab", busy_worker)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            async def request() -> None:
                assert (await client.post("/api/v1/lab/simulate", json={})).status_code == 200

            async with anyio.create_task_group() as tasks:
                for _ in range(5):
                    tasks.start_soon(request)
                try:
                    with anyio.fail_after(3):
                        await both_running.wait()
                        assert (await client.get("/health")).json() == {"status": "ok"}
                finally:
                    release.set()

    anyio.run(probe)
    assert peak == 2
