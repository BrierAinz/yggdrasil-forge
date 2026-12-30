import { API_BASE, apiFetch } from './client';
import type { ImageInfo, ImageMetadata } from './types';

export interface ListImagesOptions {
  /** Texto libre para filtrar por metadata (prompt, negative, modelo, sampler). */
  search?: string;
  /** Id de proyecto creativo; tiene precedencia sobre personaje y búsqueda. */
  project?: string;
  /** Id de personaje: filtra solo imágenes generadas con ese personaje.
   *  Tiene precedencia sobre `search` (si hay character, no se manda search). */
  character?: string;
}

export async function listImages(opts: ListImagesOptions = {}): Promise<ImageInfo[]> {
  const params = new URLSearchParams();
  const project = opts.project?.trim();
  const character = opts.character?.trim();
  const search = opts.search?.trim();
  if (project) {
    params.set('project', project);
  } else if (character) {
    // Precedencia: character gana sobre search; no mandamos ambos.
    params.set('character', character);
  } else if (search) {
    params.set('search', search);
  }
  const qs = params.toString();
  const url = qs ? `${API_BASE}/images?${qs}` : `${API_BASE}/images`;
  const res = await apiFetch(url);
  if (!res.ok) throw new Error(`Error al listar imágenes: ${res.status}`);
  return res.json();
}

export async function deleteImage(filename: string): Promise<void> {
  const res = await apiFetch(`${API_BASE}/images/${encodeURIComponent(filename)}`, {
    method: 'DELETE',
  });
  if (!res.ok) throw new Error(`Error al borrar imagen: ${res.status}`);
}

export function imageUrl(filename: string): string {
  return `${API_BASE}/images/${encodeURIComponent(filename)}`;
}

export function jpegUrl(filename: string, quality: number = 90): string {
  return `${API_BASE}/images/${encodeURIComponent(filename)}?format=jpeg&quality=${quality}`;
}

export async function fetchImageMetadata(filename: string): Promise<ImageMetadata> {
  const res = await apiFetch(`${API_BASE}/images/${encodeURIComponent(filename)}/metadata`);
  if (!res.ok) throw new Error(`Error al leer metadata: ${res.status}`);
  return res.json();
}

export interface UpscaleResult {
  filename: string;
  width: number;
  height: number;
}

/** Reescala una imagen del output dir con factor 2|3|4. */
export async function upscaleImage(
  filename: string,
  factor: number = 2,
): Promise<UpscaleResult> {
  const res = await apiFetch(
    `${API_BASE}/images/${encodeURIComponent(filename)}/upscale`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ factor }),
    },
  );
  if (!res.ok) {
    const detail = await res.text().catch(() => '');
    throw new Error(
      `Error al upscalear imagen: ${res.status}${detail ? ` — ${detail}` : ''}`,
    );
  }
  return res.json();
}
export interface ExportStaticOptions {
  /** Título del sitio generado (default backend: 'Yggdrasil Forge — Galería'). */
  title?: string;
  /** Ancho de los thumbnails JPEG (100-1200, default 400). */
  thumb_width?: number;
  /** Calidad JPEG de los thumbnails (1-100, default 80). */
  quality?: number;
}

export interface ExportResult {
  /** Directorio donde quedó el sitio estático. */
  dest: string;
  title: string;
  /** Cantidad de imágenes exportadas. */
  images: number;
  /** Imágenes saltadas (sin metadata legible, etc.). */
  skipped: number;
  size_bytes: number;
}

/**
 * Exporta la galería completa como sitio estático compartible
 * (POST /images/export-static). Sin opciones usa los defaults del backend
 * (destino exports/gallery del proyecto).
 */
export async function exportStaticGallery(
  opts: ExportStaticOptions = {},
): Promise<ExportResult> {
  const res = await apiFetch(`${API_BASE}/images/export-static`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(opts),
  });
  if (!res.ok) {
    const detail = await res.text().catch(() => '');
    throw new Error(
      `Error al exportar la galería: ${res.status}${detail ? ` — ${detail}` : ''}`,
    );
  }
  return res.json();
}
