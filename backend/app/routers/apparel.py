"""Atelier API for apparel registration, approvals, and release readiness."""

from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path
from typing import Any, Literal, NoReturn

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from PIL import Image, UnidentifiedImageError

from app.api.schemas.apparel import (
    ApparelApprovalRequest,
    ApparelCollectionRequest,
    ApparelCommercialReleaseRequest,
    ApparelDecisionRequest,
    ApparelDesignRequest,
    ApparelHumanChallengeRequest,
    ApparelHumanChallengeResponse,
    ApparelHumanDecisionRequest,
    ApparelManufacturingSpecificationRequest,
    ApparelPhysicalSampleRequest,
    ApparelProjectRequest,
    ApparelSupplierRequest,
    ApparelStudioBatchRequest,
    ApparelStudioBatchStatusResponse,
    ApparelStudioSelectRequest,
)
from app.api.schemas.agent import AgentDesignBatchCreatedResponse, AgentDesignBatchRequest
from app.application.apparel.studio import decorate_selections, select_candidate
from app.application.design_batch_status import design_batch_status
from app.application.design_batches import design_batch_recipe
from app.application.pipelines.runtime import runtime
from app.domain.apparel import (
    ApparelAttestationRejectedError,
    ApparelAttestationUnavailableError,
    ApparelConflictError,
    ApparelDesignSpec,
    ApparelNotFoundError,
    ApparelValidationError,
)
from app.domain.commercial_release import CommercialReleaseRequest
from app.domain.manufacturing import ManufacturingSpecification, PhysicalSampleRecord
from app.domain.pipelines import (
    PipelineBackpressureError,
    PipelineCapacityError,
    PipelineNotFoundError,
    PipelineStateError,
    WorkspaceViolationError,
)
from app.persistence.apparel_repository import ApparelRepository
from app.persistence.atomic import atomic_write_bytes
from app.persistence.commercial_release_repository import CommercialReleaseRepository
from app.persistence.database import Database
from app.persistence.manufacturing_repository import ManufacturingRepository
from app.persistence.paths import database_path, workspace_root
from app.services.review_inbox import review_inbox
from app.services.security import SecurityPrincipal
from app.services.local_relay_attestation import verify_local_relay_attestation

router = APIRouter(prefix='/atelier', tags=['atelier'])

_IDENTIFIER = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
_UPLOAD_ROLES = {
    'approved_source',
    'restored_source',
    'semantic_guide',
    'collaboration_logo',
}
_UPLOAD_SUFFIXES = {'.png', '.webp', '.jpg', '.jpeg'}
_MAX_UPLOAD_BYTES = 128 * 1024 * 1024


def _repository() -> ApparelRepository:
    return ApparelRepository(Database(database_path()))


def _manufacturing_repository() -> ManufacturingRepository:
    return ManufacturingRepository(Database(database_path()))


def _commercial_release_repository() -> CommercialReleaseRepository:
    return CommercialReleaseRepository(Database(database_path()))


def _raise_apparel_http(exc: Exception) -> NoReturn:
    if isinstance(exc, PipelineBackpressureError):
        raise HTTPException(
            status_code=429,
            detail=exc.as_error(),
            headers={'Retry-After': '30'},
        ) from exc
    if isinstance(exc, PipelineCapacityError):
        raise HTTPException(status_code=422, detail=exc.as_error()) from exc
    if isinstance(exc, ApparelAttestationUnavailableError):
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if isinstance(exc, ApparelAttestationRejectedError):
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if isinstance(exc, (ApparelNotFoundError, PipelineNotFoundError)):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, (ApparelConflictError, PipelineStateError)):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, (ApparelValidationError, WorkspaceViolationError, TypeError, ValueError)):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    raise HTTPException(status_code=500, detail='apparel operation failed') from exc


def _request_principal(request: Request) -> SecurityPrincipal:
    principal = getattr(request.state, 'security_principal', None)
    if not isinstance(principal, SecurityPrincipal):
        raise HTTPException(status_code=500, detail='authenticated request principal is unavailable')
    return principal


