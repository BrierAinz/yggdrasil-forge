import type { GenerationRequest } from '../../api';

export const CLOUD_MODEL_VALUE = 'cloud:seedream';

export const PROJECT_GATE_LABELS: Record<string, string> = {
  generation_enabled: 'generación habilitada',
  brief_approved: 'brief aprobado',
  commercial_rights: 'derechos comerciales',
  client_approval: 'aprobación conjunta',
  transparent_master: 'maestro transparente',
  print_validation: 'validación de impresión',
  physical_sample: 'muestra física',
};

export const PROJECT_RELATIONSHIP_LABELS: Record<string, string> = {
  creative_collaboration: 'Colaboración creativa',
  client_project: 'Proyecto de cliente',
};

export const PROJECT_RIGHTS_LABELS: Record<string, string> = {
  original: 'originales',
  licensed: 'licenciados',
  cleared: 'comprobados',
  unresolved: 'pendientes',
  pending: 'pendientes',
};

export const FAMILY_EMOJI: Record<string, string> = {
  sdxl: '🎨',
  illustrious: '🖌️',
  pony: '🐴',
  noobai: '✨',
  sd15: '🖼️',
  anima: '🌸',
  zimage: '⚡',
  'flux2-klein': '🔥',
};

export const PROMPT_MIN_HEIGHT = 96;
export const PROMPT_MAX_HEIGHT = 320;

const STORAGE_KEY = 'forja:lastParams';

export const loadStoredParams = (): Partial<GenerationRequest> | undefined => {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return undefined;
    const parsed = JSON.parse(raw) as Partial<GenerationRequest>;
    delete parsed.control;
    delete parsed.controls;
    return parsed;
  } catch {
    return undefined;
  }
};

export const saveParams = (params: Partial<GenerationRequest>) => {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(params));
  } catch {
    // Storage is a convenience; private mode and quotas must not block generation.
  }
};
