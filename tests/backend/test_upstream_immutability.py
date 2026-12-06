"""Verify unmodified coleifer/huey baseline immutability, sample parity, and authentic upstream failure probes."""

from __future__ import annotations

from huey_pi_workflow.config import get_bundled_samples_dir, get_repo_root, get_upstream_baseline_dir
from huey_pi_workflow.upstream_bridge import (
    probe_upstream_pickle_serializer,
    probe_upstream_sqlite_power_loss,
    verify_upstream_provenance,
)


def test_upstream_baseline_70_files_byte_exact() -> None:
    prov = verify_upstream_provenance()
    assert prov.provenance_verified is True, f"Mismatched files: {prov.mismatched_files}"
    assert prov.vendored_file_count == 70
    assert prov.commit == "7ea73730b9b6d413effdd67880970eb3e674974c"
    assert prov.license == "MIT"


def test_upstream_baseline_has_zero_pycache_or_pyc() -> None:
    base = get_upstream_baseline_dir()
    stray = [p for p in base.rglob("*") if p.name == "__pycache__" or p.suffix == ".pyc"]
    assert stray == []


def test_bundled_samples_match_datasets_sample_byte_for_byte() -> None:
    bundled = get_bundled_samples_dir()
    external = get_repo_root() / "datasets" / "sample"
    assert bundled.exists() and external.exists()
    b_files = sorted(p.name for p in bundled.iterdir() if p.is_file())
    e_files = sorted(p.name for p in external.iterdir() if p.is_file())
    assert b_files == e_files
    assert len(b_files) == 10
    for name in b_files:
        assert (bundled / name).read_bytes() == (external / name).read_bytes()


def test_unmodified_upstream_sqlite_dequeue_loses_in_flight_task_on_crash() -> None:
    res = probe_upstream_sqlite_power_loss(["Ingest", "TinyVLM", "Fuse", "Actuate"], crash_at_index=2)
    assert res["lost_in_flight_task"] == "Fuse"
    assert res["recovered_tasks"] == 0
    assert res["lost_count"] == 1


def test_unmodified_upstream_pickle_serializer_invokes_reduce_sentinel() -> None:
    triggered, size_b, _ = probe_upstream_pickle_serializer(marker="pytest_inert_sentinel")
    assert triggered is True
    assert size_b > 16