def _validate_linked_run(
    body: ApparelDecisionRequest, gate_name: str, actor_id: str
) -> None:
    if body.pipeline_run_id is None:
        return
    runtime.initialize()
    run = runtime.repository.get_run(
        body.pipeline_run_id,
        include_stages=gate_name == 'reviewer_technical_approved',
    )
    if run['recipe_id'] != 'apparel-v1':
        raise ApparelConflictError('the linked pipeline run is not an apparel-v1 run')
    raw_inputs = run.get('inputs')
    raw_spec = raw_inputs.get('apparel_spec') if isinstance(raw_inputs, dict) else None
    if not isinstance(raw_spec, dict):
        raise ApparelConflictError('the linked pipeline run has no apparel specification')
    spec = ApparelDesignSpec.from_dict(raw_spec)
    if (
        spec.project_id != body.project_id
        or spec.design_id != body.design_id
        or spec.version != body.design_version
    ):
        raise ApparelConflictError('the approval does not match the linked pipeline design')
    if gate_name == 'reviewer_technical_approved' and not any(
        artifact.get('digest') == body.artifact_digest.lower()
        for stage in run.get('stages', [])
        for artifact in stage.get('artifacts', [])
    ):
        raise ApparelConflictError(
            'technical approval artifact is not linked to the apparel pipeline run'
        )
    runtime.engine.validate_gate_update(
        body.pipeline_run_id,
        {gate_name: body.decision == 'approved'},
        authority=actor_id,
    )


def _require_technical_run(body: ApparelDecisionRequest, gate_name: str) -> None:
    if gate_name == 'reviewer_technical_approved' and body.pipeline_run_id is None:
        raise ApparelValidationError(
            'technical approval requires a linked apparel pipeline run'
        )


def _create_human_challenge(
    request: Request,
    body: ApparelHumanChallengeRequest,
) -> dict[str, Any]:
    transport = _request_principal(request)
    _require_technical_run(body, body.gate_name)
    _validate_linked_run(body, body.gate_name, transport.principal_id)
    return _repository().create_human_challenge(
        project_id=body.project_id,
        design_id=body.design_id,
        design_version=body.design_version,
        gate_name=body.gate_name,
        decision=body.decision,
        artifact_digest=body.artifact_digest,
        comment=body.comment,
        pipeline_run_id=body.pipeline_run_id,
        transport_actor_id=transport.principal_id,
    )


def _record_service_decision(
    request: Request,
    body: ApparelDecisionRequest,
    *,
    gate_name: str,
) -> dict[str, Any]:
    principal = _request_principal(request)
    _validate_linked_run(body, gate_name, principal.principal_id)
    operational_evidence = _manufacturing_repository().validate_gate_evidence(
        project_id=body.project_id,
        design_id=body.design_id,
        design_version=body.design_version,
        gate_name=gate_name,
        decision=body.decision,
        artifact_digest=body.artifact_digest,
    )
    evidence = {
        'request_id': getattr(request.state, 'request_id', ''),
        'review_surface': 'atelier',
        'transport_principal': {
            'principal_id': principal.principal_id,
            'principal_type': principal.principal_type,
            'authentication_method': principal.authentication_method,
            'assurance_level': principal.assurance_level,
        },
        'artifact_sha256': body.artifact_digest.lower(),
    }
    if operational_evidence is not None:
        evidence['operational_evidence'] = operational_evidence
    approval = _repository().record_approval(
        project_id=body.project_id,
        design_id=body.design_id,
        design_version=body.design_version,
        gate_name=gate_name,
        decision=body.decision,
        actor_id=principal.principal_id,
        actor_type='service',
        artifact_digest=body.artifact_digest.lower(),
        pipeline_run_id=body.pipeline_run_id,
        comment=body.comment,
        evidence=evidence,
        assurance_level=principal.assurance_level,
        authentication_method=principal.authentication_method,
    )
    if body.pipeline_run_id is not None:
        approval['pipeline'] = runtime.engine.update_gates(
            body.pipeline_run_id,
            {gate_name: body.decision == 'approved'},
            authority=principal.principal_id,
            evidence={
                'apparel_approval_id': approval['approval_id'],
                'decision_id': approval['decision_id'],
                'artifact_sha256': approval['artifact_digest'],
                'actor_id': principal.principal_id,
            },
        )
    return approval


