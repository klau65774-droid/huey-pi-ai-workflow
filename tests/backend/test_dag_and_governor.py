"""Deterministic unit tests for Pi 4B 4GB DAG compiler, model-slot governor, thermal backpressure & WAL checkpoints."""

from __future__ import annotations

import pytest

from huey_pi_workflow.dag_runtime import (
    FaultInjectionConfig,
    Pi4BResourceGovernor,
    PiResourcePolicy,
    WorkflowNodeSpec,
    benchmark_guard_sqlite_batch,
    compile_topological_order,
    execute_guard_workflow,
)
from huey_pi_workflow.errors import (
    InvalidPolicyConfigError,
    InvalidWorkflowGraphError,
    RamBudgetExceededError,
)


def test_policy_validation_rejects_conflicting_ram_and_thermal_bounds() -> None:
    with pytest.raises(InvalidPolicyConfigError):
        PiResourcePolicy(total_ram_mb=4096, os_reserve_mb=1024, max_ai_ram_mb=3500).validate()
    with pytest.raises(InvalidPolicyConfigError):
        PiResourcePolicy(thermal_warn_c=80.0, thermal_critical_c=78.0).validate()


def test_dag_compiler_rejects_cycles_self_loops_and_unknown_parents() -> None:
    with pytest.raises(InvalidWorkflowGraphError) as exc_cycle:
        compile_topological_order(
            [
                WorkflowNodeSpec(id="a", label="A", depends_on=("b",)),
                WorkflowNodeSpec(id="b", label="B", depends_on=("a",)),
            ]
        )
    assert exc_cycle.value.code == "CYCLIC_DAG_DETECTED"

    with pytest.raises(InvalidWorkflowGraphError) as exc_self:
        compile_topological_order([WorkflowNodeSpec(id="x", label="X", depends_on=("x",))])
    assert exc_self.value.code == "CYCLIC_DAG_DETECTED"

    with pytest.raises(InvalidWorkflowGraphError) as exc_missing:
        compile_topological_order([WorkflowNodeSpec(id="x", label="X", depends_on=("missing",))])
    assert exc_missing.value.code == "UNKNOWN_DEPENDENCY"


def test_4gb_ram_governor_evicts_cold_slots_and_blocks_impossible_node() -> None:
    policy = PiResourcePolicy(max_ai_ram_mb=2560)
    gov = Pi4BResourceGovernor(policy)
    r1 = gov.acquire_for_node(WorkflowNodeSpec(id="v", label="Vision", ram_mb=960, model_slot="vision"))
    assert r1["active_ram_mb"] == 960
    r2 = gov.acquire_for_node(WorkflowNodeSpec(id="s", label="SLM", ram_mb=1820, model_slot="slm"))
    assert r2["evicted_slots"] == ["vision"]
    assert r2["active_ram_mb"] == 1820
    assert gov.peak_ram_mb <= 2560
    assert gov.oom_breaches == 0

    with pytest.raises(RamBudgetExceededError):
        gov.acquire_for_node(WorkflowNodeSpec(id="huge", label="Huge", ram_mb=3000))


def test_power_loss_mid_pipeline_recovers_via_wal_and_reuses_checkpoints() -> None:
    nodes = [
        WorkflowNodeSpec(id="n0", label="Ingest", ram_mb=120, priority="high"),
        WorkflowNodeSpec(id="n1", label="Tiny", ram_mb=480, priority="high", depends_on=("n0",)),
        WorkflowNodeSpec(id="n2", label="Fuse", ram_mb=240, priority="high", depends_on=("n1",)),
        WorkflowNodeSpec(id="n3", label="Actuate", ram_mb=100, priority="critical", depends_on=("n2",)),
    ]
    res = execute_guard_workflow(
        nodes,
        policy=PiResourcePolicy(),
        faults=FaultInjectionConfig(inject_power_loss_at_step=2),
    )
    assert res.status == "PASSED"
    assert res.recovered_from_crash is True
    assert res.reused_checkpoints == 2
    assert any(st["id"] == "n2" and st["status"] == "RESUMED_CHECKPOINT" for st in res.stages)


def test_thermal_80c_sheds_low_and_normal_while_preserving_critical_safety_actuator() -> None:
    nodes = [
        WorkflowNodeSpec(id="poll", label="Poll", ram_mb=100, priority="critical"),
        WorkflowNodeSpec(id="bg", label="BgIdx", ram_mb=900, priority="low", depends_on=("poll",)),
        WorkflowNodeSpec(id="norm", label="Summary", ram_mb=1500, priority="normal", depends_on=("poll",)),
        WorkflowNodeSpec(id="relay", label="SafetyRelay", ram_mb=120, priority="critical", depends_on=("poll",)),
    ]
    res = execute_guard_workflow(
        nodes,
        policy=PiResourcePolicy(thermal_warn_c=75.0, thermal_critical_c=80.0),
        faults=FaultInjectionConfig(ambient_temp_c=82.0),
    )
    assert res.status == "PASSED"
    assert res.safety_sla_preserved is True
    by_id = {st["id"]: st["status"] for st in res.stages}
    assert by_id["bg"] == "SHED_THERMAL"
    assert by_id["norm"] == "SHED_THERMAL"
    assert by_id["relay"] == "COMPLETED"


def test_confidence_cascade_skips_heavy_fallback_when_tiny_confident() -> None:
    nodes = [
        WorkflowNodeSpec(id="in", label="In", ram_mb=100, priority="high"),
        WorkflowNodeSpec(id="tiny", label="Tiny", ram_mb=400, priority="high", depends_on=("in",), emitted_confidence=0.92),
        WorkflowNodeSpec(id="heavy", label="Heavy", ram_mb=1850, priority="normal", depends_on=("tiny",), run_if_confidence_below=0.75),
        WorkflowNodeSpec(id="out", label="Out", ram_mb=120, priority="critical", depends_on=("tiny", "heavy")),
    ]
    res = execute_guard_workflow(nodes, policy=PiResourcePolicy(), faults=FaultInjectionConfig())
    assert res.status == "PASSED"
    by_id = {st["id"]: st["status"] for st in res.stages}
    assert by_id["heavy"] == "SKIPPED_BRANCH"
    assert res.ram_peak_mb < 1000


def test_wal_micro_batch_recovers_100pct_and_slashes_commits() -> None:
    res = benchmark_guard_sqlite_batch(batch_tasks=80, crash_rate=0.25, seed=7)
    assert res["recovery_rate_pct"] == 100.0
    assert res["lost_count"] == 0
    assert res["recovered_count"] > 0
    # Upstream would issue 160 commits for 80 tasks; micro-batch stays far lower
    assert res["sqlite_commits"] < 40
