"""Default process-local worker wired to the canonical SQLite broker state."""

from __future__ import annotations

from typing import Any

from app.application.generation.broker import ClientFactory, GenerationBroker
from app.persistence.database import Database
from app.persistence.generation_broker_repository import GenerationBrokerRepository
from app.persistence.paths import database_path
from app.services.comfyui_client import ComfyUIClient


class GenerationBrokerRuntime:
    def __init__(
        self,
        database: Database | None = None,
        *,
        client_factory: ClientFactory = ComfyUIClient,
        worker_id: str | None = None,
    ) -> None:
        self.database = database or Database(database_path())
        self.repository = GenerationBrokerRepository(self.database)
        self.broker = GenerationBroker(
            self.repository,
            client_factory=client_factory,
            worker_id=worker_id,
        )

    async def start(self) -> list[str]:
        return await self.broker.start()

    async def stop(self) -> None:
        await self.broker.stop()

    def state(self) -> dict[str, Any]:
        return self.broker.state()


runtime = GenerationBrokerRuntime()
