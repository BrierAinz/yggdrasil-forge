import { request } from './client';
import type { PipelineRun } from './pipelines';

export type ApparelGate =
  | 'reviewer_direction_approved'
  | 'reviewer_art_approved'
  | 'reviewer_technical_approved'
  | 'commercial_rights'
  | 'supplier_specification'
  | 'physical_sample';

export interface AtelierProject {
  project_id: string;
  name: string;
  source_manifest: string | null;
  policy: Record<string, unknown>;
  collections: number;
  designs: number;
  created_iso: string;
  updated_iso: string;
}

export interface AtelierCollection {
  project_id: string;
  collection_id: string;
  name: string;
  metadata: Record<string, unknown>;
  designs: number;
  created_iso: string;
}

export interface ApparelCanvas {
  width_px: number;
  height_px: number;
  dpi: number;
  maximum_dimension_cm: number;
  artwork_maximum_cm: number;
}

export interface ApparelDesignSpec {
  project_id: string;
  collection_id: string;
  design_id: string;
  version: number;
  name: string;
  approved_source_sha256: string;
  canvas: ApparelCanvas;
  colorways: string[];
  print_methods: string[];
  gate_status: Record<string, boolean>;
  release_gates?: string[];
}

export interface AtelierDesignSummary {
  project_id: string;
  collection_id: string;
  design_id: string;
  version: number;
  name: string;
  fingerprint: string;
  created_iso: string;
}

export interface AtelierApproval {
  approval_id: string;
  project_id: string;
  design_id: string;
  design_version: number;
  gate_name: ApparelGate;
  decision: 'approved' | 'rejected';
  authority: string;
  decision_id: string;
  actor_id: string;
  actor_type: 'human' | 'service' | 'legacy';
  assurance_level: 'unverified' | 'transport' | 'verified';
  authentication_method: string | null;
  attestation_provider: string | null;
  attestation_id: string | null;
  attestation_consumed: boolean;
  artifact_digest: string | null;
  comment: string | null;
  evidence: Record<string, unknown>;
  created_iso: string;
}

export interface AtelierReadiness {
  project_id: string;
  design_id: string;
  design_version: number;
  required_gates: ApparelGate[];
  gate_status: Partial<Record<ApparelGate, boolean>>;
  missing_gates: ApparelGate[];
  release_ready: boolean;
  approvals: AtelierApproval[];
}

export interface AtelierReviewDecision {
  decision_id: string;
  gate_name: string;
  decision: 'approved' | 'rejected';
  authority: string;
  actor_id: string;
  actor_type: 'human' | 'service' | 'legacy';
  assurance_level: 'unverified' | 'transport' | 'verified';
  artifact_digest: string | null;
  comment: string | null;
  created_iso: string;
}

export interface AtelierReviewRevision {
  design_version: number;
  source_sha256: string;
  fingerprint: string;
  created_iso: string;
  source_revision_id?: string | null;
  source_revision_ordinal?: number | null;
  review_bundle_sha256?: string | null;
}

export interface AtelierReviewInboxItem {
  project_id: string;
  collection_id: string;
  franchise: string | null;
  design_id: string;
  name: string;
  status: string;
  technical_status: string;
  failure: { code: string; message: string } | null;
  current_revision: AtelierReviewRevision;
  previous_revision: AtelierReviewRevision | null;
  differences: {
    has_previous_revision: boolean;
    source_changed: boolean;
    changed_fields: string[];
  };
  lineage: {
    status: string;
    promotion_id: string | null;
    snapshot_sha256: string | null;
    source_revision_id: string | null;
    source_revision_ordinal: number | null;
    review_bundle_sha256: string | null;
    technical_verifications: number;
  };
  missing_gates: string[];
  pipeline_missing_gates: string[];
  release_ready: boolean;
  decisions: AtelierReviewDecision[];
  previous_decisions: AtelierReviewDecision[];
  invalidations: Array<{
    invalidation_id: string;
    gate_name: string;
    reason: string;
    created_iso: string;
  }>;
  pipeline: {
    run_id: string;
    status: string;
    lease_active: boolean;
    stages: Array<{
      stage_id: string;
      attempt: number;
      status: string;
      artifact_count: number;
      error_code: string | null;
    }>;
    retry_history: AtelierReviewHistoryEvent[];
    cancel_history: AtelierReviewHistoryEvent[];
    recovery_history: AtelierReviewHistoryEvent[];
    lease_history: AtelierReviewHistoryEvent[];
    provider_history: AtelierReviewProviderExecution[];
    generation_history: AtelierReviewGenerationJob[];
    generation_event_history: AtelierReviewGenerationEvent[];
    gpu_lease_history: AtelierReviewGpuLease[];
  } | null;
}

