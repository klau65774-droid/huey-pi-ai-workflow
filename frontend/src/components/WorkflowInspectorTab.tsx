import { CheckCircle2, Circle, Play, RefreshCw, ShieldAlert, XCircle } from "lucide-react";
import { useEffect, useEffectEvent, useMemo, useRef, useState } from "react";
import { api, ApiClientError } from "../api/client";
import { useAnimatedNumber } from "../hooks/useAnimatedNumber";
import { useLatestRequest } from "../hooks/useLatestRequest";
import type { InspectionResponse, MetaResponse, PresetSummary } from "../types/api";
import {
  formatRamGb,
  mergeMetaPolicyDefaults,
  verdictTone,
  type PolicyFormValues,
} from "../utils/workflowUi";

const SCENARIO_CAPTIONS: Record<string, string> = {
  power_loss_recovery: "Resume from SQLite WAL after sudden power cut",
  ram_4gb_model_slot_guard: "LRU model-slot eviction within 2.5 GB budget",
  thermal_80c_throttle: "Preserve safety actuator under 80°C throttling",
  pickle_rce_blocker: "Block unsafe pickle deserialization before load",
  confidence_cascade_dag: "Skip 1.8 GB fallback when TinyVLM is confident",
  sqlite_wal_burst: "Batch WAL commits to cut microSD write wear",
  cyclic_dag_guard: "Reject cyclic graphs before any worker executes",
  clean_parity_flow: "Verify identical output on healthy linear flows",
};

function splitDisplayTitle(rawTitle: string): { heading: string; sourceRef: string | null } {
  const match = rawTitle.match(/^(.*?)\s*\(([^()]+:\d+(?:-\d+)?)\)\s*$/);
  if (!match) return { heading: rawTitle, sourceRef: null };
  return { heading: match[1].trim(), sourceRef: match[2].trim() };
}
import { ConfirmClearControl } from "./ConfirmClearControl";
import { CopyButton } from "./CopyButton";
import { StatusBadge } from "./StatusBadge";

interface WorkflowInspectorTabProps {
  active: boolean;
  meta: MetaResponse | null;
  presets: PresetSummary[];
}

const DEFAULT_CUSTOM_NODES_JSON = JSON.stringify(
  [
    { id: "cam_in", label: "CamFrame", kind: "sensor_ingest", ram_mb: 140, priority: "high" },
    {
      id: "tiny_vlm",
      label: "TinyVLM",
      kind: "tiny_inference",
      ram_mb: 680,
      priority: "high",
      model_slot: "slot_tiny",
      depends_on: ["cam_in"],
      emitted_confidence: 0.86,
    },
    {
      id: "fallback",
      label: "[Fallback]",
      kind: "heavy_inference",
      ram_mb: 1780,
      priority: "normal",
      model_slot: "slot_heavy",
      depends_on: ["tiny_vlm"],
      run_if_confidence_below: 0.75,
    },
    {
      id: "actuate",
      label: "Actuate",
      kind: "safety_actuator",
      ram_mb: 120,
      priority: "critical",
      depends_on: ["tiny_vlm", "fallback"],
    },
  ],
  null,
  2,
);

