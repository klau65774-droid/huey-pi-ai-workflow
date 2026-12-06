from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest

from huey_pi_workflow.dag_runtime import (
    DurableEdgeStore,
    FaultInjectionConfig,
    Pi4BResourceGovernor,
    PiResourcePolicy,
    WorkflowNodeSpec,
    benchmark_guard_sqlite_batch,
    execute_guard_workflow,
)
from huey_pi_workflow.lab_simulator import simulate_pi4b_resource_axis, simulate_wal_durability_axis
from huey_pi_workflow.upstream_bridge import benchmark_upstream_sqlite_batch


def test_lease_fencing_protects_new_worker_and_rolls_back_entire_ack_batch(tmp_path: Path) -> None:
    db = str(tmp_path / "workflow.sqlite3")
    with closing(DurableEdgeStore(db)) as writer, closing(DurableEdgeStore(db)) as other:
        items: list[tuple[str, str, int, dict[str, Any]]] = [("a", "a", 0, {}), ("b", "b", 0, {})]
        writer.enqueue_batch("run", items)
        old = writer.acquire_lease("b", "worker", 2, now=1)
        active = writer.acquire_lease("a", "worker", 10, now=1)
        assert old is not None and active is not None
        assert other.acquire_lease("b", "worker", 10, now=2) is None
        assert other.reclaim_expired_leases("other", now=3) == []
        assert other.reclaim_expired_leases("run", now=3) == ["b"]
        new = other.acquire_lease("b", "worker", 10, now=3)
        assert new is not None and new.attempt == old.attempt + 1
        with pytest.raises(ValueError, match="Task lease"):
            writer.commit_checkpoints([(active, "COMPLETED", {"value": 1}), (old, "COMPLETED", {})], now=3)
        assert other.load_checkpoints("run") == {
            "a": {"status": "LEASED", "checkpoint": None},
            "b": {"status": "LEASED", "checkpoint": None},
        }
        writer.commit_checkpoint(active, status="COMPLETED", checkpoint={"value": 1}, now=3)
        with pytest.raises(ValueError, match="Task lease"):
            other.commit_checkpoint(new, status="COMPLETED", checkpoint={}, now=13)
        replacement = writer.acquire_lease("b", "worker", 10, now=13)
        assert replacement is not None and replacement.attempt == new.attempt + 1
        writer.commit_checkpoint(replacement, status="COMPLETED", checkpoint={"value": 2}, now=13)
        other.enqueue_batch("run", items)
    with closing(DurableEdgeStore(db)) as restarted:
        assert restarted.load_checkpoints("run") == {
            "a": {"status": "COMPLETED", "checkpoint": {"value": 1}},
            "b": {"status": "COMPLETED", "checkpoint": {"value": 2}},
        }


def test_concurrent_sqlite_connections_claim_a_stage_once(tmp_path: Path) -> None:
    db = str(tmp_path / "concurrent.sqlite3")
    with closing(DurableEdgeStore(db)) as store:
        store.enqueue_batch("run", [("t", "n", 0, {})])
    start = Barrier(2, timeout=5)

    def acquire(worker: str) -> bool:
        with closing(DurableEdgeStore(db)) as worker_store:
            start.wait()
            return worker_store.acquire_lease("t", worker, 10, now=1) is not None

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(acquire, ("one", "two"))) == [False, True]
    Path(db).unlink()


def test_model_slot_resize_and_first_load_report_the_actual_working_set() -> None:
    governor = Pi4BResourceGovernor(PiResourcePolicy(max_ai_ram_mb=1000))
    other = WorkflowNodeSpec("other", "Other", ram_mb=350, model_slot="other")
    small = WorkflowNodeSpec("small", "Small", ram_mb=200, model_slot="shared")
    large = WorkflowNodeSpec("large", "Large", ram_mb=900, model_slot="shared")
    assert not governor.acquire_for_node(small)["warm_hit"]
    assert governor.acquire_for_node(small)["warm_hit"]
    assert not governor.acquire_for_node(other)["warm_hit"]
    resized = governor.acquire_for_node(large)
    assert resized["active_ram_mb"] == 900
    assert resized["evicted_slots"] == ["shared", "other"]
    assert not resized["warm_hit"]


