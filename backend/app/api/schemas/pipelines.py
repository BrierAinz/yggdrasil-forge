"""Versioned API contracts for pipeline orchestration."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class PipelineStagePayload(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    operator: str = Field(min_length=1, max_length=64)
    operator_version: str = Field(default='1', min_length=1, max_length=32)
    needs: list[str] = Field(default_factory=list, max_length=100)
    config: dict[str, Any] = Field(default_factory=dict)
    gates: list[str] = Field(default_factory=list, max_length=100)


class PipelineRecipePayload(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1)
    description: str = Field(default='', max_length=500)
    stages: list[PipelineStagePayload] = Field(min_length=1, max_length=100)


class PipelinePlanRequest(BaseModel):
    recipe_id: str = Field(min_length=1, max_length=64)
    recipe_version: int = Field(default=1, ge=1)
    inputs: dict[str, Any] = Field(default_factory=dict)
    gate_status: dict[str, bool] = Field(default_factory=dict)
    workspace: str | None = Field(default='planned', min_length=1, max_length=240)


class PipelineRunRequest(PipelinePlanRequest):
    workspace: str | None = Field(default=None, max_length=240)
    priority: int = Field(default=0, ge=-100, le=100)
    force: bool = False


class PipelineGateDecisionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    gate_status: dict[str, bool] = Field(min_length=1, max_length=100)
    evidence: dict[str, Any] = Field(default_factory=dict)


class PipelineStageRunResponse(BaseModel):
    id: int
    run_id: str
    stage_id: str
    operator: str
    operator_version: str
    attempt: int
    status: str
    inputs: dict[str, Any]
    outputs: dict[str, Any]
    error: dict[str, Any] | None = None
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    started_iso: str
    finished_iso: str | None = None


class PipelineRunResponse(BaseModel):
    run_id: str
    recipe_id: str
    recipe_version: int
    recipe_fingerprint: str
    input_fingerprint: str
    inputs: dict[str, Any]
    workspace: str
    status: str
    priority: int
    pause_requested: bool
    cancel_requested: bool
    created_iso: str
    updated_iso: str
    started_iso: str | None = None
    finished_iso: str | None = None
    rolled_back_iso: str | None = None
    error: dict[str, Any] | None = None
    parent_run_id: str | None = None
    lease_active: bool = False
    lease_heartbeat_iso: str | None = None
    lease_expires_iso: str | None = None
    stages: list[PipelineStageRunResponse] = Field(default_factory=list)


class PipelineRunCreatedResponse(BaseModel):
    admission_state: Literal['queued'] = 'queued'
    deduplicated: bool
    run: PipelineRunResponse


class PipelineEventResponse(BaseModel):
    sequence: int
    run_id: str
    stage_id: str | None = None
    type: str
    payload: dict[str, Any]
    created_iso: str
