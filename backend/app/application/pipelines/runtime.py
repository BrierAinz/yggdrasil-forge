"""Default local pipeline runtime wired to R2 persistence."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.application.apparel.recipe import apparel_v1_recipe, apparel_v1_selected_recipe
from app.application.design_batches import design_batch_recipe, design_candidate_recipe
from app.application.pipelines.engine import PipelineEngine
from app.application.pipelines.operators import default_operator_registry, synthetic_recipe
from app.application.pipelines.scheduler import PipelineScheduler
from app.persistence.artifacts import ArtifactStore
from app.persistence.database import Database
from app.persistence.paths import artifact_root, database_path, workspace_root
from app.persistence.pipeline_repository import PipelineRepository


class PipelineRuntime:
    def __init__(self, database: Database | None = None) -> None:
        self.database = database or Database(database_path())
        self.repository = PipelineRepository(self.database)
        self.operators = default_operator_registry()
        self.artifacts = ArtifactStore(self.database, artifact_root(self.database.path))
        self.engine = PipelineEngine(
            self.repository,
            self.operators,
            self.artifacts,
            workspace_root(),
        )
        self.scheduler = PipelineScheduler(self.engine)
        self._initialized = False
        self._started_iso: str | None = None
        self._recovered_run_ids: list[str] = []
        self._auto_resumed_run_ids: list[str] = []

    def initialize(self) -> None:
        if self._initialized:
            return
        self.engine.register_recipe(synthetic_recipe())
        self.engine.register_recipe(apparel_v1_recipe())
        self.engine.register_recipe(apparel_v1_selected_recipe())
        self.engine.register_recipe(design_candidate_recipe(1))
        self.engine.register_recipe(design_candidate_recipe())
        self.engine.register_recipe(design_batch_recipe(7))
        self.engine.register_recipe(design_batch_recipe())
        self._initialized = True

    async def start(self) -> list[str]:
        self.initialize()
        was_started = bool(self.scheduler.state()["started"])
        recovered = await self.scheduler.start()
        auto_resumed: list[str] = []
        unattended_versions = {7, design_batch_recipe().version}
        for run_id in recovered:
            run = self.repository.get_run(run_id, include_stages=False)
            if (
                run["recipe_id"] != "design-batch-v1"
                or int(run["recipe_version"]) not in unattended_versions
            ):
                continue
            # The unattended parent recreates/reuses durable candidate child runs.
            # Child runs recovered as paused are retried only when their persisted
            # error is explicitly classified as safe by the parent orchestrator.
            resumed = self.engine.resume(run_id)
            await self.scheduler.submit(run_id, int(resumed["priority"]))
            auto_resumed.append(run_id)
        if not was_started:
            self._started_iso = datetime.now(timezone.utc).isoformat()
            self._recovered_run_ids = list(recovered)
            self._auto_resumed_run_ids = auto_resumed
        return recovered

    async def stop(self) -> None:
        await self.scheduler.stop()

    def recovery_state(self) -> dict[str, Any]:
        return {
            "started_iso": self._started_iso,
            "run_ids": list(self._recovered_run_ids),
            "count": len(self._recovered_run_ids),
            "auto_resumed_run_ids": list(self._auto_resumed_run_ids),
            "auto_resumed_count": len(self._auto_resumed_run_ids),
        }


runtime = PipelineRuntime()
