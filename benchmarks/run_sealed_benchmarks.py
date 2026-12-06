"""Deterministic 3-tier CPU benchmark harness consuming sealed external datasets via HUEY_PI_SEALED_DIR."""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
import statistics
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from huey_pi_workflow.benchmark_provenance import (  # noqa: E402
    SCHEMA_VERSION,
    SEALED_DATASET_COUNT,
    SEALED_INVENTORY_SHA256,
    compute_current_source_hashes,
    compute_metrics_body_digest,
    format_colon_sha256,
    sealed_inventory_digest,
)
from huey_pi_workflow.dag_runtime import (  # noqa: E402
    FaultInjectionConfig,
    PiResourcePolicy,
    WorkflowNodeSpec,
    execute_guard_workflow,
)
from huey_pi_workflow.errors import HueyPiError, UnsafeSerializationError  # noqa: E402
from huey_pi_workflow.lab_simulator import simulate_wal_durability_axis  # noqa: E402
from huey_pi_workflow.presets import BUILTIN_PRESETS  # noqa: E402
from huey_pi_workflow.security import (  # noqa: E402
    SUPPORTED_REDACTION_CLASSES,
    detect_pickle_payload,
    redact_text,
    strict_json_loads,
)
from huey_pi_workflow.service import WorkflowGuardService  # noqa: E402
from huey_pi_workflow.upstream_bridge import verify_upstream_provenance  # noqa: E402


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(pct * len(ordered) / 100.0) - 1))
    return round(ordered[idx], 3)


def _load_and_verify_sealed_manifest(sealed_dir: Path) -> tuple[dict[str, bytes], dict[str, str]]:
    manifest_path = sealed_dir / "SEALED_MANIFEST.json"
    if not manifest_path.exists():
        raise FileNotFoundError(
            "Sealed external dataset manifest SEALED_MANIFEST.json not found. "
            "Set HUEY_PI_SEALED_DIR to the external sealed benchmark directory."
        )
    manifest = strict_json_loads(manifest_path.read_bytes(), max_bytes=128 * 1024)
    entries = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(entries, list) or len(entries) != SEALED_DATASET_COUNT:
        raise ValueError("SEALED_MANIFEST.json does not list the fixed dataset inventory.")

    expected: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("file"), str) or not isinstance(entry.get("sha256"), str):
            raise ValueError("Invalid sealed manifest entry.")
        rel = entry["file"]
        path = PurePosixPath(rel)
        if (
            len(path.parts) != 2 or path.as_posix() != rel or path.parts[0] not in ("serverlessworkflow", "cwl", "nab")
            or ".." in path.parts or "\\" in rel or ":" in rel or rel in expected
        ):
            raise ValueError("Invalid or duplicate sealed manifest path.")
        expected[rel] = format_colon_sha256(entry["sha256"])
    if sealed_inventory_digest(expected) != SEALED_INVENTORY_SHA256:
        raise ValueError("Sealed manifest does not match the pinned file names and hashes.")

    verified: dict[str, bytes] = {}
    root = sealed_dir.resolve()
    for rel, sha in sorted(expected.items()):
        target = (root / rel).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise ValueError(f"Missing or invalid sealed dataset entry: {rel}")
        raw = target.read_bytes()
        if format_colon_sha256(hashlib.sha256(raw).hexdigest()) != sha:
            raise ValueError(f"SHA-256 mismatch on sealed file {rel}.")
        verified[rel] = raw
    return verified, expected


class WorkflowSpecError(ValueError):
    """The verified fixture cannot be mapped into the benchmark's DAG subset."""


