"""Deterministic Raspberry Pi 4B 4GB Resource & SQLite WAL Simulation Lab."""

from __future__ import annotations

import random
from typing import Any

from .dag_runtime import (
    Pi4BResourceGovernor,
    PiResourcePolicy,
    WorkflowNodeSpec,
    batch_output_fingerprint,
    benchmark_guard_sqlite_batch,
)
from .errors import InvalidPolicyConfigError, RamBudgetExceededError
from .upstream_bridge import benchmark_upstream_sqlite_batch


def simulate_pi4b_resource_axis(
    *,
    workload_count: int = 16,
    max_ai_ram_mb: int = 2560,
    total_ram_mb: int = 4096,
    os_reserve_mb: int = 1024,
    ambient_temp_c: float = 68.0,
    thermal_warn_c: float = 75.0,
    thermal_critical_c: float = 80.0,
    heavy_model_ratio: float = 0.5,
    seed: int = 42,
) -> dict[str, Any]:
    """Axis 1: Compare upstream blind concurrency vs Pi 4B 4GB RAM model-slot & thermal governor."""
    if thermal_critical_c <= thermal_warn_c:
        raise InvalidPolicyConfigError(
            f"thermal_critical_c ({thermal_critical_c}°C) must exceed thermal_warn_c ({thermal_warn_c}°C)."
        )

    rng = random.Random(seed)
    policy = PiResourcePolicy(
        max_ai_ram_mb=max_ai_ram_mb,
        total_ram_mb=total_ram_mb,
        os_reserve_mb=os_reserve_mb,
        thermal_warn_c=thermal_warn_c,
        thermal_critical_c=thermal_critical_c,
    )
    policy.validate()
    governor = Pi4BResourceGovernor(policy)

    # Generate deterministic mixed Raspberry Pi 4B edge AI workload stream
    tasks: list[WorkflowNodeSpec] = []
    for i in range(workload_count):
        is_critical = (i % 4 == 0)
        if is_critical:
            tasks.append(
                WorkflowNodeSpec(
                    id=f"job_{i + 1:02d}",
                    label=f"SafetyAlert-{i + 1}",
                    kind="safety_actuator",
                    ram_mb=160,
                    duration_ms=4.0,
                    priority="critical",
                    model_slot="slot_safety",
                    thermal_delta_c=0.3,
                )
            )
        elif rng.random() < heavy_model_ratio:
            slot = f"slot_heavy_{(i % 3) + 1}"
            tasks.append(
                WorkflowNodeSpec(
                    id=f"job_{i + 1:02d}",
                    label=f"HeavySLM-{i + 1}",
                    kind="heavy_inference",
                    ram_mb=rng.choice([1580, 1740, 1860]),
                    duration_ms=42.0,
                    priority="normal" if (i % 3 != 2) else "low",
                    model_slot=slot,
                    thermal_delta_c=3.6,
                )
            )
        else:
            slot = f"slot_tiny_{(i % 2) + 1}"
            tasks.append(
                WorkflowNodeSpec(
                    id=f"job_{i + 1:02d}",
                    label=f"TinyVision-{i + 1}",
                    kind="tiny_inference",
                    ram_mb=rng.choice([420, 580, 680]),
                    duration_ms=14.0,
                    priority="high" if (i % 2 == 0) else "low",
                    model_slot=slot,
                    thermal_delta_c=1.6,
                )
            )

    # Upstream simulation: 2 concurrent workers with zero model-slot eviction & zero thermal backpressure
    up_peak_ram = 0
    up_oom_breaches = 0
    up_temp = float(ambient_temp_c)
    up_peak_temp = up_temp
    up_critical_total = sum(task.priority == "critical" for task in tasks)
    up_critical_sla_misses = 0
    up_wall_ms = 0.0

    # Guard simulation: Pi4BResourceGovernor + Thermal Backpressure
    gd_temp = float(ambient_temp_c)
    gd_peak_temp = gd_temp
    gd_critical_sla_misses = 0
    gd_shed_or_deferred = 0
    gd_blocked = 0
    gd_wall_ms = 0.0
    timeline: list[dict[str, Any]] = []

    upstream_samples: list[tuple[int, bool]] = []
    for idx in range(0, len(tasks), 2):
        pair = tasks[idx : idx + 2]
        up_active_ram = sum(task.ram_mb for task in pair)
        up_peak_ram = max(up_peak_ram, up_active_ram)
        up_oom = up_active_ram > max_ai_ram_mb
        if up_oom:
            up_oom_breaches += len(pair)
        start_temp = up_temp
        up_temp = min(92.0, max(ambient_temp_c - 2.0, up_temp + sum(task.thermal_delta_c for task in pair) - 0.8))
        up_peak_temp = max(up_peak_temp, up_temp)
        observed_temp = max(start_temp, up_temp)
        throttle_factor = 2.4 if observed_temp >= thermal_critical_c else (1.35 if observed_temp >= thermal_warn_c else 1.0)
        up_wall_ms += max(task.duration_ms for task in pair) * throttle_factor + (35.0 if up_oom else 0.0)
        if observed_temp >= thermal_critical_c or up_oom:
            up_critical_sla_misses += sum(task.priority == "critical" for task in pair)
        upstream_samples.extend((up_active_ram, up_oom) for _ in pair)

    for idx, (task, (up_active_ram, up_oom)) in enumerate(zip(tasks, upstream_samples, strict=True)):
        # Guard evaluates thermal backpressure first, then strict 4GB model-slot governor
        guard_action = "EXECUTED"
        guard_ram_mb = governor.current_resident_mb
        if gd_temp >= thermal_critical_c and task.priority not in ("critical", "high"):
            guard_action = "SHED_THERMAL"
            gd_shed_or_deferred += 1
            gd_step_ms = 0.4
            gd_temp = max(ambient_temp_c - 1.5, gd_temp - 1.9)
        elif gd_temp >= thermal_warn_c and task.priority == "low":
            guard_action = "DEFERRED_THERMAL"
            gd_shed_or_deferred += 1
            gd_step_ms = 0.5
            gd_temp = max(ambient_temp_c - 1.5, gd_temp - 1.4)
        else:
            try:
                mem = governor.acquire_for_node(task)
            except RamBudgetExceededError:
                guard_action = "BLOCKED_RAM"
                gd_blocked += 1
                gd_step_ms = 0.4
                if task.priority == "critical":
                    gd_critical_sla_misses += 1
            else:
                guard_ram_mb = int(mem["active_ram_mb"])
                if mem["evicted_slots"]:
                    guard_action = "EVICT_SLOT_AND_RUN"
                elif mem["warm_hit"]:
                    guard_action = "WARM_SLOT_HIT"
                reload_penalty = 3.5 if task.model_slot and not mem["warm_hit"] else 0.0
                gd_step_ms = task.duration_ms + reload_penalty
                gd_temp = min(92.0, max(ambient_temp_c - 1.5, gd_temp + task.thermal_delta_c * 0.55 - 1.1))
        gd_peak_temp = max(gd_peak_temp, gd_temp)
        gd_wall_ms += gd_step_ms

        thermal_state = (
            "CRITICAL"
            if gd_temp >= thermal_critical_c
            else "WARN"
            if gd_temp >= thermal_warn_c
            else "NORMAL"
        )
        timeline.append(
            {
                "step_index": idx + 1,
                "job_label": task.label,
                "priority": task.priority,
                "upstream_ram_mb": up_active_ram,
                "guard_ram_mb": guard_ram_mb,
                "upstream_oom": up_oom,
                "guard_temp_c": round(gd_temp, 1),
                "thermal_state": thermal_state,
                "guard_action": guard_action,
            }
        )

    up_sla_pct = round(((up_critical_total - up_critical_sla_misses) / max(1, up_critical_total)) * 100.0, 1)
    gd_sla_pct = round(((up_critical_total - gd_critical_sla_misses) / max(1, up_critical_total)) * 100.0, 1)

    return {
        "ram_budget_mb": max_ai_ram_mb,
        "thermal_warn_c": thermal_warn_c,
        "thermal_critical_c": thermal_critical_c,
        "upstream": {
            "status": "VULNERABLE" if (up_oom_breaches > 0 or up_critical_sla_misses > 0) else "PASSED",
            "peak_ram_mb": up_peak_ram,
            "oom_breaches": up_oom_breaches,
            "peak_temp_c": round(up_peak_temp, 1),
            "safety_sla_pct": up_sla_pct,
            "total_sim_ms": round(up_wall_ms, 2),
        },
        "guard": {
            "status": "FAILED" if gd_critical_sla_misses else "BLOCKED" if gd_blocked else "PASSED",
            "peak_ram_mb": governor.peak_ram_mb,
            "oom_breaches": governor.oom_breaches,
            "peak_temp_c": round(gd_peak_temp, 1),
            "safety_sla_pct": gd_sla_pct,
            "slot_evictions": governor.evictions,
            "warm_slot_hits": governor.warm_hits,
            "thermal_shed_or_deferred": gd_shed_or_deferred,
            "total_sim_ms": round(gd_wall_ms, 2),
        },
        "oom_prevented_count": up_oom_breaches,
        "ram_headroom_saved_mb": max(0, up_peak_ram - governor.peak_ram_mb),
        "timeline": timeline,
    }


