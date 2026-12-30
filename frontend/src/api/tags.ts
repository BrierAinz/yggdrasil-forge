import { API_BASE, apiFetch } from './client';
import type { TagSuggestion } from './types';

export async function fetchTagSuggestions(q: string, limit = 8): Promise<TagSuggestion[]> {
  const params = new URLSearchParams({ q, limit: String(limit) });
  const res = await apiFetch(`${API_BASE}/tags/suggest?${params}`);
  if (!res.ok) throw new Error(`Error al sugerir tags: ${res.status}`);
  const body = (await res.json()) as { tags?: TagSuggestion[] };
  return body.tags ?? [];
}
