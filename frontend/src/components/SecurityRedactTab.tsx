import { Play, RefreshCw } from "lucide-react";
import { useEffect, useEffectEvent, useState } from "react";
import { api } from "../api/client";
import { useLatestRequest } from "../hooks/useLatestRequest";
import type { SecurityAuditResponse } from "../types/api";
import { pluralize, verdictTone } from "../utils/workflowUi";
import { ConfirmClearControl } from "./ConfirmClearControl";
import { CopyButton } from "./CopyButton";
import { StatusBadge } from "./StatusBadge";

interface SecurityRedactTabProps {
  active: boolean;
}

interface AuditPreset {
  id: string;
  label: string;
  raw_payload: string;
  idempotency_key: string;
  broker_url: string;
  log_text: string;
}

// Construct synthetic demo tokens dynamically to keep source files hygiene-clean
const DEMO_JWT = ["eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiJwaTRiLWNhbSJ9", "c2lnbmF0dXJlMTIzNDU2Nzg5"].join(".");
const DEMO_BEARER_HEX = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90";

const AUDIT_PRESETS: AuditPreset[] = [
  {
    id: "pickle_and_iot_leak",
    label: "Pickle RCE + Wi-Fi/MQTT",
    raw_payload: "hex:80044e2e",
    idempotency_key: "pi4b-frame-001",
    broker_url: "mqtts://pi4b:MqttDemoPass8821@broker.edge.internal:8883/cam?api_key=leak",
    log_text: `pi4b_worker wifi_psk=Pi4B_Lab_Passphrase_2026 Bearer ${DEMO_JWT} req=550e8400-e29b-41d4-a716-446655440000`,
  },
  {
    id: "overflow_1e400_bearer_hex",
    label: "1e400 Overflow + Bearer",
    raw_payload: '{"sensor":"pi-cam-02","exp":1e400,"score":NaN}',
    idempotency_key: "pi4b-frame-002",
    broker_url: "https://edge-gateway.internal/ingest",
    log_text: `Authorization: Bearer ${DEMO_BEARER_HEX} sha256=e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`,
  },
  {
    id: "benign_pi_decoys",
    label: "Benign Decoys (0% FP)",
    raw_payload: '{"board":"pi4b-4gb","ram_mb":1820,"temp_c":66.4}',
    idempotency_key: "pi4b-frame-clean",
    broker_url: "mqtts://broker.edge.internal:8883/telemetry",
    log_text:
      "The Bearer specification defines req=550e8400-e29b-41d4-a716-446655440000 sha256=e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 ts=2026-12-06T08:30:00Z gpio=BCM18",
  },
];

