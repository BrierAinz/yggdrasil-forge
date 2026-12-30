import { API_BASE, apiFetch } from './client';
import type { Style } from './types';

export async function fetchStyles(): Promise<Style[]> {
  const res = await apiFetch(`${API_BASE}/styles`);
  if (!res.ok) throw new Error(`Error al cargar estilos: ${res.status}`);
  const body = (await res.json()) as { styles?: Style[] };
  return body.styles ?? [];
}

export async function createStyle(
  name: string,
  positive_suffix: string,
  negative = '',
  description = ''
): Promise<Style> {
  const res = await apiFetch(`${API_BASE}/styles`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, positive_suffix, negative, description }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({} as any));
    throw new Error(body.detail ?? `Error al crear estilo: ${res.status}`);
  }
  return res.json();
}

export async function deleteStyle(id: string): Promise<void> {
  const res = await apiFetch(`${API_BASE}/styles/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({} as any));
    throw new Error(body.detail ?? `Error al borrar estilo: ${res.status}`);
  }
}
