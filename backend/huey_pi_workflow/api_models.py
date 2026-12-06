"""Strict Pydantic v2 request/response schemas locked to docs/API_CONTRACT.md."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

VerdictLiteral = Literal["PASSED", "BLOCKED", "VULNERABLE", "FAILED", "ERROR"]
DeltaClassificationLiteral = Literal[
    "SECURITY_HARDENED",
    "RESILIENCE_RECOVERED",
    "POLICY_ENFORCED",
    "PARITY_PASS",
    "PARITY_BLOCK",
    "DIVERGED_REVIEW",
]
ThermalStateLiteral = Literal["NORMAL", "WARN", "CRITICAL"]
PriorityLiteral = Literal["critical", "high", "normal", "low"]


class StrictRequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ErrorDetailModel(BaseModel):
    code: str
    message: str
    detail: Any = None
    request_id: str


class ErrorEnvelopeModel(BaseModel):
    error: ErrorDetailModel


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class UpstreamMetaModel(BaseModel):
    repo: str
    license: str
    copyright: str
    commit: str
    short_commit: str
    vendored_file_count: int
    provenance_verified: bool


class PiHardwareDefaultsModel(BaseModel):
    total_ram_mb: int
    os_reserve_mb: int
    max_ai_ram_mb: int
    effective_ram_budget_mb: int
    thermal_warn_c: float
    thermal_critical_c: float
    lease_timeout_seconds: float
    max_payload_bytes: int
    max_json_depth: int
    max_dag_nodes: int
    sqlite_busy_timeout_ms: int
    replay_cache_max_entries: int


class MetaResponse(BaseModel):
    service: str
    version: str
    target_hardware: str
    upstream: UpstreamMetaModel
    defaults: PiHardwareDefaultsModel
    supported_node_kinds: list[str]
    preset_count: int


class PresetSummaryModel(BaseModel):
    id: str
    title: str
    short_label: str
    category: str
    upstream_ref: str
    expected_upstream_status: VerdictLiteral
    expected_guard_status: VerdictLiteral
    severity_dot: Literal["none", "amber", "rose"]
    summary: str
    tags: list[str]


class PresetsListResponse(BaseModel):
    presets: list[PresetSummaryModel]


class PiResourcePolicyModel(StrictRequestModel):
    """All optional fields default to None so omitted values inherit live from Settings."""

    total_ram_mb: int | None = Field(default=None, ge=512, le=16384)
    os_reserve_mb: int | None = Field(default=None, ge=256, le=4096)
    max_ai_ram_mb: int | None = Field(default=None, ge=256, le=8192)
    thermal_warn_c: float | None = Field(default=None, ge=40.0, le=95.0)
    thermal_critical_c: float | None = Field(default=None, ge=45.0, le=100.0)
    lease_timeout_seconds: float | None = Field(default=None, ge=1.0, le=3600.0)
    max_payload_bytes: int | None = Field(default=None, ge=256, le=65536)
    max_json_depth: int | None = Field(default=None, ge=2, le=64)
    max_dag_nodes: int | None = Field(default=None, ge=2, le=256)
    enable_model_slot_mutex: bool | None = None
    enable_thermal_backpressure: bool | None = None
    enable_step_checkpoints: bool | None = None


class CustomNodeModel(StrictRequestModel):
    id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=64)
    kind: str = Field(default="tiny_inference", max_length=32)
    ram_mb: int = Field(default=256, ge=16, le=8192)
    duration_ms: float = Field(default=12.0, ge=0.1, le=5000.0)
    priority: PriorityLiteral = "normal"
    model_slot: str | None = Field(default=None, max_length=64)
    depends_on: list[str] = Field(default_factory=list, max_length=16)
    run_if_confidence_below: float | None = Field(default=None, ge=0.0, le=1.0)
    emitted_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    thermal_delta_c: float = Field(default=1.2, ge=0.0, le=25.0)


class InspectPresetRequest(StrictRequestModel):
    preset_id: str = Field(min_length=1, max_length=128)
    policy_overrides: PiResourcePolicyModel | None = None


class InspectCustomRequest(StrictRequestModel):
    nodes: list[CustomNodeModel] = Field(min_length=1, max_length=256)
    inject_power_loss_at_step: int | None = Field(default=None, ge=0, le=255)
    ambient_temp_c: float = Field(default=62.0, ge=20.0, le=100.0)
    payload_mode: Literal["strict_json", "raw_pickle_probe", "non_finite_json", "deep_json"] = "strict_json"
    raw_payload_override: str | None = None
    policy: PiResourcePolicyModel | None = None


class PolicyCheckModel(BaseModel):
    rule_id: str
    label: str
    target_ref: str
    status: VerdictLiteral
    detail: str


class LogEntryModel(BaseModel):
    ts: str
    level: str
    message: str


class DagStageModel(BaseModel):
    id: str
    label: str
    kind: str
    status: str
    ram_mb: int
    detail: str


class HardwareTelemetryModel(BaseModel):
    ram_peak_mb: int
    ram_budget_mb: int
    thermal_c: float
    thermal_warn_c: float
    thermal_critical_c: float
    thermal_state: ThermalStateLiteral
    sensor_source: str


class EngineOutcomeModel(BaseModel):
    engine: str
    engine_version: str
    status: VerdictLiteral
    badge_label: str
    accepted: bool
    security_compliant: bool
    reason_code: str
    summary: str
    error_class: str | None = None
    error_message: str | None = None
    recovered_pct: float
    oom_breaches: int
    sqlite_commits: int
    latency_ms: float
    logs: list[LogEntryModel]
    policy_checks: list[PolicyCheckModel]
    warnings: list[str]


class DiffSummaryModel(BaseModel):
    verdict_changed: bool
    delta_classification: DeltaClassificationLiteral
    summary: str
    latency_delta_ms: float


class RedactionSpanModel(BaseModel):
    category: str
    start: int
    end: int
    original_length: int
    replacement: str


class InspectionResponse(BaseModel):
    preset_id: str | None = None
    title: str
    upstream_ref: str | None = None
    hardware_telemetry: HardwareTelemetryModel
    dag_stages: list[DagStageModel]
    upstream: EngineOutcomeModel
    guard: EngineOutcomeModel
    diff_summary: DiffSummaryModel
    redacted_audit_log: str
    redactions: list[RedactionSpanModel]


class ResourceSimConfig(StrictRequestModel):
    workload_count: int = Field(default=16, ge=4, le=48)
    max_ai_ram_mb: int | None = Field(default=None, ge=512, le=3072)
    ambient_temp_c: float = Field(default=68.0, ge=45.0, le=90.0)
    thermal_warn_c: float | None = Field(default=None, ge=50.0, le=90.0)
    thermal_critical_c: float | None = Field(default=None, ge=55.0, le=98.0)
    heavy_model_ratio: float = Field(default=0.5, ge=0.1, le=0.9)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)


class WalSimConfig(StrictRequestModel):
    batch_tasks: int = Field(default=120, ge=20, le=400)
    crash_rate: float = Field(default=0.2, ge=0.05, le=0.5)
    rounds: int = Field(default=3, ge=1, le=5)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)


class LabSimulateRequest(StrictRequestModel):
    resource: ResourceSimConfig = Field(default_factory=ResourceSimConfig)
    wal_durability: WalSimConfig = Field(default_factory=WalSimConfig)


class LabSimulateResponse(BaseModel):
    resource_simulation: dict[str, Any]
    wal_durability_benchmark: dict[str, Any]


class SecurityAuditRequest(StrictRequestModel):
    raw_payload: str | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    log_text: str | None = None
    broker_url: str | None = Field(default=None, max_length=512)
    record_replay: bool = False
    reset_replay_cache: bool = False


class SecurityFindingModel(BaseModel):
    rule_id: str
    target_ref: str
    severity: str
    status: VerdictLiteral
    detail: str


class SerializationGuardModel(BaseModel):
    checked: bool
    pickle_detected: bool
    strict_json_valid: bool | None = None
    status: VerdictLiteral
    detail: str


class ReplayGuardModel(BaseModel):
    checked: bool
    idempotency_key: str | None = None
    replayed: bool
    recorded: bool
    seen_count: int
    cache_size: int
    cache_capacity: int
    cache_scope: Literal["audit_sandbox"] = "audit_sandbox"
    status: VerdictLiteral


class RedactionOutputModel(BaseModel):
    redacted_text: str
    sanitized_broker_url: str | None = None
    total_redactions: int
    categories_triggered: list[str]
    spans: list[RedactionSpanModel]
    supported_classes_count: int


class SecurityAuditResponse(BaseModel):
    overall_status: VerdictLiteral
    risk_score: int
    findings: list[SecurityFindingModel]
    serialization_guard: SerializationGuardModel
    replay_guard: ReplayGuardModel
    redaction: RedactionOutputModel


class BenchmarkProvenanceModel(BaseModel):
    upstream_commit: str
    upstream_meta_verified: bool
    sealed_datasets_external: bool
    sealed_dataset_count: int = 0
    metrics_sha256: str | None = None
    source_hashes_verified: bool = False
    drifted_files: list[str] = Field(default_factory=list)


class Tier1ConformanceModel(BaseModel):
    serverlessworkflow_total: int
    cwl_total: int
    nab_streams_total: int
    nab_total_rows_scanned: int = 0
    nab_windows_evaluated: int = 0
    nab_guard_passed: int | None = None
    nab_fallback_skipped_pct: float = 0.0
    nab_guard_oom_breaches: int = 0
    upstream_supported_pct: float
    guard_supported_pct: float
    unexpected_errors: int = 0
    latency_paired_cases: int | None = None
    upstream_p95_ms: float
    guard_p95_ms: float
    suites: list[dict[str, Any]] = Field(default_factory=list)


class Tier2Pi4BFaultsModel(BaseModel):
    power_loss_recovery_pct: float
    ram_4gb_zero_oom_pct: float
    thermal_80c_safety_sla_pct: float
    pickle_rce_blocked_pct: float
    cascade_branch_savings_pct: float
    upstream_vuln_count: int
    guard_vuln_count: int
    cases: list[dict[str, Any]] = Field(default_factory=list)


class Tier3ResilienceRedactionModel(BaseModel):
    wal_commit_reduction_pct: float
    wal_crash_recovery_pct: float
    wal_upstream_recovery_pct: float | None = None
    wal_recovery_verified: bool | None = None
    wal_clean_parity_ok: bool
    wal_clean_parity_fingerprint: str | None = None
    dos_checks_blocked: int
    dos_checks_total: int
    dos_bounds_block_pct: float
    redaction_secret_recall_pct: float
    redaction_benign_fpr_pct: float
    redaction_secret_cases: int
    redaction_benign_decoys: int
    redaction_supported_classes: int = 15


class BenchmarksResponse(BaseModel):
    status: Literal["available", "pending"]
    verification_status: str = "pending"
    overall_pass: bool = False
    generated_at: str | None = None
    ci_gates: dict[str, bool] = Field(default_factory=dict)
    provenance: BenchmarkProvenanceModel
    tier1_workflow_conformance: Tier1ConformanceModel | None = None
    tier2_pi4b_faults: Tier2Pi4BFaultsModel | None = None
    tier3_resilience_redaction: Tier3ResilienceRedactionModel | None = None
