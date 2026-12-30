import { API_BASE, apiFetch } from './client';
import type { QueueState, HistoryEntry, HistoryImagesResponse } from './types';

export async function fetchQueue(): Promise<QueueState> {
  const res = await apiFetch(`${API_BASE}/queue`);
  if (!res.ok) throw new Error(`Error al consultar cola: ${res.status}`);
  return res.json();
}

export async function cancelJob(promptId: string): Promise<{ cancelled: boolean }> {
  const res = await apiFetch(`${API_BASE}/queue/${encodeURIComponent(promptId)}/cancel`, {
    method: 'POST',
  });
  if (!res.ok) throw new Error(`Error al cancelar trabajo: ${res.status}`);
  return res.json();
}

export interface CancelAllResponse {
  cancelled: string[];
  interrupted: boolean;
}

/**
 * POST /queue/cancel-all (F13a): borra TODOS los prompts pendientes e
 * interrumpe el que esté ejecutándose. Devuelve los ids cancelados y si se
 * interrumpió la ejecución en curso.
 */
export async function cancelAllJobs(): Promise<CancelAllResponse> {
  const res = await apiFetch(`${API_BASE}/queue/cancel-all`, { method: 'POST' });
  if (!res.ok) throw new Error(`Error al cancelar la cola: ${res.status}`);
  return res.json();
}

export async function fetchHistory(
  limit = 50,
  offset = 0,
  project?: string,
): Promise<HistoryEntry[]> {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  const projectId = project?.trim();
  if (projectId) params.set('project', projectId);
  const res = await apiFetch(`${API_BASE}/history?${params}`);
  if (!res.ok) throw new Error(`Error al cargar historial: ${res.status}`);
  return res.json();
}

export async function fetchHistoryImages(promptId: string): Promise<HistoryImagesResponse> {
  const res = await apiFetch(`${API_BASE}/history/${encodeURIComponent(promptId)}/images`);
  if (!res.ok) throw new Error(`Error al cargar imágenes del historial: ${res.status}`);
  return res.json();
}

/**
 * Devuelve las entradas de un lote de variaciones (`group_id`) en orden de
 * creación. Es la fuente de la grilla comparativa (F12d).
 */
export async function fetchHistoryByGroup(groupId: string): Promise<HistoryEntry[]> {
  const params = new URLSearchParams({ group_id: groupId });
  const res = await apiFetch(`${API_BASE}/history?${params}`);
  if (!res.ok) throw new Error(`Error al cargar el lote de variaciones: ${res.status}`);
  return res.json();
}
