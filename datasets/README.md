# Datasets & External Blind Benchmark Provenance

This repository separates **small offline smoke samples** (`datasets/sample/`, `< 50 KB`, synthetic non-sensitive fixtures) from **sealed external blind evaluation datasets** (stored strictly outside the repository and supplied at benchmark runtime via `HUEY_PI_SEALED_DIR`).

---

## Sealed External Blind Evaluation Datasets (Outside Repo)

All 38 external files (1,799,439 bytes) are downloaded verbatim from official open-source repositories under permissive licenses, SHA-256 verified at every benchmark run, and never committed into this repository:

| Suite | Official Source Repository | Pinned Commit | License | Files | Purpose in 3-Tier Evaluation |
| :--- | :--- | :--- | :--- | ---: | :--- |
| **CNCF Serverless Workflow Specs** | https://github.com/serverlessworkflow/specification | `65df6bbc0ce656ab843fa7146f9705ac81f28016` | **Apache-2.0** | 16 | Tier 1A real workflow compilation & execution (`fork`, `switch`, `try-catch-retry`, `for`, `listen`, `accumulate-room-readings`) |
| **CWL v1.2 Conformance DAGs** | https://github.com/common-workflow-language/cwl-v1.2 | `8310c7c8805d6009695afa8456e1a79ed1ae4415` | **Apache-2.0** | 15 | Tier 1A multi-step fan-out/scatter/dependency DAG compilation & topological execution parity |
| **Numenta Anomaly Benchmark (NAB)** | https://github.com/numenta/NAB | `ea702d75cc2258d9d7dd35ca8e5e2539d71f3140` | **MIT** | 7 | Tier 1B real streaming machine/ambient temperature, CPU, latency & traffic telemetry CSVs + ground-truth labels driving bursty Raspberry Pi 4B edge AI cascade & thermal workflows |

### Reproducing Sealed External Benchmarks

1. Place the pinned files under an external directory (e.g., `../_sealed_benchmarks/huey-pi-ai-workflow/` with subdirectories `serverlessworkflow/`, `cwl/`, `nab/`, and `SEALED_MANIFEST.json`).
2. Run the deterministic 3-tier CPU benchmark harness:

```powershell
$env:HUEY_PI_SEALED_DIR = "<path-to-external-sealed-dir>"
$env:PYTHONDONTWRITEBYTECODE = "1"
.\.venv\Scripts\python.exe -B benchmarks\run_sealed_benchmarks.py
```

3. Verify `docs/test_metrics.json` reports `"verification_status": "evaluated"`, `"overall_pass": true`, all CI gates `true`, and `"drifted_files": []`.

---

## Smoke Samples (`datasets/sample/`)

`datasets/sample/` (mirrored verbatim in `backend/huey_pi_workflow/bundled_samples/` for standalone wheel/sdist installs) contains 8 small synthetic Raspberry Pi 4B workflow presets and 1 synthetic edge log sample strictly separated from the external blind datasets.
