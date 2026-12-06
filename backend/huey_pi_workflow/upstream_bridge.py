"""Bridge to vendored unmodified coleifer/huey (commit 7ea73730) with provenance verification."""

from __future__ import annotations

import hashlib
import json
import os
import pickle
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import get_upstream_baseline_dir
from .dag_runtime import batch_output_fingerprint

PINNED_COMMIT = "7ea73730b9b6d413effdd67880970eb3e674974c"
PINNED_META_SHA256 = "e8c119267077608ffb3f35eaa2fdc8aec17f0cf71dc8b2869c81b2e738a9801c"
_UPSTREAM_PATH_LOCK = threading.Lock()


def ensure_upstream_on_path() -> Path:
    """Place backend/upstream_baseline on sys.path so unmodified `import huey` resolves cleanly."""
    baseline_dir = get_upstream_baseline_dir().resolve()
    with _UPSTREAM_PATH_LOCK:
        package = sys.modules.get("huey")
        if package is not None:
            module_file = getattr(package, "__file__", None)
            if not module_file or Path(module_file).resolve() != baseline_dir / "huey" / "__init__.py":
                raise RuntimeError("A non-vendored huey package is already loaded.")
        elif str(baseline_dir) not in sys.path[:1]:
            sys.path.insert(0, str(baseline_dir))
    return baseline_dir


@dataclass(frozen=True)
class UpstreamProvenance:
    repo: str
    license: str
    copyright: str
    commit: str
    short_commit: str
    vendored_file_count: int
    provenance_verified: bool
    mismatched_files: list[str] = field(default_factory=list)


def verify_upstream_provenance() -> UpstreamProvenance:
    """Verify all 70 unmodified vendored coleifer/huey files match UPSTREAM_META.json SHA-256."""
    baseline_dir = get_upstream_baseline_dir()
    meta_path = baseline_dir / "UPSTREAM_META.json"
    if not meta_path.is_file() or hashlib.sha256(meta_path.read_bytes()).hexdigest() != PINNED_META_SHA256:
        return UpstreamProvenance(
            repo="https://github.com/coleifer/huey",
            license="MIT",
            copyright="Copyright (c) 2017 Charles Leifer",
            commit=PINNED_COMMIT,
            short_commit=PINNED_COMMIT[:8],
            vendored_file_count=0,
            provenance_verified=False,
            mismatched_files=["UPSTREAM_META.json"],
        )

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    files: list[dict[str, Any]] = meta.get("files", [])
    expected_paths = {str(entry["path"]) for entry in files}
    actual_paths = {
        p.relative_to(baseline_dir).as_posix()
        for p in baseline_dir.rglob("*")
        if p.is_file()
        and p != meta_path
    }

    mismatches: list[str] = []
    resolved_base = baseline_dir.resolve()
    for extra in sorted(actual_paths - expected_paths):
        mismatches.append(f"extra:{extra}")
    for missing in sorted(expected_paths - actual_paths):
        mismatches.append(f"missing:{missing}")

    for entry in files:
        rel = str(entry["path"])
        if rel not in actual_paths:
            continue
        target = baseline_dir / rel
        if target.is_symlink() or not target.resolve().is_relative_to(resolved_base):
            mismatches.append(rel)
            continue
        raw = target.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        blob_sha = hashlib.sha1(f"blob {len(raw)}\0".encode("ascii") + raw, usedforsecurity=False).hexdigest()
        if digest != entry["sha256"] or blob_sha != entry["git_blob_sha1"] or len(raw) != int(entry["bytes"]):
            mismatches.append(rel)

    return UpstreamProvenance(
        repo=str(meta.get("repo", "https://github.com/coleifer/huey")),
        license=str(meta.get("license", "MIT")),
        copyright=str(meta.get("copyright", "Copyright (c) 2017 Charles Leifer")),
        commit=str(meta.get("commit", "")),
        short_commit=str(meta.get("short_commit", "")),
        vendored_file_count=len(files),
        provenance_verified=(meta["commit"] == PINNED_COMMIT and len(expected_paths) == len(files) == 70 and not mismatches),
        mismatched_files=mismatches,
    )


# Strictly inert, side-effect-free sentinel used ONLY to prove unmodified huey.Serializer invokes __reduce__
def _record_inert_sentinel(marker: str) -> dict[str, Any]:
    return {"sentinel_triggered": True, "marker": marker}


class _InertPickleProbe:
    """Harmless sentinel class proving pickle.loads() invokes arbitrary __reduce__ callables."""

    def __init__(self, marker: str) -> None:
        self.marker = marker

    def __reduce__(self) -> tuple[Any, tuple[str]]:
        return (_record_inert_sentinel, (self.marker,))


