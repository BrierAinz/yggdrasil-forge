import { API_BASE, apiFetch, request } from './client';
import type { ModelEntry, ModelFamilyGroup, ModelCompatibility, HFModel, DownloadInfo, ModelKind, ControlNetInfo } from './types';

export async function fetchModels(): Promise<ModelEntry[]> {
  return request<ModelEntry[]>(`/models`, { method: 'GET' }, 'Error al cargar modelos');
}

export async function fetchFamilies(kind: ModelKind = 'checkpoint'): Promise<ModelFamilyGroup[]> {
  const params = new URLSearchParams({ kind });
  return request<ModelFamilyGroup[]>(
    `/models/families?${params}`,
    { method: 'GET' },
    'Error al cargar familias de modelos'
  );
}

export async function fetchCompatible(name: string): Promise<ModelCompatibility> {
  return request<ModelCompatibility>(
    `/models/${encodeURIComponent(name)}/compatible`,
    { method: 'GET' },
    'Error al cargar modelos compatibles'
  );
}

/** ControlNets instalados con su tipo de senal inferido (F18). */
export async function fetchControlNets(): Promise<ControlNetInfo[]> {
  return request<ControlNetInfo[]>(
    `/models/controlnets`,
    { method: 'GET' },
    'Error al cargar ControlNets'
  );
}

export async function searchModels(q: string): Promise<HFModel[]> {
  const params = new URLSearchParams({ q, limit: '20' });
  const res = await apiFetch(`${API_BASE}/manager/search?${params}`);
  if (!res.ok) throw new Error(`Error al buscar modelos: ${res.status}`);
  const body = await res.json() as { results?: HFModel[] };
  return body.results ?? [];
}

export async function startDownload(url: string, kind: ModelKind, filename?: string): Promise<void> {
  const res = await apiFetch(`${API_BASE}/manager/download`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url, kind, ...(filename ? { filename } : {}) }),
  });
  if (!res.ok) throw new Error(`Error al iniciar descarga: ${res.status}`);
}

export async function fetchDownloads(): Promise<DownloadInfo[]> {
  const res = await apiFetch(`${API_BASE}/manager/downloads`);
  if (!res.ok) throw new Error(`Error al listar descargas: ${res.status}`);
  const body = await res.json() as { downloads?: DownloadInfo[] };
  return body.downloads ?? [];
}
