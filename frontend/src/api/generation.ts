import { API_BASE, apiFetch, request } from './client';
import type {
  GenerationRequest,
  GenerationResponse,
  HistoryGenerationParams,
  ProgressEvent,
  InpaintParams,
  Img2ImgParams,
} from './types';

export interface UploadControlResponse {
  image_name: string;
}

/** Tamaños soportados por el proveedor cloud (Seedream 5.0). */
export type CloudSize = '2k' | '3k' | '4k';

export interface CloudGenerationResponse {
  filename: string;
  prompt_id: string;
}

/**
 * POST /generate/cloud — generación en la nube (Seedream 5.0).
 * Es una llamada única (sin WebSocket de progreso): el backend bloquea hasta
 * que el proveedor entrega y devuelve 201 con `{ filename, prompt_id }`.
 * La imagen resultante cae en la galería normal.
 *
 * Errores (lanza Error con el `detail` del backend):
 * - 503: no hay API key configurada.
 * - 502: error del proveedor cloud.
 */
export async function generateCloud(prompt: string, size: CloudSize): Promise<CloudGenerationResponse> {
  const res = await apiFetch(`${API_BASE}/generate/cloud`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ prompt, size }),
  });

  if (!res.ok) {
    let detail = `Error al generar en la nube: ${res.status}`;
    try {
      const body = await res.json();
      if (body && typeof body.detail === 'string') detail = body.detail;
    } catch {
      /* sin detail */
    }
    throw new Error(detail);
  }

  return res.json();
}

/**
 * Sube la imagen de ControlNet al backend como multipart/form-data (campo `image`).
 * El endpoint devuelve 202 con `{ image_name }`; ese nombre viaja después en el
 * campo `control.image_name` del payload de `POST /generate`.
 *
 * Errores:
 * - 503: ComfyUI no disponible (mensaje del backend si viene `detail`, fallback fijo).
 * - resto: `Error <status>` con `detail` si lo trae el backend.
 */
export async function uploadControlImage(file: File): Promise<UploadControlResponse> {
  const fd = new FormData();
  fd.append('image', file);
  const res = await apiFetch(`${API_BASE}/generate/upload-control`, { method: 'POST', body: fd });

  if (res.status === 503) {
    const body = await res.json().catch(() => ({} as any));
    throw new Error(body.detail ?? 'ComfyUI no disponible');
  }

  if (!res.ok) {
    let detail = `Error al subir imagen de control: ${res.status}`;
    try {
      const body = await res.json();
      if (body && typeof body.detail === 'string') detail = body.detail;
    } catch {
      /* sin detail */
    }
    throw new Error(detail);
  }

  return res.json();
}

