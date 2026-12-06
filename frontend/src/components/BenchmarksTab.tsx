import { AlertTriangle, CheckCircle2, Info, RefreshCw, ShieldAlert } from "lucide-react";
import type { BenchmarksResponse } from "../types/api";
import { summarizeCiGates } from "../utils/workflowUi";
import { CopyButton } from "./CopyButton";
import { StatusBadge } from "./StatusBadge";

interface BenchmarksTabProps {
  data: BenchmarksResponse | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}

export function BenchmarksTab({ data, loading, error, onRefresh }: BenchmarksTabProps) {
  const gates = data ? summarizeCiGates(data.ci_gates) : null;
  const t1 = data?.tier1_workflow_conformance ?? null;
  const t2 = data?.tier2_pi4b_faults ?? null;
  const t3 = data?.tier3_resilience_redaction ?? null;
  const evaluated = data?.verification_status === "evaluated" && data.provenance.source_hashes_verified;
  const historical = data?.verification_status === "stale";
  const overallPass =
    evaluated && data.overall_pass && gates !== null && gates.total > 0 && gates.passed === gates.total;

  const heroTone = overallPass ? "ok" : evaluated ? "danger" : "warn";

  return (
    <div className="tabpanel-inner">
      {/* Quiet Apple View Masthead */}
      <div className="view-header">
        <div className="view-header-copy">
          <h2 className="view-title">Sealed Benchmarks</h2>
          <p className="view-subtitle">
            Cryptographically verified 3-tier external evaluation across CNCF Serverless Workflow, CWL v1.2, and Numenta NAB.
          </p>
        </div>
        <button type="button" className="btn" onClick={onRefresh} disabled={loading}>
          <RefreshCw size={14} aria-hidden="true" />
          <span>{loading ? "Refreshing..." : "Refresh"}</span>
        </button>
      </div>

      {/* Authoritative Apple Verification Hero Sheet */}
      {data && (
        <section className={`verify-hero ${heroTone}`} aria-label="Benchmark provenance verification">
          <div className="verify-hero-left">
            <span className={`verify-hero-icon ${heroTone}`} aria-hidden="true">
              {overallPass ? (
                <CheckCircle2 size={22} />
              ) : evaluated ? (
                <ShieldAlert size={22} />
              ) : (
                <AlertTriangle size={22} />
              )}
            </span>
            <div>
              <h3 className="verify-hero-title">
                <span>
                  {overallPass
                    ? "All Sealed CI Gates Verified"
                    : evaluated
                      ? "Benchmark Gate Verification Failed"
                      : historical
                        ? "Historical Benchmark Snapshot"
                        : "Awaiting Host Evaluation"}
                </span>
              </h3>
              <p className="verify-hero-meta">
                {gates && gates.total > 0 ? `${gates.passed}/${gates.total} gates` : "0 gates"}
                {" · "}
                {t1 ? `${t1.unexpected_errors ?? 0} unexpected errors` : "no suite metrics"}
                {t3 ? ` · ${t3.dos_checks_blocked}/${t3.dos_checks_total} DoS blocked` : ""}
                {" · "}
                {data.provenance.source_hashes_verified
                  ? `${data.provenance.drifted_files.length} drifted files`
                  : `${data.provenance.drifted_files.length} drifted (stale provenance)`}
                {" · "}
                {data.provenance.sealed_dataset_count} external files
              </p>
            </div>
          </div>
          <StatusBadge
            label={
              overallPass
                ? "OVERALL PASS"
                : evaluated
                  ? "GATES FAILED"
                  : historical
                    ? "STALE RESULTS"
                    : "AWAITING EVALUATION"
            }
            tone={heroTone}
          />
        </section>
      )}

      {error && (
        <div className="inline-banner" role="alert">
          <span>{error}</span>
          <button type="button" className="btn" onClick={onRefresh}>
            Retry
          </button>
        </div>
      )}

      {historical && (
        <p className="inline-banner warn">
          Historical benchmark run. Current-source acceptance requires a sealed rerun.
        </p>
      )}

      {/* 4 Apple Telemetry KPI Tiles */}
      <section className="kpi-grid" aria-label="Sealed external benchmark summary">
        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Tier 1A External Specs</span>
            {t1 && <StatusBadge label={`${t1.serverlessworkflow_total + t1.cwl_total} specs`} tone="neutral" />}
          </div>
          <div className="kpi-value">{t1 ? `${t1.guard_supported_pct.toFixed(1)}%` : "--"}</div>
          <div className="kpi-foot">
            {t1
              ? `Upstream ${t1.upstream_supported_pct.toFixed(1)}% · p95 ${t1.guard_p95_ms} ms`
              : "CNCF SW + CWL v1.2"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Tier 1B Numenta NAB</span>
            {t1 && (
              <StatusBadge
                label={`${t1.nab_guard_oom_breaches ?? 0} OOM`}
                tone={!evaluated ? "neutral" : (t1.nab_guard_oom_breaches ?? 0) === 0 ? "ok" : "danger"}
              />
            )}
          </div>
          <div className="kpi-value info">
            {t1 && t1.nab_fallback_skipped_pct !== undefined
              ? `${t1.nab_fallback_skipped_pct.toFixed(1)}% Skip`
              : "--"}
          </div>
          <div className="kpi-foot">
            {t1
              ? `${(t1.nab_total_rows_scanned ?? 0).toLocaleString()} telemetry rows (${t1.nab_windows_evaluated ?? 0} windows)`
              : "Real streaming sensor cascades"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Tier 2 Pi 4B Faults</span>
            {t2 && (
              <StatusBadge
                label={`${t2.guard_vuln_count} VULNS`}
                tone={!evaluated ? "neutral" : t2.guard_vuln_count === 0 ? "ok" : "danger"}
              />
            )}
          </div>
          <div className="kpi-value">{t2 ? `${t2.power_loss_recovery_pct.toFixed(0)}%` : "--"}</div>
          <div className="kpi-foot">
            {t2
              ? `Upstream ${t2.upstream_vuln_count} vulns → Guard ${t2.guard_vuln_count} (${t2.cases.length} cases)`
              : "Power-loss, 4 GB OOM, 80°C, Pickle"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Tier 3 WAL &amp; Redact</span>
            {t3 && (
              <StatusBadge
                label={`${t3.redaction_benign_fpr_pct.toFixed(0)}% FPR`}
                tone={!evaluated ? "neutral" : t3.redaction_benign_fpr_pct === 0 ? "ok" : "danger"}
              />
            )}
          </div>
          <div className="kpi-value">{t3 ? `${t3.wal_commit_reduction_pct.toFixed(1)}%` : "--"}</div>
          <div className="kpi-foot">
            {t3
              ? `WAL recovery ${t3.wal_crash_recovery_pct.toFixed(0)}% · Recall ${t3.redaction_secret_recall_pct.toFixed(0)}% · ${t3.redaction_secret_cases} secrets and ${t3.redaction_benign_decoys} benign samples`
              : "SD-card wear & 15-class redaction"}
          </div>
        </div>
      </section>

      {/* Apple System Settings 2-Column CI Gates Checklist */}
      {gates && gates.entries.length > 0 && (
        <section className="card" aria-label="Backend CI gates">
          <div className="card-header">
            <h3 className="card-title">{evaluated ? "Backend CI Gates" : "Historical CI Gates"}</h3>
            <span className="card-subtitle mono">
              {data?.provenance.sealed_dataset_count ?? 0} sealed external files · commit{" "}
              {data?.provenance.upstream_commit.slice(0, 8)}
            </span>
          </div>
          <div className="gate-grid">
            {gates.entries.map(([gateName, passed]) => {
              const gateTone = !evaluated ? "neutral" : passed ? "ok" : "danger";
              const GateIcon = gateTone === "ok" ? CheckCircle2 : gateTone === "danger" ? ShieldAlert : Info;
              return (
                <div key={gateName} className="gate-row">
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 9, minWidth: 0 }}>
                    <GateIcon
                      size={15}
                      color={
                        gateTone === "ok"
                          ? "var(--ok)"
                          : gateTone === "danger"
                            ? "var(--danger-headline)"
                            : "var(--text-muted)"
                      }
                      style={{ flex: "none" }}
                      aria-hidden="true"
                    />
                    <span className="gate-name">{`${gateName} · ${passed ? "PASS" : "FAIL"}`}</span>
                  </span>
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* Tier 1 Suite Breakdown Table */}
      <section className="card">
        <div className="card-header">
          <h3 id="bench-suites-heading" className="card-title">
            Tier 1 External Sealed Suites (Apache-2.0 &amp; MIT)
          </h3>
          <span className="card-subtitle">{data?.generated_at ? `Evaluated ${data.generated_at}` : ""}</span>
        </div>
        <div tabIndex={0} role="region" aria-labelledby="bench-suites-heading" className="table-wrapper">
          <table className="data-table">
            <thead>
              <tr>
                <th>Suite</th>
                <th>License</th>
                <th>Total</th>
                <th>Upstream Passed</th>
                <th>Guard Passed</th>
                <th>Errors</th>
                <th>Notes</th>
              </tr>
            </thead>
            <tbody>
              {(t1?.suites ?? []).map((s, idx) => (
                <tr key={`suite-row-${idx}-${s.suite}`}>
                  <th scope="row" className="mono">
                    {s.suite}
                  </th>
                  <td>{s.license ?? "OSS"}</td>
                  <td>{s.total}</td>
                  <td>
                    {s.upstream_passed}/{s.total} ({s.upstream_pass_rate_pct.toFixed(1)}%)
                  </td>
                  <td>
                    {s.guard_passed}/{s.total} ({s.guard_pass_rate_pct.toFixed(1)}%)
                  </td>
                  <td>{(s.upstream_unexpected_errors ?? 0) + (s.guard_unexpected_errors ?? 0)}</td>
                  <td>{s.detail ?? "Topological DAG + WAL"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Collapsible Raw Provenance JSON */}
      <details className="drawer">
        <summary>Raw Benchmark &amp; Cryptographic Provenance JSON</summary>
        <div className="drawer-body">
          <div className="action-bar" style={{ marginBottom: 12 }}>
            <span className="card-subtitle mono">
              metrics_sha256: {data?.provenance.metrics_sha256 ?? "pending"}
            </span>
            <CopyButton text={data ? JSON.stringify(data, null, 2) : ""} label="Copy JSON" />
          </div>
          <pre className="code-block">{data ? JSON.stringify(data, null, 2) : "No benchmark data loaded."}</pre>
        </div>
      </details>
    </div>
  );
}
