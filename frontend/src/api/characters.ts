import { API_BASE, apiFetch } from './client';

export interface CharacterLora {
  name: string;
  strength: number;
}

export interface CharacterVariant {
  /** Derivado del label en el backend; vacío al crear una nueva. */
  id: string;
  label: string;
  /** Texto que se suma al prompt al usar la variante. */
  prompt_add: string;
  /** LoRAs propias de la variante (se encadenan con las de la base). */
  loras: CharacterLora[];
}

export interface Character {
  id: string;
  name: string;
  description: string;
  model: string | null;
  trigger: string;
  loras: CharacterLora[];
  negative: string;
  defaults: Record<string, number | string>;
  variants: CharacterVariant[];
}

export async function fetchCharacters(): Promise<Character[]> {
  const res = await apiFetch(`${API_BASE}/characters`);
  if (!res.ok) throw new Error(`Error al cargar personajes: ${res.status}`);
  const body = (await res.json()) as { characters?: Character[] };
  return body.characters ?? [];
}

export async function createCharacter(
  payload: Partial<Character> & { name: string },
): Promise<Character> {
  const res = await apiFetch(`${API_BASE}/characters`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    let detail = `Error al crear personaje: ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // sin detalle parseable, mantener el mensaje por status
    }
    throw new Error(detail);
  }
  return (await res.json()) as Character;
}

export async function updateCharacter(
  id: string,
  payload: Partial<Character>,
): Promise<Character> {
  const res = await apiFetch(`${API_BASE}/characters/${encodeURIComponent(id)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    let detail = `Error al actualizar personaje: ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // sin detalle parseable, mantener el mensaje por status
    }
    throw new Error(detail);
  }
  return (await res.json()) as Character;
}

export async function deleteCharacter(id: string): Promise<void> {
  const res = await apiFetch(`${API_BASE}/characters/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
  if (!res.ok) {
    let detail = `Error al borrar personaje: ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // sin detalle parseable, mantener el mensaje por status
    }
    throw new Error(detail);
  }
}

export async function fetchCharacterThumbnail(id: string): Promise<string | null> {
  const res = await apiFetch(`${API_BASE}/characters/${encodeURIComponent(id)}/thumbnail`);
  if (!res.ok) return null; // 404 u otro: sin miniatura, no es fatal
  const body = (await res.json()) as { thumbnail?: string | null };
  return body.thumbnail ?? null;
}

export interface ImportResult {
  imported: string[];
  skipped: string[];
  errors: { name: string; error: string }[];
}

/**
 * Importa un lote de personajes (respaldo/compartir). El id de cada uno se
 * re-deriva del name en el backend; los duplicados se saltan salvo overwrite.
 */
export async function importCharacters(
  chars: Array<Partial<Character> & { name: string }>,
  overwrite = false,
): Promise<ImportResult> {
  const res = await apiFetch(`${API_BASE}/characters/import`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ characters: chars, overwrite }),
  });
  if (!res.ok) {
    let detail = `Error al importar personajes: ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // sin detalle parseable
    }
    throw new Error(detail);
  }
  return (await res.json()) as ImportResult;
}