export async function submitGeneration(req: GenerationRequest): Promise<GenerationResponse> {
  const res = await apiFetch(`${API_BASE}/generate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  });

  if (res.status === 503) {
    const body = await res.json().catch(() => ({} as any));
    throw new Error(body.detail ?? 'Servicio no disponible (503)');
  }

  if (!res.ok) {
    const body = await res.json().catch(() => ({} as any));
    throw new Error(body.detail ?? `Error al generar: ${res.status}`);
  }
  return res.json();
}

/**
 * Elimina campos opcionales vacíos para no enviarlos al backend
 * (regresión: las opciones por defecto del UI no deben viajar si el usuario
 * no las cambió).
 */
export function cleanGenerationRequest(req: GenerationRequest): GenerationRequest {
  const out: GenerationRequest = { ...req };
  if (out.sampler != null && out.sampler === '') delete out.sampler;
  if (out.scheduler != null && out.scheduler === '') delete out.scheduler;
  if (out.clip_skip == null) delete out.clip_skip;
  if (out.vae != null && out.vae === '') delete out.vae;
  if (out.loras != null && out.loras.length === 0) delete out.loras;
  // El bloque ControlNet solo se envia si hay imagen subida y un image_name valido.
  if (out.control != null && (!out.control.image_name || out.control.image_name.trim() === '')) {
    delete out.control;
  }
  return out;
}

/**
 * Convierte evidencia del historial en un request nuevo. Conserva el prompt
 * humano y los ids del proyecto para que el backend vuelva a comprobar gates
 * y política; elimina la expansión anterior para no aplicarla dos veces.
 */
export function generationRequestFromHistory(
  params: HistoryGenerationParams,
): GenerationRequest {
  const out: HistoryGenerationParams = { ...params };
  const context = out.project;
  // Compatibilidad con entradas creadas antes de persistir project_id. No
  // podemos recuperar el prompt humano de esas entradas, pero sí conservar
  // las compuertas; duplicar una política antigua es menos peligroso que
  // re-encolar fuera del proyecto.
  if (context && !out.project_id) {
    out.project_id = context.id;
    if (context.collection_id) out.collection_id = context.collection_id;
    if (context.design_id) out.design_id = context.design_id;
    out.project_stage = context.stage;
  }
  delete out.project;
  delete out.prepared_prompt;
  delete out.prepared_negative_prompt;
  return out;
}

export function openProgressSocket(
  promptId: string,
  onEvent: (ev: ProgressEvent) => void
): WebSocket {
  const ws = new WebSocket(`ws://${location.host}/api/v1/generate/${promptId}/ws`);

  ws.onmessage = (msg) => {
    try {
      const parsed: ProgressEvent = JSON.parse(msg.data);
      onEvent(parsed);
    } catch {
      onEvent({ type: 'error', message: 'Mensaje WS inválido' });
    }
  };

  ws.onerror = () => {
    onEvent({ type: 'error', message: 'Error de conexión en tiempo real' });
  };

  return ws;
}

/**
 * Adjunta los campos avanzados opcionales del img2img/inpaint al FormData.
 * Convenciones (alineadas con /api/v1/generate/img2img y /inpaint):
 * - `sampler`, `scheduler`, `clip_skip`, `vae`, `cfg`, `steps` se envían solo
 *   si el usuario los configuró (evita pisar defaults del backend).
 * - `loras` viaja como STRING JSON '[{"name":...,"strength":...}]' y solo
 *   si hay al menos uno seleccionado.
 */
function appendAdvancedFields(fd: FormData, params: Img2ImgParams | InpaintParams): void {
  if (params.cfg != null) fd.append('cfg', String(params.cfg));
  if (params.steps != null) fd.append('steps', String(params.steps));
  if (params.sampler) fd.append('sampler', params.sampler);
  if (params.scheduler) fd.append('scheduler', params.scheduler);
  if (params.clip_skip != null) fd.append('clip_skip', String(params.clip_skip));
  if (params.vae) fd.append('vae', params.vae);
  if (params.loras && params.loras.length > 0) {
    fd.append('loras', JSON.stringify(params.loras));
  }
  if (params.character) fd.append('character', params.character);
}

export async function submitInpaint(image: File, mask: Blob, params: InpaintParams): Promise<GenerationResponse> {
  const fd = new FormData();
  fd.append('image', image);
  fd.append('mask', mask, 'mask.png');
  fd.append('prompt', params.prompt);
  fd.append('denoise', String(params.denoise ?? 1.0));
  if (params.negative_prompt) fd.append('negative_prompt', params.negative_prompt);
  if (params.seed != null) fd.append('seed', String(params.seed));
  appendAdvancedFields(fd, params);
  const res = await apiFetch(`${API_BASE}/generate/inpaint`, { method: 'POST', body: fd });
  if (!res.ok) {
    let detail = `Error ${res.status}`;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* sin detail */
    }
    throw new Error(detail);
  }
  return res.json();
}

export async function submitImg2Img(file: File, params: Img2ImgParams): Promise<GenerationResponse> {
  const fd = new FormData();
  fd.append('image', file);
  fd.append('prompt', params.prompt);
  fd.append('denoise', String(params.denoise));
  if (params.negative_prompt) fd.append('negative_prompt', params.negative_prompt);
  if (params.seed != null) fd.append('seed', String(params.seed));
  appendAdvancedFields(fd, params);
  const res = await apiFetch(`${API_BASE}/generate/img2img`, { method: 'POST', body: fd });
  if (!res.ok) {
    let detail = `Error ${res.status}`;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* sin detail */
    }
    throw new Error(detail);
  }
  return res.json();
}