interface AtelierReviewHistoryEvent {
  sequence: number;
  type: string;
  stage_id: string | null;
  created_iso: string;
}

interface AtelierReviewProviderExecution {
  execution_id: string;
  provider_name: string;
  operation: string;
  status: string;
  external_id: string | null;
  created_iso: string;
  started_iso: string;
  finished_iso: string | null;
}

interface AtelierReviewGenerationJob {
  job_id: string;
  kind: string;
  status: string;
  external_prompt_id: string | null;
  attempt: number;
  cancel_requested: boolean;
  created_iso: string;
  started_iso: string | null;
  submitted_iso: string | null;
  finished_iso: string | null;
}

interface AtelierReviewGenerationEvent {
  job_id: string;
  event_type: string;
  created_iso: string;
}

interface AtelierReviewGpuLease {
  resource_name: string;
  owner_kind: string;
  owner_id: string;
  fencing_token: number;
  acquired_iso: string;
  heartbeat_iso: string;
  expires_iso: string;
  released_iso: string | null;
}

export interface AtelierReviewInboxResponse {
  schema: 'forja-review-inbox/1';
  authority_scope: 'audit_only';
  can_satisfy_human_gate: false;
  filters: AtelierReviewInboxFilters;
  total: number;
  returned: number;
  items: AtelierReviewInboxItem[];
}

export interface AtelierReviewInboxFilters {
  collection?: string;
  franchise?: string;
  status?: string;
  failure?: string;
  revision?: string;
  limit?: number;
}

export interface AtelierUpload {
  project_id: string;
  design_id: string;
  role: 'approved_source' | 'restored_source' | 'semantic_guide' | 'collaboration_logo';
  original_name: string;
  workspace: string;
  path: string;
  sha256: string;
  size_bytes: number;
}

export interface AtelierStudioSelection {
  project_id: string;
  collection_id: string;
  design_id: string;
  design_version: number;
  apparel_run_id: string;
  status: string;
  source_sha256: string;
}

export interface AtelierStudioCandidate {
  index: number;
  direction: string;
  prompt: string;
  model: string | null;
  seed: number | null;
  sha256: string;
  attempts: number;
  child_run_id?: string;
  qa: Record<string, unknown>;
  source_url: string | null;
  technical_url: string | null;
  selection?: AtelierStudioSelection;
}

export interface AtelierStudioChildRun {
  run_id: string;
  candidate_index: number | null;
  status: string;
  attempts: number;
  error: Record<string, unknown> | null;
}

export interface AtelierStudioBatch {
  run_id: string;
  recipe_id: string;
  recipe_version: number;
  status: string;
  brief: string;
  requested: number;
  completed: number;
  failed: number;
  candidates: AtelierStudioCandidate[];
  failures?: Array<Record<string, unknown>>;
  child_runs?: AtelierStudioChildRun[];
  review_board_url: string | null;
  manifest_url: string | null;
  error: Record<string, unknown> | null;
  studio: {
    project_id?: string;
    project_name?: string;
    collection_id?: string;
    collection_name?: string;
    colorways?: string[];
    print_methods?: string[];
  };
}

