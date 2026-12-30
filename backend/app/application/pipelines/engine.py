"""Checkpointed, resumable pipeline execution engine."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import multiprocessing
import shutil
import time
import uuid
from contextlib import suppress
from pathlib import Path
from typing import Any, Awaitable, TypeVar, cast

from app.application.generation.gpu_lease import FencedGpuCoordinator
from app.application.pipelines.operators import OperatorRegistry
from app.application.pipelines.process_worker import (
    IsolatedOperatorCancelled,
    IsolatedOperatorTimeout,
    run_operator_process,
)
from app.application.retry_policy import ClassifiedOperationError
from app.domain.generation_broker import GpuLeaseLostError
from app.domain.pipelines import (
    OperatorArtifact,
    OperatorContext,
    OperatorExecutionError,
    OperatorResult,
    PipelineCapacityError,
    PipelineLeaseLostError,
    PipelineOperator,
    PipelineStateError,
    RecipeDefinition,
    RunStatus,
    StageStatus,
    TERMINAL_RUN_STATUSES,
    WorkspaceViolationError,
)
from app.persistence.artifacts import ArtifactStore
from app.persistence.generation_broker_repository import GenerationBrokerRepository
from app.persistence.pipeline_repository import PipelineRepository
from app.services.capacity import CapacityLimits, get_capacity_limits
from app.services.structured_logging import bind_observability, structured_event


_T = TypeVar('_T')


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(',', ':'),
        allow_nan=False,
    ).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


class PipelineEngine:
    def __init__(
        self,
        repository: PipelineRepository,
        operators: OperatorRegistry,
        artifact_store: ArtifactStore,
        workspace_root: Path,
        *,
        gpu_coordinator: FencedGpuCoordinator | None = None,
        run_lease_ttl_seconds: float = 120.0,
        run_lease_heartbeat_seconds: float = 30.0,
        capacity_limits: CapacityLimits | None = None,
    ) -> None:
        self.repository = repository
        self.operators = operators
        self.artifact_store = artifact_store
        self.workspace_root = workspace_root
        self._gpu_coordinator = gpu_coordinator or FencedGpuCoordinator(
            GenerationBrokerRepository(repository.database)
        )
        self._run_lease_ttl_seconds = float(run_lease_ttl_seconds)
        self._run_lease_heartbeat_seconds = float(run_lease_heartbeat_seconds)
        self.capacity_limits = capacity_limits or get_capacity_limits()
        if (
            not math.isfinite(self._run_lease_ttl_seconds)
            or self._run_lease_ttl_seconds <= 0
            or self._run_lease_ttl_seconds > 3600
        ):
            raise ValueError('run_lease_ttl_seconds must be in (0, 3600]')
        if (
            not math.isfinite(self._run_lease_heartbeat_seconds)
            or self._run_lease_heartbeat_seconds <= 0
            or self._run_lease_heartbeat_seconds >= self._run_lease_ttl_seconds
        ):
            raise ValueError('run lease heartbeat must be positive and shorter than the ttl')
        # Operators that orchestrate child runs need the canonical engine, but
        # the registry must exist before PipelineEngine can be constructed.
        # Bind that dependency generically after the engine is fully initialized.
        for spec in self.operators.list_specs():
            operator = self.operators.get(spec.name, spec.version)
            binder = getattr(operator, 'bind_pipeline_engine', None)
            if callable(binder):
                binder(self)

    def _require_capacity_configuration(self) -> None:
        if not self.capacity_limits.valid:
            raise PipelineCapacityError(
                'capacity_configuration',
                limit=None,
                observed=None,
                detail='; '.join(self.capacity_limits.errors),
            )

    def _validate_capacity_inputs(
        self, recipe: RecipeDefinition, inputs: dict[str, Any]
    ) -> None:
        self._require_capacity_configuration()
        if recipe.id != 'design-batch-v1':
            return
        count = inputs.get('count', 10)
        retries = inputs.get('retries', 5)
        if isinstance(count, bool) or not isinstance(count, int):
            raise PipelineCapacityError(
                'candidates_per_design',
                limit=self.capacity_limits.max_candidates_per_design,
                observed=None,
                detail='design batch count must be an integer',
            )
        if count > self.capacity_limits.max_candidates_per_design:
            raise PipelineCapacityError(
                'candidates_per_design',
                limit=self.capacity_limits.max_candidates_per_design,
                observed=count,
                detail='design batch exceeds MAX_CANDIDATES_PER_DESIGN',
            )
        if isinstance(retries, bool) or not isinstance(retries, int):
            raise PipelineCapacityError(
                'provider_retries',
                limit=self.capacity_limits.max_provider_retries,
                observed=None,
                detail='design batch retries must be an integer',
            )
        if retries > self.capacity_limits.max_provider_retries:
            raise PipelineCapacityError(
                'provider_retries',
                limit=self.capacity_limits.max_provider_retries,
                observed=retries,
                detail='design batch exceeds MAX_PROVIDER_RETRIES',
            )

    async def _await_with_run_heartbeat(
        self,
        run_id: str,
        lease_token: str,
        operation: Awaitable[_T],
    ) -> _T:
        """Keep the durable run lease alive while one potentially long awaitable runs."""
        task = asyncio.ensure_future(operation)
        try:
            while True:
                done, _pending = await asyncio.wait(
                    {task}, timeout=self._run_lease_heartbeat_seconds
                )
                if task in done:
                    return task.result()
                await asyncio.to_thread(
                    self.repository.renew_run_lease,
                    run_id,
                    lease_token,
                    ttl_seconds=self._run_lease_ttl_seconds,
                )
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    def gpu_in_use(self) -> bool:
        return self._gpu_coordinator.in_use()

    @staticmethod
    async def _execute_operator(
        operator: PipelineOperator,
        context: OperatorContext,
        inputs: dict[str, Any],
        *,
        timeout_seconds: float | None = None,
    ) -> OperatorResult:
        timeout = operator.spec.timeout_seconds if timeout_seconds is None else timeout_seconds
        if not math.isfinite(timeout) or timeout <= 0:
            raise OperatorExecutionError(
                f'{operator.spec.name} has invalid timeout_seconds={timeout}'
            )
        if operator.spec.process_isolated:
            return await PipelineEngine._execute_isolated_operator(
                operator, context, inputs, timeout=timeout
            )
        if operator.spec.blocking:
            execution = asyncio.to_thread(
                lambda: asyncio.run(operator.execute(context, inputs))
            )
        else:
            execution = operator.execute(context, inputs)
        return await asyncio.wait_for(execution, timeout=timeout)

    @staticmethod
    async def _execute_isolated_operator(
        operator: PipelineOperator,
        context: OperatorContext,
        inputs: dict[str, Any],
        *,
        timeout: float,
    ) -> OperatorResult:
        """Run a blocking operator in a terminable process, not a thread."""
        qualname = type(operator).__qualname__
        if '<locals>' in qualname:
            raise OperatorExecutionError(
                f'process-isolated operator must be importable: {qualname}'
            )
        process_context = multiprocessing.get_context('spawn')
        result_queue = process_context.Queue(maxsize=1)
        process = process_context.Process(
            target=run_operator_process,
            args=(
                type(operator).__module__,
                qualname,
                context.run_id,
                context.stage_id,
                context.attempt,
                str(context.workspace),
                inputs,
                result_queue,
            ),
            name=f'forja-{operator.spec.name}-{context.run_id[:8]}',
            daemon=True,
        )
        process.start()
        deadline = time.monotonic() + timeout
        try:
            while process.is_alive():
                if await context.is_cancelled():
                    process.terminate()
                    process.join(timeout=2)
                    raise IsolatedOperatorCancelled(
                        f'{operator.spec.name} was hard-cancelled in its isolated process'
                    )
                if time.monotonic() >= deadline:
                    process.terminate()
                    process.join(timeout=2)
                    raise IsolatedOperatorTimeout(
                        f'{operator.spec.name} exceeded its execution timeout'
                    )
                await asyncio.sleep(0.02)
            process.join(timeout=1)
            try:
                payload = result_queue.get(timeout=1)
            except Exception as exc:  # pragma: no cover - defensive child failure path
                raise OperatorExecutionError(
                    f'{operator.spec.name} exited without a result'
                ) from exc
            if not payload.get('ok'):
                raise OperatorExecutionError(
                    f"{payload.get('error_type', 'OperatorError')}: "
                    f"{payload.get('error_message', 'isolated operator failed')}"
                )
            raw_artifacts = payload.get('artifacts', [])
            if not isinstance(payload.get('outputs'), dict) or not isinstance(
                raw_artifacts, list
            ):
                raise OperatorExecutionError('isolated operator returned malformed result')
            from app.domain.pipelines import OperatorArtifact

            artifacts = tuple(
                OperatorArtifact(
                    Path(str(item['path'])),
                    role=str(item.get('role', 'output')),
                    kind=str(item.get('kind', 'output')),
                )
                for item in raw_artifacts
                if isinstance(item, dict) and 'path' in item
            )
            return OperatorResult(outputs=payload['outputs'], artifacts=artifacts)
        finally:
            if process.is_alive():
                process.terminate()
            process.join(timeout=2)
            result_queue.close()

    async def _execute_gpu_operator(
        self,
        operator: PipelineOperator,
        context: OperatorContext,
        inputs: dict[str, Any],
    ) -> OperatorResult:
        timeout = operator.spec.timeout_seconds
        deadline = time.monotonic() + timeout
        owner_id = f'{context.run_id}/{context.stage_id}/{context.attempt}'
        async with self._gpu_coordinator.hold(
            owner_kind='pipeline_stage',
            owner_id=owner_id,
            timeout_seconds=timeout,
        ) as guard:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f'{operator.spec.name} exhausted its timeout waiting for the GPU'
                )
            structured_event(
                'pipeline.gpu.acquired',
                operator=operator.spec.name,
                fencing_token=guard.fencing_token,
                gpu_owner_id=owner_id,
            )
            result = await self._execute_operator(
                operator,
                context,
                inputs,
                timeout_seconds=remaining,
            )
            guard.assert_owned()
            return result

    def register_recipe(self, recipe: RecipeDefinition) -> bool:
        self.validate_recipe_operators(recipe)
        return self.repository.save_recipe(recipe)

    def validate_recipe_operators(self, recipe: RecipeDefinition) -> None:
        for stage in recipe.topological_stages():
            self.operators.get(stage.operator, stage.operator_version)

    def _workspace(self, relative: str) -> Path:
        if not relative or Path(relative).is_absolute():
            raise WorkspaceViolationError('workspace must be a non-empty relative path')
        candidate = (self.workspace_root / relative).resolve()
        try:
            candidate.relative_to(self.workspace_root.resolve())
        except ValueError as exc:
            raise WorkspaceViolationError(f'workspace escapes configured root: {relative}') from exc
        return candidate

    def plan(
        self,
        recipe: RecipeDefinition,
        inputs: dict[str, Any],
        *,
        gate_status: dict[str, bool] | None = None,
        workspace: str = 'planned',
    ) -> dict[str, Any]:
        self._workspace(workspace)
        gates = gate_status or {}
        available = set(inputs)
        produced: dict[str, frozenset[str]] = {}
        missing_tools: set[str] = set()
        missing_inputs: dict[str, list[str]] = {}
        missing_gates: list[str] = []
        stages: list[dict[str, Any]] = []
        estimated_seconds = 0.0
        estimated_bytes = 0
        gpu_stages = 0

        for stage in recipe.topological_stages():
            operator = self.operators.get(stage.operator, stage.operator_version)
            dependency_keys: set[str] = set()
            for dependency in stage.needs:
                dependency_keys.update(produced[dependency])
            stage_available = available | dependency_keys | set(stage.config)
            missing = sorted(operator.spec.required_inputs - stage_available)
            if missing:
                missing_inputs[stage.id] = missing
            stage_missing_gates = [gate for gate in stage.gates if not gates.get(gate, False)]
            missing_gates.extend(stage_missing_gates)
            unavailable_tools = [tool for tool in operator.spec.tools if shutil.which(tool) is None]
            missing_tools.update(unavailable_tools)
            estimated_seconds += operator.spec.estimated_seconds
            estimated_bytes += operator.spec.estimated_bytes
            gpu_stages += int(operator.spec.gpu)
            produced[stage.id] = operator.spec.output_keys
            stages.append(
                {
                    'id': stage.id,
                    'operator': operator.spec.name,
                    'operator_version': operator.spec.version,
                    'needs': list(stage.needs),
                    'gpu': operator.spec.gpu,
                    'missing_inputs': missing,
                    'missing_gates': stage_missing_gates,
                    'missing_tools': unavailable_tools,
                    'estimated_seconds': operator.spec.estimated_seconds,
                    'estimated_bytes': operator.spec.estimated_bytes,
                }
            )

        return {
            'recipe_id': recipe.id,
            'recipe_version': recipe.version,
            'recipe_fingerprint': recipe.fingerprint,
            'stages': stages,
            'estimated_seconds': estimated_seconds,
            'estimated_bytes': estimated_bytes,
            'gpu_stages': gpu_stages,
            'missing_inputs': missing_inputs,
            'missing_gates': list(dict.fromkeys(missing_gates)),
            'missing_tools': sorted(missing_tools),
            'ready': not (missing_inputs or missing_gates or missing_tools),
        }

    def create_run(
        self,
        recipe: RecipeDefinition,
        inputs: dict[str, Any],
        *,
        workspace: str | None = None,
        gate_status: dict[str, bool] | None = None,
        priority: int = 0,
        force: bool = False,
        parent_run_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        self._validate_capacity_inputs(recipe, inputs)
        self.register_recipe(recipe)
        if recipe.id == 'apparel-v1' and gate_status:
            raise PipelineStateError(
                'apparel-v1 gates must be recorded as auditable decisions after run creation'
            )
        run_id = uuid.uuid4().hex
        workspace_rel = workspace or f'runs/{run_id}'
        self._workspace(workspace_rel)
        persisted_inputs = dict(inputs)
        persisted_inputs['_gates'] = dict(gate_status or {})
        input_fingerprint = _fingerprint(persisted_inputs)
        dedupe_identity: dict[str, Any] = {
            'recipe': recipe.fingerprint,
            'inputs': input_fingerprint,
        }
        if parent_run_id is not None:
            # Preserve the historical top-level dedupe hash while scoping child
            # identity to its durable parent lineage.
            dedupe_identity['parent_run_id'] = parent_run_id
        base_key = _fingerprint(dedupe_identity)
        dedupe_key = f'{base_key}:{run_id}' if force else base_key
        return self.repository.create_run(
            run_id=run_id,
            recipe=recipe,
            input_fingerprint=input_fingerprint,
            dedupe_key=dedupe_key,
            inputs=persisted_inputs,
            workspace_rel=workspace_rel,
            priority=priority,
            parent_run_id=parent_run_id,
            max_active_design_batches=self.capacity_limits.max_active_design_batches,
            max_pending_review=self.capacity_limits.max_pending_review,
        )

    def validate_gate_update(
        self,
        run_id: str,
        gate_status: dict[str, bool],
        *,
        authority: str,
    ) -> dict[str, Any]:
        """Validate a live gate decision without changing the original run inputs."""
        if not gate_status:
            raise PipelineStateError('gate_status must contain at least one decision')
        if not authority.strip():
            raise PipelineStateError('gate authority must be non-empty')
        if not all(
            isinstance(gate, str) and gate and isinstance(decision, bool)
            for gate, decision in gate_status.items()
        ):
            raise PipelineStateError('gate_status must contain named boolean decisions')
        run = self.repository.get_run(run_id, include_stages=False)
        if run['rolled_back_iso'] is not None:
            raise PipelineStateError('cannot update gates for a rolled-back run')
        if run['status'] in {
            RunStatus.COMPLETED.value,
            RunStatus.FAILED.value,
            RunStatus.CANCELLED.value,
        }:
            raise PipelineStateError(f"cannot update gates for run in status {run['status']}")
        recipe = self.repository.get_recipe(str(run['recipe_id']), int(run['recipe_version']))
        declared = {gate for stage in recipe.stages for gate in stage.gates}
        unknown = sorted(set(gate_status) - declared)
        if unknown:
            raise PipelineStateError(f'gate decisions are not declared by the recipe: {unknown}')
        return run

    def update_gates(
        self,
        run_id: str,
        gate_status: dict[str, bool],
        *,
        authority: str,
        evidence: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.validate_gate_update(run_id, gate_status, authority=authority)
        return self.repository.record_gate_decisions(
            run_id,
            gate_status,
            authority=authority,
            evidence=evidence,
        )

    async def _emit(
        self,
        run_id: str,
        stage_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        self.repository.append_event(run_id, event_type, payload, stage_id)

    async def _cancel_requested(self, run_id: str) -> bool:
        return bool(self.repository.get_run(run_id, include_stages=False)['cancel_requested'])

    def _validated_artifact_path(self, workspace: Path, path: Path) -> tuple[Path, str]:
        resolved = path.resolve()
        try:
            relative = resolved.relative_to(workspace.resolve())
        except ValueError as exc:
            raise WorkspaceViolationError(f'operator artifact escapes workspace: {path}') from exc
        if not resolved.is_file():
            raise OperatorExecutionError(f'operator artifact does not exist: {relative}')
        return resolved, relative.as_posix()

    async def execute_run(self, run_id: str) -> dict[str, Any]:
        run = self.repository.get_run(run_id, include_stages=False)
        status = RunStatus(str(run['status']))
        if status in TERMINAL_RUN_STATUSES:
            return self.repository.get_run(run_id)
        if status == RunStatus.RUNNING:
            return self.repository.get_run(run_id)
        if run['pause_requested']:
            self.repository.set_run_status(run_id, RunStatus.PAUSED.value)
            return self.repository.get_run(run_id)

        try:
            self._require_capacity_configuration()
        except PipelineCapacityError as exc:
            self.repository.set_run_status(
                run_id,
                RunStatus.BLOCKED.value,
                error=exc.as_error(),
                event_type='run_capacity_blocked',
                payload={'status': 'blocked', 'error': exc.as_error()},
            )
            return self.repository.get_run(run_id)

        lease_token = uuid.uuid4().hex
        if not self.repository.claim_run(
            run_id,
            lease_token,
            ttl_seconds=self._run_lease_ttl_seconds,
        ):
            return self.repository.get_run(run_id)

        recipe = self.repository.get_recipe(str(run['recipe_id']), int(run['recipe_version']))
        self.validate_recipe_operators(recipe)
        workspace = self._workspace(str(run['workspace']))
        workspace.mkdir(parents=True, exist_ok=True)
        completed = self.repository.completed_outputs(run_id)
        persisted_inputs = cast(dict[str, Any], run['inputs'])
        base_inputs = {key: value for key, value in persisted_inputs.items() if key != '_gates'}

        for stage in recipe.topological_stages():
            if stage.id in completed:
                continue
            try:
                self.repository.assert_lease(run_id, lease_token)
            except PipelineLeaseLostError:
                return self.repository.get_run(run_id)
            control = self.repository.get_run(run_id, include_stages=False)
            if control['cancel_requested']:
                self.repository.set_run_status(
                    run_id, RunStatus.CANCELLED.value, lease_token=lease_token
                )
                return self.repository.get_run(run_id)
            if control['pause_requested']:
                self.repository.set_run_status(
                    run_id, RunStatus.PAUSED.value, lease_token=lease_token
                )
                return self.repository.get_run(run_id)
            gate_status = self.repository.gate_status(run_id)
            missing_gates = [gate for gate in stage.gates if not gate_status.get(gate, False)]
            if missing_gates:
                self.repository.set_run_status(
                    run_id,
                    RunStatus.BLOCKED.value,
                    error={'code': 'missing_gates', 'gates': missing_gates},
                    payload={'status': 'blocked', 'missing_gates': missing_gates},
                    lease_token=lease_token,
                )
                return self.repository.get_run(run_id)

            operator = self.operators.get(stage.operator, stage.operator_version)
            stage_inputs = dict(base_inputs)
            for dependency in stage.needs:
                stage_inputs.update(completed[dependency])
            stage_inputs.update(stage.config)
            stage_inputs['pipeline_gate_status'] = dict(gate_status)
            missing_inputs = sorted(operator.spec.required_inputs - set(stage_inputs))
            if missing_inputs:
                error = {'code': 'missing_inputs', 'inputs': missing_inputs}
                self.repository.set_run_status(
                    run_id,
                    RunStatus.BLOCKED.value,
                    error=error,
                    payload={'status': 'blocked', **error},
                    lease_token=lease_token,
                )
                return self.repository.get_run(run_id)

            stage_run_id, attempt = self.repository.start_stage(
                run_id,
                stage.id,
                operator.spec.name,
                operator.spec.version,
                stage_inputs,
                lease_token=lease_token,
            )
            async def emit(event_type: str, payload: dict[str, Any]) -> None:
                self.repository.assert_lease(run_id, lease_token)
                await self._emit(run_id, stage.id, event_type, payload)

            async def is_cancelled() -> bool:
                return await self._cancel_requested(run_id)

            context = OperatorContext(
                run_id=run_id,
                stage_id=stage.id,
                attempt=attempt,
                workspace=workspace,
                emit=emit,
                is_cancelled=is_cancelled,
            )
            try:
                with bind_observability(run_id=run_id, stage_id=stage.id):
                    structured_event(
                        'pipeline.stage.started',
                        operator=operator.spec.name,
                        attempt=attempt,
                        timeout_seconds=operator.spec.timeout_seconds,
                    )
                    operation: Awaitable[OperatorResult]
                    if operator.spec.gpu:
                        operation = self._execute_gpu_operator(
                            operator,
                            context,
                            stage_inputs,
                        )
                    else:
                        operation = self._execute_operator(operator, context, stage_inputs)
                    result = await self._await_with_run_heartbeat(
                        run_id,
                        lease_token,
                        operation,
                    )
                missing_outputs = sorted(operator.spec.output_keys - set(result.outputs))
                if missing_outputs:
                    raise OperatorExecutionError(
                        f'{operator.spec.name} omitted outputs: {missing_outputs}'
                    )
                _fingerprint(result.outputs)
                self.repository.assert_lease(run_id, lease_token)
                artifact_rows: list[tuple[str, str, str]] = []
                validated_artifacts: list[tuple[OperatorArtifact, Path, str]] = []
                for artifact in result.artifacts:
                    path, relative = self._validated_artifact_path(workspace, artifact.path)
                    validated_artifacts.append((artifact, path, relative))
                existing_artifact_bytes = self.repository.artifact_usage(run_id)
                produced_artifact_bytes = sum(
                    path.stat().st_size for _artifact, path, _relative in validated_artifacts
                )
                projected_artifact_bytes = (
                    existing_artifact_bytes + produced_artifact_bytes
                )
                if projected_artifact_bytes > self.capacity_limits.max_artifact_bytes_per_run:
                    raise PipelineCapacityError(
                        'artifact_bytes_per_run',
                        limit=self.capacity_limits.max_artifact_bytes_per_run,
                        observed=projected_artifact_bytes,
                        detail='run exceeds MAX_ARTIFACT_BYTES_PER_RUN',
                    )
                for artifact, path, relative in validated_artifacts:
                    record = await self._await_with_run_heartbeat(
                        run_id,
                        lease_token,
                        asyncio.to_thread(
                            self.artifact_store.put_file,
                            path,
                            kind=artifact.kind,
                            metadata={
                                'run_id': run_id,
                                'stage_id': stage.id,
                                'workspace_relative_path': relative,
                            },
                        ),
                    )
                    artifact_rows.append((record.digest, artifact.role, relative))
                self.repository.complete_stage(
                    stage_run_id,
                    result.outputs,
                    artifact_rows,
                    lease_token=lease_token,
                )
                completed[stage.id] = result.outputs
                with bind_observability(run_id=run_id, stage_id=stage.id):
                    structured_event('pipeline.stage.completed', operator=operator.spec.name)
            except asyncio.CancelledError:
                raise
            except PipelineLeaseLostError:
                return self.repository.get_run(run_id)
            except PipelineCapacityError as exc:
                capacity_error = exc.as_error()
                self.repository.block_stage(
                    stage_run_id, capacity_error, lease_token=lease_token
                )
                self.repository.set_run_status(
                    run_id,
                    RunStatus.BLOCKED.value,
                    error=capacity_error,
                    event_type='run_capacity_blocked',
                    payload={
                        'status': RunStatus.BLOCKED.value,
                        'stage_id': stage.id,
                        'error': capacity_error,
                    },
                    lease_token=lease_token,
                )
                return self.repository.get_run(run_id)
            except IsolatedOperatorCancelled as exc:
                cancelled_error: dict[str, Any] = {
                    'code': 'operator_cancelled',
                    'type': type(exc).__name__,
                    'message': str(exc),
                    'retry_class': 'cancelled',
                    'retryable': False,
                    'hard_cancel': True,
                    'safe_to_retry': False,
                }
                self.repository.cancel_stage(
                    stage_run_id, cancelled_error, lease_token
                )
                self.repository.set_run_status(
                    run_id,
                    RunStatus.CANCELLED.value,
                    error=cancelled_error,
                    event_type='operator_hard_cancelled',
                    payload={
                        'status': RunStatus.CANCELLED.value,
                        'stage_id': stage.id,
                        'error': cancelled_error,
                    },
                    lease_token=lease_token,
                )
                return self.repository.get_run(run_id)
            except ClassifiedOperationError as exc:
                classified_error = exc.to_error()
                cancelled = classified_error.get('retry_class') == 'cancelled'
                if cancelled:
                    self.repository.cancel_stage(stage_run_id, classified_error, lease_token)
                else:
                    self.repository.fail_stage(
                        stage_run_id, classified_error, lease_token=lease_token
                    )
                terminal_status = (
                    RunStatus.CANCELLED.value if cancelled else RunStatus.FAILED.value
                )
                self.repository.set_run_status(
                    run_id,
                    terminal_status,
                    error=classified_error,
                    event_type=(
                        'operator_classified_cancelled'
                        if cancelled
                        else 'operator_classified_failure'
                    ),
                    payload={
                        'status': terminal_status,
                        'stage_id': stage.id,
                        'error': classified_error,
                    },
                    lease_token=lease_token,
                )
                with bind_observability(run_id=run_id, stage_id=stage.id):
                    structured_event(
                        'pipeline.stage.classified_failure',
                        level=logging.ERROR,
                        operator=operator.spec.name,
                        retry_class=classified_error['retry_class'],
                        retryable=classified_error['retryable'],
                    )
                return self.repository.get_run(run_id)
            except GpuLeaseLostError as exc:
                gpu_error: dict[str, Any] = {
                    'code': 'gpu_lease_lost',
                    'type': type(exc).__name__,
                    'message': str(exc),
                    'retry_class': 'resource_lost',
                    'retryable': True,
                    'hard_cancel': False,
                    'safe_to_retry': True,
                }
                self.repository.fail_stage(
                    stage_run_id, gpu_error, lease_token=lease_token
                )
                self.repository.set_run_status(
                    run_id,
                    RunStatus.FAILED.value,
                    error=gpu_error,
                    event_type='gpu_lease_lost',
                    payload={
                        'status': 'failed',
                        'stage_id': stage.id,
                        'error': gpu_error,
                    },
                    lease_token=lease_token,
                )
                with bind_observability(run_id=run_id, stage_id=stage.id):
                    structured_event(
                        'pipeline.stage.gpu_lease_lost',
                        level=logging.ERROR,
                        operator=operator.spec.name,
                    )
                return self.repository.get_run(run_id)
            except TimeoutError:
                timeout_error: dict[str, Any] = {
                    'code': 'operator_timeout',
                    'type': 'TimeoutError',
                    'message': f'{operator.spec.name} exceeded its execution timeout',
                    'timeout_seconds': operator.spec.timeout_seconds,
                    'retry_class': 'timeout',
                    'retryable': True,
                    'hard_cancel': operator.spec.process_isolated,
                    'safe_to_retry': True,
                }
                self.repository.fail_stage(
                    stage_run_id, timeout_error, lease_token=lease_token
                )
                self.repository.set_run_status(
                    run_id,
                    RunStatus.FAILED.value,
                    error=timeout_error,
                    event_type='operator_timed_out',
                    payload={
                        'status': 'failed',
                        'stage_id': stage.id,
                        'error': timeout_error,
                    },
                    lease_token=lease_token,
                )
                with bind_observability(run_id=run_id, stage_id=stage.id):
                    structured_event(
                        'pipeline.stage.timed_out',
                        level=logging.ERROR,
                        operator=operator.spec.name,
                        timeout_seconds=operator.spec.timeout_seconds,
                    )
                return self.repository.get_run(run_id)
            except Exception as exc:  # noqa: BLE001
                error = {'type': type(exc).__name__, 'message': str(exc)}
                self.repository.fail_stage(
                    stage_run_id, error, lease_token=lease_token
                )
                self.repository.set_run_status(
                    run_id,
                    RunStatus.FAILED.value,
                    error=error,
                    payload={'status': 'failed', 'stage_id': stage.id, 'error': error},
                    lease_token=lease_token,
                )
                with bind_observability(run_id=run_id, stage_id=stage.id):
                    structured_event(
                        'pipeline.stage.failed',
                        level=logging.ERROR,
                        operator=operator.spec.name,
                        error=error,
                    )
                return self.repository.get_run(run_id)

        if await self._cancel_requested(run_id):
            self.repository.set_run_status(
                run_id, RunStatus.CANCELLED.value, lease_token=lease_token
            )
        else:
            self.repository.set_run_status(
                run_id, RunStatus.COMPLETED.value, lease_token=lease_token
            )
        return self.repository.get_run(run_id)

    def pause(self, run_id: str) -> dict[str, Any]:
        run = self.repository.get_run(run_id, include_stages=False)
        if RunStatus(str(run['status'])) in TERMINAL_RUN_STATUSES:
            raise PipelineStateError(f"cannot pause run in status {run['status']}")
        updated = self.repository.request_control(run_id, 'pause')
        if updated['status'] == RunStatus.QUEUED.value:
            self.repository.set_run_status(run_id, RunStatus.PAUSED.value)
        return self.repository.get_run(run_id)

    def resume(self, run_id: str) -> dict[str, Any]:
        run = self.repository.get_run(run_id, include_stages=False)
        if run['status'] not in {RunStatus.PAUSED.value, RunStatus.BLOCKED.value}:
            raise PipelineStateError(f"cannot resume run in status {run['status']}")
        self.repository.clear_control(run_id, 'pause')
        self.repository.set_run_status(
            run_id,
            RunStatus.QUEUED.value,
            error=None,
            event_type='run_resumed',
            payload={'status': 'queued'},
        )
        return self.repository.get_run(run_id)

    def retry(self, run_id: str) -> dict[str, Any]:
        return self.repository.queue_retry(run_id)

    def safe_retry(self, run_id: str) -> dict[str, Any]:
        """Retry a failed run or resume a paused run recovered after a crash."""
        run = self.repository.get_run(run_id)
        if run['status'] == RunStatus.FAILED.value:
            error = run.get('error')
            if not isinstance(error, dict) or error.get('safe_to_retry') is not True:
                raise PipelineStateError(
                    'safe retry rejected: the persisted failure is not classified as retryable'
                )
            self.repository.append_event(
                run_id,
                'safe_retry_requested',
                {
                    'from_status': RunStatus.FAILED.value,
                    'retry_class': error.get('retry_class'),
                },
            )
            return self.retry(run_id)
        orphaned = any(
            stage.get('status') == StageStatus.FAILED.value
            and isinstance(stage.get('error'), dict)
            and stage['error'].get('code') == 'orphaned'
            for stage in run.get('stages', [])
        )
        if run['status'] == RunStatus.PAUSED.value and orphaned:
            self.repository.append_event(
                run_id, 'safe_retry_requested', {'from_status': RunStatus.PAUSED.value}
            )
            return self.resume(run_id)
        raise PipelineStateError(
            f"safe retry requires failed or orphan-recovered paused run, got {run['status']}"
        )

    def cancel(self, run_id: str) -> dict[str, Any]:
        run = self.repository.get_run(run_id, include_stages=False)
        if RunStatus(str(run['status'])) in TERMINAL_RUN_STATUSES:
            return self.repository.get_run(run_id)
        updated = self.repository.request_control(run_id, 'cancel')
        if updated['status'] != RunStatus.RUNNING.value:
            self.repository.set_run_status(run_id, RunStatus.CANCELLED.value)
        return self.repository.get_run(run_id)

    def rollback(self, run_id: str) -> dict[str, Any]:
        run = self.repository.get_run(run_id, include_stages=False)
        if run['status'] in {RunStatus.RUNNING.value, RunStatus.QUEUED.value}:
            raise PipelineStateError('cancel or pause the run before logical rollback')
        if run['rolled_back_iso'] is None:
            self.repository.mark_rolled_back(run_id)
        return self.repository.get_run(run_id)
