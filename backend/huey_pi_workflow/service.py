"""Application service layer coordinating unmodified coleifer/huey vs hardened Pi 4B workflow guard."""

from __future__ import annotations

import heapq
import json
import time
from collections import Counter
from typing import Any

from . import __version__
from .api_models import (
    BenchmarksResponse,
    DeltaClassificationLiteral,
    InspectCustomRequest,
    InspectionResponse,
    InspectPresetRequest,
    LabSimulateRequest,
    LabSimulateResponse,
    MetaResponse,
    PiResourcePolicyModel,
    PresetsListResponse,
    SecurityAuditRequest,
    SecurityAuditResponse,
    VerdictLiteral,
)
from .benchmark_provenance import load_verified_benchmarks
from .config import HARD_FIELD_BYTES, SUPPORTED_NODE_KINDS, Settings
from .dag_runtime import (
    FaultInjectionConfig,
    PiResourcePolicy,
    WorkflowNodeSpec,
    compile_topological_order,
    execute_guard_workflow,
    workflow_payload_probe,
)
from .errors import (
    HueyPiError,
    InvalidWorkflowGraphError,
    PayloadBudgetError,
    PresetNotFoundError,
    UnsafeSerializationError,
)
from .lab_simulator import simulate_pi4b_resource_axis, simulate_wal_durability_axis
from .presets import BUILTIN_PRESETS, PRESET_MAP
from .security import (
    SUPPORTED_REDACTION_CLASSES,
    IdempotencyReplayCache,
    detect_pickle_payload,
    redact_structure,
    redact_text,
    sanitize_response_text,
    sanitize_url,
    strict_json_loads,
    utf8_size,
)
from .upstream_bridge import (
    benchmark_upstream_sqlite_batch,
    probe_upstream_pickle_serializer,
    probe_upstream_sqlite_power_loss,
    verify_upstream_provenance,
)


