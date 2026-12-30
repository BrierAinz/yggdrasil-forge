"""Endpoints para descubrir y seleccionar modelos registrados."""

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.services.arch_specs import capacidades_ui
from app.services.model_registry import ModelRegistry

router = APIRouter()
registry = ModelRegistry()


def _registry_fresco() -> ModelRegistry:
    # El Model Manager reescribe models.yaml al registrar descargas; recargar
    # en cada request (el YAML es diminuto) evita servir un catálogo viejo.
    registry.load()
    return registry


@router.get("/models")
async def list_models(
    kind: str | None = Query(default=None, description="checkpoint | lora | vae"),
    quantization: str | None = Query(default=None, description="FP16, FP8, INT8, INT4, ..."),
    min_vram_gb: float | None = Query(default=None, ge=0),
    max_vram_gb: float | None = Query(default=None, ge=0),
) -> list[dict[str, Any]]:
    return _registry_fresco().filter(
        kind=kind,
        quantization=quantization,
        min_vram_gb=min_vram_gb,
        max_vram_gb=max_vram_gb,
    )


@router.get("/models/recommend")
async def recommend(
    available_vram_gb: float = Query(..., gt=0, description="Available VRAM in GB"),
    kind: str | None = Query(default="checkpoint", description="Preferred model type"),
) -> dict[str, Any] | None:
    return _registry_fresco().recommend(available_vram_gb=available_vram_gb, kind=kind)


@router.get("/models/families")
async def list_families(
    kind: str = Query(default="checkpoint", description="checkpoint | lora | vae"),
) -> list[dict[str, Any]]:
    return _registry_fresco().families(kind=kind)


@router.get("/models/controlnets")
async def list_controlnets() -> list[dict[str, Any]]:
    "List installed ControlNets and their inferred signal types."
    from app.services.generation_engine import GenerationEngine

    entradas = _registry_fresco().filter(kind="controlnet")
    return [
        {
            "name": e.get("name"),
            "path": e.get("path"),
            "type": GenerationEngine._controlnet_type_of(e),
            "family": e.get("family"),
        }
        for e in entradas
    ]


@router.get("/models/{name}/compatible")
async def compatible(name: str) -> dict[str, Any]:
    result = _registry_fresco().compatible(name)
    if result is None:
        raise HTTPException(status_code=404, detail=f"Modelo '{name}' no registrado")
    # M3: capacidades de UI por familia (qué controles aplican y defaults
    # recomendados). Se agrega acá, en el router, para no acoplar el registry
    # a arch_specs.
    familia = result["model"].get("family")
    result["capabilities"] = capacidades_ui(familia)
    # El motor sabe injertar ControlNet en diffusion-only, pero solo sirve un
    # artefacto de la MISMA arquitectura (uno de SDXL sobre un UNET de flux2
    # falla dentro de ComfyUI; el motor lo rechaza con 422). Si no hay ninguno
    # compatible instalado no ofrecemos el panel: sería un control condenado a
    # fallar, y aparece solo cuando el usuario descargue uno. Las familias
    # all-in-one conservan su comportamiento histórico (siempre True).
    if result["capabilities"].get("diffusion_only"):
        result["capabilities"]["supports_controlnet"] = _hay_controlnet_compatible(familia)
    return result


def _hay_controlnet_compatible(familia: str | None) -> bool:
    """¿Hay algún ControlNet instalado de la arquitectura de ``familia``?"""
    from app.services.model_registry import FAMILY_ARCH

    arch = FAMILY_ARCH.get(familia or "")
    if arch is None:
        return False
    return any(
        FAMILY_ARCH.get(entry.get("family") or "") == arch
        for entry in _registry_fresco().filter(kind="controlnet")
    )
