"""Contratos de generación compartidos por API interactiva y agentes."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.domain.generation import CONTROLNET_TYPE_ALIASES, CONTROLNET_TYPE_BY_ALIAS


class LoraSpec(BaseModel):
    name: str
    strength: float = Field(default=1.0, ge=0.1, le=1.5)


# FastAPI desambigua este nombre contra ``characters.LoraSpec`` usando el
# módulo. Conservamos la identidad histórica para que el componente OpenAPI
# siga llamándose ``app__routers__generation__LoraSpec`` durante R1.
LoraSpec.__module__ = "app.routers.generation"


class ControlSpec(BaseModel):
    "ControlNet signal. Use canny to detect edges or omit preprocessing for a prepared control map."

    image_name: str
    strength: float = 1.0
    preprocess: str | None = None
    type: str | None = None
    model: str | None = None

    @field_validator("preprocess")
    @classmethod
    def _validate_preprocess(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if value != "canny":
            raise ValueError('preprocess debe ser None o "canny"')
        return value

    @field_validator("type")
    @classmethod
    def _validate_type(cls, value: str | None) -> str | None:
        if value is None:
            return value
        normalized = CONTROLNET_TYPE_BY_ALIAS.get(value.strip().lower())
        if normalized is None:
            known = ", ".join(sorted(CONTROLNET_TYPE_ALIASES))
            raise ValueError(f"type debe ser None o uno de: {known}")
        return normalized


class GenerationRequest(BaseModel):
    prompt: str
    negative_prompt: str = ""
    model: str | None = None
    width: int = 1024
    height: int = 1024
    steps: int = 30
    cfg: float = 7.0
    seed: int | None = None
    sampler: str | None = None
    scheduler: str | None = None
    steps_override: int | None = None
    cfg_override: float | None = None
    sampler_override: str | None = None
    scheduler_override: str | None = None
    clip_skip: int | None = Field(default=None, ge=1, le=12)
    vae: str | None = None
    loras: list[LoraSpec] = Field(default_factory=list)
    control: ControlSpec | None = None
    controls: list[ControlSpec] = Field(default_factory=list)
    group_id: str | None = None
    project_id: str | None = Field(default=None, max_length=64)
    collection_id: str | None = Field(default=None, max_length=64)
    design_id: str | None = Field(default=None, max_length=64)
    project_stage: Literal["concept", "production"] = "concept"
    priority: str = "normal"
    character: str | None = Field(
        default=None,
        description=(
            "Character ID for inherited model and prompt defaults."
        ),
    )
    variant: str | None = Field(
        default=None,
        description=(
            "Character variant ID for additional prompt text and LoRAs."
        ),
    )

    @field_validator("priority")
    @classmethod
    def _validate_priority(cls, value: str) -> str:
        if value not in ("normal", "front"):
            raise ValueError("priority debe ser 'normal' o 'front'")
        return value

    @field_validator("group_id")
    @classmethod
    def _validate_group_id(cls, value: str | None) -> str | None:
        if value is None:
            return value
        stripped = value.strip()
        if not stripped or len(stripped) > 64:
            raise ValueError("group_id debe ser no-vacío y de máximo 64 caracteres")
        return stripped

    @field_validator("controls")
    @classmethod
    def _validate_controls_max(cls, value: list[ControlSpec]) -> list[ControlSpec]:
        if len(value) > 4:
            raise ValueError("controls admite como maximo 4 señales")
        return value

    def all_controls(self) -> list[ControlSpec]:
        out: list[ControlSpec] = []
        if self.control is not None:
            out.append(self.control)
        out.extend(self.controls)
        if len(out) > 4:
            raise ValueError("control + controls no pueden sumar mas de 4 señales")
        return out


class GenerationResponse(BaseModel):
    prompt_id: str