def _record_human_decision(
    request: Request,
    body: ApparelHumanDecisionRequest,
    *,
    gate_name: str,
) -> dict[str, Any]:
    transport = _request_principal(request)
    _require_technical_run(body, gate_name)
    repository = _repository()
    challenge = repository.get_human_challenge(body.attestation.challenge_id)
    verified = verify_local_relay_attestation(
        challenge=challenge,
        relay_run_id=body.attestation.relay_run_id,
        relay_approval_id=body.attestation.relay_approval_id,
    )
    human = verified.principal
    if not (
        human.principal_type == 'human'
        and human.assurance_level == 'verified'
        and 'apparel_human_approver' in human.roles
    ):
        raise ApparelAttestationRejectedError(
            'the attestation does not grant the apparel human approver role'
        )
    _validate_linked_run(body, gate_name, human.principal_id)
    evidence = {
        'request_id': getattr(request.state, 'request_id', ''),
        'review_surface': 'atelier',
        'transport_principal': {
            'principal_id': transport.principal_id,
            'principal_type': transport.principal_type,
            'authentication_method': transport.authentication_method,
            'assurance_level': transport.assurance_level,
        },
        'human_principal': {
            'principal_id': human.principal_id,
            'principal_type': human.principal_type,
            'roles': sorted(human.roles),
            'authentication_method': human.authentication_method,
            'assurance_level': human.assurance_level,
        },
        'attestation': {
            **verified.evidence,
            'challenge_id': body.attestation.challenge_id,
            'nonce': challenge['nonce'],
        },
        'artifact_sha256': body.artifact_digest.lower(),
    }
    approval = repository.record_approval(
        project_id=body.project_id,
        design_id=body.design_id,
        design_version=body.design_version,
        gate_name=gate_name,
        decision=body.decision,
        actor_id=human.principal_id,
        actor_type='human',
        artifact_digest=body.artifact_digest.lower(),
        pipeline_run_id=body.pipeline_run_id,
        decision_id=verified.relay_approval_id,
        comment=body.comment,
        evidence=evidence,
        assurance_level=human.assurance_level,
        authentication_method=human.authentication_method,
        attestation_provider=verified.provider,
        attestation_id=verified.relay_approval_id,
        human_challenge_id=body.attestation.challenge_id,
        relay_run_id=verified.relay_run_id,
    )
    if body.pipeline_run_id is not None:
        approval['pipeline'] = runtime.engine.update_gates(
            body.pipeline_run_id,
            {gate_name: body.decision == 'approved'},
            authority=human.principal_id,
            evidence={
                'apparel_approval_id': approval['approval_id'],
                'decision_id': approval['decision_id'],
                'artifact_sha256': approval['artifact_digest'],
                'actor_id': human.principal_id,
                'assurance_level': human.assurance_level,
                'attestation_provider': verified.provider,
                'attestation_id': verified.relay_approval_id,
            },
        )
    return approval


@router.get('/projects')
async def list_apparel_projects() -> list[dict[str, Any]]:
    return _repository().list_projects()


def _studio_status(run_id: str) -> dict[str, Any]:
    runtime.initialize()
    payload = design_batch_status(runtime.repository, workspace_root(), run_id)
    return decorate_selections(payload, runtime)


