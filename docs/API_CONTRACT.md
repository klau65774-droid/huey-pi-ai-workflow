# API Contract — `huey-pi-ai-workflow`

> **Status**: LOCKED (Phase 2 Contract Freeze)  
> **Target Hardware Profile**: Raspberry Pi 4B (4 GB RAM, Cortex-A72 Quad-Core ARM64, SD-card storage, 80°C thermal throttle ceiling)  
> **Upstream Baseline**: `coleifer/huey` (`MIT`, commit `7ea73730b9b6d413effdd67880970eb3e674974c`, vendored unmodified in `backend/upstream_baseline/`)  
> **OpenAPI Export Target**: `backend/docs/openapi.json` (must match live FastAPI `app.openapi()` byte-for-byte)

---

## 1. Architecture, Ports & Global Conventions

- **Backend Base URL**: `http://127.0.0.1:8000` (FastAPI + Uvicorn, Python `>= 3.12`)
- **Frontend Dev / Preview URLs**: `http://127.0.0.1:5173` (dev proxy `/api` & `/health` -> `:8000`), `http://127.0.0.1:4173` (preview)
- **CORS Default**: `http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:4173,http://localhost:4173` (configurable via `HUEY_PI_CORS_ORIGINS`, never wildcard `*` with credentials). `CORSMiddleware` wraps the entire ASGI stack (outermost) so `413` and `500` responses include `Access-Control-Allow-Origin` and `X-Request-ID` for allowed origins.
- **Content-Type**: `application/json` (UTF-8 JSON) for all API payloads. The HTTP request envelope rejects duplicate keys, non-finite numbers, invalid Unicode, and nesting beyond 64 containers with `422 VALIDATION_ERROR`. Embedded queue payload strings use the configured workflow JSON budget.
- **Request ID**: Every response, including CORS preflight, includes `X-Request-ID`. Caller-supplied headers are validated with strict ASCII decoding and fullmatch `^[A-Za-z0-9._-]{1,64}$`. Invalid values are replaced with server-generated `req_<12hex>`.
- **Zero-PII / Zero-Path Guarantee**: No response, error envelope, OpenAPI example, or benchmark artifact may leak raw stack traces, local drive letters, user home paths, or unredacted credentials.

---

## 2. Unified Error Envelope (`400` / `404` / `413` / `422` / `429` / `500`)

All non-2xx responses return:

```json
{
  "error": {
    "code": "PAYLOAD_TOO_LARGE",
    "message": "Request body exceeds hard API limit of 131072 bytes.",
    "detail": null,
    "request_id": "req_8a4f2c1d9e0b"
  }
}
```

| HTTP Status | Canonical `error.code` Values | When Returned |
| :--- | :--- | :--- |
| `400` | `BAD_REQUEST`, `INVALID_WORKFLOW_GRAPH`, `INVALID_POLICY_CONFIG` | Semantically invalid domain input (e.g., empty audit input, conflicting thermal thresholds `thermal_critical_c <= thermal_warn_c`, `max_ai_ram_mb > total_ram_mb - os_reserve_mb`). |
| `404` | `PRESET_NOT_FOUND`, `NOT_FOUND` | Unknown `preset_id` or missing route. |
| `413` | `PAYLOAD_TOO_LARGE` | Request body exceeds `131,072` bytes or single payload/log exceeds `65,536` bytes. |
| `422` | `VALIDATION_ERROR` | Pydantic schema validation failure (`loc`, `msg`, `type` only — never raw secret echo). |
| `429` | `REPLAY_CACHE_EXHAUSTED` | A request to record a new audit key reaches the unexpired cache capacity. Passive probes remain available. |
| `500` | `INTERNAL_ERROR` | Unexpected server error (sanitized generic message, zero stack trace). |

---

## 3. No-False-Green Verdict & Delta Semantics (IRON RULE)

Every engine verdict (`upstream` vs `guard`) uses:

```ts
type VerdictStatus = "PASSED" | "BLOCKED" | "VULNERABLE" | "FAILED" | "ERROR";
type DeltaClassification =
  | "SECURITY_HARDENED"
  | "RESILIENCE_RECOVERED"
  | "POLICY_ENFORCED"
  | "PARITY_PASS"
  | "PARITY_BLOCK"
  | "DIVERGED_REVIEW";
```

- Accepting a malicious `pickle` RCE probe, losing an in-flight task on power loss, breaching the 4GB RAM ceiling (OOM), or starving safety alerts at `>= 80°C` MUST render `VULNERABLE` (rose), never `PASSED`.
- Frontend delta badges derive strictly from backend `diff_summary.delta_classification` and `diff_summary.summary`.

---

## 4. REST Endpoints (All 8 Routes)

### Route 1: `GET /health`
Returns `200 OK`: `{"status": "ok"}`.

### Route 2: `GET /api/v1/meta`
Returns service version, vendored `coleifer/huey` provenance (`70` files, commit `7ea73730`), live `Settings`-backed Raspberry Pi 4B 4GB hardware defaults, supported node kinds, and `preset_count: 8`.

