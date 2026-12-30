/**
 * ControlNet en familias diffusion-only (anima/zimage/flux2).
 *
 * El panel de control ya se mostraba segun `caps.supports_controlnet`, pero
 * `makeBody` armaba el payload de diffusion-only sin `control`/`controls`: el
 * usuario podia subir la imagen, verla en el thumb y generar sin que la senal
 * viajara nunca al backend. Mismo bug que tuvieron las LoRAs antes de 8f26d62.
 */
import { describe, it, expect, vi, beforeEach, beforeAll } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import GenerationForm from './GenerationForm';
import type { ModelEntry, ModelFamilyGroup, ModelCompatibility, Style } from '../api';

const SAMPLE_FAMILIES: ModelFamilyGroup[] = [
  {
    family: 'zimage',
    label: 'ZImage',
    models: [
      { name: 'zimage-turbo', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 } satisfies ModelEntry,
    ],
  },
];

// Familia diffusion-only CON un ControlNet compatible instalado: el backend
// refina supports_controlnet contra el registry, asi que true significa "hay
// un artefacto de esta arquitectura".
const COMPAT_DIFFUSION: ModelCompatibility = {
  model: { name: 'zimage-turbo', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 },
  arch: 'zimage',
  loras: { compatible: [], sin_clasificar: [] },
  vaes: { compatible: [], sin_clasificar: [] },
};
(COMPAT_DIFFUSION.model as { family?: string }).family = 'zimage';
(COMPAT_DIFFUSION as { capabilities?: unknown }).capabilities = {
  familia: 'zimage',
  all_in_one: false,
  diffusion_only: true,
  steps: 8,
  cfg: 1,
  sampler: 'res_multistep',
  scheduler: 'simple',
  supports_loras: true,
  supports_controlnet: true,
  supports_vae_override: false,
  supports_clip_skip: false,
  supports_sampler_override: false,
};

vi.mock('../api', () => ({
  fetchFamilies: vi.fn(async () => SAMPLE_FAMILIES),
  fetchCompatible: vi.fn(async () => COMPAT_DIFFUSION),
  fetchModels: vi.fn(async () => []),
  fetchStyles: vi.fn(async () => [] as Style[]),
  submitGeneration: vi.fn(async () => ({ prompt_id: 'job-diff-1' })),
  cleanGenerationRequest: vi.fn((req: unknown) => req),
  uploadControlImage: vi.fn(async () => ({ image_name: 'controlnet_7.png' })),
  fetchControlNets: vi.fn(async () => []),
  listImages: vi.fn(async () => []),
  createStyle: vi.fn(),
  deleteStyle: vi.fn(),
  fetchGenerationPresets: vi.fn(async () => []),
  saveGenerationPreset: vi.fn(),
  deleteGenerationPreset: vi.fn(),
  fetchTagSuggestions: vi.fn(async () => []),
  fetchStyleSuggestions: vi.fn(async () => []),
  fetchProjects: vi.fn(async () => []),
  fetchProject: vi.fn(),
  fetchProjectReadiness: vi.fn(),
}));

vi.mock('../api/characters', () => ({
  fetchCharacters: vi.fn(async () => []),
  createCharacter: vi.fn(),
  updateCharacter: vi.fn(),
  deleteCharacter: vi.fn(),
  importCharacters: vi.fn(),
  fetchCharacterThumbnail: vi.fn(async () => null),
}));

beforeAll(() => {
  if (typeof URL.createObjectURL !== 'function') {
    (URL as unknown as { createObjectURL: (obj: Blob | File) => string }).createObjectURL = () =>
      'blob:mock-object-url';
  }
  if (typeof URL.revokeObjectURL !== 'function') {
    (URL as unknown as { revokeObjectURL: (url: string) => void }).revokeObjectURL = () => {
      /* no-op */
    };
  }
});

async function pickFile(name = 'pose.png') {
  const input = document.querySelector(
    'input[type="file"][data-testid="control-file-input"]'
  ) as HTMLInputElement;
  expect(input).toBeTruthy();
  Object.defineProperty(input, 'files', {
    value: [new File(['fake-bytes'], name, { type: 'image/png' })],
    configurable: true,
  });
  fireEvent.change(input);
  await screen.findByTestId('control-thumb');
  await screen.findByTestId('control-uploaded');
}

describe('GenerationForm - ControlNet en diffusion-only', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
  });

  it('con supports_controlnet el panel se muestra pese a ser diffusion-only', async () => {
    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);
    await screen.findByText(/usa su propio/i);

    expect(screen.queryByText(/Control \(ControlNet\)/i)).toBeInTheDocument();
  });

  it('la senal viaja en el payload junto con los *_override de la familia', async () => {
    const { submitGeneration } = await import('../api');
    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);
    await screen.findByText(/usa su propio/i);

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'zimage con control' } });

    fireEvent.click(await screen.findByText(/Control \(ControlNet\)/i));
    await pickFile();

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));
    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });

    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.control).toEqual({
      image_name: 'controlnet_7.png',
      strength: 0.7,
      preprocess: 'canny',
    });
    // Sigue siendo el ramal diffusion-only: los valores de la spec viajan como
    // overrides y los campos avanzados de all-in-one no aparecen.
    expect(call.steps_override).toBe(8);
    expect(call.cfg_override).toBe(1);
    expect(call).not.toHaveProperty('clip_skip');
    expect(call).not.toHaveProperty('vae');
  });
});
