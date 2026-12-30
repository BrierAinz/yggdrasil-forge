"""Contratos del administrador de modelos."""

from pydantic import BaseModel, Field, HttpUrl


class DownloadRequest(BaseModel):
    url: HttpUrl
    kind: str = Field(..., pattern=r"^(checkpoint|lora|vae|controlnet)$")
    filename: str | None = None
