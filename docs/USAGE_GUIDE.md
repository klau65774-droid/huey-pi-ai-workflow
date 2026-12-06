# Usage & Raspberry Pi 4B (4 GB RAM) Deployment Guide

This guide covers running `huey-pi-ai-workflow` both locally on a Windows/Linux workstation and directly on **Raspberry Pi 4B (4 GB RAM, Raspberry Pi OS 64-bit / ARM64)**.

---

## 1. Installing on Raspberry Pi 4B (4 GB RAM, ARM64)

```bash
# Build a standalone wheel (or install directly from the backend/ directory)
python3 -m venv .venv
source .venv/bin/activate
pip install ./backend

# Recommended Raspberry Pi 4B 4GB environment defaults (copy from .env.example)
export HUEY_PI_TOTAL_RAM_MB=4096
export HUEY_PI_OS_RESERVE_MB=1024
export HUEY_PI_MAX_AI_RAM_MB=2560
export HUEY_PI_THERMAL_WARN_C=75.0
export HUEY_PI_THERMAL_CRITICAL_C=80.0
export HUEY_PI_SQLITE_BUSY_TIMEOUT_MS=5000

# Start FastAPI server bound to loopback (or LAN IP behind reverse proxy)
PYTHONDONTWRITEBYTECODE=1 python -B -m uvicorn huey_pi_workflow.api:app --host 127.0.0.1 --port 8000
```

The inspection and resource lab endpoints use the configured ambient temperature and simulated workload heat. The inspector reports `sensor_source: "deterministic_pi4b_profile"` for that telemetry. Integrations can separately call `read_host_thermal_c()` to read the SoC thermal sensor when available.

---

## 2. Python Library Quickstart

```python
from huey_pi_workflow.dag_runtime import (
    FaultInjectionConfig,
    PiResourcePolicy,
    WorkflowNodeSpec,
    execute_guard_workflow,
)

policy = PiResourcePolicy(
    total_ram_mb=4096,
    os_reserve_mb=1024,
    max_ai_ram_mb=2560,
    thermal_warn_c=75.0,
    thermal_critical_c=80.0,
)

nodes = [
    WorkflowNodeSpec(id="ingest", label="CamFrame", kind="sensor_ingest", ram_mb=140, priority="high"),
    WorkflowNodeSpec(
        id="tiny",
        label="TinyVLM",
        kind="tiny_inference",
        ram_mb=680,
        priority="high",
        model_slot="slot_tiny_vlm",
        depends_on=("ingest",),
        emitted_confidence=0.89,
    ),
    WorkflowNodeSpec(
        id="fallback",
        label="[Fallback]",
        kind="heavy_inference",
        ram_mb=1780,
        priority="normal",
        model_slot="slot_heavy_slm",
        depends_on=("tiny",),
        run_if_confidence_below=0.75,
    ),
    WorkflowNodeSpec(
        id="actuate",
        label="SafetyRelay",
        kind="safety_actuator",
        ram_mb=120,
        priority="critical",
        depends_on=("tiny", "fallback"),
    ),
]

report = execute_guard_workflow(
    nodes,
    policy=policy,
    faults=FaultInjectionConfig(inject_power_loss_at_step=1, ambient_temp_c=64.0),
)
assert report.status == "PASSED"
assert report.recovered_from_crash is True
assert report.oom_breaches == 0
```

---

## 3. REST API Examples

### Inspect a Built-In Pi 4B Preset

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/inspect/preset" `
  -ContentType "application/json" `
  -Body '{"preset_id":"power_loss_recovery"}'
```

### Run the 2-Axis Pi 4B Resource & WAL Lab

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/lab/simulate" `
  -ContentType "application/json" `
  -Body '{"resource":{"workload_count":16,"max_ai_ram_mb":2560,"ambient_temp_c":68},"wal_durability":{"batch_tasks":120,"crash_rate":0.2,"rounds":3}}'
```

### Read-Only vs Recorded `audit_sandbox` Replay Check

```powershell
# Read-only preview (does not mutate audit_sandbox)
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/security/audit" `
  -ContentType "application/json" `
  -Body '{"idempotency_key":"pi4b-frame-001","record_replay":false,"log_text":"req=550e8400-e29b-41d4-a716-446655440000"}'

# Explicitly record into isolated audit_sandbox (runtime_replay_cache remains untouched)
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/security/audit" `
  -ContentType "application/json" `
  -Body '{"idempotency_key":"pi4b-frame-001","record_replay":true}'
```

---

## 4. Packaging Verification (`wheel` and `sdist -> wheel`)

Both direct wheel builds and wheel rebuilds from an unpacked source distribution include all 70 unmodified `coleifer/huey` baseline files (`+ UPSTREAM_META.json` = 71 entries), 10 bundled smoke samples, and `0` `.pyc` files:

```powershell
uv build --wheel backend
uv build --sdist backend
```

---

## 5. Reproducing the 3-Tier Sealed Benchmarks

1. Download the pinned datasets documented in [datasets/README.md](../datasets/README.md) into an external directory outside this repository.
2. Run:

```powershell
$env:HUEY_PI_SEALED_DIR = "<external-sealed-dir>"
$env:PYTHONDONTWRITEBYTECODE = "1"
.\.venv\Scripts\python.exe -B benchmarks\run_sealed_benchmarks.py
```

3. Confirm `GET /api/v1/benchmarks` returns `"verification_status": "evaluated"`, `"overall_pass": true`, all 10 `ci_gates` `true`, and `"drifted_files": []`.
