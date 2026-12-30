"""Contratos de operaciones de imagen y exportación."""

from pydantic import BaseModel, Field, field_validator


class UpscaleBody(BaseModel):
    factor: int = 2

    @field_validator("factor")
    @classmethod
    def _check_factor(cls, value: int) -> int:
        if value not in (2, 3, 4):
            raise ValueError("factor debe ser 2, 3 o 4")
        return value


class UpscaleResult(BaseModel):
    filename: str
    width: int
    height: int


class ExportBody(BaseModel):
    dest: str | None = None
    title: str = "Yggdrasil Forge — Galería"
    thumb_width: int = Field(default=400, ge=100, le=1200)
    quality: int = Field(default=80, ge=1, le=100)

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("title no puede estar vacío")
        if len(value) > 200:
            raise ValueError("title demasiado largo (máx 200)")
        return value


class ExportResult(BaseModel):
    dest: str
    title: str
    images: int
    skipped: int
    size_bytes: int