def simulate_wal_durability_axis(
    *,
    batch_tasks: int = 120,
    crash_rate: float = 0.2,
    rounds: int = 3,
    seed: int = 42,
    busy_timeout_ms: int = 5000,
) -> dict[str, Any]:
    """Axis 2: Interleaved multi-round SQLite WAL crash-recovery & SD-card commit benchmark."""
    up_runs: list[dict[str, Any]] = []
    gd_runs: list[dict[str, Any]] = []

    # Warmup round discarded to eliminate cold SQLite/OS cache bias
    benchmark_upstream_sqlite_batch(min(20, batch_tasks), crash_rate, seed=seed + 999, busy_timeout_ms=busy_timeout_ms)
    benchmark_guard_sqlite_batch(min(20, batch_tasks), crash_rate, seed=seed + 999, busy_timeout_ms=busy_timeout_ms)

    for r in range(rounds):
        round_seed = seed + r
        paired = (
            (benchmark_upstream_sqlite_batch, up_runs),
            (benchmark_guard_sqlite_batch, gd_runs),
        )
        for run, results in (paired if r % 2 == 0 else reversed(paired)):
            results.append(run(batch_tasks, crash_rate, seed=round_seed, busy_timeout_ms=busy_timeout_ms))
    avg_up_recovery = round(sum(float(x["recovery_rate_pct"]) for x in up_runs) / rounds, 2)
    avg_gd_recovery = round(sum(float(x["recovery_rate_pct"]) for x in gd_runs) / rounds, 2)
    avg_up_commits = round(sum(int(x["sqlite_commits"]) for x in up_runs) / rounds, 1)
    avg_gd_commits = round(sum(int(x["sqlite_commits"]) for x in gd_runs) / rounds, 1)
    avg_up_ms = round(sum(float(x["elapsed_ms"]) for x in up_runs) / rounds, 2)
    avg_gd_ms = round(sum(float(x["elapsed_ms"]) for x in gd_runs) / rounds, 2)
    total_up_lost = sum(int(x["lost_count"]) for x in up_runs)
    total_gd_lost = sum(int(x["lost_count"]) for x in gd_runs)
    total_gd_recovered = sum(int(x["recovered_count"]) for x in gd_runs)

    # Verify exact completion fingerprint parity across zero-crash parity check
    up_clean = benchmark_upstream_sqlite_batch(batch_tasks, 0.0, seed=seed + 77, busy_timeout_ms=busy_timeout_ms)
    gd_clean = benchmark_guard_sqlite_batch(batch_tasks, 0.0, seed=seed + 77, busy_timeout_ms=busy_timeout_ms)
    expected = batch_output_fingerprint([{"id": i, "payload": f"sensor-{i}"} for i in range(batch_tasks)])
    parity_ok = (
        up_clean["completed_fingerprint"] == gd_clean["completed_fingerprint"] == expected
        and up_clean["completed_count"] == gd_clean["completed_count"] == batch_tasks
    )
    recovery_ok = all(
        up["injected_crashes"] == gd["injected_crashes"] == gd["recovered_count"]
        and gd["completed_count"] == batch_tasks and gd["completed_fingerprint"] == expected
        for up, gd in zip(up_runs, gd_runs, strict=True)
    )

    commit_reduction_pct = round(
        ((avg_up_commits - avg_gd_commits) / max(1.0, avg_up_commits)) * 100.0,
        1,
    )
    return {
        "batch_tasks": batch_tasks,
        "crash_rate": crash_rate,
        "rounds": rounds,
        "upstream": {
            "status": "VULNERABLE" if total_up_lost > 0 else "PASSED",
            "recovery_rate_pct": avg_up_recovery,
            "total_lost_tasks": total_up_lost,
            "avg_sqlite_commits": avg_up_commits,
            "avg_elapsed_ms": avg_up_ms,
        },
        "guard": {
            "status": "PASSED" if recovery_ok and parity_ok else "FAILED",
            "recovery_rate_pct": avg_gd_recovery,
            "total_lost_tasks": total_gd_lost,
            "total_recovered_tasks": total_gd_recovered,
            "avg_sqlite_commits": avg_gd_commits,
            "avg_elapsed_ms": avg_gd_ms,
        },
        "commit_reduction_pct": commit_reduction_pct,
        "clean_parity_ok": parity_ok,
        "clean_parity_fingerprint": gd_clean["completed_fingerprint"],
    }