@router.post(
    '/studio/batches',
    response_model=AgentDesignBatchCreatedResponse,
    status_code=202,
)
async def create_studio_batch(
    body: ApparelStudioBatchRequest,
) -> AgentDesignBatchCreatedResponse:
    """Start one unattended batch from the two-action Atelier experience."""
    runtime.initialize()
    batch_fields = set(AgentDesignBatchRequest.model_fields) - {'priority', 'force'}
    inputs = body.model_dump(include=batch_fields)
    inputs['studio'] = {
        'project_id': body.project_id,
        'project_name': body.project_name,
        'collection_id': body.collection_id,
        'collection_name': body.collection_name,
        'colorways': body.colorways,
        'print_methods': body.print_methods,
    }
    try:
        run, deduplicated = runtime.engine.create_run(
            design_batch_recipe(),
            inputs,
            priority=body.priority,
            force=body.force,
        )
        if not deduplicated or run['status'] == 'queued':
            await runtime.scheduler.submit(str(run['run_id']), int(run['priority']))
    except (TypeError, ValueError, PipelineStateError) as exc:
        _raise_apparel_http(exc)
    run_id = str(run['run_id'])
    return AgentDesignBatchCreatedResponse(
        run_id=run_id,
        recipe_id=str(run['recipe_id']),
        recipe_version=int(run['recipe_version']),
        status=str(run['status']),
        deduplicated=deduplicated,
        status_url=f'/api/v1/atelier/studio/batches/{run_id}',
    )


@router.get(
    '/studio/batches',
    response_model=list[ApparelStudioBatchStatusResponse],
)
async def list_studio_batches(
    limit: int = Query(default=12, ge=1, le=50),
) -> list[ApparelStudioBatchStatusResponse]:
    runtime.initialize()
    runs = runtime.repository.list_runs(limit=500)
    result: list[ApparelStudioBatchStatusResponse] = []
    for run in runs:
        inputs = run.get('inputs')
        if (
            run['recipe_id'] != 'design-batch-v1'
            or not isinstance(inputs, dict)
            or not isinstance(inputs.get('studio'), dict)
        ):
            continue
        result.append(ApparelStudioBatchStatusResponse.model_validate(_studio_status(run['run_id'])))
        if len(result) >= limit:
            break
    return result


@router.get(
    '/studio/batches/{run_id}',
    response_model=ApparelStudioBatchStatusResponse,
)
async def get_studio_batch(run_id: str) -> ApparelStudioBatchStatusResponse:
    try:
        return ApparelStudioBatchStatusResponse.model_validate(_studio_status(run_id))
    except (PipelineNotFoundError, WorkspaceViolationError) as exc:
        _raise_apparel_http(exc)


@router.post('/studio/batches/{run_id}/candidates/{candidate_index}/select', status_code=201)
async def select_studio_candidate(
    run_id: str,
    candidate_index: int,
    body: ApparelStudioSelectRequest,
) -> dict[str, Any]:
    if not 1 <= candidate_index <= 20:
        raise HTTPException(status_code=422, detail='candidate_index must be between 1 and 20')
    try:
        status = _studio_status(run_id)
        return await select_candidate(
            runtime=runtime,
            repository=_repository(),
            batch_status=status,
            candidate_index=candidate_index,
            options=body.model_dump(exclude_none=True),
        )
    except (
        ApparelConflictError,
        ApparelValidationError,
        ApparelNotFoundError,
        PipelineNotFoundError,
        PipelineStateError,
        WorkspaceViolationError,
    ) as exc:
        _raise_apparel_http(exc)


@router.post('/projects', status_code=201)
async def register_apparel_project(body: ApparelProjectRequest) -> dict[str, Any]:
    _repository().register_project(
        body.project_id,
        body.name,
        source_manifest=body.source_manifest,
        policy=body.policy,
    )
    return {'project_id': body.project_id, 'registered': True}


@router.get('/collections')
async def list_apparel_collections(
    project_id: str | None = Query(default=None, max_length=64),
) -> list[dict[str, Any]]:
    return _repository().list_collections(project_id)


