import { Play } from "lucide-react";
import { useEffect, useEffectEvent, useState } from "react";
import { api } from "../api/client";
import { useAnimatedNumber } from "../hooks/useAnimatedNumber";
import { useLatestRequest } from "../hooks/useLatestRequest";
import type { LabSimulateResponse, MetaResponse } from "../types/api";
import { verdictTone } from "../utils/workflowUi";
import { StatusBadge } from "./StatusBadge";

interface Pi4BResourceLabTabProps {
  active: boolean;
  meta: MetaResponse | null;
}

export function Pi4BResourceLabTab({ active, meta }: Pi4BResourceLabTabProps) {
  const [workloadCount, setWorkloadCount] = useState(16);
  const [maxAiRamOverride, setMaxAiRamMb] = useState<number | null>(null);
  const maxAiRamMb = maxAiRamOverride ?? meta?.defaults.effective_ram_budget_mb ?? 2560;
  const [ambientTempC, setAmbientTempC] = useState(68);
  const [batchTasks, setBatchTasks] = useState(120);
  const [crashRate, setCrashRate] = useState(0.2);

  const [result, setResult] = useState<LabSimulateResponse | null>(null);
  const { run, loading, error } = useLatestRequest(active);

  const runSimulation = () =>
    run(
      (signal) =>
        api.simulateLab(
          {
            resource: {
              workload_count: workloadCount,
              max_ai_ram_mb: maxAiRamOverride,
              ambient_temp_c: ambientTempC,
              heavy_model_ratio: 0.5,
              seed: 42,
            },
            wal_durability: {
              batch_tasks: batchTasks,
              crash_rate: crashRate,
              rounds: 3,
              seed: 42,
            },
          },
          signal,
        ),
      setResult,
      "Simulation failed.",
    );

  const onEnter = useEffectEvent(() => {
    if (!result) void runSimulation();
  });
  useEffect(() => {
    if (active) onEnter();
  }, [active]);

  const res = result?.resource_simulation;
  const wal = result?.wal_durability_benchmark;

  const animOom = useAnimatedNumber(res?.oom_prevented_count ?? 0);
  const animSla = useAnimatedNumber(res?.guard.safety_sla_pct ?? 0);
  const animRecovery = useAnimatedNumber(wal?.guard.recovery_rate_pct ?? 0);
  const animCommitDrop = useAnimatedNumber(wal?.commit_reduction_pct ?? 0);

  const maxRamScale = Math.max(4096, res?.upstream.peak_ram_mb ?? 0, res?.guard.peak_ram_mb ?? 0);
  const upRamPct = res ? Math.min(100, Math.round((res.upstream.peak_ram_mb / maxRamScale) * 100)) : 0;
  const gdRamPct = res ? Math.min(100, Math.round((res.guard.peak_ram_mb / maxRamScale) * 100)) : 0;
  const budgetTickPct = res ? Math.min(96, Math.round((res.ram_budget_mb / maxRamScale) * 100)) : 62;

  const maxCommits = Math.max(1, wal?.upstream.avg_sqlite_commits ?? 1, wal?.guard.avg_sqlite_commits ?? 1);
  const upCommitPct = wal ? Math.min(100, Math.round((wal.upstream.avg_sqlite_commits / maxCommits) * 100)) : 0;
  const gdCommitPct = wal ? Math.max(4, Math.min(100, Math.round((wal.guard.avg_sqlite_commits / maxCommits) * 100))) : 0;

  return (
    <div className="tabpanel-inner">
      {/* Quiet Apple View Masthead */}
      <div className="view-header">
        <div className="view-header-copy">
          <h2 className="view-title">Pi 4B Resource Lab</h2>
          <p className="view-subtitle">
            Deterministic stress comparison for 4 GB model-slot eviction, 80°C thermal backpressure, and micro-batch SQLite WAL durability.
          </p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => void runSimulation()} disabled={loading}>
          <Play size={14} aria-hidden="true" />
          <span>{loading ? "Simulating..." : "Run Simulation"}</span>
        </button>
      </div>

      {error && (
        <div className="inline-banner" role="alert">
          <span>{error}</span>
          <button type="button" className="btn" onClick={() => void runSimulation()}>
            Retry
          </button>
        </div>
      )}

      {/* 4 Apple Telemetry KPI Tiles */}
      <section className="kpi-grid" aria-label="Pi 4B Resource Lab key metrics">
        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">OOMs Prevented</span>
            {res && (
              <StatusBadge
                label={res.guard.oom_breaches === 0 ? "ZERO OOM" : "OOM"}
                tone={res.guard.oom_breaches === 0 ? "ok" : "danger"}
              />
            )}
          </div>
          <div className="kpi-value ok">{res ? `${Math.round(animOom)}` : loading ? "Running..." : "--"}</div>
          <div className="kpi-foot">
            {res
              ? `Upstream ${res.upstream.oom_breaches} OOMs → Guard ${res.guard.oom_breaches} OOMs`
              : "Model-slot mutex vs blind worker"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Safety SLA</span>
            {res && <StatusBadge label={res.guard.status} tone={verdictTone(res.guard.status)} />}
          </div>
          <div className={`kpi-value ${res && res.guard.safety_sla_pct < 100 ? "danger" : ""}`}>
            {res ? `${animSla.toFixed(0)}%` : "--"}
          </div>
          <div className="kpi-foot">
            {res
              ? `80°C limit · Upstream ${res.upstream.safety_sla_pct.toFixed(0)}% · Shed ${res.guard.thermal_shed_or_deferred}`
              : "Critical actuator reservation"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">WAL Recovery</span>
            {wal && <StatusBadge label={wal.guard.status} tone={verdictTone(wal.guard.status)} />}
          </div>
          <div className={`kpi-value ${wal ? verdictTone(wal.guard.status) : ""}`}>
            {wal ? `${animRecovery.toFixed(1)}%` : "--"}
          </div>
          <div className="kpi-foot">
            {wal
              ? `Upstream ${wal.upstream.recovery_rate_pct.toFixed(1)}% (${wal.upstream.total_lost_tasks} lost)`
              : "SQLite WAL lease/ACK"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Commit Drop</span>
            {wal && (
              <StatusBadge
                label={wal.clean_parity_ok ? "PARITY OK" : "PARITY FAIL"}
                tone={wal.clean_parity_ok ? "ok" : "danger"}
              />
            )}
          </div>
          <div className="kpi-value info">{wal ? `${animCommitDrop.toFixed(1)}%` : "--"}</div>
          <div className="kpi-foot">
            {wal
              ? `${wal.upstream.avg_sqlite_commits} → ${wal.guard.avg_sqlite_commits} commits/round`
              : "Micro-batch WAL writes"}
          </div>
        </div>
      </section>

      {/* Proportional Visual Comparison Axes */}
      <section className="diff-grid" aria-label="Resource lab axis comparison">
        <article className="card">
          <div className="card-header">
            <h3 className="card-title">4 GB Model-Slot &amp; Thermal</h3>
            {res && <StatusBadge label={`Limit ${res.ram_budget_mb} MB`} tone="info" />}
          </div>
          {res ? (
            <div className="compare-bars">
              <div className="compare-row">
                <div className="compare-row-head">
                  <span className="compare-row-label">Unmodified coleifer/huey</span>
                  <span className="compare-row-stat">{res.upstream.peak_ram_mb} MB peak</span>
                </div>
                <div className="meter-track" aria-hidden="true">
                  <div className="meter-fill danger" style={{ width: `${upRamPct}%` }} />
                  <span className="meter-tick" style={{ left: `${budgetTickPct}%` }} />
                </div>
                <span className="compare-row-sub">
                  {res.upstream.oom_breaches} OOMs · {res.upstream.peak_temp_c}°C · Safety SLA {res.upstream.safety_sla_pct}%
                </span>
              </div>

              <div className="compare-row">
                <div className="compare-row-head">
                  <span className="compare-row-label">huey-pi-ai-workflow</span>
                  <span className="compare-row-stat">{res.guard.peak_ram_mb} MB peak</span>
                </div>
                <div className="meter-track" aria-hidden="true">
                  <div className="meter-fill ok" style={{ width: `${gdRamPct}%` }} />
                  <span className="meter-tick" style={{ left: `${budgetTickPct}%` }} />
                </div>
                <span className="compare-row-sub">
                  0 OOMs · {res.guard.peak_temp_c}°C · {res.guard.slot_evictions} LRU evictions · Limit tick {(res.ram_budget_mb / 1024).toFixed(1)} GB
                </span>
              </div>
            </div>
          ) : (
            <p className="card-subtitle">Running deterministic Pi 4B simulation...</p>
          )}
        </article>

        <article className="card">
          <div className="card-header">
            <h3 className="card-title">SQLite WAL Write Load</h3>
            {wal && <StatusBadge label={`${wal.rounds} rounds · lower is better`} tone="neutral" />}
          </div>
          {wal ? (
            <div className="compare-bars">
              <div className="compare-row">
                <div className="compare-row-head">
                  <span className="compare-row-label">Upstream SqliteHuey</span>
                  <span className="compare-row-stat">{wal.upstream.avg_sqlite_commits} commits/round</span>
                </div>
                <div className="meter-track" aria-hidden="true">
                  <div className="meter-fill coral" style={{ width: `${upCommitPct}%` }} />
                </div>
                <span className="compare-row-sub">
                  {wal.upstream.recovery_rate_pct}% recovered · {wal.upstream.total_lost_tasks} lost · {wal.upstream.avg_elapsed_ms} ms
                </span>
              </div>

              <div className="compare-row">
                <div className="compare-row-head">
                  <span className="compare-row-label">Guard WAL Store</span>
                  <span className="compare-row-stat">{wal.guard.avg_sqlite_commits} commits/round (−{wal.commit_reduction_pct.toFixed(1)}%)</span>
                </div>
                <div className="meter-track" aria-hidden="true">
                  <div className="meter-fill ok" style={{ width: `${gdCommitPct}%` }} />
                </div>
                <span className="compare-row-sub">
                  {wal.guard.recovery_rate_pct}% recovered · {wal.guard.total_recovered_tasks} reclaimed · {wal.guard.avg_elapsed_ms} ms
                </span>
              </div>
            </div>
          ) : (
            <p className="card-subtitle">Measuring interleaved SQLite WAL rounds...</p>
          )}
        </article>
      </section>

      {/* Collapsible Parameter Controls */}
      <details className="drawer">
        <summary>Tune Pi 4B Hardware &amp; Crash Simulation Parameters</summary>
        <div className="drawer-body">
          <div className="form-grid" style={{ marginBottom: 14 }}>
            <div className="field">
              <label htmlFor="sim-jobs">Workload Jobs (4–48)</label>
              <input
                id="sim-jobs"
                type="number"
                className="input"
                min={4}
                max={48}
                value={workloadCount}
                onChange={(e) => setWorkloadCount(Number(e.target.value))}
              />
            </div>
            <div className="field">
              <label htmlFor="sim-ram">Max AI RAM Budget (MB)</label>
              <input
                id="sim-ram"
                type="number"
                className="input"
                min={512}
                max={3072}
                value={maxAiRamMb}
                onChange={(e) => setMaxAiRamMb(Number(e.target.value))}
              />
            </div>
            <div className="field">
              <label htmlFor="sim-temp">Ambient SoC Temp (°C)</label>
              <input
                id="sim-temp"
                type="number"
                className="input"
                min={45}
                max={90}
                value={ambientTempC}
                onChange={(e) => setAmbientTempC(Number(e.target.value))}
              />
            </div>
            <div className="field">
              <label htmlFor="sim-batch">WAL Batch Tasks (20–400)</label>
              <input
                id="sim-batch"
                type="number"
                className="input"
                min={20}
                max={400}
                value={batchTasks}
                onChange={(e) => setBatchTasks(Number(e.target.value))}
              />
            </div>
            <div className="field">
              <label htmlFor="sim-crash">Worker Crash Rate (0.05–0.50)</label>
              <input
                id="sim-crash"
                type="number"
                className="input"
                min={0.05}
                max={0.5}
                step={0.05}
                value={crashRate}
                onChange={(e) => setCrashRate(Number(e.target.value))}
              />
            </div>
          </div>
          <button type="button" className="btn btn-primary" onClick={() => void runSimulation()} disabled={loading}>
            <Play size={14} aria-hidden="true" />
            <span>Run Lab Simulation</span>
          </button>
        </div>
      </details>

      {/* Accessible Responsive Timeline Table */}
      <section className="card">
        <div className="card-header">
          <h3 id="timeline-table-heading" className="card-title">
            Model-Slot &amp; Thermal Step Timeline
          </h3>
          <span className="card-subtitle">
            {res ? `${res.timeline.length} jobs scheduled` : "Loading timeline"}
          </span>
        </div>
        <div tabIndex={0} role="region" aria-labelledby="timeline-table-heading" className="table-wrapper">
          <table className="data-table">
            <thead>
              <tr>
                <th>#</th>
                <th>Job</th>
                <th>Priority</th>
                <th>Upstream RAM</th>
                <th>Guard RAM</th>
                <th>Guard Temp</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {(res?.timeline ?? []).map((row, idx) => (
                <tr key={`tl-row-${idx}-${row.step_index}`}>
                  <th scope="row">#{row.step_index}</th>
                  <td className="mono">{row.job_label}</td>
                  <td>{row.priority}</td>
                  <td>
                    {row.upstream_ram_mb} MB{" "}
                    {row.upstream_oom && <StatusBadge label="OOM" tone="danger" />}
                  </td>
                  <td>{row.guard_ram_mb} MB</td>
                  <td>
                    {row.guard_temp_c.toFixed(1)}°C ({row.thermal_state})
                  </td>
                  <td>
                    <StatusBadge
                      label={row.guard_action}
                      tone={
                        row.guard_action.includes("SHED") ||
                        row.guard_action.includes("DEFER") ||
                        row.guard_action === "BLOCKED_RAM"
                          ? "warn"
                          : "ok"
                      }
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
