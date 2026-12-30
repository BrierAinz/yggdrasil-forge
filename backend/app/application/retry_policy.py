"""Explicit retry taxonomy shared by durable pipeline work.

Retry decisions are data, not implicit ``except Exception`` behavior.  Callers
must name the phase that failed so validation/QA/provider failures do not get
collapsed into one ambiguous bucket.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum
from typing import Any

from app.domain.generation_broker import (
    GenerationClaimLostError,
    GenerationJobStateError,
    GpuLeaseLostError,
)
from app.domain.providers import (
    ProviderRequestError,
    ProviderTransientError,
    ProviderUnavailableError,
)
from app.services.comfyui_client import ComfyUIUnavailable, ComfyUIValidationError


class RetryClass(str, Enum):
    CANCELLED = "cancelled"
    INVALID_REQUEST = "invalid_request"
    TRANSIENT_PROVIDER = "transient_provider"
    TIMEOUT = "timeout"
    RESOURCE_LOST = "resource_lost"
    QA_REJECTED = "qa_rejected"
    INVALID_OUTPUT = "invalid_output"
    EXECUTION_FAILURE = "execution_failure"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class RetryDecision:
    retry_class: RetryClass
    retryable: bool
    reason: str
    provider: str | None = None
    hard_cancel: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "retry_class": self.retry_class.value,
            "retryable": self.retryable,
            "reason": self.reason,
            "provider": self.provider,
            "hard_cancel": self.hard_cancel,
        }


class ClassifiedOperationError(RuntimeError):
    """Operator failure carrying an auditable retry decision."""

    def __init__(self, message: str, decision: RetryDecision, *, cause_type: str) -> None:
        super().__init__(message)
        self.decision = decision
        self.cause_type = cause_type

    def to_error(self) -> dict[str, Any]:
        return {
            "code": "classified_failure",
            "type": self.cause_type,
            "message": str(self),
            **self.decision.to_dict(),
            "safe_to_retry": self.decision.retryable,
        }


def classify_retry(
    exc: BaseException,
    *,
    phase: str,
    provider: str | None = None,
) -> RetryDecision:
    """Return the retry contract for one concrete failure.

    ``phase`` is deliberately explicit.  A ``ValueError`` during request
    construction is permanent, while the same Python type raised by print QA
    means a newly generated candidate may legitimately be tried again.
    """

    if isinstance(exc, asyncio.CancelledError):
        return RetryDecision(RetryClass.CANCELLED, False, "operation cancelled", provider)
    if phase == "qa":
        return RetryDecision(
            RetryClass.QA_REJECTED,
            True,
            "candidate failed deterministic technical QA",
            provider,
        )
    if phase == "output":
        return RetryDecision(
            RetryClass.INVALID_OUTPUT,
            True,
            "provider output was missing or unusable",
            provider,
        )
    if isinstance(exc, (ComfyUIValidationError, ProviderRequestError, ValueError)):
        return RetryDecision(
            RetryClass.INVALID_REQUEST,
            False,
            "provider request or local generation configuration is invalid",
            provider,
        )
    if isinstance(exc, (ComfyUIUnavailable, ProviderUnavailableError, ProviderTransientError)):
        return RetryDecision(
            RetryClass.TRANSIENT_PROVIDER,
            True,
            "provider is temporarily unavailable",
            provider,
            hard_cancel=provider == "comfyui",
        )
    if isinstance(exc, TimeoutError):
        return RetryDecision(
            RetryClass.TIMEOUT,
            True,
            "operation exceeded its bounded timeout",
            provider,
            hard_cancel=provider == "comfyui",
        )
    if isinstance(exc, (GenerationClaimLostError, GpuLeaseLostError)):
        return RetryDecision(
            RetryClass.RESOURCE_LOST,
            True,
            "durable ownership fence was lost",
            provider,
        )
    if isinstance(exc, GenerationJobStateError):
        message = str(exc).casefold()
        if "cancel" in message:
            return RetryDecision(
                RetryClass.CANCELLED,
                False,
                "generation was cancelled",
                provider,
            )
        return RetryDecision(
            RetryClass.EXECUTION_FAILURE,
            False,
            "generation entered an invalid durable state",
            provider,
        )
    if phase == "generation":
        return RetryDecision(
            RetryClass.EXECUTION_FAILURE,
            True,
            "provider execution failed after a valid submission",
            provider,
            hard_cancel=provider == "comfyui",
        )
    return RetryDecision(
        RetryClass.UNKNOWN,
        False,
        "failure is not classified as safe to retry",
        provider,
    )


def generation_error_decision(error: dict[str, Any]) -> RetryDecision:
    """Classify one persisted durable generation failure without parsing strings."""
    code = str(error.get("code") or "").strip().lower()
    provider = "comfyui"
    if code == "validation":
        return RetryDecision(
            RetryClass.INVALID_REQUEST,
            False,
            "ComfyUI rejected the submitted workflow",
            provider,
        )
    if code == "unavailable":
        return RetryDecision(
            RetryClass.TRANSIENT_PROVIDER,
            True,
            "ComfyUI is temporarily unavailable",
            provider,
            hard_cancel=True,
        )
    if code == "timeout":
        return RetryDecision(
            RetryClass.TIMEOUT,
            True,
            "ComfyUI generation exceeded its bounded timeout",
            provider,
            hard_cancel=True,
        )
    if code in {"execution", "interrupted"}:
        return RetryDecision(
            RetryClass.EXECUTION_FAILURE,
            True,
            "ComfyUI accepted the workflow but execution did not complete",
            provider,
            hard_cancel=True,
        )
    if code in {"claim_lost", "gpu_lease_lost"}:
        return RetryDecision(
            RetryClass.RESOURCE_LOST,
            True,
            "durable ownership was lost before completion",
            provider,
        )
    return RetryDecision(
        RetryClass.UNKNOWN,
        False,
        "generation failure is not classified as safe to retry",
        provider,
    )


def classified_error(
    exc: BaseException,
    *,
    phase: str,
    provider: str | None = None,
) -> ClassifiedOperationError:
    return ClassifiedOperationError(
        str(exc) or type(exc).__name__,
        classify_retry(exc, phase=phase, provider=provider),
        cause_type=type(exc).__name__,
    )