export function WorkflowInspectorTab({ active, meta, presets }: WorkflowInspectorTabProps) {
  const [selectedPresetId, setSelectedPresetId] = useState<string>("power_loss_recovery");
  const [resultEntry, setResultEntry] = useState<{ key: string; data: InspectionResponse } | null>(null);
  const [mode, setMode] = useState<"preset" | "custom">("preset");
  const { run, loading, error } = useLatestRequest(active);

  const [policyForm, setPolicyForm] = useState<PolicyFormValues>({
    max_ai_ram_mb: 2560,
    thermal_warn_c: 75,
    thermal_critical_c: 80,
    max_json_depth: 12,
  });
  const dirtyPolicyFieldsRef = useRef<Set<keyof PolicyFormValues>>(new Set());
  const [customNodesJson, setCustomNodesJson] = useState<string>(DEFAULT_CUSTOM_NODES_JSON);
  const [customTempC, setCustomTempC] = useState<number>(64.0);
  const [customCrashStep, setCustomCrashStep] = useState<string>("1");
  const [customPayloadMode, setCustomPayloadMode] = useState<
    "strict_json" | "raw_pickle_probe" | "non_finite_json" | "deep_json"
  >("strict_json");
  const [undoSnapshot, setUndoSnapshot] = useState<string | null>(null);

  useEffect(() => {
    setPolicyForm((prev) => mergeMetaPolicyDefaults(prev, dirtyPolicyFieldsRef.current, meta));
  }, [meta]);

  const runPreset = (presetId: string) => {
    setSelectedPresetId(presetId);
    setMode("preset");
    setResultEntry(null);
    return run(
      (signal) => api.inspectPreset({ preset_id: presetId }, signal),
      (data) => setResultEntry({ key: presetId, data }),
      "Failed to run workflow preset.",
    );
  };

  const runCustom = () => {
    setMode("custom");
    setResultEntry(null);
    return run(
      async (signal) => {
        const crashStep = customCrashStep.trim();
        const crashIndex = crashStep === "" ? null : Number(crashStep);
        if (crashIndex !== null && (!Number.isInteger(crashIndex) || crashIndex < 0)) {
          throw new ApiClientError("Enter a non-negative integer crash step.", 0, "INVALID_CRASH_STEP", null);
        }
        const policy = Object.fromEntries(
          [...dirtyPolicyFieldsRef.current].map((key) => [key, policyForm[key]]),
        );
        return api.inspectCustom(
          customNodesJson,
          {
            inject_power_loss_at_step: crashIndex,
            ambient_temp_c: customTempC,
            payload_mode: customPayloadMode,
            policy,
          },
          signal,
        );
      },
      (data) => setResultEntry({ key: "custom", data }),
      "Enter valid workflow node JSON and run the custom DAG again.",
    );
  };

  const onEnter = useEffectEvent(() => {
    if (!resultEntry && mode === "preset") void runPreset(selectedPresetId);
  });
  useEffect(() => {
    if (active) onEnter();
  }, [active]);

  const data = resultEntry?.key === (mode === "custom" ? "custom" : selectedPresetId) ? resultEntry.data : null;
  const animatedRamMb = useAnimatedNumber(data?.hardware_telemetry.ram_peak_mb ?? 0);
  const animatedTempC = useAnimatedNumber(data?.hardware_telemetry.thermal_c ?? 0);

  const titleParts = useMemo(() => {
    if (!data) return { heading: "Workflow Inspector", sourceRef: null };
    return splitDisplayTitle(data.title);
  }, [data]);

  const cleanSummary = useMemo(() => {
    if (!data) {
      return "Side-by-side execution of unmodified coleifer/huey against the Pi 4B 4 GB hardened WAL DAG engine.";
    }
    return data.diff_summary.summary.replace(/checkpoint\(s\)/g, "checkpoints");
  }, [data]);

  const withinRamBudget = data
    ? data.hardware_telemetry.ram_peak_mb <= data.hardware_telemetry.ram_budget_mb
    : true;

  const diffCopyText = useMemo(() => {
    if (!data) return "";
    return JSON.stringify(
      {
        title: data.title,
        upstream: { status: data.upstream.status, reason: data.upstream.reason_code },
        guard: { status: data.guard.status, reason: data.guard.reason_code },
        hardware: data.hardware_telemetry,
        delta: data.diff_summary,
      },
      null,
      2,
    );
  }, [data]);

  const ramPct = data
    ? Math.min(100, Math.round((data.hardware_telemetry.ram_peak_mb / Math.max(1, data.hardware_telemetry.ram_budget_mb)) * 100))
    : 0;
  const thermalPct = data ? Math.min(100, Math.round((data.hardware_telemetry.thermal_c / 100) * 100)) : 0;
  const warnTickPct = data ? Math.min(95, Math.max(10, Math.round(data.hardware_telemetry.thermal_warn_c))) : 75;

  const updatePolicyField = (field: keyof PolicyFormValues, rawValue: string) => {
    const num = Number(rawValue);
    if (Number.isFinite(num)) {
      dirtyPolicyFieldsRef.current.add(field);
      setPolicyForm((prev) => ({ ...prev, [field]: num }));
    }
  };

  return (
    <div className="tabpanel-inner">
      {/* Quiet Apple View Masthead */}
      <div className="view-header">
        <div className="view-header-copy">
          <div className="view-title-row">
            <h2 className="view-title">{titleParts.heading}</h2>
            {titleParts.sourceRef && <span className="view-source-ref">{titleParts.sourceRef}</span>}
          </div>
          <p className="view-subtitle">{cleanSummary}</p>
        </div>
        <div className="btn-group">
          <CopyButton text={diffCopyText} label="Copy Diff" />
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void (mode === "custom" ? runCustom() : runPreset(selectedPresetId))}
            disabled={loading}
          >
            <RefreshCw size={14} aria-hidden="true" />
            <span>Re-run</span>
          </button>
        </div>
      </div>

      {/* Apple Bento Scenario Selector (4x2 desktop, 2x4 tablet, 1 col mobile) */}
      <section aria-label="Raspberry Pi 4B workflow scenarios">
        <div className="scenario-grid">
          {presets.map((preset) => {
            const isSelected = mode === "preset" && selectedPresetId === preset.id;
            const caption = SCENARIO_CAPTIONS[preset.id] ?? preset.summary;
            return (
              <button
                key={`preset-btn-${preset.id}`}
                type="button"
                className="scenario-btn"
                aria-pressed={isSelected}
                onClick={() => void runPreset(preset.id)}
                title={preset.summary}
              >
                <span className="scenario-btn-top">
                  <span className="scenario-label-text">{preset.short_label}</span>
                </span>
                <span className="scenario-caption">{caption}</span>
              </button>
            );
          })}
        </div>
      </section>

      {error && (
        <div className="inline-banner" role="alert">
          <span>{error}</span>
          <button
            type="button"
            className="btn"
            onClick={() => void (mode === "custom" ? runCustom() : runPreset(selectedPresetId))}
          >
            Retry
          </button>
        </div>
      )}

      {/* 4 Sculpted Apple Telemetry KPI Tiles */}
      <section className="kpi-grid" aria-label="Live comparison metrics">
        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Upstream Huey</span>
            {data && <StatusBadge label={data.upstream.badge_label} tone={verdictTone(data.upstream.status)} />}
          </div>
          <div className={`kpi-value ${data ? verdictTone(data.upstream.status) : ""}`}>
            {data ? data.upstream.status : loading ? "Running..." : "--"}
          </div>
          <div className="kpi-foot">
            {data
              ? `${data.upstream.recovered_pct.toFixed(0)}% Recovered · ${data.upstream.latency_ms.toFixed(2)} ms`
              : "Unmodified coleifer/huey"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Pi AI Guard</span>
            {data && <StatusBadge label={data.guard.badge_label} tone={verdictTone(data.guard.status)} />}
          </div>
          <div className={`kpi-value ${data ? verdictTone(data.guard.status) : ""}`}>
            {data ? (data.guard.badge_label === "RECOVERED" ? "RECOVERED" : data.guard.status) : loading ? "Running..." : "--"}
          </div>
          <div className="kpi-foot">
            {data
              ? `${data.guard.recovered_pct.toFixed(0)}% Durable · ${data.guard.latency_ms.toFixed(2)} ms`
              : "Hardened SQLite WAL DAG"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">RAM Peak</span>
            {data && (
              <StatusBadge
                label={withinRamBudget ? "IN BUDGET" : "OVER BUDGET"}
                tone={withinRamBudget ? "info" : "danger"}
              />
            )}
          </div>
          <div className="kpi-value">
            {data ? formatRamGb(animatedRamMb) : "--"}
            {data && <span className="kpi-unit">/ {formatRamGb(data.hardware_telemetry.ram_budget_mb)}</span>}
          </div>
          <div>
            <div className="meter-track" aria-hidden="true">
              <div className="meter-fill ram" style={{ width: `${ramPct}%` }} />
            </div>
            <div className="meter-meta" style={{ marginTop: 6 }}>
              <span>{data ? `${Math.round(animatedRamMb)} MB peak` : "Pi 4B 4 GB budget"}</span>
              <span>{ramPct}%</span>
            </div>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Thermal</span>
            {data && (
              <StatusBadge
                label={data.hardware_telemetry.thermal_state}
                tone={
                  data.hardware_telemetry.thermal_state === "NORMAL"
                    ? "ok"
                    : data.hardware_telemetry.thermal_state === "WARN"
                      ? "warn"
                      : "danger"
                }
              />
            )}
          </div>
          <div className="kpi-value">{data ? `${animatedTempC.toFixed(1)}°C` : "--"}</div>
          <div>
            <div className="meter-track" aria-hidden="true">
              <div
                className={`meter-fill thermal-${data ? data.hardware_telemetry.thermal_state.toLowerCase() : "normal"}`}
                style={{ width: `${thermalPct}%` }}
              />
              <span className="meter-tick" style={{ left: `${warnTickPct}%` }} />
            </div>
            <div className="meter-meta" style={{ marginTop: 6 }}>
              <span>{data ? `Crit ${data.hardware_telemetry.thermal_critical_c}°C` : "SoC monitor"}</span>
              <span>{data ? `${data.hardware_telemetry.thermal_warn_c}°C warn` : "75°C warn"}</span>
            </div>
          </div>
        </div>
      </section>

      {/* Apple Shortcuts-Style DAG Execution Flow */}
      <section className="card" aria-label="DAG execution stages">
        <div className="card-header">
          <h3 className="card-title">Execution Pipeline</h3>
          <span className="card-subtitle mono">
            {data ? data.guard.reason_code : "Waiting for run"}
          </span>
        </div>

        <div className="dag-strip-scroll">
          <div className="dag-strip">
            {(data?.dag_stages ?? []).map((stage, idx) => {
              const isOk = stage.status === "COMPLETED" || stage.status === "RESUMED_CHECKPOINT";
              const isWarn =
                stage.status === "SKIPPED_BRANCH" ||
                stage.status === "DEFERRED_THERMAL" ||
                stage.status === "SHED_THERMAL";
              const toneClass = isOk ? "ok" : isWarn ? "warn" : "danger";
              return (
                <div key={`dag-stage-${idx}-${stage.id}`} className="dag-stage-item">
                  <div className={`dag-node ${toneClass}`} title={stage.detail}>
                    {isOk ? (
                      <CheckCircle2 size={15} color="var(--ok)" aria-hidden="true" />
                    ) : isWarn ? (
                      <Circle size={13} color="var(--text-muted)" aria-hidden="true" />
                    ) : (
                      <XCircle size={15} color="var(--danger-headline)" aria-hidden="true" />
                    )}
                    <span>{stage.label}</span>
                    {isWarn && (
                      <span className="dag-node-tag">
                        {stage.status === "SKIPPED_BRANCH"
                          ? "Standby"
                          : stage.status === "SHED_THERMAL"
                            ? "Shed"
                            : "Deferred"}
                      </span>
                    )}
                  </div>
                  {idx < (data?.dag_stages.length ?? 0) - 1 && (
                    <span className="dag-connector" aria-hidden="true" />
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </section>

      {/* Side-by-Side Comparison Sheets */}
      <section className="diff-grid" aria-label="Side-by-side execution forensic logs">
        <article className="diff-panel">
          <div className="diff-panel-head">
            <h3 className="card-title">
              <ShieldAlert size={16} color="var(--danger-headline)" aria-hidden="true" />
              <span>Unmodified coleifer/huey</span>
            </h3>
            {data && <StatusBadge label={data.upstream.badge_label} tone={verdictTone(data.upstream.status)} />}
          </div>
          <div className="diff-panel-meta">
            {data ? data.upstream.summary : "Waiting for baseline execution..."}
          </div>
          <div className="diff-log-body">
            {(data?.upstream.logs ?? []).map((entry, idx) => (
              <div
                key={`up-log-${idx}-${entry.ts}`}
                className={`diff-log-row level-${entry.level.toLowerCase()}`}
              >
                <span className="log-ts">{entry.ts}</span>
                <span>{entry.message}</span>
              </div>
            ))}
          </div>
        </article>

        <article className="diff-panel">
          <div className="diff-panel-head">
            <h3 className="card-title">
              <CheckCircle2 size={16} color="var(--ok)" aria-hidden="true" />
              <span>huey-pi-ai-workflow</span>
            </h3>
            {data && <StatusBadge label={data.guard.badge_label} tone={verdictTone(data.guard.status)} />}
          </div>
          <div className="diff-panel-meta">
            {data ? data.guard.summary : "Waiting for hardened execution..."}
          </div>
          <div className="diff-log-body">
            {(data?.guard.logs ?? []).map((entry, idx) => (
              <div
                key={`gd-log-${idx}-${entry.ts}`}
                className={`diff-log-row level-${entry.level.toLowerCase()}`}
              >
                <span className="log-ts">{entry.ts}</span>
                <span>{entry.message}</span>
              </div>
            ))}
          </div>
        </article>
      </section>

      {/* Apple System Settings Style Disclosure */}
      <details className="drawer">
        <summary>Custom Pi 4B Workflow DAG &amp; Hardware Policy</summary>
        <div className="drawer-body">
          <div className="form-grid" style={{ marginBottom: 14 }}>
            <div className="field">
              <label htmlFor="pol-ram">Max AI RAM Budget (MB)</label>
              <input
                id="pol-ram"
                type="number"
                className="input"
                min={256}
                max={3072}
                value={policyForm.max_ai_ram_mb}
                onChange={(e) => updatePolicyField("max_ai_ram_mb", e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="pol-warn">Thermal Warn (°C)</label>
              <input
                id="pol-warn"
                type="number"
                className="input"
                min={45}
                max={90}
                value={policyForm.thermal_warn_c}
                onChange={(e) => updatePolicyField("thermal_warn_c", e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="pol-crit">Thermal Critical (°C)</label>
              <input
                id="pol-crit"
                type="number"
                className="input"
                min={50}
                max={98}
                value={policyForm.thermal_critical_c}
                onChange={(e) => updatePolicyField("thermal_critical_c", e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="cust-temp">Simulated SoC Temp (°C)</label>
              <input
                id="cust-temp"
                type="number"
                className="input"
                min={25}
                max={95}
                step={0.5}
                value={customTempC}
                onChange={(e) => setCustomTempC(Number(e.target.value))}
              />
            </div>
            <div className="field">
              <label htmlFor="cust-crash">Power-Loss Step Index (blank = none)</label>
              <input
                id="cust-crash"
                type="text"
                className="input"
                value={customCrashStep}
                onChange={(e) => setCustomCrashStep(e.target.value)}
                placeholder="e.g. 1"
              />
            </div>
            <div className="field">
              <label htmlFor="cust-mode">Queue Payload Mode</label>
              <select
                id="cust-mode"
                className="select"
                value={customPayloadMode}
                onChange={(e) =>
                  setCustomPayloadMode(
                    e.target.value as "strict_json" | "raw_pickle_probe" | "non_finite_json" | "deep_json",
                  )
                }
              >
                <option value="strict_json">Strict RFC-8259 JSON</option>
                <option value="raw_pickle_probe">Raw Pickle RCE Probe</option>
                <option value="non_finite_json">Non-Finite JSON (NaN / 1e400)</option>
                <option value="deep_json">Deep Nesting DoS</option>
              </select>
            </div>
          </div>

          <div className="field" style={{ marginBottom: 14 }}>
            <label htmlFor="cust-nodes">Custom Workflow DAG Nodes (JSON Array)</label>
            <textarea
              id="cust-nodes"
              className="textarea"
              rows={8}
              value={customNodesJson}
              onChange={(e) => setCustomNodesJson(e.target.value)}
            />
          </div>

          <div className="action-bar">
            <div className="btn-group">
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void runCustom()}
                disabled={loading}
              >
                <Play size={14} aria-hidden="true" />
                <span>Run Custom DAG</span>
              </button>
              <ConfirmClearControl
                label="Clear Form"
                confirmLabel="Confirm Clear"
                onConfirm={() => {
                  setUndoSnapshot(customNodesJson);
                  setCustomNodesJson("[]");
                  setCustomCrashStep("");
                }}
                canUndo={undoSnapshot !== null}
                onUndo={() => {
                  if (undoSnapshot !== null) {
                    setCustomNodesJson(undoSnapshot);
                    setUndoSnapshot(null);
                  }
                }}
              />
            </div>
            <span className="card-subtitle">
              Omitted policy fields inherit live from Pi 4B <code>Settings</code>.
            </span>
          </div>
        </div>
      </details>
    </div>
  );
}