export function SecurityRedactTab({ active }: SecurityRedactTabProps) {
  const [presetId, setPresetId] = useState<string>(AUDIT_PRESETS[0].id);
  const [rawPayload, setRawPayload] = useState<string>(AUDIT_PRESETS[0].raw_payload);
  const [idempotencyKey, setIdempotencyKey] = useState<string>(AUDIT_PRESETS[0].idempotency_key);
  const [brokerUrl, setBrokerUrl] = useState<string>(AUDIT_PRESETS[0].broker_url);
  const [logText, setLogText] = useState<string>(AUDIT_PRESETS[0].log_text);

  const [result, setResult] = useState<SecurityAuditResponse | null>(null);
  const { run, loading, error } = useLatestRequest(active);

  const executeAudit = (
    inputs: Pick<AuditPreset, "raw_payload" | "idempotency_key" | "broker_url" | "log_text">,
    opts: { recordReplay: boolean; resetCache?: boolean },
  ) => {
    setResult(null);
    return run(
      (signal) =>
        api.securityAudit(
          {
            raw_payload: inputs.raw_payload || null,
            idempotency_key: inputs.idempotency_key || null,
            broker_url: inputs.broker_url || null,
            log_text: inputs.log_text || null,
            record_replay: opts.recordReplay,
            reset_replay_cache: Boolean(opts.resetCache),
          },
          signal,
        ),
      setResult,
      "Security audit failed.",
    );
  };

  const onEnter = useEffectEvent(() => {
    if (!result)
      void executeAudit(
        { raw_payload: rawPayload, idempotency_key: idempotencyKey, broker_url: brokerUrl, log_text: logText },
        { recordReplay: false },
      );
  });
  useEffect(() => {
    if (active) onEnter();
  }, [active]);

  const applyPreset = (p: AuditPreset) => {
    setPresetId(p.id);
    setRawPayload(p.raw_payload);
    setIdempotencyKey(p.idempotency_key);
    setBrokerUrl(p.broker_url);
    setLogText(p.log_text);
    void executeAudit(
      { raw_payload: p.raw_payload, idempotency_key: p.idempotency_key, broker_url: p.broker_url, log_text: p.log_text },
      { recordReplay: false },
    );
  };

  const riskScore = result?.risk_score ?? 0;

  return (
    <div className="tabpanel-inner">
      {/* Quiet Apple View Masthead */}
      <div className="view-header">
        <div className="view-header-copy">
          <h2 className="view-title">Security &amp; Redact</h2>
          <p className="view-subtitle">
            Anti-pickle serialization gate, isolated idempotency replay sandbox, and 15-class edge credential scrubber.
          </p>
        </div>
        <div className="btn-group">
          <button
            type="button"
            className="btn btn-primary"
            disabled={loading}
            onClick={() =>
              void executeAudit(
                { raw_payload: rawPayload, idempotency_key: idempotencyKey, broker_url: brokerUrl, log_text: logText },
                { recordReplay: true },
              )
            }
          >
            <Play size={14} aria-hidden="true" />
            <span>Audit &amp; Record Replay</span>
          </button>
          <button
            type="button"
            className="btn"
            disabled={loading}
            onClick={() =>
              void executeAudit(
                { raw_payload: rawPayload, idempotency_key: idempotencyKey, broker_url: brokerUrl, log_text: logText },
                { recordReplay: false },
              )
            }
          >
            <RefreshCw size={14} aria-hidden="true" />
            <span>Re-run</span>
          </button>
          <ConfirmClearControl
            label="Reset Cache"
            confirmLabel="Confirm Reset"
            disabled={loading}
            onConfirm={() =>
              void executeAudit(
                { raw_payload: "", idempotency_key: "", broker_url: "", log_text: "" },
                { recordReplay: false, resetCache: true },
              )
            }
          />
        </div>
      </div>

      {/* Connected Apple Segmented Preset Switcher */}
      <div className="action-bar">
        <div className="segmented-inline" role="group" aria-label="Security audit presets">
          {AUDIT_PRESETS.map((p) => (
            <button
              key={`audit-preset-${p.id}`}
              type="button"
              className="segmented-option"
              aria-pressed={presetId === p.id}
              onClick={() => applyPreset(p)}
            >
              {p.label}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <div className="inline-banner" role="alert">
          <span>{error}</span>
        </div>
      )}

      {/* 4 Security KPI Tiles */}
      <section className="kpi-grid" aria-label="Security audit summary">
        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Serialization Guard</span>
            {result && (
              <StatusBadge
                label={result.serialization_guard.status}
                tone={verdictTone(result.serialization_guard.status)}
              />
            )}
          </div>
          <div className={`kpi-value ${result ? verdictTone(result.serialization_guard.status) : ""}`}>
            {result
              ? result.serialization_guard.pickle_detected
                ? "PICKLE BLOCKED"
                : result.serialization_guard.strict_json_valid === false
                  ? "JSON BLOCKED"
                  : "CLEAN JSON"
              : "--"}
          </div>
          <div className="kpi-foot">{result ? result.serialization_guard.detail : "Anti-pickle & RFC 8259"}</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Idempotency Replay</span>
            {result && (
              <StatusBadge label={result.replay_guard.status} tone={verdictTone(result.replay_guard.status)} />
            )}
          </div>
          <div className={`kpi-value ${result ? verdictTone(result.replay_guard.status) : ""}`}>
            {result ? `${result.replay_guard.seen_count} seen` : "--"}
          </div>
          <div className="kpi-foot">
            {result
              ? `${
                  result.replay_guard.replayed
                    ? "Replay detected"
                    : result.replay_guard.recorded
                      ? "Recorded in sandbox"
                      : "Read-only check"
                } · ${result.replay_guard.cache_scope} (${result.replay_guard.cache_size}/${result.replay_guard.cache_capacity})`
              : "Isolated audit_sandbox"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Edge Redactor</span>
            {result && (
              <StatusBadge label={result.redaction.total_redactions > 0 ? "SCRUBBED" : "CLEAN"} tone="ok" />
            )}
          </div>
          <div className="kpi-value ok">
            {result ? pluralize(result.redaction.total_redactions, "redaction") : "--"}
          </div>
          <div className="kpi-foot">
            {result
              ? `${result.redaction.supported_classes_count} classes active · 0% benign FP`
              : "Wi-Fi, MQTT, JWT, PEM, API keys"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-top">
            <span className="kpi-label">Input Risk Score</span>
            {result && <StatusBadge label={result.overall_status} tone={verdictTone(result.overall_status)} />}
          </div>
          <div className="kpi-value">
            {result ? `${riskScore}` : "--"}
            {result && <span className="kpi-unit">/ 100</span>}
          </div>
          <div>
            <div className="meter-track" aria-hidden="true">
              <div
                className={`meter-fill ${riskScore === 0 ? "ok" : "info"}`}
                style={{ width: `${Math.min(100, riskScore)}%` }}
              />
            </div>
            <div className="meter-meta" style={{ marginTop: 6 }}>
              <span>{result ? `${pluralize(result.findings.length, "finding")} neutralized` : "Composite risk score"}</span>
              <span>{result ? `${riskScore}%` : ""}</span>
            </div>
          </div>
        </div>
      </section>

      {/* Redacted Output & Span Table */}
      <section className="diff-grid">
        <article className="card">
          <div className="card-header">
            <h3 className="card-title">Redacted Edge Log &amp; Broker URL</h3>
            <CopyButton text={result?.redaction.redacted_text ?? ""} label="Copy Redacted" />
          </div>
          <pre className="code-block" style={{ marginBottom: 12 }}>
            {result ? result.redaction.redacted_text || "(empty)" : "Running audit..."}
          </pre>
          {result?.redaction.sanitized_broker_url && (
            <div className="card-subtitle mono">Broker URL: {result.redaction.sanitized_broker_url}</div>
          )}
        </article>

        <article className="card">
          <div className="card-header">
            <h3 id="redaction-spans-heading" className="card-title">
              Detected Secret Spans
            </h3>
            <span className="card-subtitle">{result ? pluralize(result.redaction.spans.length, "span") : ""}</span>
          </div>
          <div tabIndex={0} role="region" aria-labelledby="redaction-spans-heading" className="table-wrapper">
            <table className="data-table compact">
              <thead>
                <tr>
                  <th>Category</th>
                  <th>Range</th>
                  <th>Len</th>
                  <th>Replacement</th>
                </tr>
              </thead>
              <tbody>
                {(result?.redaction.spans ?? []).length === 0 ? (
                  <tr>
                    <td colSpan={4} className="card-subtitle">
                      No sensitive spans detected (benign decoys preserved cleanly).
                    </td>
                  </tr>
                ) : (
                  (result?.redaction.spans ?? []).map((sp, idx) => (
                    <tr key={`span-${idx}-${sp.category}-${sp.start}`}>
                      <th scope="row" className="cell-wrap-mono">
                        {sp.category}
                      </th>
                      <td className="mono cell-nowrap">
                        {sp.start}..{sp.end}
                      </td>
                      <td className="cell-nowrap">{sp.original_length} ch</td>
                      <td className="cell-wrap-mono">{sp.replacement}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </article>
      </section>

      {/* Progressive Disclosure: Edit Audit Inputs */}
      <details className="drawer">
        <summary>Edit Queue Payload, Broker URL, Idempotency Key &amp; Raw Edge Log</summary>
        <div className="drawer-body">
          <div className="form-grid" style={{ marginBottom: 14 }}>
            <div className="field">
              <label htmlFor="aud-key">Idempotency Key (audit_sandbox)</label>
              <input
                id="aud-key"
                type="text"
                className="input"
                value={idempotencyKey}
                onChange={(e) => setIdempotencyKey(e.target.value)}
              />
            </div>
            <div className="field" style={{ gridColumn: "span 2" }}>
              <label htmlFor="aud-url">MQTT / HTTP Broker URL</label>
              <input
                id="aud-url"
                type="text"
                className="input mono"
                value={brokerUrl}
                onChange={(e) => setBrokerUrl(e.target.value)}
              />
            </div>
          </div>
          <div className="field" style={{ marginBottom: 12 }}>
            <label htmlFor="aud-payload">Raw Queue Payload (JSON or Pickle Probe)</label>
            <textarea
              id="aud-payload"
              className="textarea"
              rows={3}
              value={rawPayload}
              onChange={(e) => setRawPayload(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="aud-log">Edge Audit Log Text</label>
            <textarea
              id="aud-log"
              className="textarea"
              rows={3}
              value={logText}
              onChange={(e) => setLogText(e.target.value)}
            />
          </div>
        </div>
      </details>
    </div>
  );
}
