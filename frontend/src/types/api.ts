export type VerdictStatus = "PASSED" | "BLOCKED" | "VULNERABLE" | "FAILED" | "ERROR";

export type DeltaClassification =
  | "SECURITY_HARDENED"
  | "RESILIENCE_RECOVERED"
  | "POLICY_ENFORCED"
  | "PARITY_PASS"
  | "PARITY_BLOCK"
  | "DIVERGED_REVIEW";

export type ThermalState = "NORMAL" | "WARN" | "CRITICAL";

export interface MetaResponse {
  service: string;
  version: string;
  target_hardware: string;
  upstream: {
    repo: string;
    license: string;
    copyright: string;
    commit: string;
    short_commit: string;
    vendored_file_count: number;
    provenance_verified: boolean;
  };
  defaults: {
    total_ram_mb: number;
    os_reserve_mb: number;
    max_ai_ram_mb: number;
    effective_ram_budget_mb: number;
    thermal_warn_c: number;
    thermal_critical_c: number;
    lease_timeout_seconds: number;
    max_payload_bytes: number;
    max_json_depth: number;
    max_dag_nodes: number;
    sqlite_busy_timeout_ms: number;
    replay_cache_max_entries: number;
  };
  supported_node_kinds: string[];
  preset_count: number;
}

export interface PresetSummary {
  id: string;
  title: string;
  short_label: string;
  category: string;
  upstream_ref: string;
  expected_upstream_status: VerdictStatus;
  expected_guard_status: VerdictStatus;
  severity_dot: "none" | "amber" | "rose";
  summary: string;
  tags: string[];
}

export interface PresetsListResponse {
  presets: PresetSummary[];
}

export interface PolicyCheck {
  rule_id: string;
  label: string;
  target_ref: string;
  status: VerdictStatus;
  detail: string;
}

export interface LogEntry {
  ts: string;
  level: string;
  message: string;
}

export interface DagStage {
  id: string;
  label: string;
  kind: string;
  status: string;
  ram_mb: number;
  detail: string;
}

export interface HardwareTelemetry {
  ram_peak_mb: number;
  ram_budget_mb: number;
  thermal_c: number;
  thermal_warn_c: number;
  thermal_critical_c: number;
  thermal_state: ThermalState;
  sensor_source: string;
}

export interface EngineOutcome {
  engine: string;
  engine_version: string;
  status: VerdictStatus;
  badge_label: string;
  accepted: boolean;
  security_compliant: boolean;
  reason_code: string;
  summary: string;
  error_class: string | null;
  error_message: string | null;
  recovered_pct: number;
  oom_breaches: number;
  sqlite_commits: number;
  latency_ms: number;
  logs: LogEntry[];
  policy_checks: PolicyCheck[];
  warnings: string[];
}

export interface DiffSummary {
  verdict_changed: boolean;
  delta_classification: DeltaClassification;
  summary: string;
  latency_delta_ms: number;
}

export interface RedactionSpan {
  category: string;
  start: number;
  end: number;
  original_length: number;
  replacement: string;
}

export interface InspectionResponse {
  preset_id: string | null;
  title: string;
  upstream_ref: string | null;
  hardware_telemetry: HardwareTelemetry;
  dag_stages: DagStage[];
  upstream: EngineOutcome;
  guard: EngineOutcome;
  diff_summary: DiffSummary;
  redacted_audit_log: string;
  redactions: RedactionSpan[];
}

export interface ResourceTimelineEntry {
  step_index: number;
  job_label: string;
  priority: string;
  upstream_ram_mb: number;
  guard_ram_mb: number;
  upstream_oom: boolean;
  guard_temp_c: number;
  thermal_state: ThermalState;
  guard_action: string;
}

