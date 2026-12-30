import { request } from './client';

export interface CreativeProjectSummary {
  id: string;
  name: string;
  client?: string | null;
  status: string;
  collections: number;
  designs: number;
}

export interface CreativeProjectDesign {
  id: string;
  name: string;
  status?: string;
  rights_status?: string;
  generation_enabled?: boolean;
  gate_status?: Record<string, boolean>;
}

export interface CreativeProjectCollection {
  id: string;
  name: string;
  rights_status?: string;
  generation_enabled?: boolean;
  designs?: CreativeProjectDesign[];
}

export interface CreativeProject {
  id: string;
  name: string;
  client?: string | null;
  status?: string;
  relationship?: string;
  generation_enabled?: boolean;
  collections?: CreativeProjectCollection[];
}

export interface ProjectReadiness {
  project_id: string;
  stage: 'concept' | 'production';
  collection_id: string | null;
  design_id: string | null;
  required_gates: string[];
  gate_status: Record<string, boolean>;
  missing_gates: string[];
  ready: boolean;
}

export async function fetchProjects(): Promise<CreativeProjectSummary[]> {
  const body = await request<{ projects?: CreativeProjectSummary[] }>(
    '/projects',
    { method: 'GET' },
    'Error al cargar proyectos',
  );
  return body.projects ?? [];
}

export async function fetchProject(id: string): Promise<CreativeProject> {
  return request<CreativeProject>(
    `/projects/${encodeURIComponent(id)}`,
    { method: 'GET' },
    'Error al cargar el proyecto',
  );
}

export async function fetchProjectReadiness(
  id: string,
  stage: 'concept' | 'production',
  collectionId?: string,
  designId?: string,
): Promise<ProjectReadiness> {
  const query = new URLSearchParams({ stage });
  if (collectionId) query.set('collection_id', collectionId);
  if (designId) query.set('design_id', designId);
  return request<ProjectReadiness>(
    `/projects/${encodeURIComponent(id)}/readiness?${query.toString()}`,
    { method: 'GET' },
    'Error al evaluar el proyecto',
  );
}
