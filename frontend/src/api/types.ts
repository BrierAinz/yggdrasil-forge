export type ModelKind = 'checkpoint' | 'lora' | 'vae' | 'controlnet';

export interface ModelEntry {
  name: string;
  kind: string;
  quantization: string;
  vram_min_gb: number;
}

export interface ModelFamilyGroup {
  family: string;
  label: string;
  models: ModelEntry[];
}

export interface CompatibleBucket {
  compatible: ModelEntry[];
  sin_clasificar: ModelEntry[];
}

/**
 * Capacidades de UI de una familia de arquitectura (M3). Las calcula el
 * backend en `/models/{name}/compatible` a partir de `arch_specs`.
 * - `all_in_one` (SDXL y desconocidos): todos los controles aplican.
 * - `diffusion_only` (anima/zimage/flux2-klein): el motor ignora loras,
 *   controlnet, vae override, clip_skip y sampler override; la UI los oculta
 *   y muestra los `steps`/`cfg`/`sampler` recomendados de la spec.
 */
export interface ArchCapabilities {
  familia: string | null;
  all_in_one: boolean;
  diffusion_only: boolean;
  steps: number;
  cfg: number;
  sampler: string;
  scheduler: string | null;
  supports_loras: boolean;
  supports_controlnet: boolean;
  supports_vae_override: boolean;
  supports_clip_skip: boolean;
  supports_sampler_override: boolean;
}

export interface ModelCompatibility {
  model: ModelEntry | null;
  arch: string | null;
  loras: CompatibleBucket;
  vaes: CompatibleBucket;
  capabilities?: ArchCapabilities;
}

export interface LoraSelection {
  name: string;
  strength: number;
}

/** Tipos de senal ControlNet que reconoce el backend (F18). */
export type ControlNetType =
  | 'canny'
  | 'depth'
  | 'openpose'
  | 'scribble'
  | 'lineart'
  | 'softedge'
  | 'normal'
  | 'seg'
  | 'tile'
  | 'mlsd';

/** Un ControlNet instalado, tal como lo devuelve `GET /models/controlnets`. */
export interface ControlNetInfo {
  name: string;
  path: string;
  /** null si el backend no pudo inferir el tipo desde nombre/ruta/tags. */
  type: ControlNetType | null;
  family: string | null;
}

/**
 * Bloque ControlNet del backend (`/api/v1/generate` campo `control`).
 * - `image_name` viene de `POST /api/v1/generate/upload-control` (campo multipart `image`).
 * - `preprocess`: "canny" aplica extraccion de bordes en ComfyUI; null pasa la
 *   imagen tal cual al ControlNet loader.
 * - `type` (F18): QUE ControlNet cargar. Sin el, con varios ControlNets
 *   instalados todas las senales del request resuelven al primero del
 *   registry. Se omite cuando el usuario deja el tipo en "auto".
 */
export interface ControlSpec {
  image_name: string;
  strength: number;
  preprocess: 'canny' | null;
  type?: ControlNetType;
}

export interface GenerationRequest {
  prompt: string;
  negative_prompt: string;
  model: string;
  width: number;
  height: number;
  steps: number;
  cfg: number;
  seed: number;
  sampler?: string;
  scheduler?: string;
  clip_skip?: number;
  vae?: string;
  loras?: LoraSelection[];
  /**
   * Id de un personaje de la biblioteca. El backend le aplica su trigger al
   * prompt y su negativo, y rellena checkpoint/LoRAs/defaults SOLO para los
   * campos que no vengan explícitos en el body (`model_fields_set`).
   */
  character?: string;
  /**
   * Id de una variante (outfit/estilo) del personaje. Suma su prompt_add al
   * prompt y encadena sus LoRAs. Requiere `character`.
   */
  variant?: string;
  /**
   * Overrides por-request para familias diffusion-only (backend f811b3b).
   * El frontend los envía SOLO cuando el checkpoint elegido es diffusion-only:
   * los controles se pre-cargan con los recomendados de la spec (capabilities)
   * y el usuario puede editarlos. Para all-in-one nunca viajan.
   */
  steps_override?: number;
  cfg_override?: number;
  sampler_override?: string;
  scheduler_override?: string;
  /**
   * Retrocompat F10: una única señal ControlNet.
   * El frontend envía `control` cuando hay exactamente 1 señal activa y
   * `controls` cuando hay 2-4 (ver `controls` abajo).
   */
  control?: ControlSpec;
  /**
   * Multi-señal ControlNet (F12): hasta 4 señales encadenadas.
   * Convención con el backend (F12a): si hay N>=2 señales, `controls` lleva
   * TODAS las señales en orden (el backend concatena `control` primero si
   * también viniera, pero el frontend no mezcla: usa uno u otro).
   */
  controls?: ControlSpec[];
  /**
   * Lote de variaciones (F12c/F12d): identificador compartido por las N
   * generaciones encoladas desde el modo "Variaciones". El backend lo
   * persiste top-level en el historial y `GET /history?group_id=` devuelve
   * el lote en orden de creación (base de la grilla comparativa).
   * Máximo 64 caracteres (validado en el backend).
   */
  group_id?: string;
  /** Contexto opcional de un proyecto creativo externo. */
  project_id?: string;
  /** Colección elegida dentro del proyecto. Requiere `project_id`. */
  collection_id?: string;
  /** Diseño elegido dentro de la colección. Requiere `project_id`. */
  design_id?: string;
  /** Compuertas que debe evaluar el backend antes de generar. */
  project_stage?: 'concept' | 'production';
  /**
   * Prioridad de encolado (F13a): 'front' lo encola al FRENTE de la cola de
   * ComfyUI; 'normal' (o ausente) respeta el orden FIFO. Solo aplica al
   * momento de encolar — la cola pendiente no es reordenable después.
   */
  priority?: 'normal' | 'front';
}

