"""Registro de modelos: checkpoints, LoRAs, VAEs y variantes cuantizadas.

El registro se carga desde un YAML (por defecto ``data/models.yaml`` relativo
a la raíz del proyecto, o desde la variable de entorno ``FORJA_MODELS_YAML``).
Cada entrada describe un artefacto descargable o ya presente en volumen, con
metadatos de cuantización y requerimientos de VRAM.
"""

from __future__ import annotations

import builtins
import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, field_validator

DEFAULT_YAML = Path(__file__).resolve().parents[3] / "data" / "models.yaml"

QUANTIZATION_BITS: dict[str, float | None] = {
    "FP16": 16,
    "FP8": 8,
    "INT8": 8,
    "INT4": 4,
    "Q4_K_M": 4,
    "Q5_K_M": 5,
    "Q6_K": 6,
    "Q8_0": 8,
}

# Familia → arquitectura base. Modelos de la misma arquitectura comparten
# LoRAs y VAEs (Illustrious/Pony/NoobAI son fine-tunes de SDXL).
FAMILY_ARCH: dict[str, str] = {
    "sd15": "sd15",
    "sdxl": "sdxl",
    "illustrious": "sdxl",
    "pony": "sdxl",
    "noobai": "sdxl",
    "flux1": "flux1",
    "flux2-klein": "flux2-klein",
    "anima": "anima",
    "zimage": "zimage",
}

# Etiquetas para mostrar en la UI.
FAMILY_LABELS: dict[str, str] = {
    "sd15": "Stable Diffusion 1.x",
    "sdxl": "Stable Diffusion XL",
    "illustrious": "Illustrious",
    "pony": "Pony Diffusion",
    "noobai": "NoobAI",
    "flux1": "Flux.1",
    "flux2-klein": "Flux.2 Klein",
    "anima": "Anima",
    "zimage": "ZImage",
}


class ModelEntry(BaseModel):
    """Un modelo registrado."""

    name: str
    kind: str = Field(..., pattern=r"^(checkpoint|lora|vae|controlnet|embedding|clip|unet|other)$")
    path: str
    family: str | None = None
    quantization: str = "FP16"
    vram_min_gb: float = Field(..., ge=0)
    recommended_batch: int = Field(default=1, ge=1)
    tags: list[str] = Field(default_factory=list)
    source_url: str | None = None
    description: str = ""

    @field_validator("quantization", mode="before")
    @classmethod
    def _normalize_quantization(cls, value: str) -> str:
        return value.upper().strip()


