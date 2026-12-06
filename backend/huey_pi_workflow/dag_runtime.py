"""Hardened Raspberry Pi 4B (4GB RAM) durable SQLite WAL DAG workflow engine & resource governor."""

from __future__ import annotations

import contextlib
import hashlib
import heapq
import json
import math
import os
import sqlite3
import tempfile
import time
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from .errors import (
    InvalidPolicyConfigError,
    InvalidWorkflowGraphError,
    PayloadBudgetError,
    RamBudgetExceededError,
    UnsafeSerializationError,
)
from .security import detect_pickle_payload, strict_json_dumps, strict_json_loads

PriorityLiteral = Literal["critical", "high", "normal", "low"]
ThermalStateLiteral = Literal["NORMAL", "WARN", "CRITICAL"]
NodeStatusLiteral = Literal[
    "COMPLETED",
    "RESUMED_CHECKPOINT",
    "SKIPPED_BRANCH",
    "DEFERRED_THERMAL",
    "SHED_THERMAL",
    "BLOCKED",
    "LOST_TASK",
    "OOM_KILLED",
]

_PRIORITY_RANK: dict[str, int] = {
    "critical": 0,
    "high": 1,
    "normal": 2,
    "low": 3,
}


@dataclass(frozen=True)
class PiResourcePolicy:
    """Resolved Raspberry Pi 4B 4GB hardware & security guardrails."""

    total_ram_mb: int = 4096
    os_reserve_mb: int = 1024
    max_ai_ram_mb: int = 2560
    thermal_warn_c: float = 75.0
    thermal_critical_c: float = 80.0
    lease_timeout_seconds: float = 30.0
    max_payload_bytes: int = 65_536
    max_json_depth: int = 12
    max_dag_nodes: int = 64
    sqlite_busy_timeout_ms: int = 5000
    enforce_strict_json: bool = True
    reject_pickle_payloads: bool = True
    enable_model_slot_mutex: bool = True
    enable_thermal_backpressure: bool = True
    enable_step_checkpoints: bool = True

    def validate(self) -> None:
        usable = self.total_ram_mb - self.os_reserve_mb
        if usable < 256:
            raise InvalidPolicyConfigError(
                f"Usable RAM ({usable} MB) after OS reserve ({self.os_reserve_mb} MB) is below 256 MB."
            )
        if self.max_ai_ram_mb > usable:
            raise InvalidPolicyConfigError(
                f"max_ai_ram_mb ({self.max_ai_ram_mb} MB) exceeds usable Pi RAM ({usable} MB = {self.total_ram_mb} - {self.os_reserve_mb})."
            )
        if self.max_ai_ram_mb < 256:
            raise InvalidPolicyConfigError("max_ai_ram_mb must be at least 256 MB.")
        if not math.isfinite(self.thermal_critical_c) or not self.thermal_warn_c < self.thermal_critical_c:
            raise InvalidPolicyConfigError(
                f"thermal_critical_c ({self.thermal_critical_c}°C) must exceed thermal_warn_c ({self.thermal_warn_c}°C)."
            )

    @property
    def ram_budget_mb(self) -> int:
        return min(self.max_ai_ram_mb, self.total_ram_mb - self.os_reserve_mb)


@dataclass(frozen=True)
class WorkflowNodeSpec:
    """Single node inside an embedded AI workflow DAG."""

    id: str
    label: str
    kind: str = "tiny_inference"
    ram_mb: int = 256
    duration_ms: float = 12.0
    priority: PriorityLiteral = "normal"
    model_slot: str | None = None
    depends_on: tuple[str, ...] = ()
    run_if_confidence_below: float | None = None
    emitted_confidence: float | None = None
    thermal_delta_c: float = 1.5
    payload_preview: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FaultInjectionConfig:
    """Deterministic Raspberry Pi 4B fault & telemetry scenario parameters."""

    inject_power_loss_at_step: int | None = None
    ambient_temp_c: float = 58.0
    payload_mode: Literal["strict_json", "raw_pickle_probe", "non_finite_json", "deep_json"] = "strict_json"
    concurrent_burst: int = 1
    raw_payload_override: str | None = None


def workflow_payload_probe(faults: FaultInjectionConfig, max_json_depth: int) -> str | None:
    if faults.raw_payload_override is not None:
        return faults.raw_payload_override
    if faults.payload_mode == "raw_pickle_probe":
        return "hex:80044e2e"
    if faults.payload_mode == "non_finite_json":
        return '{"sensor":"pi-cam-01","score":1e400,"confidence":NaN}'
    if faults.payload_mode == "deep_json":
        depth = max_json_depth + 4
        return "[" * depth + "1" + "]" * depth
    return None


def read_host_thermal_c(fallback_c: float) -> tuple[float, str]:
    """Read Linux Raspberry Pi SoC temperature if available, else return deterministic ambient reading."""
    pi_sensor = Path("/sys/class/thermal/thermal_zone0/temp")
    if pi_sensor.exists():
        try:
            milli_c = float(pi_sensor.read_text(encoding="utf-8").strip())
            if 10_000.0 <= milli_c <= 125_000.0:
                return round(milli_c / 1000.0, 2), "linux_thermal_zone0"
        except (OSError, ValueError):
            pass
    return round(fallback_c, 2), "deterministic_pi4b_profile"


