import copy
import hashlib
import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from huey_pi_workflow.benchmark_provenance import (
    REQUIRED_CI_GATES,
    SCHEMA_VERSION,
    TRACKED_SOURCE_FILES,
    compute_current_source_hashes,
    compute_metrics_body_digest,
    format_colon_sha256,
    load_verified_benchmarks,
    sealed_inventory_digest,
)
from huey_pi_workflow.config import get_repo_root
from huey_pi_workflow.errors import InvalidWorkflowGraphError
from huey_pi_workflow.service import WorkflowGuardService


@pytest.fixture
def runner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sealed_benchmark_fixture", get_repo_root() / TRACKED_SOURCE_FILES[-1])
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sealed_inventory_pins_paths_and_bytes_before_sampling(
    runner: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    rel = "cwl/input.cwl"
    payload = b"class: Workflow\nsteps: {}\n"
    digest = hashlib.sha256(payload).hexdigest()
    expected = {rel: format_colon_sha256(digest)}
    monkeypatch.setattr(runner, "SEALED_DATASET_COUNT", 1)
    monkeypatch.setattr(runner, "SEALED_INVENTORY_SHA256", sealed_inventory_digest(expected))
    directory = tmp_path / "cwl"
    directory.mkdir()
    dataset = directory / "input.cwl"
    dataset.write_bytes(payload)
    (directory / "unlisted.cwl").write_bytes(b"extra fixture")
    manifest = tmp_path / "SEALED_MANIFEST.json"

    def write_manifest(name: str, sha: str) -> None:
        manifest.write_text(json.dumps({"files": [{"file": name, "sha256": sha}]}), encoding="utf-8")

    write_manifest(rel, digest)
    assert runner._load_and_verify_sealed_manifest(tmp_path) == ({rel: payload}, expected)
    dataset.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        runner._load_and_verify_sealed_manifest(tmp_path)
    write_manifest(rel, hashlib.sha256(b"changed").hexdigest())
    with pytest.raises(ValueError, match="pinned"):
        runner._load_and_verify_sealed_manifest(tmp_path)
    write_manifest("cwl/../input.cwl", digest)
    with pytest.raises(ValueError, match="manifest path"):
        runner._load_and_verify_sealed_manifest(tmp_path)


def test_suite_counts_domain_and_unexpected_errors_without_skipping_the_other_engine(
    runner: ModuleType, monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = {
        "serverlessworkflow/linear.yaml": b"do:\n  - first:\n      set: {a: 1}",
        "cwl/empty.cwl": b"class: Workflow\nsteps: {}\n",
        "cwl/self.cwl": b"\n".join((b"steps:", b"  a:", b"    in:", b"      x: a/out", b"")),
    }
    svc = WorkflowGuardService()

    def failed_baseline(*args: object, **kwargs: object) -> dict[str, Any]:
        raise RuntimeError("fixture")

    monkeypatch.setattr(svc, "_run_upstream_comparison", failed_baseline)
    result = runner._evaluate_tier1_external(data, svc)
    assert result["unexpected_errors"] == 2
    assert result["latency_paired_cases"] == 0
    sw, cwl, _ = result["suites"]
    assert sw["upstream_unexpected_errors"] == 1 and sw["guard_passed"] == 1
    assert cwl["guard_domain_rejections"] == 2 and cwl["upstream_unexpected_errors"] == 1
    assert cwl["guard_passed"] == 0

    def domain_rejection(*args: object, **kwargs: object) -> dict[str, Any]:
        raise InvalidWorkflowGraphError("fixture")

    monkeypatch.setattr(svc, "_run_upstream_comparison", domain_rejection)
    result = runner._evaluate_tier1_external(data, svc)
    assert result["unexpected_errors"] == 0
    assert result["suites"][0]["upstream_domain_rejections"] == 1


@pytest.fixture
def fixture_report(tmp_path: Path) -> dict[str, Any]:
    original = get_repo_root() / "docs" / "test_metrics.json"
    report: dict[str, Any] = json.loads(original.read_text(encoding="utf-8"))
    for rel in TRACKED_SOURCE_FILES:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("local provenance fixture\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    report["evaluated_source_hashes"] = compute_current_source_hashes(tmp_path)
    report["schema_version"] = SCHEMA_VERSION
    report["verification_status"] = "evaluated"
    report["overall_pass"] = True
    report["ci_gates"] = dict.fromkeys(sorted(REQUIRED_CI_GATES), True)
    return report


def _save_report(repo: Path, report: dict[str, Any], *, seal: bool = True) -> None:
    if seal:
        report["provenance"]["metrics_sha256"] = compute_metrics_body_digest(report)
    (repo / "docs" / "test_metrics.json").write_text(json.dumps(report), encoding="utf-8")


def test_current_failed_or_stale_metrics_never_become_green(tmp_path: Path, fixture_report: dict[str, Any]) -> None:
    _save_report(tmp_path, fixture_report)
    assert load_verified_benchmarks(tmp_path)["overall_pass"] is True
    name = "tier1_zero_unexpected_errors"
    fixture_report["ci_gates"][name] = False
    fixture_report["overall_pass"] = False
    _save_report(tmp_path, fixture_report)
    failed = load_verified_benchmarks(tmp_path)
    assert failed["verification_status"] == "evaluated" and failed["overall_pass"] is False
    assert failed["ci_gates"] == fixture_report["ci_gates"]
    (tmp_path / TRACKED_SOURCE_FILES[0]).write_text("changed", encoding="utf-8")
    stale = load_verified_benchmarks(tmp_path)
    assert stale["verification_status"] == "stale" and stale["overall_pass"] is False
    assert TRACKED_SOURCE_FILES[0] in stale["provenance"]["drifted_files"]
    fixture_report["ci_gates"][name] = "false"
    _save_report(tmp_path, fixture_report)
    invalid = load_verified_benchmarks(tmp_path)
    assert invalid["overall_pass"] is False and invalid["ci_gates"] == {}


def test_digest_covers_status_gates_overall_commit_and_all_source_hashes(
    tmp_path: Path, fixture_report: dict[str, Any],
) -> None:
    _save_report(tmp_path, fixture_report)
    prior = fixture_report["provenance"]["metrics_sha256"]
    for parent, key, value in [
        (None, "verification_status", "pending"),
        (None, "overall_pass", False),
        ("provenance", "upstream_commit", "different"),
        ("ci_gates", "tier1_zero_unexpected_errors", False),
        *(("evaluated_source_hashes", rel, "different") for rel in TRACKED_SOURCE_FILES),
    ]:
        modified = copy.deepcopy(fixture_report)
        (modified if parent is None else modified[parent])[key] = value
        assert compute_metrics_body_digest(modified) != prior
        _save_report(tmp_path, modified, seal=False)
        loaded = load_verified_benchmarks(tmp_path)
        assert loaded["overall_pass"] is False
        assert "metrics_sha256 (digest mismatch)" in loaded["provenance"]["drifted_files"]


def test_malformed_historical_metrics_fall_back_to_no_verdict(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    path = tmp_path / "docs" / "test_metrics.json"
    path.write_text('{"overall_pass":true,"overall_pass":false}', encoding="utf-8")
    result = load_verified_benchmarks(tmp_path)
    assert result["verification_status"] == "stale"
    assert result["overall_pass"] is False
