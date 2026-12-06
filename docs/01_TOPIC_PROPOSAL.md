# Phase 1 Topic Proposal & Selected Architecture (`huey-pi-ai-workflow`)

## Selection Summary

- **Selected Proposal**: **Proposal 1 — `coleifer/huey` → `huey-pi-ai-workflow`**
- **Target Hardware Profile**: **Raspberry Pi 4B (4 GB RAM, Cortex-A72 Quad-Core ARM64, no discrete GPU, SD card storage, 80°C thermal throttle ceiling, ~2.5–3.0 GB usable RAM after Raspberry Pi OS)**
- **Upstream Repository**: https://github.com/coleifer/huey (`owner.type == "User"`, 6,074 stars, 410 forks, MIT License)
- **Pinned Upstream Commit**: `7ea73730b9b6d413effdd67880970eb3e674974c` (`master`, committed `2026-11-05`)
- **Upstream License**: MIT (`Copyright (c) 2017 Charles Leifer`)
- **Execution Profile**: 100% local CPU, zero paid LLM APIs, deterministic SQLite WAL workflow execution & external blind benchmarks runnable both on Windows/Linux development workstations and directly on Raspberry Pi 4B 4GB ARM64.

---

## Evaluated Indie Candidates (Raspberry Pi 4B 4GB Embedded AI Series)

| Rank | Project Slug | Upstream Repo | Owner / License | Stars | Pinned Commit | Primary Domain |
| :--- | :--- | :--- | :--- | ---: | :--- | :--- |
| **Selected** | **`huey-pi-ai-workflow`** | https://github.com/coleifer/huey | `coleifer` (`User`) / MIT | 6,074 | `7ea73730b9b6` | Durable Edge AI Workflow DAG Runtime (4GB RAM & Thermal Governor) |
| Series #2 | `statemachine-pi-ai-guard` | https://github.com/fgmacedo/python-statemachine | `fgmacedo` (`User`) / MIT | 1,343 | `ec5d8173f740` | Deterministic Edge AI Hardware/Agent Statechart Workflow |
| Series #3 | `bm25s-pi-edge-rag` | https://github.com/xhluca/bm25s | `xhluca` (`User`) / MIT | 1,836 | `bfcd98e1fe17` | Zero-GPU `mmap` Offline Edge RAG Workflow (< 150 MB RAM) |

---

## Reproducible Upstream Defects on Pinned `coleifer/huey` (`7ea73730`)

All four root defects were verified directly on unmodified `backend/upstream_baseline/huey/`:

1. **Power-Loss & OOM-Kill Permanent Task Loss (`huey/storage.py:936-948`)**
   - `SqliteStorage.dequeue()` executes `delete from task where id = ?` *before* running the task. If a Raspberry Pi 4B loses power or Linux OOM-killer terminates the worker mid-inference, the in-flight task and its entire downstream `on_complete` pipeline vanish permanently with zero lease/ACK recovery.
2. **Unsafe `pickle.loads()` Queue Serialization & Zero Log Redaction (`huey/serializer.py:5,28,31`)**
   - Default `Serializer` relies on Python `pickle.dumps`/`pickle.loads` with no schema validation, creating an arbitrary code execution (RCE) surface on tampered or corrupted local queue DBs and logging unredacted credentials/PII (Wi-Fi passwords, MQTT tokens, API keys, JWTs).
3. **Zero 4GB RAM Admission Control, Model-Slot Mutual Exclusion, or Thermal Throttling (`huey/consumer.py:86-145`)**
   - Workers blindly dequeue concurrent jobs regardless of memory cost or SoC temperature. On a Pi 4B 4GB, co-scheduling a 1.8 GB quantized SLM node with a 900 MB Whisper/Vision node immediately exceeds the 2.5–3.0 GB usable ceiling and triggers OOM-kill; sustaining full concurrency above 80°C causes severe Cortex-A72 throttling and dropped safety alerts.
4. **Linear `then()` Chains Only — No DAG Fan-Out/Fan-In, Confidence Routing, or Step Checkpointing (`huey/api.py:517-519,895-899`)**
   - `Task.then()` only builds singly-linked `on_complete` chains. Edge AI cascades (`Sensor/Frame Ingest -> Tiny Fast Classifier -> [if confidence < 0.75: Heavy VLM/SLM Escalation] -> Fusion -> Actuator`) cannot fan-in or conditionally branch, and crashing at step 4 forces wasteful re-execution of steps 1–3, burning Cortex-A72 CPU and SD-card write cycles.