def test_reboot_restores_parent_confidence_and_ignores_an_independent_stage() -> None:
    nodes = [
        WorkflowNodeSpec("parent", "Parent", priority="critical", emitted_confidence=0.93),
        WorkflowNodeSpec("unrelated", "Unrelated", priority="high", emitted_confidence=0.2),
        WorkflowNodeSpec("fallback", "Fallback", depends_on=("parent",), run_if_confidence_below=0.75),
    ]
    faults = FaultInjectionConfig(inject_power_loss_at_step=2)
    report = execute_guard_workflow(nodes, policy=PiResourcePolicy(), faults=faults)
    assert report.recovered_from_crash and report.reused_checkpoints == 2
    assert report.stages[-1]["status"] == "SKIPPED_BRANCH"
    no_checkpoints = execute_guard_workflow(
        nodes, policy=PiResourcePolicy(enable_step_checkpoints=False), faults=faults,
    )
    assert no_checkpoints.reused_checkpoints == 0
    assert no_checkpoints.stages[-1]["status"] == "RESUMED_CHECKPOINT"


@pytest.mark.parametrize(("temperature", "degraded"), [(75.0, "DEFERRED_THERMAL"), (80.0, "SHED_THERMAL")])
def test_thermal_backpressure_preserves_dependencies_of_safety_stage(temperature: float, degraded: str) -> None:
    nodes = [
        WorkflowNodeSpec("sample", "Read sensor", priority="low"),
        WorkflowNodeSpec("safety", "Actuate", priority="high", kind="safety_actuator", depends_on=("sample",)),
        WorkflowNodeSpec("index", "Index", priority="low"),
    ]
    report = execute_guard_workflow(nodes, policy=PiResourcePolicy(), faults=FaultInjectionConfig(ambient_temp_c=temperature))
    assert report.safety_sla_preserved
    assert {stage["id"]: stage["status"] for stage in report.stages} == {
        "sample": "COMPLETED", "safety": "COMPLETED", "index": degraded,
    }


def test_small_lab_budget_blocks_oversized_work_without_losing_safety() -> None:
    result = simulate_pi4b_resource_axis(workload_count=8, max_ai_ram_mb=512, heavy_model_ratio=0.9, seed=42)
    assert result["guard"]["status"] == "BLOCKED"
    assert result["guard"]["safety_sla_pct"] == 100.0
    assert result["guard"]["peak_ram_mb"] <= 512
    assert any(row["guard_action"] == "BLOCKED_RAM" for row in result["timeline"])
    assert result["timeline"][0]["upstream_ram_mb"] == result["timeline"][1]["upstream_ram_mb"]
    assert result["upstream"]["oom_breaches"] == sum(row["upstream_oom"] for row in result["timeline"])


def test_lab_wal_fails_if_recovered_output_fingerprint_is_wrong(monkeypatch: pytest.MonkeyPatch) -> None:
    from huey_pi_workflow import lab_simulator

    order: list[tuple[str, int]] = []

    def guard(batch_tasks: int, crash_rate: float, seed: int, *, busy_timeout_ms: int) -> dict[str, object]:
        order.append(("guard", seed))
        stats = benchmark_guard_sqlite_batch(batch_tasks, crash_rate, seed=seed, busy_timeout_ms=busy_timeout_ms)
        if crash_rate:
            stats["completed_fingerprint"] = "wrong-output"
        return stats

    def baseline(batch_tasks: int, crash_rate: float, seed: int, *, busy_timeout_ms: int) -> dict[str, object]:
        order.append(("upstream", seed))
        return benchmark_upstream_sqlite_batch(batch_tasks, crash_rate, seed=seed, busy_timeout_ms=busy_timeout_ms)

    monkeypatch.setattr(lab_simulator, "benchmark_guard_sqlite_batch", guard)
    monkeypatch.setattr(lab_simulator, "benchmark_upstream_sqlite_batch", baseline)
    result = simulate_wal_durability_axis(batch_tasks=24, rounds=2, seed=9)
    assert order[2:6] == [("upstream", 9), ("guard", 9), ("guard", 10), ("upstream", 10)]
    assert result["clean_parity_ok"]
    assert result["guard"]["total_lost_tasks"] == 0
    assert result["guard"]["status"] == "FAILED"