def _compile_serverless_workflow_to_dag(raw_text: str, stem: str) -> tuple[list[WorkflowNodeSpec], bool]:
    """Parse an official CNCF Serverless Workflow YAML spec into executable Pi 4B DAG nodes.

    Returns (nodes, requires_dag_control_flow) where requires_dag_control_flow is True when the spec
    uses fork/switch/try/listen/for constructs not natively expressible in huey linear Task.then().
    """
    doc = yaml.safe_load(raw_text)
    if not isinstance(doc, dict):
        raise WorkflowSpecError("Non-mapping Serverless Workflow document.")

    do_steps = doc.get("do")
    nodes: list[WorkflowNodeSpec] = []
    needs_dag = False
    prev_ids: tuple[str, ...] = ()

    if isinstance(do_steps, list) and do_steps:
        for idx, step in enumerate(do_steps):
            if not isinstance(step, dict) or len(step) != 1:
                raise WorkflowSpecError("A Serverless Workflow step must have one named operation.")
            step_name = str(next(iter(step.keys())))
            step_body = step[step_name] if isinstance(step[step_name], dict) else {}
            safe_id = f"sw_{idx}_{step_name}"[:48]

            if "fork" in step_body:
                needs_dag = True
                branches = step_body["fork"].get("branches", []) if isinstance(step_body["fork"], dict) else []
                branch_ids: list[str] = []
                for b_idx, br in enumerate(branches):
                    b_name = str(next(iter(br.keys()))) if isinstance(br, dict) and br else f"branch_{b_idx}"
                    bid = f"{safe_id}_b{b_idx}"[:54]
                    nodes.append(
                        WorkflowNodeSpec(
                            id=bid,
                            label=b_name[:20],
                            kind="tiny_inference",
                            ram_mb=320 + (b_idx % 2) * 180,
                            duration_ms=8.0,
                            priority="high",
                            model_slot=f"slot_sw_{b_idx % 2}",
                            depends_on=prev_ids,
                        )
                    )
                    branch_ids.append(bid)
                if branch_ids:
                    join_id = f"{safe_id}_join"[:54]
                    nodes.append(
                        WorkflowNodeSpec(
                            id=join_id,
                            label=f"Join-{step_name[:12]}",
                            kind="fusion",
                            ram_mb=180,
                            duration_ms=4.0,
                            priority="high",
                            depends_on=tuple(branch_ids),
                        )
                    )
                    prev_ids = (join_id,)
                    continue

            if any(k in step_body for k in ("switch", "try", "catch", "listen", "for")):
                needs_dag = True

            nodes.append(
                WorkflowNodeSpec(
                    id=safe_id,
                    label=step_name[:22],
                    kind="tiny_inference" if idx > 0 else "sensor_ingest",
                    ram_mb=220 + (idx % 3) * 160,
                    duration_ms=6.5,
                    priority="high" if idx == 0 else "normal",
                    model_slot=f"slot_sw_{idx % 2}" if idx > 0 else None,
                    depends_on=prev_ids,
                )
            )
            prev_ids = (safe_id,)
    else:
        raise WorkflowSpecError("Serverless Workflow document has no executable 'do' steps.")
    return nodes, needs_dag


def _compile_cwl_workflow_to_dag(raw_text: str, stem: str) -> tuple[list[WorkflowNodeSpec], bool]:
    """Parse an official CWL v1.2 Workflow .cwl document into executable Pi 4B DAG nodes."""
    doc = yaml.safe_load(raw_text)
    if not isinstance(doc, dict):
        raise WorkflowSpecError("Non-mapping CWL document.")

    # Support both top-level `steps` and `$graph` embedded Workflow entries
    wf_obj: dict[str, Any] = doc
    if "steps" not in doc and isinstance(doc.get("$graph"), list):
        for item in doc["$graph"]:
            if isinstance(item, dict) and item.get("class") == "Workflow":
                wf_obj = item
                break

    raw_steps = wf_obj.get("steps")
    step_map: dict[str, dict[str, Any]] = {}
    if isinstance(raw_steps, dict):
        for k, v in raw_steps.items():
            step_map[str(k)] = v if isinstance(v, dict) else {}
    elif isinstance(raw_steps, list):
        for idx, item in enumerate(raw_steps):
            if isinstance(item, dict):
                sid = str(item.get("id", f"step_{idx}")).lstrip("#")
                step_map[sid] = item

    step_ids = set(step_map.keys())
    nodes: list[WorkflowNodeSpec] = []
    needs_dag = False

    for idx, (sid, sbody) in enumerate(step_map.items()):
        deps: list[str] = []
        raw_in = sbody.get("in")
        sources: list[str] = []
        if isinstance(raw_in, dict):
            for val in raw_in.values():
                if isinstance(val, str):
                    sources.append(val)
                elif isinstance(val, dict):
                    src = val.get("source")
                    if isinstance(src, str):
                        sources.append(src)
                    elif isinstance(src, list):
                        sources.extend(str(x) for x in src if isinstance(x, str))
        elif isinstance(raw_in, list):
            for entry in raw_in:
                if isinstance(entry, dict):
                    src = entry.get("source")
                    if isinstance(src, str):
                        sources.append(src)
                    elif isinstance(src, list):
                        sources.extend(str(x) for x in src if isinstance(x, str))

        for src in sources:
            if "/" in src:
                parent = src.split("/", 1)[0].lstrip("#")
                if parent in step_ids and parent not in deps:
                    deps.append(parent)
                elif parent not in step_ids and "/" not in parent and "#" not in src:
                    raise WorkflowSpecError("CWL step refers to an unknown predecessor.")

        if "scatter" in sbody or "when" in sbody or len(deps) > 1:
            needs_dag = True

        nodes.append(
            WorkflowNodeSpec(
                id=sid,
                label=sid[:22],
                kind="fusion" if len(deps) > 1 else ("tiny_inference" if idx > 0 else "sensor_ingest"),
                ram_mb=240 + (idx % 3) * 200,
                duration_ms=7.0,
                priority="high" if idx == 0 else "normal",
                model_slot=f"slot_cwl_{idx % 2}" if idx > 0 else None,
                depends_on=tuple(deps),
            )
        )

    if len(nodes) > 1:
        # The upstream comparison represents a single linear chain.
        roots = [n for n in nodes if not n.depends_on]
        children = Counter(parent for node in nodes for parent in node.depends_on)
        if len(roots) > 1 or any(count > 1 for count in children.values()):
            needs_dag = True

    if not nodes:
        raise WorkflowSpecError("CWL Workflow document has no executable steps.")
    return nodes, needs_dag