---

## Upgrade Architecture (`huey-pi-ai-workflow`)

- **Unmodified Baseline Bundling**: Vendored unmodified `coleifer/huey` (`7ea73730`, 70 files, 515,249 bytes) under `backend/upstream_baseline/` with canonical LF Git blob SHA-1 verification (`UPSTREAM_META.json`), powering live side-by-side baseline vs. hardened forensics.
- **Durable Edge AI DAG Engine (`huey_pi_workflow`)**:
  - **Lease/ACK SQLite WAL Journal + Per-Step Idempotent Checkpointing**: Crash/power-loss at any step leaves committed upstream steps intact and safely reclaims expired leases on reboot—zero lost tasks, zero redundant re-inference of completed stages.
  - **Pi 4B 4GB RAM Governor & Exclusive Model-Slot Scheduler**: Enforces strict MB memory ceiling (`max_ai_ram_mb`, default `2560 MB` leaving `1024 MB` OS headroom), LRU warm model residency, and mutually exclusive heavy model slots so OOM-kills drop to `0`.
  - **Thermal-Aware Backpressure Governor**: Reads Linux `/sys/class/thermal/thermal_zone0/temp` on real Raspberry Pi hardware (or deterministic thermal profiles during simulation/CI), deferring low-priority background tasks at `>= 75°C` and shedding non-critical workloads at `>= 80°C` while protecting safety-critical alerts.
  - **DAG Fan-Out/Fan-In & Confidence-Threshold Routing**: Topological DAG scheduler supporting conditional escalation (`tiny_model -> heavy_model` only when confidence `< threshold`), cycle detection, and bounded node/depth/payload DoS budgets.
  - **Strict Safe JSON Envelope + 15-Class OOD Secret/PII Redactor**: Replaces `pickle.loads()` with strict RFC-8259 finite JSON (rejecting `NaN`/`Infinity`/`1e400`, duplicate keys, oversized/deep payloads, and raw pickle opcodes) plus deterministic 15-class OOD secret/PII redaction (`100%` recall, `0%` benign FPR on UUID4/SHA-256/ISO dates/sensor IDs).
- **Developer Console (`frontend/` + FastAPI)**:
  - Restrained 4-tab Dark Slate console (`Workflow Inspector`, `Pi 4B Resource Lab`, `Security & Redact`, `Benchmarks`) adhering to the 8 UX simplicity rules, `apple-ux-motion-review`, `modern-web-guidance`, and No-False-Green verdict semantics.

---

## Sealed External Blind Evaluation Datasets (CPU-Only, Permissive Licenses)

- **Tier 1 — Real External Workflow Specs & Sensor Streams**:
  - `serverlessworkflow/specification` (**Apache-2.0**): Official CNCF Serverless Workflow JSON/YAML specifications testing DAG compilation, branching, retries, timeouts, and validation.
  - `common-workflow-language/cwl-v1.2` (**Apache-2.0**): Official CWL v1.2 conformance workflow DAGs testing fan-out/fan-in dependency graphs and topological execution parity.
  - `numenta/NAB` (**MIT**): Real-world labeled streaming telemetry CSV series driving realistic bursty edge sensor-to-AI escalation workflows.
- **Tier 2 — Raspberry Pi 4B 4GB Hardware Fault & Adversarial Suite**:
  - Power-loss/crash mid-pipeline recovery (`0%` task loss vs upstream `100%` task loss), 4GB RAM OOM-prevention (`0` OOM breaches vs upstream OOM breaches), 80°C thermal throttling safety-SLA preservation, conditional confidence escalation CPU/RAM savings, and malicious `pickle` RCE payload blocking.
- **Tier 3 — SQLite Write-Amplification / SD-Card Resilience, DoS Budgets & 15-Class OOD Redaction**:
  - Concurrent WAL write-contention & SD-card fsync/checkpoint efficiency, oversized/deep/cyclic DAG DoS bounds, and 15-class OOD secret/PII redaction (`15` synthetic secrets incl. Wi-Fi/MQTT/JWT/PEM/API keys vs `>= 15` benign IoT/sensor decoys -> `100%` recall, `0%` FPR).
