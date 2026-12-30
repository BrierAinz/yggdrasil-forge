import { API_BASE, apiFetch } from './client';
import type { GenerationPreset, GenerationPresetParams } from './types';

export async function fetchGenerationPresets(): Promise<GenerationPreset[]> {
  const res = await apiFetch(`${API_BASE}/generation-presets`);
  if (!res.ok) throw new Error(`Error al cargar presets: ${res.status}`);
  const body = await res.json() as { presets?: GenerationPreset[] };
  return body.presets ?? [];
}

export async function saveGenerationPreset(name: string, params: GenerationPresetParams): Promise<GenerationPreset> {
  const res = await apiFetch(`${API_BASE}/generation-presets`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, params }),
  });
  if (!res.ok) throw new Error(`Error al guardar preset: ${res.status}`);
  return res.json();
}

export async function deleteGenerationPreset(id: string): Promise<void> {
  const res = await apiFetch(`${API_BASE}/generation-presets/${encodeURIComponent(id)}`, { method: 'DELETE' });
  if (!res.ok) throw new Error(`Error al borrar preset: ${res.status}`);
}