export interface AtelierStudioBatchCreated {
  run_id: string;
  recipe_id: string;
  recipe_version: number;
  status: string;
  deduplicated: boolean;
  status_url: string;
}

export interface AtelierStudioSelectionResult {
  deduplicated: boolean;
  source: {
    design_batch_run_id: string;
    candidate_index: number;
    sha256: string;
  };
  design: AtelierDesignSummary;
  run: PipelineRun;
  approvals: AtelierApproval[];
}

export type HumanApprovalKind = 'direction' | 'art' | 'technical';

export interface AtelierHumanDecisionPayload {
  project_id: string;
  design_id: string;
  design_version: number;
  decision: 'approved' | 'rejected';
  artifact_digest: string;
  comment?: string;
  pipeline_run_id?: string;
}

export interface AtelierHumanAttestation {
  provider: 'local_relay';
  challenge_id: string;
  relay_run_id: string;
  relay_approval_id: string;
}

export interface AtelierHumanChallenge extends AtelierHumanDecisionPayload {
  provider: 'local_relay';
  challenge_id: string;
  nonce: string;
  gate_name: Extract<ApparelGate, `reviewer_${string}`>;
  comment_sha256: string;
  action: string;
  reason: string;
  requested_by: string;
  transport_actor_id: string;
  created_iso: string;
  expires_iso: string;
  consumed_iso: string | null;
  canonical_sha256: string;
  relay_request: {
    action: string;
    risk: 'privileged';
    reason: string;
    requested_by: string;
    ttl_seconds: number;
  };
}

export async function fetchAtelierProjects(): Promise<AtelierProject[]> {
  return request<AtelierProject[]>('/atelier/projects', { method: 'GET' }, 'Error al cargar Taller');
}

export async function fetchAtelierCollections(projectId?: string): Promise<AtelierCollection[]> {
  const query = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
  return request<AtelierCollection[]>(
    `/atelier/collections${query}`,
    { method: 'GET' },
    'Error al cargar colecciones',
  );
}

export async function fetchAtelierDesigns(projectId?: string): Promise<AtelierDesignSummary[]> {
  const query = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
  return request<AtelierDesignSummary[]>(
    `/atelier/designs${query}`,
    { method: 'GET' },
    'Error al cargar diseños',
  );
}

export async function fetchAtelierDesign(
  projectId: string,
  designId: string,
  version?: number,
): Promise<ApparelDesignSpec> {
  const query = version ? `?version=${version}` : '';
  return request<ApparelDesignSpec>(
    `/atelier/designs/${encodeURIComponent(projectId)}/${encodeURIComponent(designId)}${query}`,
    { method: 'GET' },
    'Error al cargar el diseño',
  );
}

export async function fetchAtelierReadiness(
  projectId: string,
  designId: string,
  version?: number,
): Promise<AtelierReadiness> {
  const query = version ? `?version=${version}` : '';
  return request<AtelierReadiness>(
    `/atelier/designs/${encodeURIComponent(projectId)}/${encodeURIComponent(designId)}/readiness${query}`,
    { method: 'GET' },
    'Error al evaluar compuertas',
  );
}

export async function fetchAtelierReviewInbox(
  filters: AtelierReviewInboxFilters = {},
): Promise<AtelierReviewInboxResponse> {
  const query = new URLSearchParams();
  Object.entries(filters).forEach(([key, value]) => {
    if (value !== undefined && String(value).trim()) query.set(key, String(value).trim());
  });
  const encoded = query.toString();
  const suffix = encoded ? `?${encoded}` : '';
  return request<AtelierReviewInboxResponse>(
    `/atelier/review-inbox${suffix}`,
    { method: 'GET' },
    'Error al cargar Review Inbox',
  );
}