def compile_topological_order(nodes: list[WorkflowNodeSpec], *, max_nodes: int = 64) -> list[WorkflowNodeSpec]:
    """Validate DAG structure (no duplicates, no missing parents, no cycles) and return Kahn topological order."""
    if not nodes:
        raise InvalidWorkflowGraphError("Workflow DAG must contain at least one node.", code="EMPTY_DAG")
    if len(nodes) > max_nodes:
        raise InvalidWorkflowGraphError(
            f"Workflow DAG node count ({len(nodes)}) exceeds max_dag_nodes budget ({max_nodes}).",
            code="DAG_NODE_LIMIT_EXCEEDED",
        )

    by_id: dict[str, WorkflowNodeSpec] = {}
    order_index: dict[str, int] = {}
    for idx, node in enumerate(nodes):
        if node.id in by_id:
            raise InvalidWorkflowGraphError(f"Duplicate workflow node id '{node.id}'.", code="DUPLICATE_NODE_ID")
        by_id[node.id] = node
        order_index[node.id] = idx

    in_degree: dict[str, int] = {node.id: 0 for node in nodes}
    children: dict[str, list[str]] = {node.id: [] for node in nodes}
    for node in nodes:
        for parent_id in node.depends_on:
            if parent_id == node.id:
                raise InvalidWorkflowGraphError(
                    f"Self-loop cycle detected on node '{node.id}'.",
                    code="CYCLIC_DAG_DETECTED",
                )
            if parent_id not in by_id:
                raise InvalidWorkflowGraphError(
                    f"Node '{node.id}' depends on unknown node '{parent_id}'.",
                    code="UNKNOWN_DEPENDENCY",
                )
            in_degree[node.id] += 1
            children[parent_id].append(node.id)

    # Deterministic priority-aware Kahn topological sort
    ready: list[tuple[int, int, str]] = []
    for node in nodes:
        if in_degree[node.id] == 0:
            heapq.heappush(ready, (_PRIORITY_RANK[node.priority], order_index[node.id], node.id))

    ordered: list[WorkflowNodeSpec] = []
    while ready:
        _, _, nid = heapq.heappop(ready)
        ordered.append(by_id[nid])
        for child_id in children[nid]:
            in_degree[child_id] -= 1
            if in_degree[child_id] == 0:
                child = by_id[child_id]
                heapq.heappush(ready, (_PRIORITY_RANK[child.priority], order_index[child_id], child_id))

    if len(ordered) != len(nodes):
        raise InvalidWorkflowGraphError(
            "Workflow DAG contains a dependency cycle; execution refused before queuing.",
            code="CYCLIC_DAG_DETECTED",
        )
    return ordered


class Pi4BResourceGovernor:
    """Enforces 4GB RAM budget with LRU warm model-slot residency and exclusive heavy-model eviction."""

    def __init__(self, policy: PiResourcePolicy) -> None:
        self.policy = policy
        self.budget_mb = policy.ram_budget_mb
        # OrderedDict[slot_name, ram_mb] (MRU at end)
        self._resident_slots: OrderedDict[str, int] = OrderedDict()
        self.peak_ram_mb: int = 0
        self.evictions: int = 0
        self.warm_hits: int = 0
        self.oom_breaches: int = 0

    @property
    def current_resident_mb(self) -> int:
        return sum(self._resident_slots.values())

    def acquire_for_node(self, node: WorkflowNodeSpec) -> dict[str, Any]:
        """Acquire memory budget for node, evicting cold LRU model slots when needed."""
        working_mb = max(16, node.ram_mb)
        if working_mb > self.budget_mb:
            raise RamBudgetExceededError(
                f"Node '{node.id}' requires {working_mb} MB, exceeding Pi 4B AI budget of {self.budget_mb} MB."
            )

        evicted_slots: list[str] = []
        slot = node.model_slot if self.policy.enable_model_slot_mutex else None
        resident_mb = self._resident_slots.get(slot) if slot else None
        warm_hit = resident_mb == working_mb
        if slot and warm_hit:
            self._resident_slots.move_to_end(slot)
            self.warm_hits += 1
            active_mb = self.current_resident_mb
        else:
            if slot and resident_mb is not None:
                del self._resident_slots[slot]
                evicted_slots.append(slot)
                self.evictions += 1
            # Reserve working set + evict oldest cold slots until it fits strictly within budget
            while self.current_resident_mb + working_mb > self.budget_mb and self._resident_slots:
                old_slot, _ = self._resident_slots.popitem(last=False)
                evicted_slots.append(old_slot)
                self.evictions += 1

            if slot:
                self._resident_slots[slot] = working_mb
                active_mb = self.current_resident_mb
            else:
                # Transient non-model working set (released immediately after step)
                active_mb = self.current_resident_mb + working_mb

        if active_mb > self.budget_mb:
            self.oom_breaches += 1
        if active_mb > self.peak_ram_mb:
            self.peak_ram_mb = active_mb

        return {
            "active_ram_mb": active_mb,
            "budget_mb": self.budget_mb,
            "evicted_slots": evicted_slots,
            "warm_hit": warm_hit,
        }


@dataclass(frozen=True)
class TaskLease:
    task_id: str
    worker_id: str
    attempt: int
    payload: dict[str, Any] = field(default_factory=dict)


