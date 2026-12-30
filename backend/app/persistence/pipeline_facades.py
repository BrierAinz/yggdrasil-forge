"""Narrow, compatibility-preserving views over :mod:`pipeline_repository`.

These facades are deliberately thin.  They establish extraction seams for the
next refactor while keeping ``PipelineRepository`` as the current runtime
implementation and preserving every existing transaction boundary.
"""

from __future__ import annotations

import builtins
from typing import Any, TYPE_CHECKING

from app.domain.pipelines import RecipeDefinition

if TYPE_CHECKING:
    from app.persistence.pipeline_repository import PipelineRepository


class RecipeRepositoryFacade:
    def __init__(self, repository: PipelineRepository) -> None:
        self._repository = repository

    def save(self, recipe: RecipeDefinition) -> bool:
        return self._repository.save_recipe(recipe)

    def get(self, recipe_id: str, version: int) -> RecipeDefinition:
        return self._repository.get_recipe(recipe_id, version)

    def list(self) -> list[dict[str, Any]]:
        return self._repository.list_recipes()


class RunRepositoryFacade:
    def __init__(self, repository: PipelineRepository) -> None:
        self._repository = repository

    def create(self, **kwargs: Any) -> tuple[dict[str, Any], bool]:
        return self._repository.create_run(**kwargs)

    def get(self, run_id: str, *, include_stages: bool = True) -> dict[str, Any]:
        return self._repository.get_run(run_id, include_stages=include_stages)

    def list(self, *, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        return self._repository.list_runs(limit=limit, offset=offset)

    def children(self, parent_run_id: str) -> builtins.list[dict[str, Any]]:
        return self._repository.list_child_runs(parent_run_id)


class DecisionRepositoryFacade:
    def __init__(self, repository: PipelineRepository) -> None:
        self._repository = repository

    def list(self, run_id: str) -> list[dict[str, Any]]:
        return self._repository.gate_decisions(run_id)

    def status(self, run_id: str) -> dict[str, bool]:
        return self._repository.gate_status(run_id)

    def record(
        self,
        run_id: str,
        gate_status: dict[str, bool],
        *,
        authority: str,
        evidence: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self._repository.record_gate_decisions(
            run_id,
            gate_status,
            authority=authority,
            evidence=evidence,
        )


class LeaseRepositoryFacade:
    def __init__(self, repository: PipelineRepository) -> None:
        self._repository = repository

    def claim(self, run_id: str, lease_token: str, *, ttl_seconds: float = 120.0) -> bool:
        return self._repository.claim_run(run_id, lease_token, ttl_seconds=ttl_seconds)

    def renew(self, run_id: str, lease_token: str, *, ttl_seconds: float = 120.0) -> str:
        return self._repository.renew_run_lease(run_id, lease_token, ttl_seconds=ttl_seconds)

    def assert_live(self, run_id: str, lease_token: str) -> None:
        self._repository.assert_lease(run_id, lease_token)


class PipelineRepositoryFacade:
    """Stable grouped accessors while the legacy repository remains canonical."""

    def __init__(self, repository: PipelineRepository) -> None:
        self.recipes = RecipeRepositoryFacade(repository)
        self.runs = RunRepositoryFacade(repository)
        self.decisions = DecisionRepositoryFacade(repository)
        self.leases = LeaseRepositoryFacade(repository)
