/**
 * Tests del selector de tipo de senal ControlNet (F18).
 *
 * Bug que cubren: la UI nunca mandaba `model` ni `type`, asi que con varios
 * ControlNets instalados (canny + depth + openpose, que el Model Manager
 * ofrece descargar) TODAS las senales de un request resolvian al primero del
 * registry. El selector deja elegir el tipo por senal.
 */

import { describe, it, expect, vi, beforeEach, beforeAll } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import GenerationForm from './GenerationForm';
import type { ModelEntry, ModelFamilyGroup, ModelCompatibility, Style } from '../api';

const SAMPLE_FAMILIES: ModelFamilyGroup[] = [
  {
    family: 'sdxl',
    label: 'Stable Diffusion XL',
    models: [
      { name: 'sdxl-base', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 } satisfies ModelEntry,
    ],
  },
];

const SAMPLE_COMPAT_SDXL: ModelCompatibility = {
  model: { name: 'sdxl-base', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 },
  arch: 'sdxl',
  loras: { compatible: [], sin_clasificar: [] },
  vaes: { compatible: [], sin_clasificar: [] },
};
(SAMPLE_COMPAT_SDXL.model as { family?: string }).family = 'sdxl';

/** Tres ControlNets instalados, uno por tipo. */
const CONTROLNETS_INSTALADOS = [
  { name: 'CN Canny', path: 'controlnet-canny-sdxl.safetensors', type: 'canny', family: null },
  { name: 'CN Depth', path: 'controlnet-depth-sdxl.safetensors', type: 'depth', family: null },
  { name: 'CN Pose', path: 'OpenPoseXL2.safetensors', type: 'openpose', family: null },
];

const fetchControlNetsMock = vi.fn(async () => CONTROLNETS_INSTALADOS);

vi.mock('../api', () => ({
  fetchFamilies: vi.fn(async () => SAMPLE_FAMILIES),
  fetchCompatible: vi.fn(async () => SAMPLE_COMPAT_SDXL),
  fetchModels: vi.fn(async () => []),
  fetchStyles: vi.fn(async () => [] as Style[]),
  submitGeneration: vi.fn(async () => ({ prompt_id: 'job-types-1' })),
  cleanGenerationRequest: vi.fn((req: unknown) => req),
  uploadControlImage: vi.fn(async () => ({ image_name: 'cn_0.png' })),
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
  fetchControlNets: (...args: unknown[]) => fetchControlNetsMock(...(args as [])),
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

function makeFile(name = 'ctrl.png', type = 'image/png'): File {
  return new File(['fake-bytes'], name, { type });
}

/** Abre el form, escribe el prompt y despliega la seccion Control. */
async function abrirControl(prompt = 'con tipos') {
  render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);
  const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
  fireEvent.change(textarea, { target: { value: prompt } });
  await screen.findByText(/sdxl-base/);
  fireEvent.click(await screen.findByText(/Control \(ControlNet\)/i));
}

async function subirEnSlot(idx: number, file: File) {
  const testid = idx === 0 ? 'control-file-input' : `control-file-input-${idx}`;
  const input = document.querySelector(
    `input[type="file"][data-testid="${testid}"]`,
  ) as HTMLInputElement;
  expect(input).toBeTruthy();
  Object.defineProperty(input, 'files', { value: [file], configurable: true });
  fireEvent.change(input);
  await screen.findByTestId(idx === 0 ? 'control-thumb' : `control-thumb-${idx}`);
  await screen.findByTestId(idx === 0 ? 'control-uploaded' : `control-uploaded-${idx}`);
}

async function generarYLeerPayload() {
  const { submitGeneration } = await import('../api');
  fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));
  await waitFor(() => {
    expect(submitGeneration).toHaveBeenCalledTimes(1);
  });
  return (submitGeneration as any).mock.calls[0][0];
}

