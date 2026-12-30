"""Shared types for generation orchestration."""

from typing import Any, TypeAlias

JsonObject: TypeAlias = dict[str, Any]
Workflow: TypeAlias = dict[str, JsonObject]
