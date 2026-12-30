"""Contratos de generación cloud."""

from pydantic import BaseModel, field_validator

from app.domain.cloud import SEEDREAM_SIZES


class CloudGenerationRequest(BaseModel):
    prompt: str
    size: str = "2k"

    @field_validator("prompt")
    @classmethod
    def _prompt_no_vacio(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("prompt no puede estar vacío")
        return value

    @field_validator("size")
    @classmethod
    def _size_valido(cls, value: str) -> str:
        if value not in SEEDREAM_SIZES:
            raise ValueError(f"size debe ser uno de {sorted(SEEDREAM_SIZES)}")
        return value


class CloudGenerationResponse(BaseModel):
    filename: str
    prompt_id: str