@router.post('/collections', status_code=201)
async def register_apparel_collection(body: ApparelCollectionRequest) -> dict[str, Any]:
    try:
        _repository().register_collection(
            body.project_id, body.collection_id, body.name, body.metadata
        )
    except ApparelNotFoundError as exc:
        _raise_apparel_http(exc)
    return {
        'project_id': body.project_id,
        'collection_id': body.collection_id,
        'registered': True,
    }


@router.post('/uploads', status_code=201)
async def upload_apparel_asset(
    project_id: str = Form(min_length=1, max_length=64),
    design_id: str = Form(min_length=1, max_length=64),
    role: Literal[
        'approved_source',
        'restored_source',
        'semantic_guide',
        'collaboration_logo',
    ] = Form(),
    asset: UploadFile = File(),
) -> dict[str, Any]:
    """Store an immutable image input inside a design-scoped pipeline workspace."""
    if _IDENTIFIER.fullmatch(project_id) is None or _IDENTIFIER.fullmatch(design_id) is None:
        raise HTTPException(status_code=422, detail='project_id or design_id is invalid')
    if role not in _UPLOAD_ROLES:
        raise HTTPException(status_code=422, detail='unsupported apparel upload role')
    if not any(item['project_id'] == project_id for item in _repository().list_projects()):
        raise HTTPException(status_code=404, detail=f'apparel project not found: {project_id}')
    suffix = Path(asset.filename or '').suffix.lower()
    if suffix not in _UPLOAD_SUFFIXES:
        raise HTTPException(status_code=415, detail='apparel inputs must be PNG, WebP, or JPEG')
    payload = await asset.read(_MAX_UPLOAD_BYTES + 1)
    if not payload:
        raise HTTPException(status_code=422, detail='uploaded apparel input is empty')
    if len(payload) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail='apparel input exceeds 128 MiB')
    try:
        with Image.open(io.BytesIO(payload)) as image:
            image.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise HTTPException(status_code=422, detail='uploaded apparel input is not a valid image') from exc

    digest = hashlib.sha256(payload).hexdigest()
    workspace_rel = Path('atelier') / project_id / design_id
    root = workspace_root().resolve()
    target = (root / workspace_rel / 'inputs' / f'{role}-{digest[:12]}{suffix}').resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail='apparel upload escaped its workspace') from exc
    atomic_write_bytes(target, payload)
    runtime.initialize()
    registered = runtime.artifacts.put_file(target, kind='input')
    if registered.digest != digest:
        raise HTTPException(status_code=500, detail='apparel upload digest registration failed')
    return {
        'project_id': project_id,
        'design_id': design_id,
        'role': role,
        'original_name': asset.filename,
        'workspace': workspace_rel.as_posix(),
        'path': target.relative_to(root / workspace_rel).as_posix(),
        'sha256': digest,
        'size_bytes': len(payload),
    }


@router.post('/designs', status_code=201)
async def register_apparel_design(body: ApparelDesignRequest) -> dict[str, Any]:
    try:
        spec = ApparelDesignSpec.from_dict(body.spec)
        _repository().save_design(spec)
    except (ApparelValidationError, ApparelConflictError, ApparelNotFoundError) as exc:
        _raise_apparel_http(exc)
    return {
        'project_id': spec.project_id,
        'design_id': spec.design_id,
        'version': spec.version,
        'fingerprint': spec.fingerprint,
    }


@router.get('/designs')
async def list_apparel_designs(
    project_id: str | None = Query(default=None, max_length=64),
) -> list[dict[str, Any]]:
    return _repository().list_designs(project_id)


@router.get('/suppliers')
async def list_apparel_suppliers() -> list[dict[str, Any]]:
    """List immutable supplier identities; no row grants a release gate."""
    return _manufacturing_repository().list_suppliers()