### Route 3: `GET /api/v1/presets`
Lists the 8 deterministic Raspberry Pi 4B embedded AI workflow presets:
1. `power_loss_recovery` — Power-Loss Task Recovery (`huey/storage.py:936-948`)
2. `ram_4gb_model_slot_guard` — 4GB RAM Model-Slot Guard (`huey/consumer.py:86-145`)
3. `thermal_80c_throttle` — 80°C Thermal Throttle (`huey/consumer.py:86-145`)
4. `pickle_rce_blocker` — Pickle RCE Blocker (`huey/serializer.py:5,28,31`)
5. `confidence_cascade_dag` — Confidence Cascade DAG (`huey/api.py:517-519,895-899`)
6. `sqlite_wal_burst` — SQLite WAL Burst (`huey/storage.py:851-948`)
7. `cyclic_dag_guard` — Cyclic DAG & Depth Guard (DAG DoS & strict RFC-8259 JSON)
8. `clean_parity_flow` — Clean Parity Flow (legitimate low-RAM linear IoT AI pipeline)

### Route 4: `POST /api/v1/inspect/preset`
Runs a named preset side-by-side on unmodified `coleifer/huey` and `huey_pi_workflow`.
- Request: `{"preset_id": "power_loss_recovery", "policy_overrides": null}`
- Optional `policy_overrides` fields default to `None` and inherit live from `Settings`.
- Turning model-slot retention off makes each stage reserve transient RAM. Turning step checkpoints off keeps durable task dispositions and omits step outputs used to restore simulated execution state.
- Response: `preset_id`, `title`, `upstream_ref`, `hardware_telemetry` (`ram_peak_mb`, `ram_budget_mb`, `thermal_c`, `thermal_warn_c`, `thermal_critical_c`, `thermal_state`), `dag_stages[]`, `upstream`, `guard`, `diff_summary` (`verdict_changed`, `delta_classification`, `summary`, `latency_delta_ms`), `redacted_audit_log`, `redactions[]`.
- Errors: `400 INVALID_POLICY_CONFIG`, `404 PRESET_NOT_FOUND`, `422 VALIDATION_ERROR`.

### Route 5: `POST /api/v1/inspect/custom`
Runs side-by-side inspection on a custom embedded AI workflow DAG (`nodes[]`), fault injection settings (`inject_power_loss_at_step`, `ambient_temp_c`, `payload_mode`), and optional `PiResourcePolicy`.
- The schema accepts up to 256 nodes. The effective `max_dag_nodes` defaults to 64 and inherits from settings when omitted. Invalid graphs return `400 INVALID_WORKFLOW_GRAPH` with a specific `detail.reason_code`.
- The optional crash index is zero-based in the compiled order and must refer to a stage in the graph. Conditional nodes use the minimum reported confidence among their direct parents. They run if no parent has a confidence value.
- Errors: `400 BAD_REQUEST` / `INVALID_WORKFLOW_GRAPH` / `INVALID_POLICY_CONFIG`, `413 PAYLOAD_TOO_LARGE`, `422 VALIDATION_ERROR`.

### Route 6: `POST /api/v1/lab/simulate`
Runs deterministic CPU simulations on Raspberry Pi 4B 4GB hardware constraints across two axes:
1. **Axis 1 — 4GB RAM Model-Slot & Thermal Backpressure Simulation**: compares upstream concurrent execution vs hardened model-slot mutual exclusion & thermal shedding across configurable `workload_count` (`4..48`), `max_ai_ram_mb` (`512..3072`), `ambient_temp_c` (`45..90`), `heavy_model_ratio` (`0.1..0.9`), `seed`.
   Jobs that individually exceed the Guard RAM budget receive `BLOCKED_RAM` in the timeline. The simulation continues with eligible work, including safety tasks.
2. **Axis 2 — SQLite WAL Power-Loss Recovery & SD-Card Write Efficiency Benchmark**: compares unmodified `SqliteStorage` vs hardened WAL lease/ACK journal across configurable `batch_tasks` (`20..400`), `crash_rate` (`0.05..0.5`), `rounds` (`1..5`). Both sides use WAL with `synchronous=FULL` and paired crash selections. The response reports workload transaction counts, simulated crash recovery, and output parity. A transaction count measures SQLite commits.
- Errors: `400 INVALID_POLICY_CONFIG`, `422 VALIDATION_ERROR`.

### Route 7: `POST /api/v1/security/audit`
Performs strict serialization and RFC-8259 JSON auditing, isolated `audit_sandbox` replay checking, broker URL sanitization, and 15-class secret and PII redaction. The default `record_replay: false` leaves logical cache entries and hit counts unchanged. `reset_replay_cache: true` clears the audit sandbox after request validation. Reset and a replay check for the same request share one cache lock.
- Errors: `400 BAD_REQUEST`, `413 PAYLOAD_TOO_LARGE`, `422 VALIDATION_ERROR`, `429 REPLAY_CACHE_EXHAUSTED`.

### Route 8: `GET /api/v1/benchmarks`
Returns provenance-verified 3-tier benchmark metrics loaded from `docs/test_metrics.json`, exposing verbatim `ci_gates: dict[str, bool]`, `overall_pass`, `verification_status`, `provenance`, `tier1_workflow_conformance`, `tier2_pi4b_faults`, and `tier3_resilience_redaction`.
- An evaluated result may have failed gates. A stale or pending result has `overall_pass: false`. Historical Boolean gate values remain visible alongside the effective verification state.
- New reports include paired latency sample counts and the number of NAB windows that passed the Guard on Tier 1. Tier 2 format-only probes may report `upstream_status: "NOT_RUN"` within the benchmark case list. Tier 3 exposes the WAL parity fingerprint and whether recovery produced the expected outputs.
