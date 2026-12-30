import type { GenerationRequest, ImageMetadataParams } from '../../api';

export function modelBasename(modelPath: string | undefined | null): string {
  if (!modelPath) return '';
  const noDirectories = modelPath.split(/[\\/]/).pop() ?? modelPath;
  const extensionIndex = noDirectories.lastIndexOf('.');
  return extensionIndex > 0 ? noDirectories.slice(0, extensionIndex) : noDirectories;
}

export function metadataToGenerationRequest(params: ImageMetadataParams): GenerationRequest {
  const request: GenerationRequest = {
    prompt: params.prompt,
    negative_prompt: params.negative_prompt,
    model: modelBasename(params.model),
    width: params.width,
    height: params.height,
    steps: params.steps,
    cfg: params.cfg,
    seed: params.seed,
    sampler: params.sampler_name,
    scheduler: params.scheduler,
  };
  if (params.clip_skip != null) request.clip_skip = params.clip_skip;
  if (params.vae) request.vae = params.vae;
  if (params.loras && params.loras.length > 0) {
    request.loras = params.loras.map((lora) => ({
      name: lora.name,
      strength: lora.strength,
    }));
  }
  return request;
}

export function relativeDate(iso: string): string {
  const timestamp = new Date(iso).getTime();
  if (Number.isNaN(timestamp)) return '';
  const seconds = Math.max(0, Math.floor((Date.now() - timestamp) / 1000));
  if (seconds < 60) return 'hace instantes';
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `hace ${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `hace ${hours} h`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `hace ${days} d`;
  const months = Math.floor(days / 30);
  if (months < 12) return `hace ${months} mes${months > 1 ? 'es' : ''}`;
  const years = Math.floor(months / 12);
  return `hace ${years} año${years > 1 ? 's' : ''}`;
}