export async function registerAtelierProject(project: {
  project_id: string;
  name: string;
}): Promise<{ project_id: string; registered: boolean }> {
  return request('/atelier/projects', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(project),
  }, 'Error al registrar proyecto');
}

export async function registerAtelierCollection(collection: {
  project_id: string;
  collection_id: string;
  name: string;
}): Promise<{ project_id: string; collection_id: string; registered: boolean }> {
  return request('/atelier/collections', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(collection),
  }, 'Error al registrar colección');
}

export async function registerAtelierDesign(
  spec: ApparelDesignSpec,
): Promise<{ project_id: string; design_id: string; version: number; fingerprint: string }> {
  return request('/atelier/designs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ spec }),
  }, 'Error al registrar diseño');
}

export async function uploadAtelierAsset(
  projectId: string,
  designId: string,
  role: AtelierUpload['role'],
  asset: File,
): Promise<AtelierUpload> {
  const body = new FormData();
  body.set('project_id', projectId);
  body.set('design_id', designId);
  body.set('role', role);
  body.set('asset', asset);
  return request<AtelierUpload>(
    '/atelier/uploads',
    { method: 'POST', body },
    `Error al cargar ${role}`,
  );
}

export async function recordAtelierApproval(payload: {
  project_id: string;
  design_id: string;
  design_version: number;
  gate_name: ApparelGate;
  decision: 'approved' | 'rejected';
  artifact_digest: string;
  comment?: string;
  pipeline_run_id?: string;
}): Promise<AtelierApproval & { pipeline?: { gate_status: Record<string, boolean> } }> {
  return request('/atelier/approvals', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }, 'Error al registrar decisión');
}

const HUMAN_GATE_BY_KIND: Record<HumanApprovalKind, Extract<ApparelGate, `reviewer_${string}`>> = {
  direction: 'reviewer_direction_approved',
  art: 'reviewer_art_approved',
  technical: 'reviewer_technical_approved',
};

export async function createAtelierHumanChallenge(
  kind: HumanApprovalKind,
  payload: AtelierHumanDecisionPayload,
): Promise<AtelierHumanChallenge> {
  return request('/atelier/approvals/human/challenges', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...payload, gate_name: HUMAN_GATE_BY_KIND[kind] }),
  }, 'Error al crear el desafío de aprobación humana');
}

export async function recordAtelierHumanApproval(
  kind: HumanApprovalKind,
  payload: AtelierHumanDecisionPayload & { attestation: AtelierHumanAttestation },
): Promise<AtelierApproval & { pipeline?: { gate_status: Record<string, boolean> } }> {
  return request(`/atelier/approvals/${kind}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }, 'Error al verificar y registrar la decisión humana');
}

export async function createAtelierStudioBatch(payload: {
  brief: string;
  count?: number;
  product?: string;
  project_id?: string;
  project_name?: string;
  collection_id?: string;
  collection_name?: string;
  force?: boolean;
}): Promise<AtelierStudioBatchCreated> {
  return request('/atelier/studio/batches', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }, 'Error al crear el lote de diseños');
}

export async function fetchAtelierStudioBatches(limit = 12): Promise<AtelierStudioBatch[]> {
  return request(
    `/atelier/studio/batches?limit=${limit}`,
    { method: 'GET' },
    'Error al cargar los lotes de diseño',
  );
}

export async function fetchAtelierStudioBatch(runId: string): Promise<AtelierStudioBatch> {
  return request(
    `/atelier/studio/batches/${encodeURIComponent(runId)}`,
    { method: 'GET' },
    'Error al cargar el lote de diseño',
  );
}

export async function selectAtelierStudioCandidate(
  runId: string,
  candidateIndex: number,
  payload: { name?: string; design_id?: string } = {},
): Promise<AtelierStudioSelectionResult> {
  return request(
    `/atelier/studio/batches/${encodeURIComponent(runId)}/candidates/${candidateIndex}/select`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    'Error al preparar el candidato',
  );
}
