# huey-pi-ai-workflow

> **Language**: **English** | [简体中文](README.zh.md)

**Durable Raspberry Pi 4B (4 GB RAM) Embedded AI Workflow DAG Runtime, 4 GB Model-Slot & 80°C Thermal Governor, and Forensic Console** — built on top of an unmodified, cryptographically pinned copy of [`coleifer/huey`](https://github.com/coleifer/huey) (`MIT`, commit `7ea73730`, 70 files verified).

Designed to run **100% locally on CPU** with **zero Redis, zero Docker, zero PyTorch bloat, and zero paid LLM APIs** — both on Windows/Linux development workstations and directly on **Raspberry Pi 4B (4 GB RAM, Cortex-A72 ARM64)** hardware.

---

## Why This Upgrade Exists (Verified Upstream Gaps on Pi 4B 4 GB RAM)

Running unmodified `coleifer/huey` (`7ea73730`) for multi-stage edge AI workflows on a 4 GB Raspberry Pi 4B exposes four concrete, reproducible failures:

1. **Power-Loss / OOM Permanent Task Loss (`huey/storage.py:936-948`)**: `SqliteStorage.dequeue()` executes `DELETE FROM task WHERE id = ?` *before* running the task. Abrupt power loss or an OOM-kill mid-inference permanently destroys the in-flight stage and breaks the downstream pipeline (`0%` recovery).
2. **Unsafe `pickle.loads()` Queue Serialization (`huey/serializer.py:5,28,31`)**: Default `Serializer` invokes Python `pickle.loads()` on queue payloads without schema validation, creating an arbitrary `__reduce__` code execution surface on tampered or corrupted local SQLite files and logging unredacted Wi-Fi/MQTT/API credentials.
3. **Zero 4 GB RAM Model-Slot Governor & 80°C Thermal Throttling (`huey/consumer.py:86-145`)**: Concurrent workers blindly co-schedule heavy quantized models (e.g., 1.82 GB SLM + 0.96 GB Vision = 2.78 GB > 2.56 GB usable AI budget), triggering Linux OOM-killer, and keep executing low-priority background indexing above 80°C while starving critical safety actuators.
4. **Linear `Task.then()` Chains Only (`huey/api.py:517-519,895-899`)**: No multi-parent DAG fan-in, no confidence-threshold conditional escalation (`TinyVLM -> [Fallback HeavySLM only if confidence < 0.75]`), no cycle detection, and per-task SQLite autocommits that accelerate microSD write amplification.

---

## Architecture

```mermaid
flowchart LR
    Sensor["Pi 4B Sensor / Camera / Telemetry"] --> Guard["Strict RFC-8259 JSON & Anti-Pickle Gate"]
    Guard --> Compiler["Kahn Topological DAG Compiler (Cycle & Node Bounds)"]
    Compiler --> WAL["DurableEdgeStore (SQLite WAL · Micro-Batch Lease/ACK · Step Checkpoints)"]
    WAL --> Gov["Pi 4B 4GB Governor (LRU Model-Slot Mutex · /sys thermal_zone0 75°C/80°C)"]
    Gov --> Cascade["Confidence Cascade (TinyVLM -> Conditional Fallback -> Fuse -> Safety Actuator)"]
    Cascade --> Redact["15-Class OOD Edge Redactor (Wi-Fi / MQTT / JWT / PEM / API Keys)"]
    Redact --> UI["FastAPI + React 19 Forensic Console (Unmodified coleifer/huey vs Guard)"]
```

---

## Console Screenshots (Live Production Build)

| Workflow Inspector (Dark · 1440px) | Workflow Inspector (Light · 1440px) |
| :---: | :---: |
| ![Workflow Inspector Dark](docs/screenshots/01_inspector_dark_desktop.png) | ![Workflow Inspector Light](docs/screenshots/02_inspector_light_desktop.png) |

| Pi 4B Resource Lab (Dark · 1440px) | Security & Redact Sandbox (Dark · 1440px) |
| :---: | :---: |
| ![Pi 4B Resource Lab](docs/screenshots/03_resource_lab_dark_desktop.png) | ![Security and Redact](docs/screenshots/04_security_dark_desktop.png) |

| Sealed Benchmarks (`10/10` CI Gates) | Tablet (`768px`) & Mobile (`375px`) |
| :---: | :---: |
| ![Benchmarks Dashboard](docs/screenshots/05_benchmarks_dark_desktop.png) | ![Tablet 768](docs/screenshots/06_inspector_tablet_768.png) ![Mobile 375](docs/screenshots/07_inspector_mobile_375.png) |

---

## 3-Tier Sealed External Blind Benchmarks (`10/10` CI Gates Passing)

All 38 external benchmark files (`1,799,439 B`, strictly outside this repository) are verified against the pinned 38-file canonical inventory SHA-256 manifest in memory before any evaluation executes, and all 12 tracked source files in [docs/test_metrics.json](docs/test_metrics.json) match the current tree (`verification_status: "evaluated"`, `overall_pass: true`, `drifted_files: []`, `metrics_sha256: eefe4d92:...:9fb0fdcd`):

| Benchmark Tier & Dataset | License | Unmodified `coleifer/huey` (`7ea73730`) | `huey-pi-ai-workflow` | Verified Gate |
| :--- | :--- | ---: | ---: | :--- |
| **Tier 1A · CNCF Serverless Workflow** (`16` specs) | Apache-2.0 | `0/16` (`0.0%`) | **`16/16` (`100.0%`)** | **PASS** (`0` errors) |
| **Tier 1A · CWL v1.2 Conformance DAGs** (`15` specs) | Apache-2.0 | `10/15` (`66.67%`) | **`15/15` (`100.0%`)** | **PASS** (`0` errors) |
| **Tier 1A · Combined External Specs** (`31` specs) | Apache-2.0 | `32.26%` (`p95 53.582 ms`, `10` paired) | **`100.0%`** (`p95 16.843 ms`, `10` paired) | **PASS** (+67.74 pp) |
| **Tier 1B · Numenta NAB Streaming** (`6` CSVs, `57,203` rows, `60` windows) | MIT | `0/60` (`0.0%`) | **`60/60` (`100.0%`)** · **`0` OOM** · **`88.33%` heavy skips** (`53/60`) | **PASS** |
| **Tier 2 · Pi 4B Fault & Security Suite** (`14` cases) | Deterministic | `10` vulnerabilities (`2` format-only `NOT_RUN`) | **`0` vulnerabilities** (`100.0%` power-loss, 4GB RAM, 80°C SLA, pickle) | **PASS** |
| **Tier 3 · Interleaved SQLite WAL Durability** (`120` tasks × `3` rounds, `20%` crash) | Deterministic | `77.5%` recovery | **`100.0%` recovery** · **`90.8%` commit reduction** (`parity: true`) | **PASS** |
| **Tier 3 · DAG / JSON / RAM DoS Budgets** (`7` probes) | Deterministic | Unbounded | **`7/7` (`100.0%` blocked)** | **PASS** |
| **Tier 3 · 15-Class OOD Edge Redaction** (`15` secrets vs `15` benign decoys) | Deterministic | `0%` (unredacted) | **`100.0%` full-span recall · `0.0%` benign FPR** | **PASS** |

---

## REST API Surface (All 8 Routes)

Live FastAPI `app.openapi()` is byte-identical to [backend/docs/openapi.json](backend/docs/openapi.json) (see [docs/API_CONTRACT.md](docs/API_CONTRACT.md)):

| Method | Route | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health` | Liveness probe (`{"status": "ok"}`) |
| `GET` | `/api/v1/meta` | Service metadata, 70-file upstream provenance, live `HUEY_PI_*` Pi 4B defaults |
| `GET` | `/api/v1/presets` | List 8 deterministic Raspberry Pi 4B embedded AI workflow presets |
| `POST` | `/api/v1/inspect/preset` | Run preset side-by-side on unmodified `coleifer/huey` vs hardened guard |
| `POST` | `/api/v1/inspect/custom` | Run side-by-side comparison on custom DAG JSON, fault profile & Pi 4B policy |
| `POST` | `/api/v1/lab/simulate` | Run 2-axis Pi 4B Resource Lab (4 GB model-slot/thermal + interleaved SQLite WAL) |
| `POST` | `/api/v1/security/audit` | Anti-pickle / RFC-8259 check, isolated `audit_sandbox` replay & 15-class redactor |
| `GET` | `/api/v1/benchmarks` | Provenance-verified 3-tier benchmark metrics & verbatim `ci_gates` |

---

## 3-Step Quickstart (Windows / Linux / Raspberry Pi 4B ARM64)

### 1. Backend Setup & Tests

```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe fastapi "uvicorn[standard]" "pydantic>=2.8" "pydantic-settings>=2.4" anyio httpx pytest ruff mypy pyyaml hatchling
uv pip install --python .venv\Scripts\python.exe --no-deps -e backend
$env:PYTHONDONTWRITEBYTECODE = "1"
.\.venv\Scripts\python.exe -B -m pytest tests/backend -v
```

### 2. Start Backend & Frontend Console

```powershell
# Terminal 1: FastAPI backend on :8000
.\.venv\Scripts\python.exe -B -m uvicorn huey_pi_workflow.api:app --host 127.0.0.1 --port 8000

# Terminal 2: React 19 console on :5173 (proxies /api and /health to :8000)
cd frontend
npm install
npm run dev
```

### 3. Reproducing Sealed External Benchmarks

See [datasets/README.md](datasets/README.md) and [docs/USAGE_GUIDE.md](docs/USAGE_GUIDE.md) for downloading the pinned Apache-2.0 / MIT datasets externally and running:

```powershell
$env:HUEY_PI_SEALED_DIR = "<external-sealed-dataset-dir>"
.\.venv\Scripts\python.exe -B benchmarks\run_sealed_benchmarks.py
```

---

## License & Upstream Attribution

Licensed under the **MIT License** (see [LICENSE](LICENSE)).

Bundles an unmodified copy of [`coleifer/huey`](https://github.com/coleifer/huey) (`commit 7ea73730b9b6d413effdd67880970eb3e674974c`) under `backend/upstream_baseline/`:
`Copyright (c) 2017 Charles Leifer` (MIT License).
