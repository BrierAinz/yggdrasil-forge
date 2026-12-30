"""Contratos de presets de generación."""

from pydantic import BaseModel, Field


class PresetParams(BaseModel):
    "Generation settings to save."

    model: str = Field(default="", description="Checkpoint model.")
    loras: list[str] = Field(default_factory=list, description="LoRA list.")
    vae: str = Field(default="", description="Selected VAE.")
    sampler: str = Field(default="", description="Sampler.")
    scheduler: str = Field(default="", description="Scheduler.")
    clip_skip: int = Field(default=1, description="CLIP skip.")
    cfg: float = Field(default=7.0, description="CFG scale.")
    steps: int = Field(default=20, description="Inference steps.")
    width: int = Field(default=512, description="Image width.")
    height: int = Field(default=512, description="Image height.")
    negative_prompt: str = Field(default="", description="Negative prompt.")


class PresetCreate(BaseModel):
    name: str = Field(..., min_length=1, description="Preset name.")
    params: dict[str, object] = Field(
        ...,
        description="Complete generation settings.",
    )


class PresetOut(BaseModel):
    id: str
    name: str
    params: dict[str, object]


class PresetsListResponse(BaseModel):
    presets: list[PresetOut]


class DeleteResponse(BaseModel):
    deleted: str


DeleteResponse.__module__ = "app.routers.generation_presets"
