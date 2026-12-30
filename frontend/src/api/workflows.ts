import { API_BASE, apiFetch } from './client';
import type { WorkflowInfo } from './types';

export async function fetchWorkflows(): Promise<WorkflowInfo[]> {
  const res = await apiFetch(`${API_BASE}/workflows`);
  if (!res.ok) throw new Error(`Error al cargar workflows: ${res.status}`);
  const body = (await res.json().catch(() => ({} as any))) as { workflows?: WorkflowInfo[] };
  return body.workflows ?? [];
}

export async function fetchWorkflow(name: string): Promise<{ name: string; builtin: boolean; content: string }> {
  const res = await apiFetch(`${API_BASE}/workflows/${encodeURIComponent(name)}`);
  if (!res.ok) throw new Error(`Error al cargar workflow: ${res.status}`);
  return res.json();
}

export async function createWorkflow(name: string, graph: Record<string, unknown>): Promise<{ name: string; builtin: boolean; content: string }> {
  const res = await apiFetch(`${API_BASE}/workflows`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, graph }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({} as any));
    throw new Error(body.detail ?? `Error al guardar workflow: ${res.status}`);
  }
  return res.json();
}

export async function runWorkflow(name: string): Promise<{ prompt_id: string }> {
  const res = await apiFetch(`${API_BASE}/workflows/${encodeURIComponent(name)}/run`, {
    method: 'POST',
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({} as any));
    throw new Error(body.detail ?? `Error al ejecutar workflow: ${res.status}`);
  }
  return res.json();
}
