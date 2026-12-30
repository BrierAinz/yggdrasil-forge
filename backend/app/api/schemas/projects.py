"""Contratos de proyectos creativos."""

from typing import Literal

from pydantic import BaseModel, Field


class PrepareProjectRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    negative_prompt: str = Field(default="", max_length=8000)
    stage: Literal["concept", "production"] = "concept"
    collection_id: str | None = Field(default=None, max_length=64)
    design_id: str | None = Field(default=None, max_length=64)