@router.post('/suppliers', status_code=201)
async def register_apparel_supplier(
    request: Request,
    body: ApparelSupplierRequest,
) -> dict[str, Any]:
    principal = _request_principal(request)
    try:
        return _manufacturing_repository().register_supplier(
            supplier_id=body.supplier_id,
            name=body.name,
            metadata=body.metadata,
            recorded_by=principal.principal_id,
        )
    except (ApparelConflictError, ApparelValidationError) as exc:
        _raise_apparel_http(exc)


@router.post('/manufacturing/specifications', status_code=201)
async def record_apparel_manufacturing_specification(
    request: Request,
    body: ApparelManufacturingSpecificationRequest,
) -> dict[str, Any]:
    """Record supplier instructions without mutating art or satisfying a gate."""
    principal = _request_principal(request)
    try:
        specification = ManufacturingSpecification.from_dict(body.model_dump())
        return _manufacturing_repository().record_specification(
            specification,
            recorded_by=principal.principal_id,
        )
    except (
        ApparelConflictError,
        ApparelNotFoundError,
        ApparelValidationError,
    ) as exc:
        _raise_apparel_http(exc)


@router.post('/manufacturing/physical-samples', status_code=201)
async def record_apparel_physical_sample(
    request: Request,
    body: ApparelPhysicalSampleRequest,
) -> dict[str, Any]:
    """Record physical evidence without granting any art or release decision."""
    principal = _request_principal(request)
    try:
        sample = PhysicalSampleRecord.from_dict(body.model_dump())
        return _manufacturing_repository().record_physical_sample(
            sample,
            recorded_by=principal.principal_id,
        )
    except (
        ApparelConflictError,
        ApparelNotFoundError,
        ApparelValidationError,
    ) as exc:
        _raise_apparel_http(exc)


@router.get('/designs/{project_id}/{design_id}/manufacturing-specifications')
async def list_apparel_manufacturing_specifications(
    project_id: str,
    design_id: str,
    version: int | None = Query(default=None, ge=1),
) -> list[dict[str, Any]]:
    try:
        return _manufacturing_repository().list_specifications(
            project_id=project_id,
            design_id=design_id,
            design_version=version,
        )
    except ApparelNotFoundError as exc:
        _raise_apparel_http(exc)


@router.get('/designs/{project_id}/{design_id}/physical-samples')
async def list_apparel_physical_samples(
    project_id: str,
    design_id: str,
    version: int | None = Query(default=None, ge=1),
) -> list[dict[str, Any]]:
    try:
        return _manufacturing_repository().list_physical_samples(
            project_id=project_id,
            design_id=design_id,
            design_version=version,
        )
    except ApparelNotFoundError as exc:
        _raise_apparel_http(exc)


@router.post('/commercial-releases', status_code=201)
async def record_apparel_commercial_release(
    request: Request,
    body: ApparelCommercialReleaseRequest,
) -> dict[str, Any]:
    """Persist local authorization; never publish or deploy a release."""
    principal = _request_principal(request)
    try:
        release = CommercialReleaseRequest.from_dict(body.model_dump())
        return _commercial_release_repository().record_release(
            release,
            authority=principal.principal_id,
        )
    except (
        ApparelConflictError,
        ApparelNotFoundError,
        ApparelValidationError,
    ) as exc:
        _raise_apparel_http(exc)


@router.get('/designs/{project_id}/{design_id}/commercial-releases')
async def list_apparel_commercial_releases(
    project_id: str,
    design_id: str,
    version: int | None = Query(default=None, ge=1),
) -> list[dict[str, Any]]:
    """Read historical local authorizations without granting new authority."""
    try:
        return _commercial_release_repository().list_releases(
            project_id=project_id,
            design_id=design_id,
            design_version=version,
        )
    except ApparelNotFoundError as exc:
        _raise_apparel_http(exc)


