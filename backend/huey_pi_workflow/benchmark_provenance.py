"""Cryptographic provenance verification for docs/test_metrics.json (source hashes, upstream commit, datasets, gates)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .api_models import BenchmarksResponse
from .config import get_repo_root
from .errors import HueyPiError
from .security import strict_json_loads
from .upstream_bridge import PINNED_COMMIT, UpstreamProvenance, verify_upstream_provenance

TRACKED_SOURCE_FILES: tuple[str, ...] = (
    "backend/huey_pi_workflow/config.py",
    "backend/huey_pi_workflow/errors.py",
    "backend/huey_pi_workflow/security.py",
    "backend/huey_pi_workflow/upstream_bridge.py",
    "backend/huey_pi_workflow/dag_runtime.py",
    "backend/huey_pi_workflow/presets.py",
    "backend/huey_pi_workflow/lab_simulator.py",
    "backend/huey_pi_workflow/benchmark_provenance.py",
    "backend/huey_pi_workflow/api_models.py",
    "backend/huey_pi_workflow/service.py",
    "backend/huey_pi_workflow/api.py",
    "benchmarks/run_sealed_benchmarks.py",
)


def format_colon_sha256(hex_digest: str) -> str:
    """Lossless 8-hex colon-grouped SHA-256 format (preserves all 256 bits cleanly for hygiene scans)."""
    clean = hex_digest.replace(":", "").strip().lower()
    if len(clean) != 64:
        return clean
    return ":".join(clean[i : i + 8] for i in range(0, 64, 8))


def sha256_file_grouped(path: Path) -> str:
    return format_colon_sha256(hashlib.sha256(path.read_bytes()).hexdigest())


def compute_current_source_hashes(repo_root: Path | None = None) -> dict[str, str]:
    root = repo_root or get_repo_root()
    out: dict[str, str] = {}
    for rel in TRACKED_SOURCE_FILES:
        target = root / rel
        if target.exists():
            out[rel] = sha256_file_grouped(target)
    return out


SCHEMA_VERSION = "1.1.0"
SEALED_DATASET_COUNT = 38
SEALED_INVENTORY_SHA256 = "59bcf95cb110696a055af350a7b06344c797208e7ff9ee7d6b49d1b52632315c"
REQUIRED_CI_GATES = frozenset({
    "upstream_provenance_verified",
    "tier1_sw_cwl_guard_100pct",
    "tier1_zero_unexpected_errors",
    "tier1_nab_zero_oom_and_sla",
    "tier2_power_loss_100pct_recovery",
    "tier2_adversarial_zero_guard_vulns",
    "tier3_wal_commit_reduction_ge_70pct",
    "tier3_wal_clean_parity_verified",
    "tier3_dos_bounds_100pct",
    "tier3_redaction_100pct_recall_0pct_fpr",
})
_GROUPED_SHA = re.compile(r"(?:[0-9a-f]{8}:){7}[0-9a-f]{8}")
_GATE_NAME = re.compile(r"[a-z][a-z0-9_]{0,119}")


def _digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def sealed_inventory_digest(hashes: dict[str, str]) -> str:
    return _digest(hashes)


def compute_metrics_body_digest(report: dict[str, Any]) -> str:
    """Hash the entire report except the digest field itself."""
    provenance = {key: value for key, value in report["provenance"].items() if key != "metrics_sha256"}
    return format_colon_sha256(_digest({**report, "provenance": provenance}))


def _unavailable(upstream: UpstreamProvenance, reason: str, *, missing: bool = False) -> dict[str, Any]:
    return {
        "status": "pending",
        "verification_status": "pending" if missing else "stale",
        "overall_pass": False,
        "generated_at": None,
        "ci_gates": {},
        "provenance": {
            "upstream_commit": upstream.commit,
            "upstream_meta_verified": upstream.provenance_verified,
            "sealed_datasets_external": True,
            "sealed_dataset_count": 0,
            "metrics_sha256": None,
            "source_hashes_verified": False,
            "drifted_files": [reason],
        },
        "tier1_workflow_conformance": None,
        "tier2_pi4b_faults": None,
        "tier3_resilience_redaction": None,
    }


def load_verified_benchmarks(repo_root: Path | None = None) -> dict[str, Any]:
    """Expose historical metrics while validating the current source, inventory, and gates."""
    root = repo_root or get_repo_root()
    upstream = verify_upstream_provenance()
    metrics_path = root / "docs" / "test_metrics.json"
    try:
        report = strict_json_loads(metrics_path.read_bytes(), max_bytes=512 * 1024, max_depth=32)
    except FileNotFoundError:
        return _unavailable(upstream, "docs/test_metrics.json (missing)", missing=True)
    except (OSError, HueyPiError):
        return _unavailable(upstream, "docs/test_metrics.json (unreadable or invalid)")
    if not isinstance(report, dict) or not isinstance(report.get("provenance"), dict):
        return _unavailable(upstream, "docs/test_metrics.json (invalid structure)")

    prov = report["provenance"]
    recorded_hashes = report.get("evaluated_source_hashes")
    current_hashes = compute_current_source_hashes(root)
    drifted = [
        rel for rel in TRACKED_SOURCE_FILES
        if not isinstance(recorded_hashes, dict) or rel not in current_hashes or recorded_hashes.get(rel) != current_hashes[rel]
    ]
    if not isinstance(recorded_hashes, dict) or set(recorded_hashes) != set(TRACKED_SOURCE_FILES):
        drifted.append("evaluated_source_hashes (invalid inventory)")
    recorded_commit = prov.get("upstream_commit")
    upstream_matches = upstream.provenance_verified and recorded_commit == upstream.commit == PINNED_COMMIT
    if not upstream_matches or prov.get("upstream_meta_verified") is not True:
        drifted.append("upstream_baseline (provenance mismatch)")

    recorded_digest = prov.get("metrics_sha256")
    if recorded_digest != compute_metrics_body_digest(report):
        drifted.append("metrics_sha256 (digest mismatch)")
    if report.get("schema_version") != SCHEMA_VERSION:
        drifted.append("schema_version (historical or unsupported)")
    datasets = prov.get("sealed_dataset_sha256")
    if (
        not isinstance(datasets, dict) or len(datasets) != SEALED_DATASET_COUNT
        or type(prov.get("sealed_dataset_count")) is not int or prov["sealed_dataset_count"] != len(datasets)
        or sealed_inventory_digest(datasets) != SEALED_INVENTORY_SHA256
        or prov.get("sealed_datasets_external") is not True
    ):
        drifted.append("sealed_dataset_sha256 (inventory mismatch)")

    raw_gates = report.get("ci_gates")
    if not isinstance(raw_gates, dict) or not all(
        _GATE_NAME.fullmatch(name) and type(passed) is bool for name, passed in raw_gates.items()
    ):
        return _unavailable(upstream, "ci_gates (invalid Boolean map)")
    if not REQUIRED_CI_GATES.issubset(raw_gates):
        drifted.append("ci_gates (required gate missing)")
    all_pass = bool(raw_gates) and all(raw_gates.values())
    if report.get("overall_pass") is not all_pass:
        drifted.append("overall_pass (inconsistent with ci_gates)")
    if report.get("verification_status") != "evaluated":
        drifted.append("verification_status (evaluation not confirmed)")

    generated_at = report.get("generated_at")
    if not isinstance(generated_at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", generated_at):
        drifted.append("generated_at (invalid format)")
        generated_at = None

    available = {
        "status": "available",
        "verification_status": "evaluated" if not drifted else "stale",
        "overall_pass": not drifted and all_pass,
        "generated_at": generated_at,
        "ci_gates": raw_gates,
        "provenance": {
            "upstream_commit": upstream.commit,
            "upstream_meta_verified": upstream_matches,
            "sealed_datasets_external": prov.get("sealed_datasets_external") is True,
            "sealed_dataset_count": len(datasets) if isinstance(datasets, dict) else 0,
            "metrics_sha256": recorded_digest if isinstance(recorded_digest, str) and _GROUPED_SHA.fullmatch(recorded_digest) else None,
            "source_hashes_verified": not drifted,
            "drifted_files": drifted,
        },
        "tier1_workflow_conformance": report.get("tier1_workflow_conformance"),
        "tier2_pi4b_faults": report.get("tier2_pi4b_faults"),
        "tier3_resilience_redaction": report.get("tier3_resilience_redaction"),
    }
    try:
        verified = BenchmarksResponse.model_validate(available, strict=True)
    except ValidationError:
        return _unavailable(upstream, "docs/test_metrics.json (invalid metrics fields)")
    if any(tier is None for tier in (
        verified.tier1_workflow_conformance, verified.tier2_pi4b_faults, verified.tier3_resilience_redaction,
    )):
        return _unavailable(upstream, "docs/test_metrics.json (missing metrics tier)")
    return verified.model_dump()
