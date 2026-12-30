"""HTTP schemas for Atelier apparel projects, designs, and approvals."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.api.schemas.agent import AgentDesignBatchRequest, AgentDesignBatchStatusResponse


class ApparelProjectRequest(BaseModel):
    project_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    name: str = Field(min_length=1, max_length=200)
    source_manifest: str | None = Field(default=None, max_length=4096)
    policy: dict[str, Any] = Field(default_factory=dict)


class ApparelCollectionRequest(BaseModel):
    project_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    collection_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    name: str = Field(min_length=1, max_length=200)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ApparelDesignRequest(BaseModel):
    spec: dict[str, Any]


class ApparelSupplierRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    supplier_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    name: str = Field(min_length=1, max_length=200)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ApparelPrintArea(BaseModel):
    model_config = ConfigDict(extra='forbid')

    placement: str = Field(min_length=1, max_length=100)
    width_cm: float = Field(gt=0, le=200)
    height_cm: float = Field(gt=0, le=200)


class ApparelManufacturingSpecificationRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    project_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    design_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    design_version: int = Field(ge=1)
    supplier_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    garment_model: str = Field(min_length=1, max_length=200)
    fabric: str = Field(min_length=1, max_length=200)
    garment_color: str = Field(min_length=1, max_length=200)
    printing_process: str = Field(min_length=1, max_length=200)
    print_area: ApparelPrintArea
    ink_profile: str = Field(min_length=1, max_length=200)
    required_dpi: int = Field(ge=72, le=2400)
    evidence_artifact_digest: str = Field(pattern=r'^[A-Fa-f0-9]{64}$')
    notes: str | None = Field(default=None, min_length=1, max_length=4000)


class ApparelPhysicalSampleRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    project_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    design_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    design_version: int = Field(ge=1)
    specification_id: str = Field(pattern=r'^[A-Fa-f0-9]{32}$')
    sample_date: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    outcome: Literal['pass', 'rejected']
    issue_classification: Literal[
        'none',
        'artwork',
        'supplier_calibration',
        'garment',
        'print_process',
        'other',
    ]
    issues: list[str] = Field(default_factory=list, max_length=50)
    evidence_artifact_digest: str = Field(pattern=r'^[A-Fa-f0-9]{64}$')
    photo_artifact_digests: list[str] = Field(min_length=1, max_length=20)
    notes: str | None = Field(default=None, min_length=1, max_length=4000)


class ApparelCommercialReleaseArtifact(BaseModel):
    model_config = ConfigDict(extra='forbid')

    role: str = Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    artifact_digest: str = Field(pattern=r'^[A-Fa-f0-9]{64}$')


class ApparelCommercialReleaseRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    project_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    design_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    design_version: int = Field(ge=1)
    supplier_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    specification_id: str = Field(pattern=r'^[A-Fa-f0-9]{32}$')
    sample_id: str = Field(pattern=r'^[A-Fa-f0-9]{32}$')
    artifacts: list[ApparelCommercialReleaseArtifact] = Field(
        min_length=1, max_length=50
    )
    notes: str | None = Field(default=None, min_length=1, max_length=4000)


class ApparelDecisionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    project_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    design_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
    design_version: int = Field(default=1, ge=1)
    decision: Literal['approved', 'rejected']
    artifact_digest: str = Field(pattern=r'^[A-Fa-f0-9]{64}$')
    comment: str | None = Field(default=None, max_length=4000)
    pipeline_run_id: str | None = Field(default=None, pattern=r'^[A-Fa-f0-9]{32}$')


class ApparelApprovalRequest(ApparelDecisionRequest):
    gate_name: str = Field(pattern=r'^[a-z][a-z0-9_]{0,99}$')


class ApparelHumanAttestation(BaseModel):
    model_config = ConfigDict(extra='forbid')

    provider: Literal['local_relay'] = 'local_relay'
    challenge_id: str = Field(pattern=r'^[A-Fa-f0-9]{32}$')
    relay_run_id: str = Field(pattern=r'^relay_[A-Fa-f0-9]{16}$')
    relay_approval_id: str = Field(pattern=r'^approval_[A-Fa-f0-9]{16}$')


class ApparelHumanDecisionRequest(ApparelDecisionRequest):
    attestation: ApparelHumanAttestation


class ApparelHumanChallengeRequest(ApparelDecisionRequest):
    gate_name: Literal[
        'reviewer_direction_approved',
        'reviewer_art_approved',
        'reviewer_technical_approved',
    ]


class LocalRelayApprovalRequest(BaseModel):
    action: str
    risk: Literal['privileged']
    reason: str
    requested_by: str
    ttl_seconds: int = Field(ge=60, le=1800)


class ApparelHumanChallengeResponse(BaseModel):
    provider: Literal['local_relay']
    challenge_id: str
    nonce: str
    project_id: str
    design_id: str
    design_version: int
    gate_name: str
    decision: Literal['approved', 'rejected']
    artifact_digest: str
    comment_sha256: str
    pipeline_run_id: str | None
    action: str
    reason: str
    requested_by: str
    transport_actor_id: str
    created_iso: str
    expires_iso: str
    consumed_iso: str | None
    canonical_sha256: str
    relay_request: LocalRelayApprovalRequest


class ApparelStudioBatchRequest(AgentDesignBatchRequest):
    """A design batch with defaults for its later Atelier selection."""

    count: int = Field(default=5, ge=1, le=20)
    steps: int = Field(default=22, ge=1, le=150)
    retries: int = Field(default=2, ge=0, le=5)
    project_id: str = Field(
        default='brier-playeras', pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$'
    )
    project_name: str = Field(default='Brier Playeras', min_length=1, max_length=200)
    collection_id: str = Field(
        default='conceptos', pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$'
    )
    collection_name: str = Field(default='Conceptos', min_length=1, max_length=200)
    colorways: list[str] = Field(
        default_factory=lambda: ['dark_garment', 'light_garment'], min_length=1, max_length=32
    )
    print_methods: list[str] = Field(
        default_factory=lambda: ['DTG', 'DTF'], min_length=1, max_length=32
    )


class ApparelStudioBatchStatusResponse(AgentDesignBatchStatusResponse):
    studio: dict[str, Any] = Field(default_factory=dict)


class ApparelStudioSelectRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    project_id: str | None = Field(
        default=None, pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$'
    )
    project_name: str | None = Field(default=None, min_length=1, max_length=200)
    collection_id: str | None = Field(
        default=None, pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$'
    )
    collection_name: str | None = Field(default=None, min_length=1, max_length=200)
    design_id: str | None = Field(
        default=None, pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$'
    )
    name: str | None = Field(default=None, min_length=1, max_length=200)
    colorways: list[str] | None = Field(default=None, min_length=1, max_length=32)
    print_methods: list[str] | None = Field(default=None, min_length=1, max_length=32)