@router.get('/review-inbox')
async def get_review_inbox(
    collection: str | None = Query(default=None, max_length=64),
    franchise: str | None = Query(default=None, max_length=200),
    status: str | None = Query(default=None, max_length=64),
    failure: str | None = Query(default=None, max_length=128),
    revision: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    """Expose review state without creating, inheriting, or consuming authority."""
    runtime.initialize()
    return review_inbox(
        runtime.database,
        collection=collection,
        franchise=franchise,
        status=status,
        failure=failure,
        revision=revision,
        limit=limit,
    )


@router.get('/designs/{project_id}/{design_id}')
async def get_apparel_design(
    project_id: str,
    design_id: str,
    version: int | None = Query(default=None, ge=1),
) -> dict[str, Any]:
    try:
        return _repository().get_design(project_id, design_id, version).to_dict()
    except ApparelNotFoundError as exc:
        _raise_apparel_http(exc)


@router.get('/designs/{project_id}/{design_id}/readiness')
async def get_apparel_readiness(
    project_id: str,
    design_id: str,
    version: int | None = Query(default=None, ge=1),
) -> dict[str, Any]:
    try:
        return _repository().readiness(project_id, design_id, version)
    except ApparelNotFoundError as exc:
        _raise_apparel_http(exc)


@router.post(
    '/approvals/human/challenges',
    response_model=ApparelHumanChallengeResponse,
    status_code=201,
)
async def create_apparel_human_challenge(
    request: Request,
    body: ApparelHumanChallengeRequest,
) -> ApparelHumanChallengeResponse:
    try:
        return ApparelHumanChallengeResponse.model_validate(
            _create_human_challenge(request, body)
        )
    except (
        ApparelConflictError,
        ApparelValidationError,
        ApparelNotFoundError,
        PipelineNotFoundError,
        PipelineStateError,
    ) as exc:
        _raise_apparel_http(exc)


@router.post('/approvals', status_code=201)
async def record_apparel_approval(
    request: Request, body: ApparelApprovalRequest
) -> dict[str, Any]:
    try:
        if body.gate_name.startswith('reviewer_'):
            raise ApparelValidationError(
                f'{body.gate_name} requires its explicit human approval endpoint'
            )
        return _record_service_decision(request, body, gate_name=body.gate_name)
    except (
        ApparelConflictError,
        ApparelValidationError,
        ApparelNotFoundError,
        PipelineNotFoundError,
        PipelineStateError,
    ) as exc:
        _raise_apparel_http(exc)


@router.post('/approvals/direction', status_code=201)
async def record_direction_approval(
    request: Request, body: ApparelHumanDecisionRequest
) -> dict[str, Any]:
    try:
        return _record_human_decision(
            request, body, gate_name='reviewer_direction_approved'
        )
    except (
        ApparelAttestationRejectedError,
        ApparelAttestationUnavailableError,
        ApparelConflictError,
        ApparelValidationError,
        ApparelNotFoundError,
        PipelineNotFoundError,
        PipelineStateError,
    ) as exc:
        _raise_apparel_http(exc)


@router.post('/approvals/art', status_code=201)
async def record_art_approval(
    request: Request, body: ApparelHumanDecisionRequest
) -> dict[str, Any]:
    try:
        return _record_human_decision(request, body, gate_name='reviewer_art_approved')
    except (
        ApparelAttestationRejectedError,
        ApparelAttestationUnavailableError,
        ApparelConflictError,
        ApparelValidationError,
        ApparelNotFoundError,
        PipelineNotFoundError,
        PipelineStateError,
    ) as exc:
        _raise_apparel_http(exc)


@router.post('/approvals/technical', status_code=201)
async def record_technical_approval(
    request: Request, body: ApparelHumanDecisionRequest
) -> dict[str, Any]:
    try:
        return _record_human_decision(
            request, body, gate_name='reviewer_technical_approved'
        )
    except (
        ApparelAttestationRejectedError,
        ApparelAttestationUnavailableError,
        ApparelConflictError,
        ApparelValidationError,
        ApparelNotFoundError,
        PipelineNotFoundError,
        PipelineStateError,
    ) as exc:
        _raise_apparel_http(exc)
