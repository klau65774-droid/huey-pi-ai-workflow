"""Domain-specific error hierarchy for huey-pi-ai-workflow."""

from __future__ import annotations

from typing import Any


class HueyPiError(Exception):
    """Base domain exception with structured HTTP mapping metadata."""

    code: str = "BAD_REQUEST"
    status_code: int = 400

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.detail = detail


class InvalidPolicyConfigError(HueyPiError):
    code = "INVALID_POLICY_CONFIG"
    status_code = 400


class InvalidWorkflowGraphError(HueyPiError):
    code = "INVALID_WORKFLOW_GRAPH"
    status_code = 400


class PresetNotFoundError(HueyPiError):
    code = "PRESET_NOT_FOUND"
    status_code = 404


class PayloadBudgetError(HueyPiError):
    code = "PAYLOAD_TOO_LARGE"
    status_code = 413


class UnsafeSerializationError(HueyPiError):
    code = "UNSAFE_SERIALIZATION"
    status_code = 400


class RamBudgetExceededError(HueyPiError):
    code = "RAM_BUDGET_EXCEEDED"
    status_code = 400


class ThermalCriticalError(HueyPiError):
    code = "THERMAL_CRITICAL"
    status_code = 503


class ReplayCacheExhaustedError(HueyPiError):
    code = "REPLAY_CACHE_EXHAUSTED"
    status_code = 429
