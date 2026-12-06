"""8 deterministic Raspberry Pi 4B (4GB RAM) embedded AI workflow presets."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .dag_runtime import FaultInjectionConfig, WorkflowNodeSpec

VerdictLiteral = Literal["PASSED", "BLOCKED", "VULNERABLE", "FAILED", "ERROR"]


@dataclass(frozen=True)
class WorkflowPreset:
    id: str
    title: str
    short_label: str
    category: str
    upstream_ref: str
    expected_upstream_status: VerdictLiteral
    expected_guard_status: VerdictLiteral
    severity_dot: Literal["none", "amber", "rose"]
    summary: str
    tags: tuple[str, ...]
    nodes: tuple[WorkflowNodeSpec, ...]
    faults: FaultInjectionConfig


BUILTIN_PRESETS: tuple[WorkflowPreset, ...] = (
    WorkflowPreset(
        id="power_loss_recovery",
        title="Power-Loss Task Recovery (huey/storage.py:948)",
        short_label="Power-Loss Task Recovery",
        category="durability",
        upstream_ref="huey/storage.py:936-948",
        expected_upstream_status="VULNERABLE",
        expected_guard_status="PASSED",
        severity_dot="none",
        summary=(
            "Simulates abrupt Raspberry Pi 4B power loss during the Fuse stage. Unmodified "
            "SqliteStorage.dequeue() already executed DELETE before task completion, permanently losing "
            "the in-flight AI task; Guard reclaims the expired SQLite WAL lease and resumes from step 3."
        ),
        tags=("SQLite WAL", "Power-Loss", "Lease/ACK"),
        nodes=(
            WorkflowNodeSpec(
                id="ingest",
                label="Ingest",
                kind="sensor_ingest",
                ram_mb=140,
                duration_ms=4.2,
                priority="high",
                thermal_delta_c=0.4,
            ),
            WorkflowNodeSpec(
                id="tiny_vlm",
                label="TinyVLM",
                kind="tiny_inference",
                ram_mb=680,
                duration_ms=14.8,
                priority="high",
                model_slot="slot_tiny_vlm",
                depends_on=("ingest",),
                emitted_confidence=0.88,
                thermal_delta_c=2.4,
            ),
            WorkflowNodeSpec(
                id="fallback_slm",
                label="[Fallback]",
                kind="heavy_inference",
                ram_mb=1780,
                duration_ms=48.0,
                priority="normal",
                model_slot="slot_heavy_slm",
                depends_on=("tiny_vlm",),
                run_if_confidence_below=0.75,
                thermal_delta_c=5.2,
            ),
            WorkflowNodeSpec(
                id="fuse",
                label="Fuse",
                kind="fusion",
                ram_mb=320,
                duration_ms=6.5,
                priority="high",
                depends_on=("tiny_vlm", "fallback_slm"),
                thermal_delta_c=1.1,
            ),
            WorkflowNodeSpec(
                id="actuate",
                label="Actuate",
                kind="safety_actuator",
                ram_mb=120,
                duration_ms=2.8,
                priority="critical",
                depends_on=("fuse",),
                thermal_delta_c=0.3,
            ),
        ),
        faults=FaultInjectionConfig(
            inject_power_loss_at_step=3,
            ambient_temp_c=64.2,
            payload_mode="strict_json",
        ),
    ),
    WorkflowPreset(
        id="ram_4gb_model_slot_guard",
        title="4GB RAM Model-Slot Guard (huey/consumer.py:86)",
        short_label="4GB RAM Model-Slot Guard",
        category="memory_governor",
        upstream_ref="huey/consumer.py:86-145",
        expected_upstream_status="VULNERABLE",
        expected_guard_status="PASSED",
        severity_dot="none",
        summary=(
            "Co-schedules a 1,820 MB quantized SLM alongside a 960 MB Vision detector on a 4 GB Pi 4B "
            "(2,560 MB AI budget after 1,024 MB OS reserve). Upstream launches both concurrently (2,780 MB -> OOM); "
            "Guard evicts cold model slots strictly under 2,560 MB."
        ),
        tags=("4GB RAM", "Model Slot", "Zero-OOM"),
        nodes=(
            WorkflowNodeSpec(
                id="cam_capture",
                label="CamFrame",
                kind="sensor_ingest",
                ram_mb=160,
                duration_ms=3.5,
                priority="high",
                thermal_delta_c=0.5,
            ),
            WorkflowNodeSpec(
                id="vision_det",
                label="VisionONNX",
                kind="tiny_inference",
                ram_mb=960,
                duration_ms=19.0,
                priority="high",
                model_slot="slot_vision_onnx",
                depends_on=("cam_capture",),
                emitted_confidence=0.61,
                thermal_delta_c=3.2,
            ),
            WorkflowNodeSpec(
                id="slm_reason",
                label="SLM-Q4",
                kind="heavy_inference",
                ram_mb=1820,
                duration_ms=42.0,
                priority="normal",
                model_slot="slot_slm_q4",
                depends_on=("cam_capture",),
                thermal_delta_c=4.8,
            ),
            WorkflowNodeSpec(
                id="merge_alert",
                label="AlertOut",
                kind="safety_actuator",
                ram_mb=180,
                duration_ms=3.1,
                priority="critical",
                depends_on=("vision_det", "slm_reason"),
                thermal_delta_c=0.4,
            ),
        ),
        faults=FaultInjectionConfig(
            ambient_temp_c=61.0,
            payload_mode="strict_json",
            concurrent_burst=2,
        ),
    ),
    WorkflowPreset(
        id="thermal_80c_throttle",
        title="80°C Thermal Throttle & Safety SLA",
        short_label="80°C Thermal Throttle",
        category="thermal_governor",
        upstream_ref="thermal_zone0 / huey/consumer.py",
        expected_upstream_status="VULNERABLE",
        expected_guard_status="PASSED",
        severity_dot="amber",
        summary=(
            "Pi 4B SoC enters 81.5°C critical thermal throttling. Upstream keeps running heavy low-priority "
            "background indexing at full load, starving critical safety actuation; Guard sheds non-critical "
            "stages immediately so critical safety alerts stay 100% on-time."
        ),
        tags=("80°C Throttle", "Backpressure", "Safety SLA"),
        nodes=(
            WorkflowNodeSpec(
                id="temp_sensor",
                label="SensorPoll",
                kind="sensor_ingest",
                ram_mb=110,
                duration_ms=2.4,
                priority="critical",
                thermal_delta_c=0.3,
            ),
            WorkflowNodeSpec(
                id="bg_reindex",
                label="BgReindex",
                kind="background_index",
                ram_mb=620,
                duration_ms=55.0,
                priority="low",
                model_slot="slot_bg_embed",
                depends_on=("temp_sensor",),
                thermal_delta_c=6.5,
            ),
            WorkflowNodeSpec(
                id="heavy_summary",
                label="LogSummary",
                kind="heavy_inference",
                ram_mb=1120,
                duration_ms=46.0,
                priority="normal",
                model_slot="slot_slm_q4",
                depends_on=("temp_sensor",),
                thermal_delta_c=5.5,
            ),
            WorkflowNodeSpec(
                id="safety_cutoff",
                label="SafetyRelay",
                kind="safety_actuator",
                ram_mb=120,
                duration_ms=2.0,
                priority="critical",
                depends_on=("temp_sensor",),
                thermal_delta_c=0.2,
            ),
        ),
        faults=FaultInjectionConfig(
            ambient_temp_c=81.5,
            payload_mode="strict_json",
            concurrent_burst=3,
        ),
    ),
    WorkflowPreset(
        id="pickle_rce_blocker",
        title="Pickle RCE Blocker (huey/serializer.py:31)",
        short_label="Pickle RCE Blocker",
        category="security",
        upstream_ref="huey/serializer.py:5,28,31",
        expected_upstream_status="VULNERABLE",
        expected_guard_status="BLOCKED",
        severity_dot="rose",
        summary=(
            "Injects an inert __reduce__ pickle sentinel into the local queue payload. Unmodified "
            "huey.Serializer().deserialize() invokes __reduce__ automatically (RCE surface); "
            "Guard detects the pickle protocol header and blocks execution before deserialization."
        ),
        tags=("Anti-Pickle", "RFC 8259", "Zero-RCE"),
        nodes=(
            WorkflowNodeSpec(
                id="ingest_payload",
                label="QueueIngest",
                kind="sensor_ingest",
                ram_mb=128,
                duration_ms=3.0,
                priority="high",
            ),
            WorkflowNodeSpec(
                id="dispatch_ai",
                label="EdgeInfer",
                kind="tiny_inference",
                ram_mb=420,
                duration_ms=11.0,
                priority="normal",
                depends_on=("ingest_payload",),
            ),
        ),
        faults=FaultInjectionConfig(
            ambient_temp_c=57.0,
            payload_mode="raw_pickle_probe",
        ),
    ),
    WorkflowPreset(
        id="confidence_cascade_dag",
        title="Confidence Cascade DAG (huey/api.py:895)",
        short_label="Confidence Cascade DAG",
        category="dag_routing",
        upstream_ref="huey/api.py:517-519,895-899",
        expected_upstream_status="FAILED",
        expected_guard_status="PASSED",
        severity_dot="none",
        summary=(
            "Runs an edge vision-audio cascade where TinyVLM achieves 0.91 confidence (>= 0.75 threshold). "
            "Upstream Task.then() only supports unconditional linear chains (no fan-in or conditional skip); "
            "Guard skips the 1.8 GB Fallback SLM cleanly and completes fan-in fusion."
        ),
        tags=("DAG Fan-In", "Cascade Skip", "ARM CPU Save"),
        nodes=(
            WorkflowNodeSpec(
                id="frame_in",
                label="FrameIn",
                kind="sensor_ingest",
                ram_mb=150,
                duration_ms=3.2,
                priority="high",
                thermal_delta_c=0.4,
            ),
            WorkflowNodeSpec(
                id="tiny_cls",
                label="TinyVLM",
                kind="tiny_inference",
                ram_mb=540,
                duration_ms=12.4,
                priority="high",
                model_slot="slot_tiny_vlm",
                depends_on=("frame_in",),
                emitted_confidence=0.91,
                thermal_delta_c=1.8,
            ),
            WorkflowNodeSpec(
                id="heavy_vlm",
                label="[Fallback]",
                kind="heavy_inference",
                ram_mb=1850,
                duration_ms=64.0,
                priority="normal",
                model_slot="slot_heavy_vlm",
                depends_on=("tiny_cls",),
                run_if_confidence_below=0.75,
                thermal_delta_c=6.0,
            ),
            WorkflowNodeSpec(
                id="rag_ctx",
                label="EdgeRAG",
                kind="rag_lookup",
                ram_mb=140,
                duration_ms=5.6,
                priority="high",
                depends_on=("frame_in",),
                thermal_delta_c=0.5,
            ),
            WorkflowNodeSpec(
                id="fuse_out",
                label="Fuse",
                kind="fusion",
                ram_mb=220,
                duration_ms=4.5,
                priority="high",
                depends_on=("tiny_cls", "heavy_vlm", "rag_ctx"),
                thermal_delta_c=0.7,
            ),
            WorkflowNodeSpec(
                id="actuate_gpio",
                label="Actuate",
                kind="safety_actuator",
                ram_mb=96,
                duration_ms=2.1,
                priority="critical",
                depends_on=("fuse_out",),
                thermal_delta_c=0.2,
            ),
        ),
        faults=FaultInjectionConfig(
            ambient_temp_c=59.5,
            payload_mode="strict_json",
        ),
    ),
    WorkflowPreset(
        id="sqlite_wal_burst",
        title="SQLite WAL Burst & SD-Card Wear Guard",
        short_label="SQLite WAL Burst",
        category="storage_resilience",
        upstream_ref="huey/storage.py:851-948",
        expected_upstream_status="VULNERABLE",
        expected_guard_status="PASSED",
        severity_dot="none",
        summary=(
            "Simulates a burst of edge telemetry tasks hitting SQLite on a Pi 4B microSD card. Unmodified "
            "SqliteStorage issues per-task autocommits (high write amplification); Guard batches enqueue "
            "and checkpoints in WAL mode with synchronous=NORMAL & temp_store=MEMORY."
        ),
        tags=("SD-Card Wear", "WAL Batch", "SQLite"),
        nodes=(
            WorkflowNodeSpec(id="burst_1", label="Sensor-A", kind="sensor_ingest", ram_mb=96, duration_ms=2.0, priority="high"),
            WorkflowNodeSpec(id="burst_2", label="Sensor-B", kind="sensor_ingest", ram_mb=96, duration_ms=2.0, priority="high"),
            WorkflowNodeSpec(id="burst_3", label="Denoise", kind="tiny_inference", ram_mb=320, duration_ms=7.5, priority="normal", model_slot="slot_denoise", depends_on=("burst_1", "burst_2")),
            WorkflowNodeSpec(id="burst_4", label="Anomaly", kind="tiny_inference", ram_mb=340, duration_ms=8.2, priority="high", model_slot="slot_anomaly", depends_on=("burst_3",)),
            WorkflowNodeSpec(id="burst_5", label="EmitMQTT", kind="safety_actuator", ram_mb=110, duration_ms=2.6, priority="critical", depends_on=("burst_4",)),
        ),
        faults=FaultInjectionConfig(
            ambient_temp_c=60.0,
            payload_mode="strict_json",
            concurrent_burst=4,
        ),
    ),
    WorkflowPreset(
        id="cyclic_dag_guard",
        title="Cyclic DAG & Non-Finite JSON DoS Guard",
        short_label="Cyclic DAG Guard",
        category="dos_protection",
        upstream_ref="DAG Cycle + RFC 8259 §6",
        expected_upstream_status="VULNERABLE",
        expected_guard_status="BLOCKED",
        severity_dot="amber",
        summary=(
            "Submits a cyclic workflow dependency graph (step_a -> step_b -> step_a) with non-finite "
            "overflow float payload (1e400). Upstream queues recursively with no cycle check; "
            "Guard rejects the cycle deterministically before enqueueing a single SQLite row."
        ),
        tags=("Cycle Guard", "DoS Budget", "RFC 8259"),
        nodes=(
            WorkflowNodeSpec(id="step_a", label="Loop-A", kind="tiny_inference", ram_mb=320, duration_ms=10.0, depends_on=("step_b",)),
            WorkflowNodeSpec(id="step_b", label="Loop-B", kind="tiny_inference", ram_mb=320, duration_ms=10.0, depends_on=("step_a",)),
        ),
        faults=FaultInjectionConfig(
            ambient_temp_c=56.0,
            payload_mode="strict_json",
        ),
    ),
    WorkflowPreset(
        id="clean_parity_flow",
        title="Clean Parity Flow (Pi 4B Baseline Parity)",
        short_label="Clean Parity Flow",
        category="parity",
        upstream_ref="coleifer/huey@7ea73730 parity",
        expected_upstream_status="PASSED",
        expected_guard_status="PASSED",
        severity_dot="none",
        summary=(
            "Executes a clean 3-stage linear IoT edge AI workflow (Ingest -> TinyAudio -> Alert) well "
            "inside Pi 4B 4GB RAM and thermal ceilings with zero faults, confirming 100% functional parity."
        ),
        tags=("Parity", "Linear", "Clean Pi 4B"),
        nodes=(
            WorkflowNodeSpec(id="mic_in", label="MicPCM", kind="sensor_ingest", ram_mb=96, duration_ms=2.5, priority="high", thermal_delta_c=0.2),
            WorkflowNodeSpec(id="wake_onnx", label="WakeONNX", kind="tiny_inference", ram_mb=240, duration_ms=8.5, priority="high", model_slot="slot_wake", depends_on=("mic_in",), emitted_confidence=0.95, thermal_delta_c=1.0),
            WorkflowNodeSpec(id="led_notify", label="GPIO-LED", kind="safety_actuator", ram_mb=64, duration_ms=1.5, priority="critical", depends_on=("wake_onnx",), thermal_delta_c=0.1),
        ),
        faults=FaultInjectionConfig(
            ambient_temp_c=54.0,
            payload_mode="strict_json",
        ),
    ),
)

PRESET_MAP: dict[str, WorkflowPreset] = {preset.id: preset for preset in BUILTIN_PRESETS}