export interface LabSimulateResponse {
  resource_simulation: {
    ram_budget_mb: number;
    thermal_warn_c: number;
    thermal_critical_c: number;
    upstream: {
      status: VerdictStatus;
      peak_ram_mb: number;
      oom_breaches: number;
      peak_temp_c: number;
      safety_sla_pct: number;
      total_sim_ms: number;
    };
    guard: {
      status: VerdictStatus;
      peak_ram_mb: number;
      oom_breaches: number;
      peak_temp_c: number;
      safety_sla_pct: number;
      slot_evictions: number;
      warm_slot_hits: number;
      thermal_shed_or_deferred: number;
      total_sim_ms: number;
    };
    oom_prevented_count: number;
    ram_headroom_saved_mb: number;
    timeline: ResourceTimelineEntry[];
  };
  wal_durability_benchmark: {
    batch_tasks: number;
    crash_rate: number;
    rounds: number;
    upstream: {
      status: VerdictStatus;
      recovery_rate_pct: number;
      total_lost_tasks: number;
      avg_sqlite_commits: number;
      avg_elapsed_ms: number;
    };
    guard: {
      status: VerdictStatus;
      recovery_rate_pct: number;
      total_lost_tasks: number;
      total_recovered_tasks: number;
      avg_sqlite_commits: number;
      avg_elapsed_ms: number;
    };
    commit_reduction_pct: number;
    clean_parity_ok: boolean;
    clean_parity_fingerprint: string;
  };
}

export interface SecurityAuditResponse {
  overall_status: VerdictStatus;
  risk_score: number;
  findings: Array<{
    rule_id: string;
    target_ref: string;
    severity: string;
    status: VerdictStatus;
    detail: string;
  }>;
  serialization_guard: {
    checked: boolean;
    pickle_detected: boolean;
    strict_json_valid: boolean | null;
    status: VerdictStatus;
    detail: string;
  };
  replay_guard: {
    checked: boolean;
    idempotency_key: string | null;
    replayed: boolean;
    recorded: boolean;
    seen_count: number;
    cache_size: number;
    cache_capacity: number;
    cache_scope: "audit_sandbox";
    status: VerdictStatus;
  };
  redaction: {
    redacted_text: string;
    sanitized_broker_url: string | null;
    total_redactions: number;
    categories_triggered: string[];
    spans: RedactionSpan[];
    supported_classes_count: number;
  };
}

export interface BenchmarksResponse {
  status: "available" | "pending";
  verification_status: string;
  overall_pass: boolean;
  generated_at: string | null;
  ci_gates: Record<string, boolean>;
  provenance: {
    upstream_commit: string;
    upstream_meta_verified: boolean;
    sealed_datasets_external: boolean;
    sealed_dataset_count: number;
    metrics_sha256: string | null;
    source_hashes_verified: boolean;
    drifted_files: string[];
  };
  tier1_workflow_conformance: {
    serverlessworkflow_total: number;
    cwl_total: number;
    nab_streams_total: number;
    nab_total_rows_scanned?: number;
    nab_windows_evaluated?: number;
    nab_guard_passed?: number | null;
    nab_fallback_skipped_pct?: number;
    nab_guard_oom_breaches?: number;
    upstream_supported_pct: number;
    guard_supported_pct: number;
    unexpected_errors?: number;
    latency_paired_cases?: number | null;
    upstream_p95_ms: number;
    guard_p95_ms: number;
    suites: Array<{
      suite: string;
      license?: string;
      total: number;
      upstream_passed: number;
      upstream_pass_rate_pct: number;
      guard_passed: number;
      guard_pass_rate_pct: number;
      guard_unexpected_errors?: number;
      upstream_unexpected_errors?: number;
      detail?: string;
    }>;
  } | null;
  tier2_pi4b_faults: {
    power_loss_recovery_pct: number;
    ram_4gb_zero_oom_pct: number;
    thermal_80c_safety_sla_pct: number;
    pickle_rce_blocked_pct: number;
    cascade_branch_savings_pct: number;
    upstream_vuln_count: number;
    guard_vuln_count: number;
    cases: Array<{
      id: string;
      category: string;
      upstream_status: VerdictStatus | "NOT_RUN";
      guard_status: VerdictStatus;
      delta_classification: DeltaClassification;
      guard_compliant: boolean;
    }>;
  } | null;
  tier3_resilience_redaction: {
    wal_commit_reduction_pct: number;
    wal_crash_recovery_pct: number;
    wal_upstream_recovery_pct?: number | null;
    wal_recovery_verified?: boolean | null;
    wal_clean_parity_ok: boolean;
    wal_clean_parity_fingerprint?: string | null;
    dos_checks_blocked: number;
    dos_checks_total: number;
    dos_bounds_block_pct: number;
    redaction_secret_recall_pct: number;
    redaction_benign_fpr_pct: number;
    redaction_secret_cases: number;
    redaction_benign_decoys: number;
    redaction_supported_classes: number;
  } | null;
}