describe('ControlSection - selector de tipo (F18)', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    fetchControlNetsMock.mockResolvedValue(CONTROLNETS_INSTALADOS);
  });

  it('con varios ControlNets instalados muestra el selector de tipo', async () => {
    await abrirControl();
    const select = await screen.findByTestId('control-type');
    expect(select).toBeInTheDocument();
    // Auto + los 3 tipos instalados.
    expect((select as HTMLSelectElement).options).toHaveLength(4);
  });

  it('el selector arranca en Auto y el payload NO lleva type', async () => {
    await abrirControl();
    await screen.findByTestId('control-type');
    await subirEnSlot(0, makeFile());

    const call = await generarYLeerPayload();
    expect(call.control).toEqual({
      image_name: 'cn_0.png',
      strength: 0.7,
      preprocess: 'canny',
    });
    expect(call.control).not.toHaveProperty('type');
  });

  it('elegir "depth" manda type=depth en el payload', async () => {
    await abrirControl();
    const select = await screen.findByTestId('control-type');
    await subirEnSlot(0, makeFile());
    fireEvent.change(select, { target: { value: 'depth' } });

    const call = await generarYLeerPayload();
    expect(call.control.type).toBe('depth');
  });

  it('un tipo distinto de canny apaga el preprocesado y deshabilita el checkbox', async () => {
    await abrirControl();
    const select = await screen.findByTestId('control-type');
    await subirEnSlot(0, makeFile());

    const canny = screen.getByTestId('control-canny') as HTMLInputElement;
    expect(canny.checked).toBe(true);
    expect(canny.disabled).toBe(false);

    fireEvent.change(select, { target: { value: 'openpose' } });

    await waitFor(() => {
      expect((screen.getByTestId('control-canny') as HTMLInputElement).checked).toBe(false);
    });
    expect((screen.getByTestId('control-canny') as HTMLInputElement).disabled).toBe(true);

    const call = await generarYLeerPayload();
    expect(call.control).toEqual({
      image_name: 'cn_0.png',
      strength: 0.7,
      preprocess: null,
      type: 'openpose',
    });
  });

  it('elegir canny explicitamente deja el preprocesado disponible', async () => {
    await abrirControl();
    const select = await screen.findByTestId('control-type');
    await subirEnSlot(0, makeFile());

    fireEvent.change(select, { target: { value: 'canny' } });

    const canny = screen.getByTestId('control-canny') as HTMLInputElement;
    expect(canny.disabled).toBe(false);
    expect(canny.checked).toBe(true);

    const call = await generarYLeerPayload();
    expect(call.control).toEqual({
      image_name: 'cn_0.png',
      strength: 0.7,
      preprocess: 'canny',
      type: 'canny',
    });
  });

  it('volver a Auto quita el type del payload', async () => {
    await abrirControl();
    const select = await screen.findByTestId('control-type');
    await subirEnSlot(0, makeFile());

    fireEvent.change(select, { target: { value: 'depth' } });
    fireEvent.change(select, { target: { value: '' } });

    const call = await generarYLeerPayload();
    expect(call.control).not.toHaveProperty('type');
  });

  it('dos senales con tipos distintos viajan con su type propio', async () => {
    const { uploadControlImage } = await import('../api');
    (uploadControlImage as any)
      .mockImplementationOnce(async () => ({ image_name: 'bordes.png' }))
      .mockImplementationOnce(async () => ({ image_name: 'profundidad.png' }));

    await abrirControl('dos tipos');
    await screen.findByTestId('control-type');
    await subirEnSlot(0, makeFile('a.png'));
    fireEvent.change(screen.getByTestId('control-type'), { target: { value: 'canny' } });

    fireEvent.click(screen.getByTestId('control-add'));
    await subirEnSlot(1, makeFile('b.png'));
    fireEvent.change(await screen.findByTestId('control-type-1'), { target: { value: 'depth' } });

    const call = await generarYLeerPayload();
    expect(call.controls).toHaveLength(2);
    expect(call.controls[0].type).toBe('canny');
    expect(call.controls[1].type).toBe('depth');
    // La 2da es un mapa ya preprocesado: sin canny.
    expect(call.controls[1].preprocess).toBeNull();
  });

  it('con un solo tipo instalado el selector no se muestra (no aporta)', async () => {
    fetchControlNetsMock.mockResolvedValue([CONTROLNETS_INSTALADOS[0]]);
    await abrirControl();
    await subirEnSlot(0, makeFile());
    expect(screen.queryByTestId('control-type')).toBeNull();
  });

  it('si el catalogo de ControlNets falla se sigue en modo auto sin romper', async () => {
    fetchControlNetsMock.mockRejectedValue(new Error('backend caido'));
    await abrirControl();
    await subirEnSlot(0, makeFile());
    expect(screen.queryByTestId('control-type')).toBeNull();

    const call = await generarYLeerPayload();
    expect(call.control).not.toHaveProperty('type');
  });

  it('ControlNets sin tipo reconocido no ensucian el selector', async () => {
    fetchControlNetsMock.mockResolvedValue([
      ...CONTROLNETS_INSTALADOS,
      { name: 'raro', path: 'modelo_raro.safetensors', type: null, family: null },
    ] as any);
    await abrirControl();
    const select = await screen.findByTestId('control-type');
    expect((select as HTMLSelectElement).options).toHaveLength(4);
  });
});
