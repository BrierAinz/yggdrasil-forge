"""Provider and creative-tool contracts independent from concrete SDKs."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Protocol


class ProviderError(Exception):
    """Base error for a provider operation."""


class ProviderNotFoundError(ProviderError):
    """The requested provider is not registered."""


class ProviderUnavailableError(ProviderError):
    """The provider cannot currently accept work."""


class ProviderRequestError(ProviderError):
    """The request is invalid and must not be retried."""


class ProviderTransientError(ProviderError):
    """A temporary failure may be retried when the operation is idempotent."""


class ProviderCircuitOpenError(ProviderUnavailableError):
    """Calls are blocked after repeated transient failures."""


class ProviderCategory(str, Enum):
    IMAGE_PROVIDER = 'image_provider'
    UPSCALER = 'upscaler'
    RASTER_OPERATOR = 'raster_operator'
    EDITABLE_EXPORTER = 'editable_exporter'
    DELIVERY_EXPORTER = 'delivery_exporter'


@dataclass(frozen=True)
class OperationCapability:
    name: str
    idempotent: bool
    description: str

    def to_dict(self) -> dict[str, Any]:
        return {
            'name': self.name,
            'idempotent': self.idempotent,
            'description': self.description,
        }


@dataclass(frozen=True)
class ProviderCapabilities:
    name: str
    display_name: str
    adapter_version: str
    categories: tuple[ProviderCategory, ...]
    operations: tuple[OperationCapability, ...]
    input_formats: tuple[str, ...] = ()
    output_formats: tuple[str, ...] = ()
    sizes: tuple[str, ...] = ()
    supports_transparency: bool = False
    supports_seed: bool = False
    supports_references: bool = False
    cost_known: bool = False
    limits: dict[str, int | float | str] = field(default_factory=dict)

    def operation(self, name: str) -> OperationCapability:
        for operation in self.operations:
            if operation.name == name:
                return operation
        raise ProviderRequestError(
            f"provider {self.name!r} does not support operation {name!r}"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            'name': self.name,
            'display_name': self.display_name,
            'adapter_version': self.adapter_version,
            'categories': [item.value for item in self.categories],
            'operations': [item.to_dict() for item in self.operations],
            'input_formats': list(self.input_formats),
            'output_formats': list(self.output_formats),
            'sizes': list(self.sizes),
            'supports_transparency': self.supports_transparency,
            'supports_seed': self.supports_seed,
            'supports_references': self.supports_references,
            'cost_known': self.cost_known,
            'limits': self.limits,
        }


@dataclass(frozen=True)
class ProviderHealth:
    status: str
    configured: bool
    available: bool
    version: str | None = None
    latency_ms: float | None = None
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            'status': self.status,
            'configured': self.configured,
            'available': self.available,
            'version': self.version,
            'latency_ms': self.latency_ms,
            'reason': self.reason,
        }


@dataclass(frozen=True)
class ProviderArtifact:
    path: Path
    role: str = 'output'
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderResult:
    outputs: dict[str, Any] = field(default_factory=dict)
    artifacts: tuple[ProviderArtifact, ...] = ()
    external_id: str | None = None


class ProviderAdapter(Protocol):
    capabilities: ProviderCapabilities

    async def health(self, *, probe: bool = False) -> ProviderHealth: ...

    async def execute(
        self,
        operation: str,
        payload: dict[str, Any],
        workspace: Path,
    ) -> ProviderResult: ...


class ImageProvider(Protocol):
    async def generate(self, payload: dict[str, Any], workspace: Path) -> ProviderResult: ...


class Upscaler(Protocol):
    async def upscale(self, payload: dict[str, Any], workspace: Path) -> ProviderResult: ...


class RasterOperator(Protocol):
    async def apply(self, payload: dict[str, Any], workspace: Path) -> ProviderResult: ...


class EditableExporter(Protocol):
    async def export_editable(
        self, payload: dict[str, Any], workspace: Path
    ) -> ProviderResult: ...


class DeliveryExporter(Protocol):
    async def export_delivery(
        self, payload: dict[str, Any], workspace: Path
    ) -> ProviderResult: ...