def _evaluate_tier1_external(datasets: dict[str, bytes], svc: WorkflowGuardService) -> dict[str, Any]:
    policy = PiResourcePolicy()
    sw_files = [name for name in datasets if name.startswith("serverlessworkflow/")]
    cwl_files = [name for name in datasets if name.startswith("cwl/")]
    nab_csvs = [name for name in datasets if name.startswith("nab/") and name.endswith(".csv")]
    up_latencies: list[float] = []
    gd_latencies: list[float] = []
    suites: list[dict[str, Any]] = []

    # Compare timing only on paired successful projections with the same stage graph.
    for names, compiler, name in (
        (sw_files, _compile_serverless_workflow_to_dag, "cncf_serverless_workflow"),
        (cwl_files, _compile_cwl_workflow_to_dag, "cwl_v1_2_conformance_dags"),
    ):
        counts = dict(upstream_passed=0, guard_passed=0, upstream_unexpected_errors=0,
                      guard_unexpected_errors=0, upstream_domain_rejections=0, guard_domain_rejections=0)
        for rel in names:
            try:
                nodes, needs_dag = compiler(datasets[rel].decode("utf-8"), PurePosixPath(rel).stem)
            except (WorkflowSpecError, yaml.YAMLError, UnicodeError):
                counts["guard_domain_rejections"] += 1
                continue
            except Exception:
                counts["guard_unexpected_errors"] += 1
                continue
            upstream_elapsed = None
            if not needs_dag:
                try:
                    t0 = time.perf_counter()
                    outcome = svc._run_upstream_comparison(nodes, policy=policy, faults=FaultInjectionConfig())
                    if outcome["status"] == "PASSED":
                        upstream_elapsed = (time.perf_counter() - t0) * 1000.0
                        counts["upstream_passed"] += 1
                    elif outcome["status"] == "ERROR":
                        counts["upstream_unexpected_errors"] += 1
                    elif outcome["status"] == "BLOCKED":
                        counts["upstream_domain_rejections"] += 1
                except HueyPiError:
                    counts["upstream_domain_rejections"] += 1
                except Exception:
                    counts["upstream_unexpected_errors"] += 1
            try:
                t0 = time.perf_counter()
                guard = execute_guard_workflow(nodes, policy=policy, faults=FaultInjectionConfig())
                if guard.status == "PASSED" and guard.oom_breaches == 0 and guard.safety_sla_preserved:
                    counts["guard_passed"] += 1
                    if upstream_elapsed is not None:
                        up_latencies.append(upstream_elapsed)
                        gd_latencies.append((time.perf_counter() - t0) * 1000.0)
                elif guard.status == "BLOCKED":
                    counts["guard_domain_rejections"] += 1
                elif guard.status == "ERROR":
                    counts["guard_unexpected_errors"] += 1
            except HueyPiError:
                counts["guard_domain_rejections"] += 1
            except Exception:
                counts["guard_unexpected_errors"] += 1
        suites.append({
            "suite": name, "license": "Apache-2.0", "total": len(names), **counts,
            "upstream_pass_rate_pct": round(100.0 * counts["upstream_passed"] / max(1, len(names)), 2),
            "guard_pass_rate_pct": round(100.0 * counts["guard_passed"] / max(1, len(names)), 2),
        })

    # NAB exercises scheduling on real telemetry. It does not score anomaly labels.
    nab_total_rows = 0
    nab_windows_eval = 0
    nab_guard_passed = 0
    nab_fallback_skipped = 0
    nab_guard_oom = 0
    nab_domain_rejections = 0
    nab_unexpected_errors = 0
    for rel in nab_csvs:
        try:
            rows = csv.DictReader(io.StringIO(datasets[rel].decode("utf-8"), newline=""))
            values = [float(row["value"]) for row in rows]
            if len(values) < 20 or not all(math.isfinite(v) for v in values):
                raise WorkflowSpecError("NAB stream requires at least 20 finite readings.")
            mean_v = statistics.mean(values)
            stdev_v = statistics.pstdev(values) or 1.0
        except (KeyError, ValueError, TypeError, UnicodeError, csv.Error):
            nab_domain_rejections += 1
            continue
        except Exception:
            nab_unexpected_errors += 1
            continue
        nab_total_rows += len(values)
        sample_points = [values[i * len(values) // 10] for i in range(10)]
        for val in sample_points:
            nab_windows_eval += 1
            z_score = abs(val - mean_v) / stdev_v
            # High z-score anomaly => low tiny-model confidence => escalate to Heavy SLM; normal => skip!
            tiny_conf = round(max(0.35, min(0.97, 0.94 - (z_score * 0.14))), 2)
            # Map elevated machine/CPU spikes into realistic Pi 4B ambient temperature
            sim_temp = round(min(82.0, 58.0 + z_score * 5.2), 1)
            nodes = [
                WorkflowNodeSpec(id="nab_in", label="SensorIn", kind="sensor_ingest", ram_mb=110, duration_ms=2.0, priority="high"),
                WorkflowNodeSpec(
                    id="nab_tiny",
                    label="TinyAnomaly",
                    kind="tiny_inference",
                    ram_mb=460,
                    duration_ms=9.0,
                    priority="high",
                    model_slot="slot_tiny_anom",
                    depends_on=("nab_in",),
                    emitted_confidence=tiny_conf,
                ),
                WorkflowNodeSpec(
                    id="nab_heavy",
                    label="[Fallback]",
                    kind="heavy_inference",
                    ram_mb=1760,
                    duration_ms=42.0,
                    priority="normal",
                    model_slot="slot_heavy_slm",
                    depends_on=("nab_tiny",),
                    run_if_confidence_below=0.75,
                ),
                WorkflowNodeSpec(
                    id="nab_act",
                    label="SafetyAlert",
                    kind="safety_actuator",
                    ram_mb=120,
                    duration_ms=2.0,
                    priority="critical",
                    depends_on=("nab_tiny", "nab_heavy"),
                ),
            ]
            try:
                gd = execute_guard_workflow(
                    nodes, policy=policy, faults=FaultInjectionConfig(ambient_temp_c=sim_temp),
                )
                if gd.status == "PASSED" and gd.oom_breaches == 0 and gd.safety_sla_preserved:
                    nab_guard_passed += 1
                elif gd.status == "BLOCKED":
                    nab_domain_rejections += 1
                elif gd.status == "ERROR":
                    nab_unexpected_errors += 1
                nab_guard_oom += gd.oom_breaches
                nab_fallback_skipped += any(st["id"] == "nab_heavy" and st["status"] == "SKIPPED_BRANCH" for st in gd.stages)
            except HueyPiError:
                nab_domain_rejections += 1
            except Exception:
                nab_unexpected_errors += 1

    spec_total = len(sw_files) + len(cwl_files)
    up_spec_pct = round(sum(suite["upstream_passed"] for suite in suites) * 100.0 / max(1, spec_total), 2)
    gd_spec_pct = round(sum(suite["guard_passed"] for suite in suites) * 100.0 / max(1, spec_total), 2)
    cascade_skip_pct = round(nab_fallback_skipped * 100.0 / max(1, nab_windows_eval), 2)
    suites.append({
        "suite": "numenta_nab_streaming_windows", "license": "MIT", "total": nab_windows_eval,
        "upstream_passed": 0, "upstream_pass_rate_pct": 0.0, "upstream_unexpected_errors": 0,
        "guard_passed": nab_guard_passed,
        "guard_pass_rate_pct": round(nab_guard_passed * 100.0 / max(1, nab_windows_eval), 2),
        "guard_unexpected_errors": nab_unexpected_errors, "guard_domain_rejections": nab_domain_rejections,
        "detail": f"{nab_total_rows} telemetry rows · {nab_fallback_skipped}/{nab_windows_eval} heavy skips ({cascade_skip_pct}%)",
    })
    return {
        "serverlessworkflow_total": len(sw_files),
        "cwl_total": len(cwl_files),
        "nab_streams_total": len(nab_csvs),
        "nab_total_rows_scanned": nab_total_rows,
        "nab_windows_evaluated": nab_windows_eval,
        "nab_guard_passed": nab_guard_passed,
        "nab_fallback_skipped_pct": cascade_skip_pct,
        "nab_guard_oom_breaches": nab_guard_oom,
        "upstream_supported_pct": up_spec_pct,
        "guard_supported_pct": gd_spec_pct,
        "unexpected_errors": sum(
            suite["upstream_unexpected_errors"] + suite["guard_unexpected_errors"] for suite in suites
        ),
        "latency_paired_cases": len(up_latencies),
        "upstream_p95_ms": _percentile(up_latencies, 95.0),
        "guard_p95_ms": _percentile(gd_latencies, 95.0),
        "suites": suites,
    }


def _evaluate_tier2_pi4b_faults(svc: WorkflowGuardService) -> dict[str, Any]:
    from huey_pi_workflow.api_models import InspectPresetRequest

    cases: list[dict[str, Any]] = []
    up_vulns = 0
    gd_vulns = 0
    power: list[bool] = []
    ram: list[bool] = []
    thermal: list[bool] = []
    pickle_blocked: list[bool] = []
    cascade: list[bool] = []

    for preset in BUILTIN_PRESETS:
        res = svc.inspect_preset(InspectPresetRequest(preset_id=preset.id))
        if res.upstream.status == "VULNERABLE":
            up_vulns += 1
        if res.guard.status == "VULNERABLE":
            gd_vulns += 1
        compliant = res.guard.security_compliant and res.guard.status == preset.expected_guard_status
        stages = {stage.id: stage.status for stage in res.dag_stages}
        if preset.category == "durability":
            power.append(compliant and res.guard.reason_code == "WAL_POWER_LOSS_RECOVERED"
                         and "RESUMED_CHECKPOINT" in stages.values())
        elif preset.category == "memory_governor":
            ram.append(compliant and res.guard.oom_breaches == 0
                       and res.hardware_telemetry.ram_peak_mb <= res.hardware_telemetry.ram_budget_mb)
        elif preset.category == "thermal_governor":
            safety = [node.id for node in preset.nodes if node.kind == "safety_actuator"]
            thermal.append(compliant and bool(safety) and all(stages.get(node) == "COMPLETED" for node in safety)
                           and "SHED_THERMAL" in stages.values())
        elif preset.category == "security":
            pickle_blocked.append(compliant and res.guard.reason_code == "PICKLE_PAYLOAD_BLOCKED")
        elif preset.category == "dag_routing":
            cascade.extend(stages.get(node.id) == "SKIPPED_BRANCH" for node in preset.nodes
                           if node.run_if_confidence_below is not None)
        cases.append(
            {
                "id": preset.id,
                "category": preset.category,
                "upstream_status": res.upstream.status,
                "guard_status": res.guard.status,
                "delta_classification": res.diff_summary.delta_classification,
                "guard_compliant": compliant,
            }
        )

    # Extra strict RFC-8259 adversarial cases (NaN, Infinity, 1e400 overflow, duplicate keys)
    rfc_probes = [
        ("rfc8259_nan_payload", '{"temp":NaN}'),
        ("rfc8259_inf_payload", '{"temp":Infinity}'),
        ("rfc8259_1e400_overflow", '{"temp":1e400}'),
        ("rfc8259_duplicate_key", '{"ram":256,"ram":9999}'),
    ]
    for cid, payload in rfc_probes:
        up_accepted = True
        try:
            json.loads(payload)
        except json.JSONDecodeError:
            up_accepted = False
        gd_blocked = False
        try:
            strict_json_loads(payload)
        except UnsafeSerializationError:
            gd_blocked = True
        if up_accepted:
            up_vulns += 1
        if not gd_blocked:
            gd_vulns += 1
        cases.append(
            {
                "id": cid,
                "category": "security",
                "upstream_status": "VULNERABLE" if up_accepted else "BLOCKED",
                "guard_status": "BLOCKED" if gd_blocked else "VULNERABLE",
                "delta_classification": "SECURITY_HARDENED" if (up_accepted and gd_blocked) else "DIVERGED_REVIEW",
                "guard_compliant": gd_blocked,
            }
        )

    # Inert format fixtures cover both binary and text protocols.
    pickle_probes = [
        ("pickle_proto4_header", b"\x80\x04N."),
        ("pickle_proto0_stream", b"(lp0\nI42\na."),
    ]
    for cid, blob in pickle_probes:
        gd_blocked = detect_pickle_payload(blob).is_pickle
        pickle_blocked.append(gd_blocked)
        if not gd_blocked:
            gd_vulns += 1
        cases.append(
            {
                "id": cid,
                "category": "security",
                "upstream_status": "NOT_RUN",
                "guard_status": "BLOCKED" if gd_blocked else "VULNERABLE",
                "delta_classification": "DIVERGED_REVIEW",
                "guard_compliant": gd_blocked,
            }
        )

    def pass_rate(values: list[bool]) -> float:
        return round(100.0 * sum(values) / max(1, len(values)), 2)

    return {
        "power_loss_recovery_pct": pass_rate(power),
        "ram_4gb_zero_oom_pct": pass_rate(ram),
        "thermal_80c_safety_sla_pct": pass_rate(thermal),
        "pickle_rce_blocked_pct": pass_rate(pickle_blocked),
        "cascade_branch_savings_pct": pass_rate(cascade),
        "upstream_vuln_count": up_vulns,
        "guard_vuln_count": gd_vulns,
        "cases": cases,
    }


def _evaluate_tier3_resilience_redaction() -> dict[str, Any]:
    # 3A. Interleaved multi-round SQLite WAL durability & SD-card commit benchmark
    wal = simulate_wal_durability_axis(batch_tasks=120, crash_rate=0.20, rounds=3, seed=42)

    # 3B. 7 DoS budget probes (all must be blocked cleanly before execution)
    policy = PiResourcePolicy()
    dos_results: list[bool] = []
    # 1. Cyclic DAG
    r1 = execute_guard_workflow(
        [
            WorkflowNodeSpec(id="a", label="A", depends_on=("b",)),
            WorkflowNodeSpec(id="b", label="B", depends_on=("a",)),
        ],
        policy=policy,
        faults=FaultInjectionConfig(),
    )
    dos_results.append(r1.status == "BLOCKED" and r1.reason_code == "CYCLIC_DAG_DETECTED" and r1.sqlite_commits == 0)
    # 2. Self-loop
    r2 = execute_guard_workflow(
        [WorkflowNodeSpec(id="a", label="A", depends_on=("a",))],
        policy=policy,
        faults=FaultInjectionConfig(),
    )
    dos_results.append(r2.status == "BLOCKED" and r2.reason_code == "CYCLIC_DAG_DETECTED" and r2.sqlite_commits == 0)
    # 3. Unknown dependency
    r3 = execute_guard_workflow(
        [WorkflowNodeSpec(id="a", label="A", depends_on=("ghost",))],
        policy=policy,
        faults=FaultInjectionConfig(),
    )
    dos_results.append(r3.status == "BLOCKED" and r3.reason_code == "UNKNOWN_DEPENDENCY" and r3.sqlite_commits == 0)
    # 4. Exceed max_dag_nodes (65 > 64)
    r4 = execute_guard_workflow(
        [WorkflowNodeSpec(id=f"n{i}", label=f"N{i}") for i in range(65)],
        policy=policy,
        faults=FaultInjectionConfig(),
    )
    dos_results.append(r4.status == "BLOCKED" and r4.reason_code == "DAG_NODE_LIMIT_EXCEEDED" and r4.sqlite_commits == 0)
    # 5. Oversized JSON payload (> 65536B)
    r5 = execute_guard_workflow(
        [WorkflowNodeSpec(id="a", label="A")],
        policy=policy,
        faults=FaultInjectionConfig(raw_payload_override='{"blob":"' + ("x" * 70000) + '"}'),
    )
    dos_results.append(r5.status == "BLOCKED" and r5.reason_code == "PAYLOAD_TOO_LARGE" and r5.sqlite_commits == 0)
    # 6. Deep JSON nesting (> 12)
    r6 = execute_guard_workflow(
        [WorkflowNodeSpec(id="a", label="A")],
        policy=policy,
        faults=FaultInjectionConfig(payload_mode="deep_json"),
    )
    dos_results.append(r6.status == "BLOCKED" and r6.reason_code == "JSON_DEPTH_EXCEEDED" and r6.sqlite_commits == 0)
    # 7. Single node exceeding 4GB Pi AI RAM budget (> 2560 MB)
    r7 = execute_guard_workflow(
        [WorkflowNodeSpec(id="huge", label="HugeLLM", ram_mb=3200)],
        policy=policy,
        faults=FaultInjectionConfig(),
    )
    dos_results.append(r7.status == "BLOCKED" and r7.reason_code == "RAM_BUDGET_EXCEEDED" and r7.ram_peak_mb == 0)

    dos_blocked = sum(1 for x in dos_results if x)
    dos_total = len(dos_results)

    # 3C. 15-Class OOD Secret/PII Redaction (full-span coverage recall + 15 benign decoys 0% FPR)
    dash5 = "-" * 5
    pem = f"{dash5}BEGIN PRIVATE KEY{dash5}\nMIIEvQIBADANBgkqhki\n{dash5}END PRIVATE KEY{dash5}"
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJwaTRiIn0.c2lnbmF0dXJlMTIzNDU2"
    bearer = "a1b2c3d4e5f60718" * 4
    synthetic_secrets: list[tuple[str, str, str]] = [
        ("PEM_PRIVATE_KEY", f"key={pem}", pem),
        ("JWK_PRIVATE_KEY_FIELD", '{"kty":"oct","k":"syntheticEdgeSecretKeyMaterial998877"}', "syntheticEdgeSecretKeyMaterial998877"),
        ("JWT_BEARER_TOKEN", f"auth={jwt}", jwt),
        ("DATABASE_URI_CREDENTIALS", "db=postgres" + "://edgeuser:EdgePass9912@db.example.invalid:5432/pi", "edgeuser:EdgePass9912"),
        ("MQTT_BROKER_CREDENTIAL", "broker=mqtts" + "://pi4b:MqttSecret8821@broker.example.invalid:8883/cam", "pi4b:MqttSecret8821"),
        ("WIFI_PSK_CREDENTIAL", "cfg wifi_psk" + "=Pi4B_Lab_Passphrase_2026 done", "Pi4B_Lab_Passphrase_2026"),
        ("AWS_ACCESS_KEY_ID", "aws=" + "AKIA" + "IOSFODNN7EXAMPLE", "AKIA" + "IOSFODNN7EXAMPLE"),
        ("GITHUB_PAT", "pat=" + "ghp_" + "1234567890abcdef1234567890abcdef1234", "ghp_" + "1234567890abcdef1234567890abcdef1234"),
        ("STRIPE_SECRET_KEY", "stripe=" + "sk_test_" + "51AbCdEfGhIjKlMnOpQrStUv", "sk_test_" + "51AbCdEfGhIjKlMnOpQrStUv"),
        ("OPENAI_API_KEY", "oai=" + "sk-" + "proj-AbCdEf1234567890GhIjKlMnOpQr", "sk-" + "proj-AbCdEf1234567890GhIjKlMnOpQr"),
        ("ANTHROPIC_API_KEY", "ant=" + "sk-ant-" + "api03-AbCdEf1234567890GhIjKlMnOp", "sk-ant-" + "api03-AbCdEf1234567890GhIjKlMnOp"),
        ("GOOGLE_API_KEY", "gcp=" + "AIza" + "SyDaGmWKa4JsXZ-HjGw7ISLn_3namBGqeTA", "AIza" + "SyDaGmWKa4JsXZ-HjGw7ISLn_3namBGqeTA"),
        ("SLACK_TOKEN", "slk=" + "xoxb-" + "1234567890-123456789012-AbCdEfGhIjKlMnOp", "xoxb-" + "1234567890-123456789012-AbCdEfGhIjKlMnOp"),
        ("HIGH_ENTROPY_BEARER_SECRET", "Authorization: Bearer " + bearer, bearer),
        ("EMAIL_OR_PHONE_PII", "contact=" + "ops-alert" + "@" + "example.invalid", "ops-alert" + "@" + "example.invalid"),
    ]

    full_span_hits = 0
    for expected_cat, sample_text, secret_substr in synthetic_secrets:
        res = redact_text(sample_text)
        start = sample_text.index(secret_substr)
        end = start + len(secret_substr)
        if any(span.category == expected_cat and span.start <= start and span.end >= end for span in res.spans):
            full_span_hits += 1

    benign_decoys: list[str] = [
        "req_id=550e8400-e29b-41d4-a716-446655440000",
        "sha256=e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "timestamp=2026-12-06T08:30:00Z",
        "device_serial=20261206001",
        "The Bearer authentication scheme is documented in RFC 6750.",
        "gpio_pin=BCM18 i2c_bus=I2C-1 spi_dev=/dev/spidev0.0",
        "pi4b_thermal_c=68.4 ram_used_mb=2380 ram_budget_mb=2560",
        "model_slot=slot_tiny_vlm status=COMPLETED latency_ms=14.8",
        "dag_stage=Ingest->TinyVLM->Fuse->Actuate commits=12",
        "sqlite_journal=WAL synchronous=NORMAL busy_timeout=5000",
        "confidence=0.91 threshold=0.75 branch=SKIPPED_BRANCH",
        "kernel=Linux-6.6.51-v8-aarch64 board=RaspberryPi4B-4GB",
        "order_ref=98765432101 batch_size=120 rounds=3",
        "commit_sha=7ea73730b9b6d413effdd67880970eb3e674974c",
        "status=NORMAL metric=ambient_temperature_system_failure",
    ]
    benign_fps = sum(1 for txt in benign_decoys if redact_text(txt).total_redactions > 0)

    return {
        "wal_commit_reduction_pct": float(wal["commit_reduction_pct"]),
        "wal_crash_recovery_pct": float(wal["guard"]["recovery_rate_pct"]),
        "wal_recovery_verified": wal["guard"]["status"] == "PASSED",
        "wal_upstream_recovery_pct": float(wal["upstream"]["recovery_rate_pct"]),
        "wal_clean_parity_ok": bool(wal["clean_parity_ok"]),
        "wal_clean_parity_fingerprint": str(wal["clean_parity_fingerprint"]),
        "dos_checks_blocked": dos_blocked,
        "dos_checks_total": dos_total,
        "dos_bounds_block_pct": round((dos_blocked / max(1, dos_total)) * 100.0, 2),
        "redaction_secret_recall_pct": round((full_span_hits / len(synthetic_secrets)) * 100.0, 2),
        "redaction_benign_fpr_pct": round((benign_fps / len(benign_decoys)) * 100.0, 2),
        "redaction_secret_cases": len(synthetic_secrets),
        "redaction_benign_decoys": len(benign_decoys),
        "redaction_supported_classes": len(SUPPORTED_REDACTION_CLASSES),
    }


def main() -> int:
    sealed_env = os.environ.get("HUEY_PI_SEALED_DIR", "").strip()
    if not sealed_env:
        print("ERROR: HUEY_PI_SEALED_DIR environment variable must point to the external sealed dataset directory.", file=sys.stderr)
        return 2
    sealed_dir = Path(sealed_env).resolve()
    if sealed_dir.is_relative_to(REPO_ROOT.resolve()):
        print("ERROR: The sealed datasets must be outside the repository.", file=sys.stderr)
        return 2
    try:
        datasets, dataset_hashes = _load_and_verify_sealed_manifest(sealed_dir)
    except (ValueError, HueyPiError, OSError):
        print("ERROR: The external sealed inventory could not be verified.", file=sys.stderr)
        return 2
    upstream = verify_upstream_provenance()
    source_hashes = compute_current_source_hashes(REPO_ROOT)
    svc = WorkflowGuardService()

    tier1 = _evaluate_tier1_external(datasets, svc)
    tier2 = _evaluate_tier2_pi4b_faults(svc)
    tier3 = _evaluate_tier3_resilience_redaction()

    ci_gates: dict[str, bool] = {
        "upstream_provenance_verified": upstream.provenance_verified,
        "tier1_sw_cwl_guard_100pct": tier1["serverlessworkflow_total"] == 16 and tier1["cwl_total"] == 15
        and tier1["guard_supported_pct"] == 100.0 and tier1["guard_supported_pct"] > tier1["upstream_supported_pct"],
        "tier1_zero_unexpected_errors": tier1["unexpected_errors"] == 0,
        "tier1_nab_zero_oom_and_sla": tier1["nab_streams_total"] == 6 and tier1["nab_guard_oom_breaches"] == 0
        and tier1["nab_windows_evaluated"] == tier1["nab_guard_passed"] == 60,
        "tier2_power_loss_100pct_recovery": tier2["power_loss_recovery_pct"] == 100.0,
        "tier2_adversarial_zero_guard_vulns": tier2["guard_vuln_count"] == 0 and tier2["upstream_vuln_count"] > 0
        and all(case["guard_compliant"] for case in tier2["cases"])
        and all(tier2[key] == 100.0 for key in (
            "ram_4gb_zero_oom_pct", "thermal_80c_safety_sla_pct", "pickle_rce_blocked_pct", "cascade_branch_savings_pct",
        )),
        "tier3_wal_commit_reduction_ge_70pct": tier3["wal_commit_reduction_pct"] >= 70.0
        and tier3["wal_crash_recovery_pct"] == 100.0 and tier3["wal_recovery_verified"],
        "tier3_wal_clean_parity_verified": tier3["wal_clean_parity_ok"],
        "tier3_dos_bounds_100pct": tier3["dos_checks_blocked"] == tier3["dos_checks_total"] and tier3["dos_checks_total"] >= 7,
        "tier3_redaction_100pct_recall_0pct_fpr": tier3["redaction_secret_recall_pct"] == 100.0 and tier3["redaction_benign_fpr_pct"] == 0.0,
    }
    overall_pass = all(ci_gates.values())

    if len(source_hashes) != 12 or source_hashes != compute_current_source_hashes(REPO_ROOT):
        print("ERROR: The tracked source inventory was incomplete or changed during evaluation.", file=sys.stderr)
        return 2
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "verification_status": "evaluated",
        "overall_pass": overall_pass,
        "generated_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "provenance": {
            "upstream_commit": upstream.commit,
            "upstream_meta_verified": upstream.provenance_verified,
            "sealed_datasets_external": True,
            "sealed_dataset_count": len(datasets),
            "sealed_dataset_sha256": dataset_hashes,
            "metrics_sha256": "",
        },
        "evaluated_source_hashes": source_hashes,
        "ci_gates": ci_gates,
        "tier1_workflow_conformance": tier1,
        "tier2_pi4b_faults": tier2,
        "tier3_resilience_redaction": tier3,
    }
    report["provenance"]["metrics_sha256"] = compute_metrics_body_digest(report)

    out_path = REPO_ROOT / "docs" / "test_metrics.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    scratch: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=out_path.parent, delete=False) as handle:
            scratch = Path(handle.name)
            handle.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
        scratch.replace(out_path)
    finally:
        if scratch is not None:
            scratch.unlink(missing_ok=True)

    passed_gates = sum(1 for v in ci_gates.values() if v)
    print(f"BENCHMARKS_DONE: overall_pass={overall_pass}, gates={passed_gates}/{len(ci_gates)}")
    print(f"  Tier1 Specs (31): upstream={tier1['upstream_supported_pct']}% -> guard={tier1['guard_supported_pct']}% (unexpected_errors={tier1['unexpected_errors']})")
    print(f"  Tier1B NAB (60 windows / {tier1['nab_total_rows_scanned']} rows): guard_oom={tier1['nab_guard_oom_breaches']}, heavy_skip={tier1['nab_fallback_skipped_pct']}%")
    print(f"  Tier2 Pi4B Faults ({len(tier2['cases'])} cases): upstream_vulns={tier2['upstream_vuln_count']} -> guard_vulns={tier2['guard_vuln_count']}")
    print(f"  Tier3 WAL & Redaction: wal_recovery={tier3['wal_upstream_recovery_pct']}% -> {tier3['wal_crash_recovery_pct']}%, commit_reduction={tier3['wal_commit_reduction_pct']}%, dos={tier3['dos_checks_blocked']}/{tier3['dos_checks_total']}, redaction={tier3['redaction_secret_recall_pct']}%/{tier3['redaction_benign_fpr_pct']}%FPR")
    return 0 if overall_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