def probe_upstream_pickle_serializer(marker: str = "huey_pickle_probe") -> tuple[bool, int, str]:
    """Run unmodified coleifer/huey Serializer().deserialize() on an inert __reduce__ probe."""
    ensure_upstream_on_path()
    from huey.serializer import Serializer

    ser = Serializer()
    payload_bytes = pickle.dumps(_InertPickleProbe(marker), protocol=4)
    result = ser.deserialize(payload_bytes)
    triggered = result == {"sentinel_triggered": True, "marker": marker}
    return triggered, len(payload_bytes), f"huey.Serializer().deserialize() invoked __reduce__ ({len(payload_bytes)}B)"


def probe_upstream_sqlite_power_loss(task_names: list[str], crash_at_index: int) -> dict[str, Any]:
    """Run unmodified SqliteHuey enqueue + dequeue and simulate abrupt worker power-loss mid-step.

    Demonstrates huey/storage.py:948 where dequeue() executes DELETE before task completion,
    leaving 0 recoverable copies of the in-flight task after crash/power-loss.
    """
    ensure_upstream_on_path()
    from huey.storage import SqliteStorage

    with tempfile.TemporaryDirectory(prefix="huey_up_crash_") as tmp_dir:
        db_path = os.path.join(tmp_dir, "upstream_huey.db")
        t0 = time.perf_counter()
        storage = SqliteStorage(name="pi-edge", filename=db_path, journal_mode="wal", fsync=True, timeout=5)
        try:
            for idx, name in enumerate(task_names):
                storage.enqueue(json.dumps({"step": idx, "node": name}).encode("utf-8"))

            completed: list[str] = []
            lost_task: str | None = None
            remaining_after_crash = 0
            for idx in range(len(task_names)):
                raw = storage.dequeue()
                if raw is None:
                    break
                item = json.loads(raw.decode("utf-8"))
                if idx == crash_at_index:
                    # Worker process dies / Pi loses power AFTER dequeue() already executed DELETE
                    lost_task = str(item["node"])
                    remaining_after_crash = int(storage.queue_size())
                    break
                completed.append(str(item["node"]))

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return {
                "total_steps": len(task_names),
                "completed_before_crash": completed,
                "lost_in_flight_task": lost_task,
                "remaining_in_queue_after_crash": remaining_after_crash,
                "recovered_tasks": 0,
                "lost_count": 1 if lost_task is not None else 0,
                "sqlite_commits": len(task_names) + len(completed) + (1 if lost_task else 0),
                "elapsed_ms": round(elapsed_ms, 3),
            }
        finally:
            storage.close()


def benchmark_upstream_sqlite_batch(
    batch_tasks: int, crash_rate: float, seed: int = 42, *, busy_timeout_ms: int = 5000,
) -> dict[str, Any]:
    """Measure unmodified SqliteStorage enqueue/dequeue throughput on the shared WAL durability setting."""
    ensure_upstream_on_path()
    import random

    from huey.storage import SqliteStorage

    rng = random.Random(seed)
    crashed = {i for i in range(batch_tasks) if rng.random() < crash_rate}
    inputs = [json.dumps({"id": i, "payload": f"sensor-{i}"}, separators=(",", ":")).encode() for i in range(batch_tasks)]
    with tempfile.TemporaryDirectory(prefix="huey_up_batch_") as tmp_dir:
        db_path = os.path.join(tmp_dir, "upstream_batch.db")
        storage = SqliteStorage(
            name="pi-batch", filename=db_path, journal_mode="wal", fsync=True, timeout=busy_timeout_ms / 1000,
        )
        try:
            _ = storage.conn  # Open the worker connection outside the timed interval.
            t0 = time.perf_counter()
            for payload in inputs:
                storage.enqueue(payload)

            completed: list[dict[str, Any]] = []
            dequeued = 0
            for _ in inputs:
                raw = storage.dequeue()
                if raw is None:
                    break
                dequeued += 1
                result = json.loads(raw)
                if result["id"] not in crashed:
                    completed.append(result)

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return {
                "total_tasks": batch_tasks,
                "completed_count": len(completed),
                "lost_count": batch_tasks - len(completed),
                "injected_crashes": len(crashed),
                "recovery_rate_pct": round(len(completed) / max(1, batch_tasks) * 100.0, 2),
                "sqlite_commits": len(inputs) + dequeued,
                "elapsed_ms": round(elapsed_ms, 3),
                "completed_fingerprint": batch_output_fingerprint(completed),
            }
        finally:
            storage.close()