/** Contexto auditable que el backend conserva junto con una generación. */
export interface CreativeProjectHistoryContext {
  id: string;
  name: string;
  client?: string | null;
  stage: 'concept' | 'production';
  collection_id?: string | null;
  design_id?: string | null;
  rights_status?: string | null;
  gate_status?: Record<string, boolean>;
}

/**
 * El historial añade evidencia de la expansión del prompt. Esos campos son
 * informativos y no deben reenviarse al endpoint de generación.
 */
export interface HistoryGenerationParams extends GenerationRequest {
  project?: CreativeProjectHistoryContext;
  prepared_prompt?: string;
  prepared_negative_prompt?: string;
}

export type GenerationPresetParams = Omit<Partial<GenerationRequest>, 'prompt' | 'seed'>;

export interface GenerationPreset {
  id: string;
  name: string;
  params: GenerationPresetParams;
}

export interface GenerationResponse {
  prompt_id: string;
}

export interface ProgressEvent {
  type: 'queued' | 'progress' | 'executing' | 'executed' | 'error' | 'preview';
  node?: string;
  // number en progress/queued; string (data URI) en preview.
  value?: number | string;
  max?: number;
  message?: string;
}

export interface ImageInfo {
  filename: string;
  size_bytes: number;
  modified_iso: string;
}

export interface ImageMetadataLora {
  name: string;
  strength: number;
}

export interface ImageMetadataParams {
  model: string;
  prompt: string;
  negative_prompt: string;
  seed: number;
  steps: number;
  cfg: number;
  sampler_name: string;
  scheduler: string;
  denoise: number | null;
  width: number;
  height: number;
  clip_skip?: number;
  vae?: string;
  loras: ImageMetadataLora[];
}

export interface ImageMetadata {
  available: boolean;
  params?: ImageMetadataParams;
  /** Parámetros originales del historial; conservan proyecto y compuertas. */
  history_params?: HistoryGenerationParams;
}

export interface QueueState {
  running: string[];
  pending: string[];
}

export interface HistoryEntry {
  prompt_id: string;
  params: HistoryGenerationParams;
  created_iso: string;
  /** Nombres de archivo de las imágenes resultantes (si el backend ya las cacheó). */
  images?: string[];
  /**
   * Lote de variaciones (F12c): las entradas encoladas juntas desde el modo
   * "Variaciones" comparten este id. La grilla comparativa (F12d) las
   * recupera con `fetchHistoryByGroup`.
   */
  group_id?: string;
}

export interface HistoryImagesResponse {
  images: string[];
  cached: boolean;
}

export interface HFModel {
  id: string;
  downloads: number;
  likes: number;
  tags: string[];
}

export interface DownloadInfo {
  download_id: string;
  filename: string;
  kind: ModelKind;
  status: 'downloading' | 'completed' | 'error';
  total_bytes: number | null;
  downloaded_bytes: number;
  error: string | null;
}

export interface Style {
  id: string;
  name: string;
  positive_suffix: string;
  negative: string;
  description: string;
  builtin: boolean;
}

export interface Img2ImgParams {
  prompt: string;
  negative_prompt?: string;
  denoise: number;
  steps?: number;
  cfg?: number;
  seed?: number;
  sampler?: string;
  scheduler?: string;
  clip_skip?: number;
  vae?: string;
  loras?: LoraSelection[];
  /** Id de un personaje: la Forja resuelve checkpoint, LoRAs, trigger y negativo. */
  character?: string;
}

export interface AppSettings {
  comfyui_url: string | null;
  output_dir: string | null;
  vram_tier: string;
}

export interface WorkflowInfo {
  name: string;
  builtin: boolean;
  has_placeholders: boolean;
}

export interface InpaintParams {
  prompt: string;
  negative_prompt?: string;
  denoise?: number;
  steps?: number;
  cfg?: number;
  seed?: number;
  sampler?: string;
  scheduler?: string;
  clip_skip?: number;
  vae?: string;
  loras?: LoraSelection[];
  /** Id de un personaje: la Forja resuelve checkpoint, LoRAs, trigger y negativo. */
  character?: string;
}

export interface TagSuggestion {
  tag: string;
  count: number;
}
