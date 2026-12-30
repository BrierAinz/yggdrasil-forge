"""Environment-aware provider runtime without import-time database writes."""

from __future__ import annotations

import os
from dataclasses import dataclass

from app.adapters.providers.landscape import LandscapeProvider
from app.adapters.providers.comfyui import ComfyUIProvider
from app.adapters.providers.local_tools import (
    ManifestDeliveryProvider,
    OpenRasterProvider,
    PillowToolsProvider,
)
from app.adapters.providers.manual_import import ManualImportProvider
from app.adapters.providers.seedream import SeedreamProvider
from app.application.providers.registry import ProviderRegistry
from app.application.providers.service import ProviderService
from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from app.persistence.paths import artifact_root, database_path, workspace_root
from app.persistence.provider_repository import ProviderExecutionRepository


@dataclass(frozen=True)
class ProviderRuntime:
    database: Database
    repository: ProviderExecutionRepository
    registry: ProviderRegistry
    service: ProviderService


_runtime_key: tuple[str, str, str, str] | None = None
_runtime: ProviderRuntime | None = None


def _build() -> ProviderRuntime:
    db = Database(database_path())
    store = ArtifactStore(db, artifact_root(db.path))
    registry = ProviderRegistry()
    registry.register(ComfyUIProvider())
    registry.register(LandscapeProvider())
    registry.register(SeedreamProvider())
    registry.register(ManualImportProvider())
    registry.register(PillowToolsProvider())
    registry.register(OpenRasterProvider())
    registry.register(ManifestDeliveryProvider())
    repository = ProviderExecutionRepository(db)
    repository.recover_orphans()
    service = ProviderService(registry, repository, store, workspace_root())
    return ProviderRuntime(db, repository, registry, service)


def get_provider_runtime() -> ProviderRuntime:
    """Reuse circuit state while respecting per-test and portable environment paths."""
    global _runtime, _runtime_key
    key = (
        str(database_path()),
        str(artifact_root(database_path())),
        str(workspace_root()),
        os.getenv('FORJA_IMPORT_ROOTS', ''),
    )
    if _runtime is None or _runtime_key != key:
        _runtime = _build()
        _runtime_key = key
    return _runtime