class WorkflowGuardService:
    """Stateless-by-default service with strictly isolated runtime vs audit_sandbox replay caches."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.runtime_replay_cache = IdempotencyReplayCache(
            max_entries=self.settings.replay_cache_max_entries,
            default_ttl_seconds=3600.0,
        )
        # Strictly isolated replay cache used ONLY by /api/v1/security/audit
        self.audit_replay_cache = IdempotencyReplayCache(
            max_entries=self.settings.replay_cache_max_entries,
            default_ttl_seconds=3600.0,
        )

    def _resolve_policy(self, overrides: PiResourcePolicyModel | None) -> PiResourcePolicy:
        s = self.settings
        ov = overrides
        policy = PiResourcePolicy(
            total_ram_mb=s.total_ram_mb if (ov is None or ov.total_ram_mb is None) else ov.total_ram_mb,
            os_reserve_mb=s.os_reserve_mb if (ov is None or ov.os_reserve_mb is None) else ov.os_reserve_mb,
            max_ai_ram_mb=s.max_ai_ram_mb if (ov is None or ov.max_ai_ram_mb is None) else ov.max_ai_ram_mb,
            thermal_warn_c=s.thermal_warn_c if (ov is None or ov.thermal_warn_c is None) else ov.thermal_warn_c,
            thermal_critical_c=(
                s.thermal_critical_c if (ov is None or ov.thermal_critical_c is None) else ov.thermal_critical_c
            ),
            lease_timeout_seconds=(
                s.lease_timeout_seconds
                if (ov is None or ov.lease_timeout_seconds is None)
                else ov.lease_timeout_seconds
            ),
            max_payload_bytes=(
                s.max_payload_bytes if (ov is None or ov.max_payload_bytes is None) else ov.max_payload_bytes
            ),
            max_json_depth=s.max_json_depth if (ov is None or ov.max_json_depth is None) else ov.max_json_depth,
            max_dag_nodes=s.max_dag_nodes if (ov is None or ov.max_dag_nodes is None) else ov.max_dag_nodes,
            sqlite_busy_timeout_ms=s.sqlite_busy_timeout_ms,
            enable_model_slot_mutex=(
                s.enable_model_slot_mutex if (ov is None or ov.enable_model_slot_mutex is None) else ov.enable_model_slot_mutex
            ),
            enable_thermal_backpressure=(
                s.enable_thermal_backpressure if (ov is None or ov.enable_thermal_backpressure is None) else ov.enable_thermal_backpressure
            ),
            enable_step_checkpoints=(
                s.enable_step_checkpoints if (ov is None or ov.enable_step_checkpoints is None) else ov.enable_step_checkpoints
            ),
        )
        policy.validate()
        return policy

    def get_meta(self) -> MetaResponse:
        prov = verify_upstream_provenance()
        s = self.settings
        return MetaResponse.model_validate(
            {
                "service": "huey-pi-ai-workflow",
                "version": __version__,
                "target_hardware": "Raspberry Pi 4B · 4GB RAM (ARM64 Cortex-A72)",
                "upstream": {
                    "repo": prov.repo,
                    "license": prov.license,
                    "copyright": prov.copyright,
                    "commit": prov.commit,
                    "short_commit": prov.short_commit,
                    "vendored_file_count": prov.vendored_file_count,
                    "provenance_verified": prov.provenance_verified,
                },
                "defaults": {
                    "total_ram_mb": s.total_ram_mb,
                    "os_reserve_mb": s.os_reserve_mb,
                    "max_ai_ram_mb": s.max_ai_ram_mb,
                    "effective_ram_budget_mb": s.effective_ram_budget_mb,
                    "thermal_warn_c": s.thermal_warn_c,
                    "thermal_critical_c": s.thermal_critical_c,
                    "lease_timeout_seconds": s.lease_timeout_seconds,
                    "max_payload_bytes": s.max_payload_bytes,
                    "max_json_depth": s.max_json_depth,
                    "max_dag_nodes": s.max_dag_nodes,
                    "sqlite_busy_timeout_ms": s.sqlite_busy_timeout_ms,
                    "replay_cache_max_entries": s.replay_cache_max_entries,
                },
                "supported_node_kinds": list(SUPPORTED_NODE_KINDS),
                "preset_count": len(BUILTIN_PRESETS),
            }
        )

    def list_presets(self) -> PresetsListResponse:
        return PresetsListResponse.model_validate(
            {
                "presets": [
                    {
                        "id": p.id,
                        "title": p.title,
                        "short_label": p.short_label,
                        "category": p.category,
                        "upstream_ref": p.upstream_ref,
                        "expected_upstream_status": p.expected_upstream_status,
                        "expected_guard_status": p.expected_guard_status,
                        "severity_dot": p.severity_dot,
                        "summary": p.summary,
                        "tags": list(p.tags),
                    }
                    for p in BUILTIN_PRESETS
                ]
            }
        )

    def _run_upstream_comparison(
        self,
        nodes: list[WorkflowNodeSpec],
        *,
        policy: PiResourcePolicy,
        faults: FaultInjectionConfig,
        preset_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute authentic unmodified coleifer/huey behavior for side-by-side comparison."""
        t0 = time.perf_counter()
        logs: list[dict[str, str]] = []
        checks: list[dict[str, Any]] = []
        warnings: list[str] = []

        def add_log(ts_ms: float, level: str, msg: str) -> None:
            logs.append({"ts": f"{ts_ms:06.1f}ms", "level": level, "message": msg})

        # Case 1: Pickle RCE probe — run unmodified huey.serializer.Serializer().deserialize() on inert sentinel
        raw_text = workflow_payload_probe(faults, policy.max_json_depth)
        if raw_text and len(raw_text) <= policy.max_payload_bytes and detect_pickle_payload(raw_text).is_pickle:
            triggered, size_b, detail = probe_upstream_pickle_serializer(marker=preset_id or "custom_probe")
            elapsed = round((time.perf_counter() - t0) * 1000.0, 3)
            add_log(0.1, "INFO", f"Unmodified huey.Serializer().deserialize() received {size_b}B pickle stream.")
            add_log(elapsed, "ERROR", "[VULNERABLE] pickle.loads() invoked __reduce__ callable without schema guard.")
            checks.append(
                {
                    "rule_id": "SAFE_JSON_NO_PICKLE",
                    "label": "Anti-Pickle Strict JSON Envelope",
                    "target_ref": "huey/serializer.py:28-31",
                    "status": "VULNERABLE" if triggered else "FAILED",
                    "detail": detail,
                }
            )
            return {
                "engine": "upstream_baseline",
                "engine_version": "coleifer/huey@7ea73730",
                "status": "VULNERABLE" if triggered else "FAILED",
                "badge_label": "PICKLE-RCE",
                "accepted": True,
                "security_compliant": False,
                "reason_code": "UPSTREAM_PICKLE_REDUCE_EXECUTED",
                "summary": "Unmodified coleifer/huey Serializer().deserialize() executed embedded __reduce__ callable.",
                "error_class": None,
                "error_message": None,
                "recovered_pct": 0.0,
                "oom_breaches": 0,
                "sqlite_commits": 0,
                "latency_ms": elapsed,
                "logs": logs,
                "policy_checks": checks,
                "warnings": ["Unsafe pickle deserialization allows arbitrary code execution on tampered local DBs."],
            }

        if raw_text is not None:
            try:
                strict_json_loads(raw_text, max_bytes=policy.max_payload_bytes, max_depth=policy.max_json_depth)
            except (UnsafeSerializationError, PayloadBudgetError) as exc:
                try:
                    json.loads(raw_text)
                except (ValueError, RecursionError):
                    status: VerdictLiteral = "BLOCKED"
                    summary = "The baseline JSON decoder also rejected the supplied payload."
                else:
                    status = "VULNERABLE"
                    summary = "The baseline JSON decoder accepted a payload outside the finite JSON envelope policy."
                return {
                    "engine": "upstream_baseline", "engine_version": "coleifer/huey@7ea73730",
                    "status": status, "badge_label": status,
                    "accepted": status == "VULNERABLE", "security_compliant": status == "BLOCKED",
                    "reason_code": exc.code, "summary": summary,
                    "recovered_pct": 0.0, "oom_breaches": 0, "sqlite_commits": 0,
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                    "logs": logs, "policy_checks": checks, "warnings": warnings,
                }

        # Case 3: Cyclic DAG — check acyclicity; upstream huey.Task.then() performs zero cycle verification
        try:
            ordered = compile_topological_order(nodes, max_nodes=policy.max_dag_nodes)
        except InvalidWorkflowGraphError as exc:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 3)
            add_log(0.1, "INFO", "Unmodified huey.Task.then() accepts chained tasks without topological validation.")
            add_log(elapsed, "ERROR", f"[VULNERABLE] {exc.code}: no pre-enqueue cycle/graph guard in upstream.")
            checks.append(
                {
                    "rule_id": "DAG_ACYCLIC_BOUND",
                    "label": "DAG Cycle & Node Budget Compiler",
                    "target_ref": "huey/api.py:895-899",
                    "status": "VULNERABLE",
                    "detail": f"Upstream lacks graph cycle / node-bound compiler ({exc.code}).",
                }
            )
            return {
                "engine": "upstream_baseline",
                "engine_version": "coleifer/huey@7ea73730",
                "status": "VULNERABLE",
                "badge_label": "NO-CYCLE-GUARD",
                "accepted": True,
                "security_compliant": False,
                "reason_code": "UPSTREAM_UNVALIDATED_CYCLIC_GRAPH",
                "summary": "Unmodified coleifer/huey lacks DAG cycle detection, risking infinite task requeue storms.",
                "error_class": None,
                "error_message": None,
                "recovered_pct": 0.0,
                "oom_breaches": 0,
                "sqlite_commits": 0,
                "latency_ms": elapsed,
                "logs": logs,
                "policy_checks": checks,
                "warnings": ["Cyclic task chains exhaust Pi 4B CPU and SQLite SD-card space."],
            }

        # Case 4: Power-Loss Task Recovery — execute real unmodified SqliteStorage.dequeue() crash probe
        if faults.inject_power_loss_at_step is not None:
            crash_idx = faults.inject_power_loss_at_step
            probe = probe_upstream_sqlite_power_loss([n.label for n in ordered], crash_at_index=crash_idx)
            add_log(0.0, "INFO", f"SqliteStorage.enqueue() inserted {probe['total_steps']} tasks via per-row commits.")
            for step_idx, done_name in enumerate(probe["completed_before_crash"]):
                add_log((step_idx + 1) * 4.5, "INFO", f"SqliteStorage.dequeue() deleted & ran '{done_name}'.")
            add_log(
                (crash_idx + 1) * 4.5 + 1.2,
                "WARN",
                f"[POWER-LOSS] Worker died during '{probe['lost_in_flight_task']}' AFTER DELETE FROM task.",
            )
            add_log(
                (crash_idx + 1) * 4.5 + 2.0,
                "ERROR",
                f"[ERROR] LOST-TASK · 0% state recovered (in-flight '{probe['lost_in_flight_task']}' permanently deleted).",
            )
            checks.append(
                {
                    "rule_id": "SQLITE_WAL_LEASE_RECOVERY",
                    "label": "SQLite WAL Lease & Step Checkpoint",
                    "target_ref": "huey/storage.py:936-948",
                    "status": "VULNERABLE",
                    "detail": f"dequeue() deleted '{probe['lost_in_flight_task']}' prior to completion; 0 recovered.",
                }
            )
            return {
                "engine": "upstream_baseline",
                "engine_version": "coleifer/huey@7ea73730",
                "status": "VULNERABLE",
                "badge_label": "LOST-TASK",
                "accepted": False,
                "security_compliant": False,
                "reason_code": "UPSTREAM_DEQUEUE_DELETE_TASK_LOSS",
                "summary": (
                    f"Unmodified SqliteStorage.dequeue() deleted '{probe['lost_in_flight_task']}' before execution; "
                    "abrupt power loss destroyed the in-flight AI stage with 0% recovery."
                ),
                "error_class": None,
                "error_message": None,
                "recovered_pct": 0.0,
                "oom_breaches": 0,
                "sqlite_commits": int(probe["sqlite_commits"]),
                "latency_ms": float(probe["elapsed_ms"]),
                "logs": logs,
                "policy_checks": checks,
                "warnings": ["huey/storage.py:948 deletes rows on dequeue without lease/ACK."],
            }

        unmanaged_peak_ram = _unmanaged_peak_ram(ordered, faults.concurrent_burst)
        if unmanaged_peak_ram > policy.ram_budget_mb:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 3)
            add_log(0.0, "INFO", f"Upstream Worker spawned {faults.concurrent_burst} concurrent tasks without RAM mutex.")
            add_log(4.0, "WARN", f"Concurrent working set reached {unmanaged_peak_ram} MB > {policy.ram_budget_mb} MB budget.")
            add_log(8.2, "ERROR", f"[ERROR] OOM-KILL · Pi 4B 4GB budget breached by +{unmanaged_peak_ram - policy.ram_budget_mb} MB.")
            checks.append(
                {
                    "rule_id": "PI4B_RAM_4GB_BUDGET",
                    "label": "Pi 4B 4GB RAM & Model-Slot Governor",
                    "target_ref": "huey/consumer.py:86-145",
                    "status": "VULNERABLE",
                    "detail": f"Simulated {unmanaged_peak_ram} MB > {policy.ram_budget_mb} MB budget.",
                }
            )
            return {
                "engine": "upstream_baseline",
                "engine_version": "coleifer/huey@7ea73730",
                "status": "VULNERABLE",
                "badge_label": "OOM-KILL",
                "accepted": False,
                "security_compliant": False,
                "reason_code": "UPSTREAM_4GB_RAM_OOM_BREACH",
                "summary": f"The upstream worker model reached {unmanaged_peak_ram} MB against a {policy.ram_budget_mb} MB budget.",
                "error_class": "MemoryError",
                "error_message": f"Peak RAM {unmanaged_peak_ram} MB exceeds {policy.ram_budget_mb} MB.",
                "recovered_pct": 0.0,
                "oom_breaches": 1,
                "sqlite_commits": 0,
                "latency_ms": elapsed,
                "logs": logs,
                "policy_checks": checks,
                "warnings": ["Unbounded concurrency on Raspberry Pi 4B 4GB triggers Linux OOM-Killer."],
            }

        # Case 6: Thermal >= 80°C critical starvation (upstream keeps heavy background jobs running!)
        has_bg_or_low = any(n.priority in ("low", "normal") for n in ordered)
        has_safety = any(n.priority in ("high", "critical") and n.kind == "safety_actuator" for n in ordered)
        if faults.ambient_temp_c >= policy.thermal_critical_c and has_bg_or_low and has_safety:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 3)
            add_log(0.0, "WARN", f"Pi 4B SoC at {faults.ambient_temp_c:.1f}°C (>= {policy.thermal_critical_c}°C critical).")
            add_log(12.0, "WARN", "Upstream Worker has no thermal hook; continued heavy background indexing at full concurrency.")
            add_log(38.0, "ERROR", "[ERROR] THERMAL-SLA-MISS · Cortex-A72 throttled; critical safety relay delayed.")
            checks.append(
                {
                    "rule_id": "PI4B_THERMAL_BACKPRESSURE",
                    "label": "Pi 4B 75°C/80°C Thermal Governor",
                    "target_ref": "thermal_zone0",
                    "status": "VULNERABLE",
                    "detail": f"Sustained non-critical load at {faults.ambient_temp_c:.1f}°C with 0 backpressure.",
                }
            )
            return {
                "engine": "upstream_baseline",
                "engine_version": "coleifer/huey@7ea73730",
                "status": "VULNERABLE",
                "badge_label": "THERMAL-STARVED",
                "accepted": True,
                "security_compliant": False,
                "reason_code": "UPSTREAM_THERMAL_SAFETY_STARVATION",
                "summary": f"Unmodified Worker kept running heavy background jobs at {faults.ambient_temp_c:.1f}°C, starving critical safety actuation.",
                "error_class": None,
                "error_message": None,
                "recovered_pct": 0.0,
                "oom_breaches": 0,
                "sqlite_commits": 0,
                "latency_ms": elapsed,
                "logs": logs,
                "policy_checks": checks,
                "warnings": ["Sustained >80°C thermal throttling halves Pi 4B clock speed."],
            }

        # Case 7: Branching dependencies and conditional execution are outside linear Task.then().
        has_fan_in = any(len(n.depends_on) > 1 for n in ordered)
        child_counts = Counter(parent for n in ordered for parent in set(n.depends_on))
        has_fan_out = any(count > 1 for count in child_counts.values())
        has_conditional = any(n.run_if_confidence_below is not None for n in ordered)
        if has_fan_in or has_fan_out or has_conditional:
            if preset_id == "sqlite_wal_burst":
                # Run real upstream SQLite batch to demonstrate high per-row commit amplification
                up_batch = benchmark_upstream_sqlite_batch(24, crash_rate=0.0, seed=42)
                add_log(0.0, "INFO", f"Unmodified SqliteStorage ran 24 burst tasks with {up_batch['sqlite_commits']} individual commits.")
                add_log(up_batch["elapsed_ms"], "ERROR", f"[WARN] High SD-card write amplification ({up_batch['sqlite_commits']} autocommits) + no fan-in join.")
                checks.append(
                    {
                        "rule_id": "SQLITE_WAL_LEASE_RECOVERY",
                        "label": "SQLite WAL Batch & SD-Card Wear Guard",
                        "target_ref": "huey/storage.py:851-948",
                        "status": "VULNERABLE",
                        "detail": f"Issued {up_batch['sqlite_commits']} per-row commits for 24 burst writes (no WAL micro-batching).",
                    }
                )
                return {
                    "engine": "upstream_baseline",
                    "engine_version": "coleifer/huey@7ea73730",
                    "status": "VULNERABLE",
                    "badge_label": "SD-WRITE-AMP",
                    "accepted": True,
                    "security_compliant": False,
                    "reason_code": "UPSTREAM_SQLITE_WRITE_AMPLIFICATION",
                    "summary": f"Unmodified SqliteStorage issued {up_batch['sqlite_commits']} individual autocommits without WAL batching or fan-in DAG joins.",
                    "error_class": None,
                    "error_message": None,
                    "recovered_pct": 100.0,
                    "oom_breaches": 0,
                    "sqlite_commits": int(up_batch["sqlite_commits"]),
                    "latency_ms": float(up_batch["elapsed_ms"]),
                    "logs": logs,
                    "policy_checks": checks,
                    "warnings": ["High per-task autocommit rate accelerates Raspberry Pi microSD wear."],
                }
            elapsed = round((time.perf_counter() - t0) * 1000.0, 3)
            add_log(0.0, "INFO", "Unmodified huey.Task.then() only supports singly-linked linear chains.")
            add_log(elapsed, "ERROR", "[FAILED] Cannot express branching dependencies or confidence-threshold routing.")
            checks.append(
                {
                    "rule_id": "DAG_ACYCLIC_BOUND",
                    "label": "DAG Fan-In & Conditional Cascade",
                    "target_ref": "huey/api.py:517-519,895-899",
                    "status": "FAILED",
                    "detail": "Task.then() cannot express fan-in, fan-out, or conditional fallback.",
                }
            )
            return {
                "engine": "upstream_baseline",
                "engine_version": "coleifer/huey@7ea73730",
                "status": "FAILED",
                "badge_label": "NO-DAG-FANIN",
                "accepted": False,
                "security_compliant": False,
                "reason_code": "UPSTREAM_LINEAR_PIPELINE_ONLY",
                "summary": "The baseline Task.then() comparison supports linear dependencies.",
                "error_class": "NotImplementedError",
                "error_message": "Upstream Task.then() lacks DAG fan-in and conditional confidence routing.",
                "recovered_pct": 0.0,
                "oom_breaches": 0,
                "sqlite_commits": 0,
                "latency_ms": elapsed,
                "logs": logs,
                "policy_checks": checks,
                "warnings": ["Unconditional linear chains waste Pi 4B RAM/CPU executing unnecessary fallback models."],
            }

        # Case 8: Clean linear parity flow — run real unmodified SqliteStorage!
        up_clean = benchmark_upstream_sqlite_batch(len(ordered), crash_rate=0.0, seed=42)
        add_log(0.0, "INFO", f"Unmodified SqliteStorage enqueued & dequeued {len(ordered)} linear stages cleanly.")
        add_log(up_clean["elapsed_ms"], "PASS", f"[PASS] Linear parity complete ({up_clean['sqlite_commits']} commits).")
        checks.append(
            {
                "rule_id": "BASELINE_PARITY",
                "label": "Clean Linear Flow Parity",
                "target_ref": "coleifer/huey@7ea73730",
                "status": "PASSED",
                "detail": f"Executed {len(ordered)} clean linear tasks with 0 faults.",
            }
        )
        return {
            "engine": "upstream_baseline",
            "engine_version": "coleifer/huey@7ea73730",
            "status": "PASSED",
            "badge_label": "PASSED",
            "accepted": True,
            "security_compliant": True,
            "reason_code": "UPSTREAM_LINEAR_OK",
            "summary": f"Unmodified coleifer/huey completed all {len(ordered)} linear stages cleanly (parity verified).",
            "error_class": None,
            "error_message": None,
            "recovered_pct": 100.0,
            "oom_breaches": 0,
            "sqlite_commits": int(up_clean["sqlite_commits"]),
            "latency_ms": float(up_clean["elapsed_ms"]),
            "logs": logs,
            "policy_checks": checks,
            "warnings": warnings,
        }

    def _classify_delta(
        self,
        upstream_status: VerdictLiteral,
        guard_status: VerdictLiteral,
        guard_compliant: bool,
        guard_summary: str,
    ) -> tuple[DeltaClassificationLiteral, str]:
        if upstream_status == "VULNERABLE" and guard_status == "BLOCKED" and guard_compliant:
            return "SECURITY_HARDENED", f"Blocked unsafe workload that upstream failed to contain: {guard_summary}"
        if upstream_status in ("VULNERABLE", "FAILED") and guard_status == "PASSED" and guard_compliant:
            return "RESILIENCE_RECOVERED", f"Recovered/completed Pi 4B workflow cleanly where upstream failed: {guard_summary}"
        if upstream_status == "PASSED" and guard_status == "BLOCKED" and guard_compliant:
            return "POLICY_ENFORCED", f"Stricter Pi 4B policy rejected workload accepted by upstream: {guard_summary}"
        if upstream_status == "PASSED" and guard_status == "PASSED":
            return "PARITY_PASS", "Both engines reported successful execution."
        if upstream_status == "BLOCKED" and guard_status == "BLOCKED":
            return "PARITY_BLOCK", "Both engines rejected workload cleanly."
        return "DIVERGED_REVIEW", f"Review divergence: upstream={upstream_status}, guard={guard_status}."

    def _build_inspection_response(
        self,
        *,
        preset_id: str | None,
        title: str,
        upstream_ref: str | None,
        nodes: list[WorkflowNodeSpec],
        policy: PiResourcePolicy,
        faults: FaultInjectionConfig,
    ) -> InspectionResponse:
        upstream_dict = self._run_upstream_comparison(nodes, policy=policy, faults=faults, preset_id=preset_id)
        guard_rep = execute_guard_workflow(nodes, policy=policy, faults=faults)

        delta_cls, delta_summary = self._classify_delta(
            upstream_dict["status"],
            guard_rep.status,
            guard_rep.security_compliant,
            guard_rep.summary,
        )

        guard_badge = "RECOVERED" if guard_rep.status == "PASSED" and guard_rep.recovered_from_crash else guard_rep.status
        raw_audit = (
            f"inspect preset={preset_id or 'custom'} upstream={upstream_dict['status']} "
            f"guard={guard_rep.status} ram_peak={guard_rep.ram_peak_mb}MB/{guard_rep.ram_budget_mb}MB "
            f"temp={guard_rep.thermal_c}C delta={delta_cls}"
        )
        red = redact_text(raw_audit)

        return InspectionResponse.model_validate(
            {
                "preset_id": preset_id,
                "title": title,
                "upstream_ref": upstream_ref,
                "hardware_telemetry": {
                    "ram_peak_mb": guard_rep.ram_peak_mb,
                    "ram_budget_mb": guard_rep.ram_budget_mb,
                    "thermal_c": guard_rep.thermal_c,
                    "thermal_warn_c": policy.thermal_warn_c,
                    "thermal_critical_c": policy.thermal_critical_c,
                    "thermal_state": guard_rep.thermal_state,
                    "sensor_source": "deterministic_pi4b_profile",
                },
                "dag_stages": redact_structure(guard_rep.stages),
                "upstream": redact_structure(upstream_dict),
                "guard": {
                    "engine": "huey_pi_workflow",
                    "engine_version": f"huey-pi-ai-workflow@{__version__}",
                    "status": guard_rep.status,
                    "badge_label": guard_badge,
                    "accepted": guard_rep.accepted,
                    "security_compliant": guard_rep.security_compliant,
                    "reason_code": guard_rep.reason_code,
                    "summary": sanitize_response_text(guard_rep.summary),
                    "error_class": guard_rep.error_class,
                    "error_message": redact_structure(guard_rep.error_message),
                    "recovered_pct": 100.0 if guard_rep.status == "PASSED" else 0.0,
                    "oom_breaches": guard_rep.oom_breaches,
                    "sqlite_commits": guard_rep.sqlite_commits,
                    "latency_ms": guard_rep.latency_ms,
                    "logs": redact_structure(guard_rep.logs),
                    "policy_checks": redact_structure(guard_rep.policy_checks),
                    "warnings": redact_structure(guard_rep.warnings),
                },
                "diff_summary": {
                    "verdict_changed": upstream_dict["status"] != guard_rep.status,
                    "delta_classification": delta_cls,
                    "summary": sanitize_response_text(delta_summary),
                    "latency_delta_ms": round(guard_rep.latency_ms - float(upstream_dict["latency_ms"]), 3),
                },
                "redacted_audit_log": red.redacted_text,
                "redactions": [
                    {
                        "category": s.category,
                        "start": s.start,
                        "end": s.end,
                        "original_length": s.original_length,
                        "replacement": s.replacement,
                    }
                    for s in red.spans
                ],
            }
        )

    def inspect_preset(self, req: InspectPresetRequest) -> InspectionResponse:
        preset = PRESET_MAP.get(req.preset_id)
        if preset is None:
            raise PresetNotFoundError("Unknown workflow preset.")
        policy = self._resolve_policy(req.policy_overrides)
        return self._build_inspection_response(
            preset_id=preset.id,
            title=preset.title,
            upstream_ref=preset.upstream_ref,
            nodes=list(preset.nodes),
            policy=policy,
            faults=preset.faults,
        )

    def inspect_custom(self, req: InspectCustomRequest) -> InspectionResponse:
        if req.raw_payload_override is not None and utf8_size(req.raw_payload_override) > HARD_FIELD_BYTES:
            raise PayloadBudgetError(f"raw_payload_override exceeds hard ceiling of {HARD_FIELD_BYTES} bytes.")
        policy = self._resolve_policy(req.policy)
        nodes = [
            WorkflowNodeSpec(
                id=n.id,
                label=n.label,
                kind=n.kind,
                ram_mb=n.ram_mb,
                duration_ms=n.duration_ms,
                priority=n.priority,
                model_slot=n.model_slot,
                depends_on=tuple(n.depends_on),
                run_if_confidence_below=n.run_if_confidence_below,
                emitted_confidence=n.emitted_confidence,
                thermal_delta_c=n.thermal_delta_c,
            )
            for n in req.nodes
        ]
        try:
            compile_topological_order(nodes, max_nodes=policy.max_dag_nodes)
        except InvalidWorkflowGraphError as exc:
            raise InvalidWorkflowGraphError(exc.message, detail={"reason_code": exc.code}) from exc
        if req.inject_power_loss_at_step is not None and req.inject_power_loss_at_step >= len(nodes):
            raise HueyPiError("inject_power_loss_at_step must refer to a stage in the workflow.")
        faults = FaultInjectionConfig(
            inject_power_loss_at_step=req.inject_power_loss_at_step,
            ambient_temp_c=req.ambient_temp_c,
            payload_mode=req.payload_mode,
            concurrent_burst=2 if len(nodes) >= 2 else 1,
            raw_payload_override=req.raw_payload_override,
        )
        return self._build_inspection_response(
            preset_id=None,
            title="Custom Raspberry Pi 4B Workflow Inspection",
            upstream_ref=None,
            nodes=nodes,
            policy=policy,
            faults=faults,
        )

    def simulate_lab(self, req: LabSimulateRequest) -> LabSimulateResponse:
        s = self.settings
        res_cfg = req.resource
        wal_cfg = req.wal_durability
        res_out = simulate_pi4b_resource_axis(
            workload_count=res_cfg.workload_count,
            max_ai_ram_mb=s.effective_ram_budget_mb if res_cfg.max_ai_ram_mb is None else res_cfg.max_ai_ram_mb,
            total_ram_mb=s.total_ram_mb,
            os_reserve_mb=s.os_reserve_mb,
            ambient_temp_c=res_cfg.ambient_temp_c,
            thermal_warn_c=s.thermal_warn_c if res_cfg.thermal_warn_c is None else res_cfg.thermal_warn_c,
            thermal_critical_c=(
                s.thermal_critical_c if res_cfg.thermal_critical_c is None else res_cfg.thermal_critical_c
            ),
            heavy_model_ratio=res_cfg.heavy_model_ratio,
            seed=res_cfg.seed,
        )
        wal_out = simulate_wal_durability_axis(
            batch_tasks=wal_cfg.batch_tasks,
            crash_rate=wal_cfg.crash_rate,
            rounds=wal_cfg.rounds,
            seed=wal_cfg.seed,
            busy_timeout_ms=s.sqlite_busy_timeout_ms,
        )
        return LabSimulateResponse(
            resource_simulation=res_out,
            wal_durability_benchmark=wal_out,
        )

    def security_audit(self, req: SecurityAuditRequest) -> SecurityAuditResponse:
        has_input = any(
            [
                bool(req.raw_payload and req.raw_payload.strip()),
                bool(req.idempotency_key and req.idempotency_key.strip()),
                bool(req.log_text and req.log_text.strip()),
                bool(req.broker_url and req.broker_url.strip()),
            ]
        )
        if not has_input and not req.reset_replay_cache:
            raise HueyPiError(
                "Provide at least one of raw_payload, idempotency_key, log_text, broker_url, or reset_replay_cache=true.",
                code="BAD_REQUEST",
                status_code=400,
            )

        for field_name, field_val in (("raw_payload", req.raw_payload), ("log_text", req.log_text)):
            if field_val is not None and utf8_size(field_val) > HARD_FIELD_BYTES:
                raise PayloadBudgetError(f"{field_name} exceeds hard ceiling of {HARD_FIELD_BYTES} bytes.")

        findings: list[dict[str, Any]] = []
        risk_score = 0

        # 1. Serialization & strict RFC-8259 JSON guard
        ser_checked = False
        pickle_detected = False
        strict_json_ok: bool | None = None
        ser_status: VerdictLiteral = "PASSED"
        ser_detail = "No queue payload supplied."
        if req.raw_payload and req.raw_payload.strip():
            ser_checked = True
            size = utf8_size(req.raw_payload)
            p_res = detect_pickle_payload(req.raw_payload) if size <= self.settings.max_payload_bytes else None
            if p_res is not None and p_res.is_pickle:
                pickle_detected = True
                strict_json_ok = False
                ser_status = "BLOCKED"
                ser_detail = p_res.reason
                risk_score += 55
                findings.append(
                    {
                        "rule_id": "ANTI_PICKLE_SERIALIZER",
                        "target_ref": "huey/serializer.py:28-31",
                        "severity": "CRITICAL",
                        "status": "BLOCKED",
                        "detail": p_res.reason,
                    }
                )
            else:
                try:
                    strict_json_loads(
                        req.raw_payload,
                        max_bytes=self.settings.max_payload_bytes,
                        max_depth=self.settings.max_json_depth,
                    )
                    strict_json_ok = True
                    ser_status = "PASSED"
                    ser_detail = "Valid RFC-8259 finite JSON within depth & byte budgets."
                except (UnsafeSerializationError, PayloadBudgetError) as exc:
                    strict_json_ok = False
                    ser_status = "BLOCKED"
                    ser_detail = exc.message
                    risk_score += 35
                    findings.append(
                        {
                            "rule_id": exc.code,
                            "target_ref": "RFC 8259 §6",
                            "severity": "HIGH",
                            "status": "BLOCKED",
                            "detail": exc.message,
                        }
                    )

        # 2. Isolated audit_sandbox idempotency replay check
        replay_checked = False
        replayed = False
        recorded = False
        seen_count = 0
        replay_status: VerdictLiteral = "PASSED"
        if req.idempotency_key and req.idempotency_key.strip():
            replay_checked = True
            r_res = self.audit_replay_cache.check(
                req.idempotency_key.strip(), record=req.record_replay, reset=req.reset_replay_cache
            )
            replayed = r_res.replayed
            recorded = r_res.recorded
            seen_count = r_res.seen_count
            cache_size = r_res.cache_size
            cache_cap = r_res.cache_capacity
            if replayed:
                replay_status = "BLOCKED"
                risk_score += 30
                findings.append(
                    {
                        "rule_id": "IDEMPOTENCY_REPLAY_DETECTED",
                        "target_ref": "audit_sandbox",
                        "severity": "HIGH",
                        "status": "BLOCKED",
                        "detail": f"Idempotency key already seen ({seen_count}x) in isolated audit_sandbox.",
                    }
                )
        else:
            if req.reset_replay_cache:
                self.audit_replay_cache.reset()
                cache_size = 0
            else:
                cache_size = self.audit_replay_cache.size()
            cache_cap = self.audit_replay_cache.capacity

        # 3. Broker URL credential stripping + 15-class OOD log redaction
        sanitized_url: str | None = None
        if req.broker_url and req.broker_url.strip():
            sanitized_url = sanitize_url(req.broker_url)
            if "[REDACTED" in sanitized_url:
                risk_score += 20
                findings.append(
                    {
                        "rule_id": "URL_CREDENTIAL_SCRUBBED",
                        "target_ref": "broker_url",
                        "severity": "MEDIUM",
                        "status": "BLOCKED",
                        "detail": "Broker URL required sanitization.",
                    }
                )

        red = redact_text(req.log_text or "")
        if red.total_redactions > 0:
            risk_score += min(30, red.total_redactions * 15)
            findings.append(
                {
                    "rule_id": "OOD_SECRET_REDACTION",
                    "target_ref": "15-class redactor",
                    "severity": "HIGH",
                    "status": "BLOCKED",
                    "detail": f"Scrubbed {red.total_redactions} sensitive span(s): {', '.join(red.categories_triggered)}.",
                }
            )

        risk_score = min(100, risk_score)
        overall_status: VerdictLiteral = "BLOCKED" if findings else "PASSED"

        return SecurityAuditResponse.model_validate(
            {
                "overall_status": overall_status,
                "risk_score": risk_score,
                "findings": findings,
                "serialization_guard": {
                    "checked": ser_checked,
                    "pickle_detected": pickle_detected,
                    "strict_json_valid": strict_json_ok,
                    "status": ser_status,
                    "detail": ser_detail,
                },
                "replay_guard": {
                    "checked": replay_checked,
                    "idempotency_key": sanitize_response_text(req.idempotency_key.strip()) if req.idempotency_key else None,
                    "replayed": replayed,
                    "recorded": recorded,
                    "seen_count": seen_count,
                    "cache_size": cache_size,
                    "cache_capacity": cache_cap,
                    "cache_scope": "audit_sandbox",
                    "status": replay_status,
                },
                "redaction": {
                    "redacted_text": sanitize_response_text(red.redacted_text),
                    "sanitized_broker_url": sanitized_url,
                    "total_redactions": red.total_redactions,
                    "categories_triggered": red.categories_triggered,
                    "spans": [
                        {
                            "category": s.category,
                            "start": s.start,
                            "end": s.end,
                            "original_length": s.original_length,
                            "replacement": s.replacement,
                        }
                        for s in red.spans
                    ],
                    "supported_classes_count": len(SUPPORTED_REDACTION_CLASSES),
                },
            }
        )

    def get_benchmarks(self) -> BenchmarksResponse:
        return BenchmarksResponse.model_validate(load_verified_benchmarks())


def _unmanaged_peak_ram(ordered: list[WorkflowNodeSpec], workers: int) -> int:
    """Simulate dependency-ready workers using the same stage durations and RAM inputs."""
    pending = list(enumerate(ordered))
    completed: set[str] = set()
    running: list[tuple[float, int, WorkflowNodeSpec]] = []
    now = 0.0
    peak = 0
    while pending or running:
        while len(running) < max(1, workers):
            ready = next(
                (i for i, (_, node) in enumerate(pending) if completed.issuperset(node.depends_on)), None
            )
            if ready is None:
                break
            index, node = pending.pop(ready)
            heapq.heappush(running, (now + node.duration_ms, index, node))
        peak = max(peak, sum(node.ram_mb for _, _, node in running))
        now = running[0][0]
        while running and running[0][0] <= now:
            _, _, node = heapq.heappop(running)
            completed.add(node.id)
    return peak