class ModelRegistry:
    """Carga y consulta el catálogo de modelos desde YAML."""

    def __init__(self, yaml_path: str | os.PathLike[str] | None = None) -> None:
        configured_path: str | os.PathLike[str]
        if yaml_path is not None:
            configured_path = yaml_path
        else:
            configured_path = os.getenv("FORJA_MODELS_YAML") or DEFAULT_YAML
        self.yaml_path = Path(configured_path)
        self._entries: builtins.list[ModelEntry] = []
        self.load()

    def load(self) -> None:
        """Carga el YAML. Si no existe, el registro queda vacío."""
        self._entries = []
        if not self.yaml_path.exists():
            return
        with self.yaml_path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        for raw in data.get("models", []):
            self._entries.append(ModelEntry(**raw))

    def list(self) -> builtins.list[dict[str, Any]]:
        """Devuelve todas las entradas serializadas."""
        return [e.model_dump() for e in self._entries]

    def filter(
        self,
        kind: str | None = None,
        quantization: str | None = None,
        min_vram_gb: float | None = None,
        max_vram_gb: float | None = None,
        tags: builtins.list[str] | None = None,
    ) -> builtins.list[dict[str, Any]]:
        """Filtra el catálogo por criterios combinados."""
        results = self._entries
        if kind:
            results = [e for e in results if e.kind.lower() == kind.lower()]
        if quantization:
            results = [e for e in results if e.quantization.lower() == quantization.lower()]
        if min_vram_gb is not None:
            results = [e for e in results if e.vram_min_gb >= min_vram_gb]
        if max_vram_gb is not None:
            results = [e for e in results if e.vram_min_gb <= max_vram_gb]
        if tags:
            results = [e for e in results if any(t in e.tags for t in tags)]
        return [e.model_dump() for e in results]

    def recommend(
        self,
        available_vram_gb: float,
        kind: str | None = "checkpoint",
    ) -> dict[str, Any] | None:
        """Recomienda el modelo más adecuado para la VRAM disponible.

        Prioriza modelos que entren en la VRAM disponible. Entre los que
        encajan, prefiere menor cuantización (más precisa). Si ninguno encaja,
        devuelve el de menor requerimiento con una advertencia implícita.
        """
        candidates = self._entries
        if kind:
            candidates = [e for e in candidates if e.kind.lower() == kind.lower()]
        if not candidates:
            return None

        def _score(entry: ModelEntry) -> tuple[float, float, float, float]:
            fits = entry.vram_min_gb <= available_vram_gb
            bits = QUANTIZATION_BITS.get(entry.quantization, 16) or 16
            if fits:
                # Entre los que entran: primero los que entran (0 < 1),
                # luego mayor precision (bits mas altos → -bits mas bajo),
                # luego menor VRAM como desempate.
                return (0.0, -bits, 0.0, entry.vram_min_gb)
            # Si ninguno entra, el docstring promete devolver el de menor
            # requerimiento. Marcamos el grupo "no entra" con (1.0) y dentro
            # de el priorizamos menor VRAM, ignorando precision (no nos
            # sirve un FP16 si igual no corre).
            return (1.0, 0.0, entry.vram_min_gb, 0)

        best = min(candidates, key=_score)
        return best.model_dump()

    def get(self, name: str) -> dict[str, Any] | None:
        """Busca un modelo por nombre exacto."""
        for entry in self._entries:
            if entry.name.lower() == name.lower():
                return entry.model_dump()
        return None

    def families(self, kind: str = "checkpoint") -> builtins.list[dict[str, Any]]:
        """Agrupa los modelos de un tipo por familia para la UI."""
        groups: dict[str, builtins.list[dict[str, Any]]] = {}
        for entry in self._entries:
            if entry.kind.lower() != kind.lower():
                continue
            key = entry.family or "sin-clasificar"
            groups.setdefault(key, []).append(entry.model_dump())
        return [
            {
                "family": key,
                "label": FAMILY_LABELS.get(key, "Sin clasificar" if key == "sin-clasificar" else key),
                "models": models,
            }
            for key, models in sorted(groups.items())
        ]

    def compatible(self, name: str) -> dict[str, Any] | None:
        """LoRAs y VAEs compatibles con la arquitectura del modelo dado.

        Los artefactos sin familia se incluyen marcados como inciertos, para
        que la UI los ofrezca en un grupo aparte en vez de ocultarlos.
        """
        base = self.get(name)
        if base is None:
            return None
        base_arch = FAMILY_ARCH.get(base.get("family") or "")

        def _bucket(kind: str) -> dict[str, builtins.list[dict[str, Any]]]:
            sure: builtins.list[dict[str, Any]] = []
            unsure: builtins.list[dict[str, Any]] = []
            for entry in self._entries:
                if entry.kind.lower() != kind:
                    continue
                arch = FAMILY_ARCH.get(entry.family or "")
                if arch is not None and base_arch is not None and arch == base_arch:
                    sure.append(entry.model_dump())
                elif entry.family is None or FAMILY_ARCH.get(entry.family) is None:
                    # Artefacto sin familia declarada, o con familia que el
                    # backend aún no sabe mapear a una arquitectura. Por
                    # simetría con el docstring ("artefactos inciertos en
                    # grupo aparte"), los incluimos acá en vez de
                    # ocultarlos al usuario.
                    unsure.append(entry.model_dump())
            return {"compatible": sure, "sin_clasificar": unsure}

        return {
            "model": base,
            "arch": base_arch,
            "loras": _bucket("lora"),
            "vaes": _bucket("vae"),
        }
