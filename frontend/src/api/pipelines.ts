import { API_BASE, request } from './client';

export interface PipelineArtifact {
  digest: string;
  role: string;
  kind: string;
  path: string;
}

export interface PipelineStageRun {
  id: number;
  stage_id: string;
  operator: string;
  attempt: number;
  status: string;
  outputs: Record<string, unknown>;
  error: Record<string, unknown> | null;
  artifacts: PipelineArtifact[];
  started_iso: string;
  finished_iso: string | null;
}

export interface PipelineRun {
  run_id: string;
  recipe_id: string;
  recipe_version: number;
  inputs: Record<string, unknown>;
  workspace: string;
  status: string;
  priority: number;
  created_iso: string;
  updated_iso: string;
  error: Record<string, unknown> | null;
  lease_active: boolean;
  lease_heartbeat_iso?: string | null;
  lease_expires_iso?: string | null;
  stages: PipelineStageRun[];
}

export interface PipelineEvent {
  sequence: number;
  run_id: string;
  stage_id: string | null;
  type: string;
  payload: Record<string, unknown>;
  created_iso: string;
}

export async function fetchPipelineRuns(limit = 100): Promise<PipelineRun[]> {
  return request<PipelineRun[]>(
    `/pipelines/runs?limit=${limit}`,
    { method: 'GET' },
    'Error al cargar ejecuciones',
  );
}

export async function createApparelRun(payload: {
  workspace: string;
  apparelSpec: Record<string, unknown>;
  paths: Record<string, string>;
}): Promise<{ deduplicated: boolean; run: PipelineRun }> {
  const checkpointPaths = Object.fromEntries(
    Object.entries(payload.paths).filter(([, path]) => Boolean(path)),
  );
  return request('/pipelines/runs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      recipe_id: 'apparel-v1',
      recipe_version: 2,
      workspace: payload.workspace,
      inputs: {
        apparel_spec: payload.apparelSpec,
        approved_source_path: payload.paths.approved_source,
        restored_source_path: payload.paths.restored_source,
        semantic_guide_path: payload.paths.semantic_guide,
        collaboration_logo_path: payload.paths.collaboration_logo || undefined,
        checkpoint_paths: checkpointPaths,
        krita_timeout_seconds: 600,
      },
    }),
  }, 'Error al iniciar apparel-v1');
}

export async function resumePipelineRun(runId: string): Promise<PipelineRun> {
  return request<PipelineRun>(
    `/pipelines/runs/${encodeURIComponent(runId)}/resume`,
    { method: 'POST' },
    'Error al reanudar ejecución',
  );
}

export async function safeRetryPipelineRun(runId: string): Promise<PipelineRun> {
  return request<PipelineRun>(
    `/pipelines/runs/${encodeURIComponent(runId)}/retry-safe`,
    { method: 'POST' },
    'No fue posible reintentar con seguridad',
  );
}

export async function fetchPipelineEvents(runId: string): Promise<PipelineEvent[]> {
  return request<PipelineEvent[]>(
    `/pipelines/runs/${encodeURIComponent(runId)}/events?limit=500`,
    { method: 'GET' },
    'Error al cargar el timeline',
  );
}

export function pipelineArtifactUrl(runId: string, digest: string): string {
  return `${API_BASE}/pipelines/runs/${encodeURIComponent(runId)}/artifacts/${encodeURIComponent(digest)}`;
}
