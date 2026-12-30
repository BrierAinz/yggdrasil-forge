"""Contratos de workflows ComfyUI."""

from typing import Any

from pydantic import BaseModel, Field


class WorkflowCreate(BaseModel):
    name: str = Field(
        ...,
        min_length=1,
        max_length=50,
        description="Workflow name.",
    )
    graph: dict[str, Any] = Field(..., description="ComfyUI graph.")


class WorkflowOut(BaseModel):
    name: str
    builtin: bool
    content: str


class WorkflowListItem(BaseModel):
    name: str
    builtin: bool
    has_placeholders: bool


class WorkflowsListResponse(BaseModel):
    workflows: list[WorkflowListItem]


class RunWorkflowResponse(BaseModel):
    prompt_id: str