class DurableEdgeStore:
    """SQLite WAL lease/ACK + per-step RFC-8259 JSON checkpoint store minimizing SD-card wear."""

    def __init__(
        self, db_path: str, *, busy_timeout_ms: int = 5000, max_payload_bytes: int = 65_536, max_json_depth: int = 12,
    ) -> None:
        self.db_path = db_path
        self.max_payload_bytes = max_payload_bytes
        self.max_json_depth = max_json_depth
        self._conn = sqlite3.connect(db_path, timeout=busy_timeout_ms / 1000.0, isolation_level=None)
        try:
            self._initialize()
        except BaseException:
            self._conn.close()
            raise
        self.sqlite_commits = 0

    def _initialize(self) -> None:
        mode = self._conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        if mode != "wal":
            raise sqlite3.OperationalError("Durable workflow storage requires SQLite WAL.")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.execute("PRAGMA temp_store=MEMORY")
        self._conn.executescript(
            """
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS edge_tasks (
                task_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                node_id TEXT NOT NULL,
                status TEXT NOT NULL,
                priority INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                lease_owner TEXT,
                lease_expires_at REAL,
                attempts INTEGER NOT NULL DEFAULT 0,
                checkpoint_json TEXT,
                updated_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_edge_tasks_run_status
                ON edge_tasks (run_id, status, priority);
            COMMIT;
            """
        )

    @contextlib.contextmanager
    def _write(self) -> Iterator[None]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._conn.execute("COMMIT")
        except BaseException:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise
        self.sqlite_commits += 1

    def _encode(self, value: dict[str, Any]) -> str:
        return strict_json_dumps(value, max_bytes=self.max_payload_bytes, max_depth=self.max_json_depth)

    def enqueue_batch(self, run_id: str, items: list[tuple[str, str, int, dict[str, Any]]]) -> None:
        """Atomically enqueue a workflow batch in a single WAL transaction (SD-card wear safe)."""
        if not items:
            return
        now = time.time()
        rows = [
            (
                task_id,
                run_id,
                node_id,
                "QUEUED",
                priority,
                self._encode(payload),
                None,
                None,
                0,
                None,
                now,
            )
            for task_id, node_id, priority, payload in items
        ]
        with self._write():
            self._conn.executemany(
                """
                INSERT INTO edge_tasks
                (task_id, run_id, node_id, status, priority, payload_json, lease_owner, lease_expires_at, attempts, checkpoint_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO NOTHING
                """,
                rows,
            )

    def acquire_lease(
        self,
        task_id: str,
        worker_id: str,
        lease_seconds: float,
        *,
        now: float | None = None,
    ) -> TaskLease | None:
        return next(iter(self.acquire_lease_batch([task_id], worker_id, lease_seconds, now=now)), None)

    def acquire_lease_batch(
        self,
        task_ids: list[str],
        worker_id: str,
        lease_seconds: float,
        *,
        now: float | None = None,
    ) -> list[TaskLease]:
        """Micro-batch lease acquisition in a single WAL commit to minimize Pi microSD wear."""
        leases: list[TaskLease] = []
        if not task_ids:
            return leases
        if not math.isfinite(lease_seconds) or lease_seconds <= 0:
            raise ValueError("Lease duration must be finite and positive.")
        with self._write():
            # Persist an epoch deadline so a reboot does not reset the clock used by the lease.
            ts = time.time() if now is None else now
            for task_id in task_ids:
                row = self._conn.execute(
                    """
                    UPDATE edge_tasks
                       SET status = 'LEASED', lease_owner = ?, lease_expires_at = ?,
                           attempts = attempts + 1, updated_at = ?
                     WHERE task_id = ?
                       AND (status = 'QUEUED' OR (status = 'LEASED' AND lease_expires_at <= ?))
                    RETURNING attempts, payload_json
                    """,
                    (worker_id, ts + lease_seconds, ts, task_id, ts),
                ).fetchall()
                if row:
                    payload = strict_json_loads(
                        row[0][1], max_bytes=self.max_payload_bytes, max_depth=self.max_json_depth
                    )
                    if not isinstance(payload, dict):
                        raise ValueError("Stored task payload must be a JSON object.")
                    leases.append(TaskLease(task_id, worker_id, int(row[0][0]), payload))
        return leases

    def reclaim_expired_leases(self, run_id: str, *, now: float | None = None) -> list[str]:
        """Reclaim tasks left LEASED by a power-lost or crashed worker after lease expiry."""
        with self._write():
            ts = time.time() if now is None else now
            rows = self._conn.execute(
                """
                UPDATE edge_tasks
                   SET status = 'QUEUED', lease_owner = NULL, lease_expires_at = NULL, updated_at = ?
                 WHERE run_id = ? AND status = 'LEASED' AND lease_expires_at <= ?
                RETURNING node_id
                """,
                (ts, run_id, ts),
            ).fetchall()
        return sorted(str(row[0]) for row in rows)

    def commit_checkpoint(
        self,
        lease: TaskLease,
        *,
        status: str,
        checkpoint: dict[str, Any] | None,
        now: float | None = None,
    ) -> None:
        self.commit_checkpoints([(lease, status, checkpoint)], now=now)

    def commit_checkpoints(
        self, items: list[tuple[TaskLease, str, dict[str, Any] | None]], *, now: float | None = None,
    ) -> None:
        rows = [(lease, status, self._encode(value) if value is not None else None) for lease, status, value in items]
        if not rows:
            return
        with self._write():
            ts = time.time() if now is None else now
            for lease, status, encoded in rows:
                cur = self._conn.execute(
                    """
                    UPDATE edge_tasks
                       SET status = ?, checkpoint_json = ?, lease_owner = NULL,
                           lease_expires_at = NULL, updated_at = ?
                     WHERE task_id = ? AND status = 'LEASED' AND lease_owner = ? AND attempts = ?
                           AND lease_expires_at > ?
                    """,
                    (status, encoded, ts, lease.task_id, lease.worker_id, lease.attempt, ts),
                )
                if cur.rowcount != 1:
                    raise ValueError("Task lease expired or changed before checkpoint commit.")

    def load_checkpoints(self, run_id: str) -> dict[str, dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT node_id, status, checkpoint_json FROM edge_tasks WHERE run_id = ?",
            (run_id,),
        ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for node_id, status, cp_json in rows:
            parsed = strict_json_loads(
                cp_json, max_bytes=self.max_payload_bytes, max_depth=self.max_json_depth
            ) if cp_json else None
            out[str(node_id)] = {"status": str(status), "checkpoint": parsed}
        return out

    def close(self) -> None:
        self._conn.close()


@dataclass
class GuardExecutionReport:
    status: Literal["PASSED", "BLOCKED", "VULNERABLE", "FAILED", "ERROR"]
    accepted: bool
    security_compliant: bool
    reason_code: str
    summary: str
    error_class: str | None
    error_message: str | None
    ram_peak_mb: int
    ram_budget_mb: int
    thermal_c: float
    thermal_state: ThermalStateLiteral
    recovered_from_crash: bool
    reused_checkpoints: int
    oom_breaches: int
    safety_sla_preserved: bool
    sqlite_commits: int
    latency_ms: float
    stages: list[dict[str, Any]]
    logs: list[dict[str, str]]
    policy_checks: list[dict[str, Any]]
    warnings: list[str]


def execute_guard_workflow(
    nodes: list[WorkflowNodeSpec],
    *,
    policy: PiResourcePolicy,
    faults: FaultInjectionConfig,
) -> GuardExecutionReport:
    """Run the hardened Raspberry Pi 4B 4GB DAG engine with WAL checkpoints, RAM & thermal governance."""
    t0 = time.perf_counter()
    policy.validate()
    logs: list[dict[str, str]] = []
    policy_checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    stages: list[dict[str, Any]] = []

    def add_log(ts_ms: float, level: str, message: str) -> None:
        logs.append({"ts": f"{ts_ms:06.1f}ms", "level": level, "message": message})

    # 1. Serialization & Payload Guard (blocks pickle opcodes, NaN/1e400, deep JSON before touching SQLite)
    raw_text = workflow_payload_probe(faults, policy.max_json_depth)
    insp = detect_pickle_payload(raw_text) if raw_text and len(raw_text) <= policy.max_payload_bytes else None
    if insp is not None and insp.is_pickle:
        add_log(0.2, "ERROR", f"[BLOCK] {insp.reason} Strict JSON envelope refused pickle deserialization.")
        policy_checks.append(
            {
                "rule_id": "SAFE_JSON_NO_PICKLE",
                "label": "Anti-Pickle Strict JSON Envelope",
                "target_ref": "huey/serializer.py:28-31",
                "status": "BLOCKED",
                "detail": insp.reason,
            }
        )
        return GuardExecutionReport(
            status="BLOCKED",
            accepted=False,
            security_compliant=True,
            reason_code="PICKLE_PAYLOAD_BLOCKED",
            summary="Refused raw Python pickle payload before queue deserialization; zero arbitrary code executed.",
            error_class="UnsafeSerializationError",
            error_message=insp.reason,
            ram_peak_mb=48,
            ram_budget_mb=policy.ram_budget_mb,
            thermal_c=round(faults.ambient_temp_c, 1),
            thermal_state=_classify_thermal(faults.ambient_temp_c, policy),
            recovered_from_crash=False,
            reused_checkpoints=0,
            oom_breaches=0,
            safety_sla_preserved=True,
            sqlite_commits=0,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            stages=[
                {
                    "id": "deserialize_guard",
                    "label": "Envelope Guard",
                    "kind": "security_gate",
                    "status": "BLOCKED",
                    "ram_mb": 48,
                    "detail": "Pickle protocol header rejected",
                }
            ],
            logs=logs,
            policy_checks=policy_checks,
            warnings=[],
        )

    if raw_text is not None:
        try:
            strict_json_loads(
                raw_text,
                max_bytes=policy.max_payload_bytes,
                max_depth=policy.max_json_depth,
            )
            policy_checks.append(
                {
                    "rule_id": "RFC8259_STRICT_JSON",
                    "label": "RFC 8259 Finite JSON & Depth Guard",
                    "target_ref": "RFC 8259 §6",
                    "status": "PASSED",
                    "detail": f"Payload within {policy.max_payload_bytes}B and depth <= {policy.max_json_depth}.",
                }
            )
        except (UnsafeSerializationError, PayloadBudgetError) as exc:
            add_log(0.3, "ERROR", f"[BLOCK] {exc.code}: {exc.message}")
            policy_checks.append(
                {
                    "rule_id": "RFC8259_STRICT_JSON",
                    "label": "RFC 8259 Finite JSON & Depth Guard",
                    "target_ref": "RFC 8259 §6",
                    "status": "BLOCKED",
                    "detail": exc.message,
                }
            )
            return GuardExecutionReport(
                status="BLOCKED",
                accepted=False,
                security_compliant=True,
                reason_code=exc.code,
                summary=exc.message,
                error_class=type(exc).__name__,
                error_message=exc.message,
                ram_peak_mb=48,
                ram_budget_mb=policy.ram_budget_mb,
                thermal_c=round(faults.ambient_temp_c, 1),
                thermal_state=_classify_thermal(faults.ambient_temp_c, policy),
                recovered_from_crash=False,
                reused_checkpoints=0,
                oom_breaches=0,
                safety_sla_preserved=True,
                sqlite_commits=0,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                stages=[
                    {
                        "id": "json_guard",
                        "label": "Strict JSON Gate",
                        "kind": "security_gate",
                        "status": "BLOCKED",
                        "ram_mb": 48,
                        "detail": exc.code,
                    }
                ],
                logs=logs,
                policy_checks=policy_checks,
                warnings=[],
            )
    else:
        policy_checks.append(
            {
                "rule_id": "SAFE_JSON_NO_PICKLE",
                "label": "Anti-Pickle Strict JSON Envelope",
                "target_ref": "huey/serializer.py:28-31",
                "status": "PASSED",
                "detail": "Strict RFC-8259 JSON serialization active (pickle disabled).",
            }
        )

    # 2. DAG Topological Compilation & Cycle / Node-Limit Verification
    try:
        ordered = compile_topological_order(nodes, max_nodes=policy.max_dag_nodes)
        policy_checks.append(
            {
                "rule_id": "DAG_ACYCLIC_BOUND",
                "label": "DAG Cycle & Node Budget Compiler",
                "target_ref": "huey/api.py:895-899",
                "status": "PASSED",
                "detail": f"Compiled {len(ordered)} nodes in deterministic topological order.",
            }
        )
    except InvalidWorkflowGraphError as exc:
        add_log(0.4, "ERROR", f"[BLOCK] {exc.code}: {exc.message}")
        policy_checks.append(
            {
                "rule_id": "DAG_ACYCLIC_BOUND",
                "label": "DAG Cycle & Node Budget Compiler",
                "target_ref": "huey/api.py:895-899",
                "status": "BLOCKED",
                "detail": exc.message,
            }
        )
        return GuardExecutionReport(
            status="BLOCKED",
            accepted=False,
            security_compliant=True,
            reason_code=exc.code,
            summary=exc.message,
            error_class=type(exc).__name__,
            error_message=exc.message,
            ram_peak_mb=48,
            ram_budget_mb=policy.ram_budget_mb,
            thermal_c=round(faults.ambient_temp_c, 1),
            thermal_state=_classify_thermal(faults.ambient_temp_c, policy),
            recovered_from_crash=False,
            reused_checkpoints=0,
            oom_breaches=0,
            safety_sla_preserved=True,
            sqlite_commits=0,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            stages=[
                {
                    "id": n.id,
                    "label": n.label,
                    "kind": n.kind,
                    "status": "BLOCKED",
                    "ram_mb": n.ram_mb,
                    "detail": exc.code,
                }
                for n in nodes[:8]
            ],
            logs=logs,
            policy_checks=policy_checks,
            warnings=[],
        )

    # 3. Durable SQLite WAL Execution with Pi 4B 4GB RAM Governor + Thermal Backpressure + Crash Resume
    temp_dir = tempfile.TemporaryDirectory(prefix="huey_pi_guard_")
    db_path = os.path.join(temp_dir.name, "edge_workflow.db")

    def open_store() -> DurableEdgeStore:
        return DurableEdgeStore(
            db_path, busy_timeout_ms=policy.sqlite_busy_timeout_ms,
            max_payload_bytes=policy.max_payload_bytes, max_json_depth=policy.max_json_depth,
        )

    try:
        store = open_store()
    except BaseException:
        temp_dir.cleanup()
        raise
    governor = Pi4BResourceGovernor(policy)
    peak_ram_mb = 0
    closed_store_commits = 0
    run_id = "run_pi4b_01"
    current_temp_c = float(faults.ambient_temp_c)
    sim_clock_ms = 0.0
    recovered_from_crash = False
    reused_checkpoints = 0
    safety_sla_preserved = True
    confidences: dict[str, float] = {}
    thermal_actions = 0
    protected = {node.id for node in ordered if node.priority in ("critical", "high")}
    for node in reversed(ordered):
        if node.id in protected:
            protected.update(node.depends_on)

    try:
        batch_rows = [
            (
                f"{run_id}:{node.id}",
                node.id,
                _PRIORITY_RANK[node.priority],
                {"node": node.id, "kind": node.kind, "ram_mb": node.ram_mb, "preview": node.payload_preview},
            )
            for node in ordered
        ]
        store.enqueue_batch(run_id, batch_rows)
        add_log(
            sim_clock_ms,
            "INFO",
            f"WAL batch enqueued {len(ordered)} DAG stages (budget={policy.ram_budget_mb}MB, warn={policy.thermal_warn_c}°C).",
        )

        # Execute each stage; simulate power-loss & lease recovery if configured
        crash_step = faults.inject_power_loss_at_step
        worker_id = "pi4b-worker-1"
        lease_clock = 1000.0
        idx = 0
        while idx < len(ordered):
            node = ordered[idx]
            task_id = f"{run_id}:{node.id}"
            lease_clock += 1.0
            lease = store.acquire_lease(task_id, worker_id, policy.lease_timeout_seconds, now=lease_clock)
            if lease is None:
                raise RuntimeError("Expected a queued stage to be available for lease.")

            resumed = idx == crash_step
            if resumed:
                sim_clock_ms += 4.5
                add_log(sim_clock_ms, "WARN", f"[POWER-LOSS] Worker stopped after leasing '{node.label}'.")
                closed_store_commits += store.sqlite_commits
                store.close()
                store = open_store()
                governor = Pi4BResourceGovernor(policy)
                lease_clock += policy.lease_timeout_seconds + 1.0
                reclaimed = store.reclaim_expired_leases(run_id, now=lease_clock)
                checkpoints = store.load_checkpoints(run_id)
                terminal_states = {"COMPLETED", "SKIPPED_BRANCH", "SHED_THERMAL", "DEFERRED_THERMAL"}
                if any(checkpoints[previous.id]["status"] not in terminal_states for previous in ordered[:idx]):
                    raise RuntimeError("A prerequisite of the interrupted stage was not committed.")
                confidences.clear()
                current_temp_c = faults.ambient_temp_c
                for previous in ordered[:idx]:
                    saved = checkpoints[previous.id]["checkpoint"]
                    if checkpoints[previous.id]["status"] == "COMPLETED" and saved is not None:
                        reused_checkpoints += 1
                        current_temp_c = saved["temp_c"]
                        if saved["confidence"] is not None:
                            confidences[previous.id] = saved["confidence"]
                recovered_from_crash = node.id in reclaimed
                worker_id = "pi4b-worker-reboot"
                lease = store.acquire_lease(task_id, worker_id, policy.lease_timeout_seconds, now=lease_clock)
                if not recovered_from_crash or lease is None:
                    raise RuntimeError("The restarted worker could not reclaim the in-flight stage.")
                sim_clock_ms += 3.2
                add_log(
                    sim_clock_ms, "PASS",
                    f"[RECOVER] Reclaimed {reclaimed} via WAL lease; reused {reused_checkpoints} committed step(s).",
                )

            observed_confidence = min((confidences[parent] for parent in node.depends_on if parent in confidences), default=None)
            if (
                node.run_if_confidence_below is not None
                and observed_confidence is not None
                and observed_confidence >= node.run_if_confidence_below
            ):
                store.commit_checkpoint(
                    lease,
                    status="SKIPPED_BRANCH",
                    checkpoint={"skipped": True, "confidence": observed_confidence},
                    now=lease_clock,
                )
                add_log(
                    sim_clock_ms,
                    "INFO",
                    f"[SKIP] {node.label} standby (confidence {observed_confidence:.2f} >= {node.run_if_confidence_below:.2f}; saved {node.ram_mb}MB).",
                )
                stages.append(
                    {
                        "id": node.id,
                        "label": node.label,
                        "kind": node.kind,
                        "status": "SKIPPED_BRANCH",
                        "ram_mb": 0,
                        "detail": f"Standby (conf {observed_confidence:.2f})",
                    }
                )
                idx += 1
                continue

            # Thermal backpressure check BEFORE allocating model RAM
            if policy.enable_thermal_backpressure:
                if current_temp_c >= policy.thermal_critical_c and node.id not in protected:
                    thermal_actions += 1
                    store.commit_checkpoint(
                        lease,
                        status="SHED_THERMAL",
                        checkpoint={"shed": True, "temp_c": round(current_temp_c, 1)},
                        now=lease_clock,
                    )
                    add_log(
                        sim_clock_ms,
                        "WARN",
                        f"[SHED] {node.label} shed at {current_temp_c:.1f}°C (>= {policy.thermal_critical_c}°C) to protect critical safety SLA.",
                    )
                    stages.append(
                        {
                            "id": node.id,
                            "label": node.label,
                            "kind": node.kind,
                            "status": "SHED_THERMAL",
                            "ram_mb": 0,
                            "detail": f"Shed at {current_temp_c:.1f}°C",
                        }
                    )
                    idx += 1
                    continue
                if current_temp_c >= policy.thermal_warn_c and node.priority == "low" and node.id not in protected:
                    thermal_actions += 1
                    store.commit_checkpoint(
                        lease,
                        status="DEFERRED_THERMAL",
                        checkpoint={"deferred": True, "temp_c": round(current_temp_c, 1)},
                        now=lease_clock,
                    )
                    add_log(
                        sim_clock_ms,
                        "WARN",
                        f"[DEFER] {node.label} deferred at {current_temp_c:.1f}°C (>= {policy.thermal_warn_c}°C).",
                    )
                    stages.append(
                        {
                            "id": node.id,
                            "label": node.label,
                            "kind": node.kind,
                            "status": "DEFERRED_THERMAL",
                            "ram_mb": 0,
                            "detail": f"Deferred at {current_temp_c:.1f}°C",
                        }
                    )
                    idx += 1
                    continue

            if (
                not policy.enable_thermal_backpressure and current_temp_c >= policy.thermal_critical_c
                and node.id not in protected and any(n.priority in ("critical", "high") for n in ordered[idx + 1:])
            ):
                safety_sla_preserved = False

            # 4GB RAM Governor: allocate / evict cold model slots before execution
            try:
                mem_info = governor.acquire_for_node(node)
            except RamBudgetExceededError as exc:
                add_log(sim_clock_ms, "ERROR", f"[BLOCK] {exc.message}")
                policy_checks.append(
                    {
                        "rule_id": "PI4B_RAM_4GB_BUDGET",
                        "label": "Pi 4B 4GB RAM & Model-Slot Governor",
                        "target_ref": "huey/consumer.py:86-145",
                        "status": "BLOCKED",
                        "detail": exc.message,
                    }
                )
                return GuardExecutionReport(
                    status="BLOCKED",
                    accepted=False,
                    security_compliant=True,
                    reason_code="RAM_BUDGET_EXCEEDED",
                    summary=exc.message,
                    error_class="RamBudgetExceededError",
                    error_message=exc.message,
                    ram_peak_mb=peak_ram_mb,
                    ram_budget_mb=policy.ram_budget_mb,
                    thermal_c=round(current_temp_c, 1),
                    thermal_state=_classify_thermal(current_temp_c, policy),
                    recovered_from_crash=recovered_from_crash,
                    reused_checkpoints=reused_checkpoints,
                    oom_breaches=0,
                    safety_sla_preserved=safety_sla_preserved and not any(
                        n.priority in ("critical", "high") for n in ordered[idx:]
                    ),
                    sqlite_commits=closed_store_commits + store.sqlite_commits,
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    stages=stages
                    + [
                        {
                            "id": node.id,
                            "label": node.label,
                            "kind": node.kind,
                            "status": "BLOCKED",
                            "ram_mb": node.ram_mb,
                            "detail": "Exceeds Pi 4B RAM budget",
                        }
                    ],
                    logs=logs,
                    policy_checks=policy_checks,
                    warnings=warnings,
                )

            if mem_info["evicted_slots"]:
                add_log(
                    sim_clock_ms,
                    "INFO",
                    f"[RAM-GUARD] Evicted cold slot(s) {mem_info['evicted_slots']} -> active {mem_info['active_ram_mb']}/{policy.ram_budget_mb}MB.",
                )

            peak_ram_mb = max(peak_ram_mb, governor.peak_ram_mb)
            sim_clock_ms += node.duration_ms
            current_temp_c = min(max(faults.ambient_temp_c, 92.0), current_temp_c + node.thermal_delta_c)
            if node.emitted_confidence is not None:
                confidences[node.id] = node.emitted_confidence

            stage_status: NodeStatusLiteral = "RESUMED_CHECKPOINT" if resumed else "COMPLETED"
            store.commit_checkpoint(
                lease,
                status="COMPLETED",
                checkpoint={
                    "node": node.id,
                    "active_ram_mb": mem_info["active_ram_mb"],
                    "temp_c": current_temp_c,
                    "confidence": node.emitted_confidence,
                } if policy.enable_step_checkpoints else None,
                now=lease_clock,
            )
            add_log(
                sim_clock_ms,
                "PASS" if stage_status == "RESUMED_CHECKPOINT" else "INFO",
                f"[{'RESUMED' if stage_status == 'RESUMED_CHECKPOINT' else 'OK'}] {node.label} done "
                f"(ram={mem_info['active_ram_mb']}MB/{policy.ram_budget_mb}MB, temp={current_temp_c:.1f}°C).",
            )
            stages.append(
                {
                    "id": node.id,
                    "label": node.label,
                    "kind": node.kind,
                    "status": stage_status,
                    "ram_mb": mem_info["active_ram_mb"],
                    "detail": (
                        f"Resumed via WAL · {mem_info['active_ram_mb']}MB"
                        if stage_status == "RESUMED_CHECKPOINT"
                        else f"Done · {mem_info['active_ram_mb']}MB"
                    ),
                }
            )
            idx += 1

        commits = closed_store_commits + store.sqlite_commits
        final_thermal_state = _classify_thermal(current_temp_c, policy)
        policy_checks.extend(
            [
                {
                    "rule_id": "SQLITE_WAL_LEASE_RECOVERY",
                    "label": "SQLite WAL Lease & Step Checkpoint",
                    "target_ref": "huey/storage.py:936-948",
                    "status": "PASSED",
                    "detail": (
                        f"Recovered in-flight task after power-loss and reused {reused_checkpoints} committed checkpoint(s)."
                        if recovered_from_crash
                        else f"All {len(ordered)} stage dispositions committed ({commits} WAL transactions)."
                    ),
                },
                {
                    "rule_id": "PI4B_RAM_4GB_BUDGET",
                    "label": "Pi 4B 4GB RAM & Model-Slot Governor",
                    "target_ref": "huey/consumer.py:86-145",
                    "status": "PASSED",
                    "detail": f"Peak RAM {peak_ram_mb} MB / {policy.ram_budget_mb} MB (0 OOM).",
                },
                {
                    "rule_id": "PI4B_THERMAL_BACKPRESSURE",
                    "label": "Pi 4B 75°C/80°C Thermal Governor",
                    "target_ref": "thermal_zone0",
                    "status": "PASSED" if safety_sla_preserved else "VULNERABLE",
                    "detail": f"Thermal {current_temp_c:.1f}°C ({final_thermal_state}); shed/deferred {thermal_actions} stage(s), safety SLA {'preserved' if safety_sla_preserved else 'missed'}.",
                },
            ]
        )

        if not safety_sla_preserved:
            summary = "Unprotected background work at the critical temperature delayed safety work in the simulation."
        elif recovered_from_crash:
            summary = f"Power-loss recovered cleanly via SQLite WAL lease; reused {reused_checkpoints} upstream checkpoint(s), 0 tasks lost."
        elif thermal_actions > 0:
            summary = f"Thermal governor active at {current_temp_c:.1f}°C; protected safety-critical stages while shedding/deferring {thermal_actions} background stage(s)."
        elif governor.evictions > 0:
            summary = f"Model-slot governor kept peak at {peak_ram_mb} MB / {policy.ram_budget_mb} MB via cold-slot evictions."
        else:
            summary = f"Processed {len(ordered)} DAG stages with a RAM peak of {peak_ram_mb} MB."

        add_log(sim_clock_ms + 0.5, "PASS" if safety_sla_preserved else "WARN", summary)
        return GuardExecutionReport(
            status="PASSED" if safety_sla_preserved else "VULNERABLE",
            accepted=True,
            security_compliant=safety_sla_preserved,
            reason_code=(
                "THERMAL_SAFETY_SLA_MISSED"
                if not safety_sla_preserved
                else "WAL_POWER_LOSS_RECOVERED"
                if recovered_from_crash
                else "THERMAL_SAFETY_SLA_PROTECTED"
                if thermal_actions > 0
                else "MODEL_SLOT_RAM_PROTECTED"
                if governor.evictions > 0
                else "EDGE_DAG_VERIFIED"
            ),
            summary=summary,
            error_class=None,
            error_message=None,
            ram_peak_mb=peak_ram_mb,
            ram_budget_mb=policy.ram_budget_mb,
            thermal_c=round(current_temp_c, 1),
            thermal_state=final_thermal_state,
            recovered_from_crash=recovered_from_crash,
            reused_checkpoints=reused_checkpoints,
            oom_breaches=governor.oom_breaches,
            safety_sla_preserved=safety_sla_preserved,
            sqlite_commits=commits,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            stages=stages,
            logs=logs,
            policy_checks=policy_checks,
            warnings=warnings,
        )
    finally:
        try:
            store.close()
        finally:
            temp_dir.cleanup()


def _classify_thermal(temp_c: float, policy: PiResourcePolicy) -> ThermalStateLiteral:
    if temp_c >= policy.thermal_critical_c:
        return "CRITICAL"
    if temp_c >= policy.thermal_warn_c:
        return "WARN"
    return "NORMAL"


def batch_output_fingerprint(outputs: list[dict[str, Any]]) -> str:
    ordered = sorted(outputs, key=lambda output: int(output["id"]))
    encoded = json.dumps(ordered, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def benchmark_guard_sqlite_batch(
    batch_tasks: int,
    crash_rate: float,
    *,
    seed: int = 42,
    busy_timeout_ms: int = 5000,
) -> dict[str, Any]:
    """Measure DurableEdgeStore batched WAL enqueue/checkpoint throughput, crash recovery, and parity."""
    import random

    rng = random.Random(seed)
    with tempfile.TemporaryDirectory(prefix="huey_pi_batch_") as tmp_dir:
        db_path = os.path.join(tmp_dir, "guard_batch.db")
        run_id = f"batch_{seed}"
        items = [
            (f"{run_id}:t{i}", f"t{i}", 2, {"id": i, "payload": f"sensor-{i}"})
            for i in range(batch_tasks)
        ]
        crashed = {i for i in range(batch_tasks) if rng.random() < crash_rate}
        now = 1000.0
        micro_batch = 16
        recovered_count = 0
        with contextlib.closing(DurableEdgeStore(db_path, busy_timeout_ms=busy_timeout_ms)) as store:
            t0 = time.perf_counter()
            store.enqueue_batch(run_id, items)
            for start in range(0, batch_tasks, micro_batch):
                chunk_tids = [item[0] for item in items[start : start + micro_batch]]
                leases = store.acquire_lease_batch(chunk_tids, worker_id="w1", lease_seconds=5.0, now=now)
                store.commit_checkpoints(
                    [(lease, "COMPLETED", lease.payload) for lease in leases if lease.payload["id"] not in crashed],
                    now=now,
                )
            commits = store.sqlite_commits
            if not crashed:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                checkpoints = store.load_checkpoints(run_id)

        if crashed:
            with contextlib.closing(DurableEdgeStore(db_path, busy_timeout_ms=busy_timeout_ms)) as restarted:
                reclaimed = restarted.reclaim_expired_leases(run_id, now=now + 10.0)
                for start in range(0, len(reclaimed), micro_batch):
                    chunk_tids = [f"{run_id}:{node_id}" for node_id in reclaimed[start : start + micro_batch]]
                    leases = restarted.acquire_lease_batch(chunk_tids, worker_id="w_reboot", lease_seconds=5.0, now=now + 11.0)
                    restarted.commit_checkpoints([(lease, "COMPLETED", lease.payload) for lease in leases], now=now + 11.0)
                commits += restarted.sqlite_commits
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                checkpoints = restarted.load_checkpoints(run_id)
                recovered_count = sum(checkpoints[f"t{i}"]["status"] == "COMPLETED" for i in crashed)

        completed = [item["checkpoint"] for item in checkpoints.values() if item["status"] == "COMPLETED"]
        recovery_pct = round((len(completed) / max(1, batch_tasks)) * 100.0, 2)
        return {
            "total_tasks": batch_tasks,
            "completed_count": len(completed),
            "injected_crashes": len(crashed),
            "recovered_count": recovered_count,
            "lost_count": batch_tasks - len(completed),
            "recovery_rate_pct": recovery_pct,
            "sqlite_commits": commits,
            "elapsed_ms": round(elapsed_ms, 3),
            "completed_fingerprint": batch_output_fingerprint(completed),
        }
