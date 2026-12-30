"""Contratos de la API síncrona para agentes."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.api.schemas.generation import ControlSpec, LoraSpec


class AgentGenerateRequest(BaseModel):
    "Blocking image generation request with an explicit timeout and no queue priority."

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
    timeout: float = Field(default=600.0, gt=0, le=3600)
    character: str | None = Field(
        default=None,
        description=(
            "Library character ID. Missing generation settings inherit character defaults."
        ),
    )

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


class AgentGenerateResponse(BaseModel):
    prompt_id: str
    images: list[str]
    image_urls: list[str]
    seed: int | None = None
    elapsed_s: float


class AgentDesignBatchRequest(BaseModel):
    "High-level batch brief for candidate designs."

    brief: str = Field(min_length=3, max_length=4000)
    count: int = Field(default=10, ge=1, le=20)
    product: str = Field(default="t-shirt", min_length=1, max_length=100)
    directions: list[str] = Field(default_factory=list, max_length=20)
    negative_prompt: str = Field(default="", max_length=4000)
    model: str | None = None
    width: int = Field(default=1024, ge=256, le=4096)
    height: int = Field(default=1024, ge=256, le=4096)
    steps: int = Field(default=30, ge=1, le=150)
    cfg: float = Field(default=7.0, gt=0, le=100)
    seed: int | None = None
    retries: int = Field(default=5, ge=0, le=5)
    timeout_per_design: float = Field(default=600.0, gt=0, le=3600)
    target_width_px: int = Field(default=5316, ge=256, le=20_000)
    target_height_px: int = Field(default=5906, ge=256, le=20_000)
    dpi: int = Field(default=300, ge=72, le=2400)
    artwork_maximum_cm: float = Field(default=45.0, gt=0, le=200)
    background_tolerance: int = Field(default=36, ge=5, le=120)
    priority: int = Field(default=20, ge=-100, le=100)
    force: bool = False

    @field_validator("directions")
    @classmethod
    def _validate_directions(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value]
        if any(not item or len(item) > 500 for item in cleaned):
            raise ValueError("directions contiene una direccion vacia o demasiado larga")
        return cleaned


class AgentDesignBatchCreatedResponse(BaseModel):
    admission_state: Literal['queued'] = 'queued'
    run_id: str
    recipe_id: str
    recipe_version: int
    status: str
    deduplicated: bool
    status_url: str


class AgentDesignBatchStatusResponse(BaseModel):
    run_id: str
    recipe_id: str
    recipe_version: int
    status: str
    brief: str
    requested: int
    completed: int
    failed: int
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    review_board_url: str | None = None
    manifest_url: str | None = None
    error: dict[str, Any] | None = None


class AgentSequenceRequest(BaseModel):
    "Scene and duration for a rendered sequence."

    scene: str = Field(
        min_length=1,
        description="Base scene in English. This takes precedence over shot directions.",
    )
    beats: list[str] = Field(
        default_factory=list,
        description="Optional shot directions. Omit to cycle through default camera angles.",
    )
    duration_s: float = Field(gt=0, le=600)
    seconds_per_image: float = Field(default=5.0, gt=0, le=60)
    crossfade_s: float = Field(default=0.6, ge=0, le=5)
    dim: float = Field(default=0.15, ge=0, le=0.6)
    width: int = Field(default=768, ge=256, le=2048)
    height: int = Field(default=1344, ge=256, le=2048)
    out_width: int = Field(default=1080, ge=256, le=2160)
    out_height: int = Field(default=1920, ge=256, le=3840)
    steps: int = Field(default=22, ge=1, le=150)
    model: str | None = None
    seed: int | None = None
    cache_key: str | None = Field(
        default=None,
        max_length=64,
        description="Reuse images cached for the same scene.",
    )
    force: bool = Field(
        default=False,
        description="Ignore cached images and regenerate.",
    )
    timeout: float = Field(default=600.0, gt=0, le=3600)
    character: str | None = None


class AgentSequenceResponse(BaseModel):
    video: str
    video_url: str
    images: list[str]
    image_urls: list[str]
    n_images: int
    reused: int
    elapsed_s: float
