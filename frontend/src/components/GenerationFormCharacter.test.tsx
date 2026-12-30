/**
 * Cableado del selector de personajes en GenerationForm.
 *
 * Va en su propio archivo (como ControlSectionDiffusion/Emit/Types) porque
 * necesita mockear `../api/characters`, que el test grande no conoce.
 *
 * Lo que se verifica es justo donde este proyecto ya se tropezó dos veces: que
 * el dato ELEGIDO EN LA UI VIAJE en el body. Pasó con las LoRAs (`8f26d62`) y
 * con las señales de ControlNet en diffusion-only (`c3762d8`): el control se
 * veía, se podía usar, y no se mandaba nada. Un test de render no lo detecta.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import GenerationForm from './GenerationForm';
import type { ModelFamilyGroup, ModelCompatibility, Style } from '../api';
import type { Character } from '../api/characters';

const FAMILIES: ModelFamilyGroup[] = [
  {
    family: 'sdxl',
    label: 'Stable Diffusion XL',
    models: [{ name: 'sdxl-base', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 }],
  },
  {
    family: 'illustrious',
    label: 'Illustrious',
    models: [{ name: 'illustrious-v1', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 }],
  },
];

const COMPAT: ModelCompatibility = {
  model: { name: 'sdxl-base', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 },
  arch: 'sdxl',
  loras: { compatible: [], sin_clasificar: [] },
  vaes: { compatible: [], sin_clasificar: [] },
};

const MOONFERN: Character = {
  id: 'moonfern',
  name: 'Moonfern',
  description: 'Influencer IA',
  model: 'illustrious-v1',
  trigger: 'moonfern',
  loras: [],
  negative: 'blurry',
  defaults: { steps: 8, cfg: 1 },
  variants: [],
};

vi.mock('../api', () => ({
  fetchFamilies: vi.fn(async () => FAMILIES),
  fetchCompatible: vi.fn(async () => COMPAT),
  fetchModels: vi.fn(async () => []),
  fetchStyles: vi.fn(async () => [] as Style[]),
  submitGeneration: vi.fn(async () => ({ prompt_id: 'job-1' })),
  cleanGenerationRequest: vi.fn((req: unknown) => req),
  listImages: vi.fn(async () => []),
  createStyle: vi.fn(),
  deleteStyle: vi.fn(),
  fetchGenerationPresets: vi.fn(async () => []),
  fetchProjects: vi.fn(async () => []),
  fetchProject: vi.fn(),
  fetchProjectReadiness: vi.fn(),
  saveGenerationPreset: vi.fn(),
  deleteGenerationPreset: vi.fn(),
  generateCloud: vi.fn(),
  fetchTagSuggestions: vi.fn(async () => []),
}));

vi.mock('../api/characters', () => ({
  fetchCharacters: vi.fn(async () => [] as Character[]),
  createCharacter: vi.fn(async (payload: any) => ({ ...MOONFERN, ...payload, id: 'nuevo' })),
  updateCharacter: vi.fn(async (id: string, payload: any) => ({ ...MOONFERN, ...payload, id })),
  deleteCharacter: vi.fn(async () => {}),
  // El CharacterPicker pide la miniatura al elegir un personaje: sin este
  // mock la llamada da undefined y rompe los tests que lo montan.
  fetchCharacterThumbnail: vi.fn(async () => null),
}));

async function renderConPersonaje() {
  const { fetchCharacters } = await import('../api/characters');
  (fetchCharacters as any).mockResolvedValueOnce([MOONFERN]);
  render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);
  const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
  fireEvent.change(textarea, { target: { value: 'a fox' } });
  return screen.findByRole('combobox', { name: 'Personaje' });
}

describe('GenerationForm · personajes', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
  });

  it('sin personajes guardados no ofrece el selector', async () => {
    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);
    expect(await screen.findByText(/No hay personajes guardados todavía/i)).toBeInTheDocument();
  });

  it('elegir un personaje manda su id en el body', async () => {
    const { submitGeneration } = await import('../api');
    const select = await renderConPersonaje();

    fireEvent.change(select, { target: { value: 'moonfern' } });
    fireEvent.click(screen.getByRole('button', { name: /generar/i }));

    await waitFor(() => expect(submitGeneration).toHaveBeenCalledTimes(1));
    const body = (submitGeneration as any).mock.calls[0][0];
    expect(body.character).toBe('moonfern');
  });

  it('elegir una variante manda variant en el body (junto al character)', async () => {
    const { fetchCharacters } = await import('../api/characters');
    const conVariante: Character = {
      ...MOONFERN,
      variants: [{ id: 'formal', label: 'Formal', prompt_add: 'suit', loras: [] }],
    };
    (fetchCharacters as any).mockResolvedValueOnce([conVariante]);
    const { submitGeneration } = await import('../api');

    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);
    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'a fox' } });

    const select = await screen.findByRole('combobox', { name: 'Personaje' });
    fireEvent.change(select, { target: { value: 'moonfern' } });

    // El selector de variante aparece porque el personaje tiene variantes.
    const variantSelect = await screen.findByRole('combobox', { name: 'Variante' });
    fireEvent.change(variantSelect, { target: { value: 'formal' } });
    fireEvent.click(screen.getByRole('button', { name: /generar/i }));

    await waitFor(() => expect(submitGeneration).toHaveBeenCalledTimes(1));
    const body = (submitGeneration as any).mock.calls[0][0];
    expect(body.character).toBe('moonfern');
    expect(body.variant).toBe('formal');
  });

  it('elegir un personaje precarga su checkpoint y sus defaults en el formulario', async () => {
    const { submitGeneration } = await import('../api');
    const select = await renderConPersonaje();

    fireEvent.change(select, { target: { value: 'moonfern' } });
    fireEvent.click(screen.getByRole('button', { name: /generar/i }));

    await waitFor(() => expect(submitGeneration).toHaveBeenCalledTimes(1));
    const body = (submitGeneration as any).mock.calls[0][0];
    // La UI manda SIEMPRE steps/cfg, así que el backend no puede rellenarlos:
    // por eso el formulario tiene que precargarlos al elegir el personaje.
    expect(body.model).toBe('illustrious-v1');
    expect(body.steps).toBe(8);
    expect(body.cfg).toBe(1);
  });

  it('guardar como personaje manda el estado actual del formulario', async () => {
    const { createCharacter } = await import('../api/characters');
    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);

    const negativo = await screen.findByPlaceholderText(/elementos a evitar/i);
    fireEvent.change(negativo, { target: { value: 'borroso' } });
    await screen.findByText(/sdxl-base/);

    fireEvent.click(screen.getByRole('button', { name: /guardar como personaje/i }));
    fireEvent.change(screen.getByLabelText('Nombre del personaje'), {
      target: { value: '  Moonfern  ' },
    });
    fireEvent.change(screen.getByLabelText('Trigger del personaje'), {
      target: { value: 'moonfern' },
    });
    fireEvent.click(screen.getByRole('button', { name: /guardar personaje/i }));

    await waitFor(() => expect(createCharacter).toHaveBeenCalledTimes(1));
    const payload = (createCharacter as any).mock.calls[0][0];
    expect(payload.name).toBe('Moonfern');
    expect(payload.trigger).toBe('moonfern');
    expect(payload.model).toBe('sdxl-base');
    expect(payload.negative).toBe('borroso');
    // defaults solo con claves que el backend acepta.
    expect(payload.defaults.width).toBe(1024);
    expect(payload.defaults.steps).toBe(30);
    expect(payload.defaults).not.toHaveProperty('seed');
  });

  it('guardar con seed lockeada persiste seed en defaults', async () => {
    const { createCharacter } = await import('../api/characters');
    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);

    await screen.findByText(/sdxl-base/);
    // El usuario fija un seed a propósito: tipea el valor y activa el lock.
    fireEvent.change(screen.getByPlaceholderText('Aleatoria'), { target: { value: '12345' } });
    fireEvent.click(screen.getByRole('button', { name: /fijar seed entre generaciones/i }));

    fireEvent.click(screen.getByRole('button', { name: /guardar como personaje/i }));
    fireEvent.change(screen.getByLabelText('Nombre del personaje'), { target: { value: 'Moonfern' } });
    fireEvent.change(screen.getByLabelText('Trigger del personaje'), { target: { value: 'moonfern' } });
    fireEvent.click(screen.getByRole('button', { name: /guardar personaje/i }));

    await waitFor(() => expect(createCharacter).toHaveBeenCalledTimes(1));
    const payload = (createCharacter as any).mock.calls[0][0];
    // Con lock + valor válido, el seed viaja en defaults (cierra el ciclo v2).
    expect(payload.defaults.seed).toBe(12345);
  });

  it('actualizar un personaje precarga sus datos y manda el formulario actual', async () => {
    const { updateCharacter } = await import('../api/characters');
    const select = await renderConPersonaje();
    fireEvent.change(select, { target: { value: 'moonfern' } });

    fireEvent.click(screen.getByRole('button', { name: /actualizar personaje/i }));

    // El formulario arranca con los datos del personaje, no vacío: editar es
    // retocar lo que ya hay.
    expect((screen.getByLabelText('Nombre del personaje') as HTMLInputElement).value).toBe(
      'Moonfern',
    );
    expect((screen.getByLabelText('Trigger del personaje') as HTMLInputElement).value).toBe(
      'moonfern',
    );

    fireEvent.change(screen.getByLabelText('Trigger del personaje'), {
      target: { value: 'moonfern_v2' },
    });
    fireEvent.click(screen.getByRole('button', { name: /^actualizar personaje$/i }));

    await waitFor(() => expect(updateCharacter).toHaveBeenCalledTimes(1));
    const [id, payload] = (updateCharacter as any).mock.calls[0];
    expect(id).toBe('moonfern');
    expect(payload.trigger).toBe('moonfern_v2');
    // Y arrastra los parámetros que haya ahora en el formulario: el caso real
    // es "ajusté esto hasta que quedó bien, guardalo en el personaje".
    expect(payload.defaults.steps).toBe(8);
  });

  it('sin personaje elegido no se ofrece actualizar', async () => {
    await renderConPersonaje();
    expect(screen.queryByRole('button', { name: /actualizar personaje/i })).toBeNull();
  });

  it('volver a "— Ninguno —" deja de mandar el personaje', async () => {
    const { submitGeneration } = await import('../api');
    const select = await renderConPersonaje();

    fireEvent.change(select, { target: { value: 'moonfern' } });
    fireEvent.change(select, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: /generar/i }));

    await waitFor(() => expect(submitGeneration).toHaveBeenCalledTimes(1));
    const body = (submitGeneration as any).mock.calls[0][0];
    expect(body.character).toBeUndefined();
  });
});
