"""Contratos de la biblioteca de personajes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class LoraSpec(BaseModel):
    "A LoRA associated with a character."

    name: str = Field(..., min_length=1, description="LoRA name.")
    strength: float = Field(..., description="LoRA strength from 0.1 to 1.5.")


LoraSpec.__module__ = "app.routers.characters"


class CharacterDefaults(BaseModel):
    "Optional character generation defaults."

    width: int | None = Field(default=None, gt=0, description="Width.")
    height: int | None = Field(default=None, gt=0, description="Height.")
    steps: int | None = Field(default=None, gt=0, description="Steps.")
    cfg: float | None = Field(default=None, gt=0, description="CFG scale.")
    sampler: str | None = Field(default=None, description="Sampler.")
    scheduler: str | None = Field(default=None, description="Scheduler.")
    clip_skip: int | None = Field(default=None, ge=1, le=12, description="CLIP skip.")
    vae: str | None = Field(default=None, description="VAE.")
    seed: int | None = Field(default=None, description="Seed.")


class CharacterCreate(BaseModel):
    "Create a character."

    name: str = Field(..., min_length=1, description="Character name.")
    description: str = Field(default="", description="Optional description.")
    model: str | None = Field(default=None, description="Optional checkpoint.")
    trigger: str = Field(default="", description="Optional trigger word.")
    loras: list[LoraSpec] = Field(default_factory=list, description="LoRA list.")
    negative: str = Field(default="", description="Negative prompt.")
    defaults: dict[str, Any] = Field(
        default_factory=dict,
        description="Default generation settings.",
    )
    variants: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Outfit or style variants with label, prompt_add and loras.",
    )


class CharacterUpdate(BaseModel):
    "Partial update of an existing character."

    name: str | None = Field(default=None, min_length=1)
    description: str | None = None
    model: str | None = None
    trigger: str | None = None
    loras: list[LoraSpec] | None = None
    negative: str | None = None
    defaults: dict[str, Any] | None = None
    variants: list[dict[str, Any]] | None = None


class CharacterOut(BaseModel):
    id: str
    name: str
    description: str
    model: str | None
    trigger: str
    loras: list[LoraSpec]
    negative: str
    defaults: dict[str, Any]
    variants: list[dict[str, Any]] = Field(default_factory=list)


class CharactersListResponse(BaseModel):
    characters: list[CharacterOut]


class DeleteResponse(BaseModel):
    deleted: str


DeleteResponse.__module__ = "app.routers.characters"


class ImportRequest(BaseModel):
    "An exported batch of characters."

    characters: list[dict[str, Any]] = Field(default_factory=list)
    overwrite: bool = False


class ImportResult(BaseModel):
    imported: list[str]
    skipped: list[str]
    errors: list[dict[str, str]]


class ThumbnailOut(BaseModel):
    character_id: str
    thumbnail: str | None
