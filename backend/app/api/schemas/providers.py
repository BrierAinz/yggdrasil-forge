"""HTTP contracts for provider discovery and audited imports."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ProviderCatalogEntry(BaseModel):
    capabilities: dict[str, Any]
    health: dict[str, Any]
    circuit: str


class ManualImportRequest(BaseModel):
    source_path: str = Field(min_length=1, max_length=4096)
    workspace: str = Field(default='manual-imports', min_length=1, max_length=255)


class ProviderExecutionSummary(BaseModel):
    execution_id: str
    provider_name: str
    operation: str
    status: str
    request: dict[str, Any]
    response: dict[str, Any]
    error: dict[str, Any] | None
    external_id: str | None
    workspace_rel: str
    created_iso: str
    started_iso: str
    finished_iso: str | None


class ProviderExecutionDetail(ProviderExecutionSummary):
    artifacts: list[dict[str, Any]]
