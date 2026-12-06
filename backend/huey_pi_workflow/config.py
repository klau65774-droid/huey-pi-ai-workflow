"""Typed runtime settings for Raspberry Pi 4B (4GB RAM) embedded AI workflow guardrails."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "http://127.0.0.1:4173",
    "http://localhost:4173",
)

SUPPORTED_NODE_KINDS: tuple[str, ...] = (
    "sensor_ingest",
    "tiny_inference",
    "heavy_inference",
    "rag_lookup",
    "fusion",
    "safety_actuator",
    "background_index",
)

HARD_API_BODY_BYTES = 131_072
HARD_FIELD_BYTES = 65_536


class Settings(BaseSettings):
    """Environment-driven settings backed by HUEY_PI_* variables."""

    model_config = SettingsConfigDict(
        env_prefix="HUEY_PI_",
        extra="ignore",
        case_sensitive=False,
    )

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    cors_origins: str = ",".join(DEFAULT_CORS_ORIGINS)
    log_level: str = "INFO"

    # Raspberry Pi 4B (4 GB RAM) hardware guardrail defaults
    total_ram_mb: int = Field(default=4096, ge=512, le=16384)
    os_reserve_mb: int = Field(default=1024, ge=256, le=4096)
    max_ai_ram_mb: int = Field(default=2560, ge=256, le=8192)
    thermal_warn_c: float = Field(default=75.0, ge=40.0, le=95.0)
    thermal_critical_c: float = Field(default=80.0, ge=45.0, le=100.0)
    lease_timeout_seconds: float = Field(default=30.0, ge=1.0, le=3600.0)
    max_payload_bytes: int = Field(default=65536, ge=256, le=HARD_FIELD_BYTES)
    max_json_depth: int = Field(default=12, ge=2, le=64)
    max_dag_nodes: int = Field(default=64, ge=2, le=256)
    sqlite_busy_timeout_ms: int = Field(default=5000, ge=100, le=60000)
    replay_cache_max_entries: int = Field(default=4096, ge=16, le=65536)
    enable_model_slot_mutex: bool = True
    enable_thermal_backpressure: bool = True
    enable_step_checkpoints: bool = True

    @field_validator("cors_origins")
    @classmethod
    def _reject_wildcard(cls, value: str) -> str:
        parts = [p.strip() for p in value.split(",") if p.strip()]
        if "*" in parts:
            raise ValueError("Wildcard '*' CORS origin is disallowed.")
        return ",".join(parts)

    @property
    def cors_origin_list(self) -> list[str]:
        return [p.strip() for p in self.cors_origins.split(",") if p.strip()]

    @property
    def effective_ram_budget_mb(self) -> int:
        usable = max(256, self.total_ram_mb - self.os_reserve_mb)
        return min(self.max_ai_ram_mb, usable)


def get_backend_root() -> Path:
    """Return the backend/ package root (works in repo checkout and installed wheel)."""
    return Path(__file__).resolve().parent.parent


def get_repo_root() -> Path:
    """Return the repository root if present, otherwise backend root."""
    backend_root = get_backend_root()
    candidate = backend_root.parent
    if (candidate / "docs").exists() or (candidate / "benchmarks").exists():
        return candidate
    return backend_root


def get_upstream_baseline_dir() -> Path:
    """Locate vendored unmodified coleifer/huey baseline."""
    backend_candidate = get_backend_root() / "upstream_baseline"
    if backend_candidate.exists():
        return backend_candidate
    pkg_candidate = Path(__file__).resolve().parent / "upstream_baseline"
    return pkg_candidate


def get_bundled_samples_dir() -> Path:
    """Locate package-internal bundled smoke samples (sdist/wheel safe)."""
    return Path(__file__).resolve().parent / "bundled_samples"
