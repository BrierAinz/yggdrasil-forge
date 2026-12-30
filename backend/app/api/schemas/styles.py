"""Contratos de estilos de prompt."""

from pydantic import BaseModel, Field


class StyleCreate(BaseModel):
    name: str = Field(..., min_length=1, description="Style name.")
    positive_suffix: str = Field(
        ...,
        min_length=1,
        description="Positive prompt suffix.",
    )
    negative: str = Field(default="", description="Optional negative prompt suffix.")
    description: str = Field(default="", description="Optional description.")


class StyleOut(BaseModel):
    id: str
    name: str
    positive_suffix: str
    negative: str
    description: str
    builtin: bool


class StylesListResponse(BaseModel):
    styles: list[StyleOut]


class DeleteResponse(BaseModel):
    deleted: str


DeleteResponse.__module__ = "app.routers.styles"
