import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import GenerationForm from './GenerationForm';
import type {
  ModelEntry,
  ModelFamilyGroup,
  ModelCompatibility,
  Style,
} from '../api';

const SAMPLE_FAMILIES: ModelFamilyGroup[] = [
  {
    family: 'sdxl',
    label: 'Stable Diffusion XL',
    models: [
      { name: 'sdxl-base', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 } satisfies ModelEntry,
    ],
  },
  {
    family: 'illustrious',
    label: 'Illustrious',
    models: [
      { name: 'illustrious-v1', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 } satisfies ModelEntry,
    ],
  },
  {
    family: 'flux1',
    label: 'Flux.1',
    models: [
      { name: 'flux1-dev', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 24 } satisfies ModelEntry,
    ],
  },
];

const SAMPLE_COMPAT_SDXL: ModelCompatibility = {
  model: { name: 'sdxl-base', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 },
  arch: 'sdxl',
  loras: {
    compatible: [{ name: 'sdxl-detail-lora', kind: 'lora', quantization: 'fp16', vram_min_gb: 4 }],
    sin_clasificar: [{ name: 'mystery-lora', kind: 'lora', quantization: 'fp16', vram_min_gb: 4 }],
  },
  vaes: {
    compatible: [{ name: 'sdxl-vae', kind: 'vae', quantization: 'fp16', vram_min_gb: 1 }],
    sin_clasificar: [{ name: 'unknown-vae', kind: 'vae', quantization: 'fp16', vram_min_gb: 1 }],
  },
};

const SAMPLE_COMPAT_ILL: ModelCompatibility = {
  model: { name: 'illustrious-v1', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 },
  arch: 'sdxl',
  loras: {
    compatible: [{ name: 'illy-char-lora', kind: 'lora', quantization: 'fp16', vram_min_gb: 4 }],
    sin_clasificar: [],
  },
  vaes: { compatible: [], sin_clasificar: [] },
};

(SAMPLE_COMPAT_SDXL.model as { family?: string }).family = 'sdxl';
(SAMPLE_COMPAT_ILL.model as { family?: string }).family = 'illustrious';

const SAMPLE_COMPAT_FLUX: ModelCompatibility = {
  model: { name: 'flux1-dev', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 24 } as ModelCompatibility['model'],
  arch: 'flux1',
  loras: {
    compatible: [{ name: 'flux-detail-lora', kind: 'lora', quantization: 'fp16', vram_min_gb: 4 }],
    sin_clasificar: [],
  },
  vaes: { compatible: [], sin_clasificar: [] },
};
(SAMPLE_COMPAT_FLUX.model as { family?: string }).family = 'flux1';

const compatByName: Record<string, ModelCompatibility> = {
  'sdxl-base': SAMPLE_COMPAT_SDXL,
  'illustrious-v1': SAMPLE_COMPAT_ILL,
  'flux1-dev': SAMPLE_COMPAT_FLUX,
};

vi.mock('../api', () => ({
  fetchFamilies: vi.fn(async () => SAMPLE_FAMILIES),
  fetchCompatible: vi.fn(async (name: string) => {
    const c = compatByName[name];
    if (!c) throw new Error(`no compat for ${name}`);
    return c;
  }),
  fetchModels: vi.fn(async () => []),
  fetchStyles: vi.fn(async () => [] as Style[]),
  submitGeneration: vi.fn(async () => ({ prompt_id: 'job-abc-123' })),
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
  generateCloud: vi.fn(async () => ({ filename: 'cloud-abc123.png', prompt_id: 'cloud-job-1' })),
  fetchTagSuggestions: vi.fn(async () => []),
}));

vi.mock('../api/characters', () => ({
  fetchCharacters: vi.fn(async () => []),
  createCharacter: vi.fn(),
  updateCharacter: vi.fn(),
  deleteCharacter: vi.fn(),
  importCharacters: vi.fn(),
  fetchCharacterThumbnail: vi.fn(async () => null),
}));

describe('GenerationForm', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    compatByName['sdxl-base'] = SAMPLE_COMPAT_SDXL;
    compatByName['illustrious-v1'] = SAMPLE_COMPAT_ILL;
    compatByName['flux1-dev'] = SAMPLE_COMPAT_FLUX;
  });

  it('carga familias y agrupa modelos en <optgroup>', async () => {
    const onStart = vi.fn();
    render(
      <GenerationForm
        activePromptId={null}
        onStart={onStart}
        onToast={() => {}}
      />
    );

    await waitFor(() => {
      expect(screen.getByText(/sdxl-base/)).toBeInTheDocument();
    });

    const select = screen.getByRole('combobox', { name: /Modelo/i });
    const optgroups = within(select as HTMLSelectElement).getAllByRole('group');
    expect(optgroups.length).toBe(4); // 3 familias locales + grupo Cloud fijo
    const labels = optgroups.map((g) => g.getAttribute('label'));
    expect(labels).toEqual(
      expect.arrayContaining(['Stable Diffusion XL', 'Illustrious', 'Flux.1'])
    );
  });

  it('cambiar checkpoint dispara fetchCompatible y muestra sus LoRAs', async () => {
    const { fetchCompatible } = await import('../api');
    const onStart = vi.fn();
    render(
      <GenerationForm
        activePromptId={null}
        onStart={onStart}
        onToast={() => {}}
      />
    );

    await screen.findByText(/sdxl-base/);

    // Por defecto selecciona sdxl-base; debería haberse pedido su compat.
    await waitFor(() => {
      expect(fetchCompatible).toHaveBeenCalledWith('sdxl-base');
    });

    // El panel de LoRAs debe mostrar los compatibles y los sin clasificar.
    expect(await screen.findByText(/sdxl-detail-lora/)).toBeInTheDocument();
    expect(await screen.findByText(/mystery-lora/)).toBeInTheDocument();
  });

  it('seleccionar LoRA + generar envía loras:[{name,strength}] en el payload', async () => {
    const { submitGeneration } = await import('../api');
    const onStart = vi.fn();
    render(
      <GenerationForm
        activePromptId={null}
        onStart={onStart}
        onToast={() => {}}
      />
    );

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'a cat in space' } });

    await screen.findByText(/sdxl-base/);

    // esperar a que aparezcan los LoRAs del modelo por defecto
    const loraCheckbox = await screen.findByRole('checkbox', { name: /sdxl-detail-lora/i });
    fireEvent.click(loraCheckbox);

    const submitBtn = screen.getByRole('button', { name: /generar/i });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });

    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.prompt).toBe('a cat in space');
    expect(call.model).toBe('sdxl-base');
    expect(call.loras).toEqual([{ name: 'sdxl-detail-lora', strength: 1 }]);
    expect(onStart).toHaveBeenCalledWith('job-abc-123');
  });

  it('deselecciona LoRAs cuando cambia la familia del checkpoint', async () => {
    const { submitGeneration } = await import('../api');
    const onStart = vi.fn();
    render(
      <GenerationForm
        activePromptId={null}
        onStart={onStart}
        onToast={() => {}}
      />
    );

    await screen.findByText(/sdxl-base/);

    // seleccionar un LoRA del primer modelo
    const loraCb = await screen.findByRole('checkbox', { name: /sdxl-detail-lora/i });
    fireEvent.click(loraCb);

    // cambiar a flux (otra familia)
    const select = screen.getByRole('combobox', { name: /Modelo/i }) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: 'flux1-dev' } });

    // el LoRA anterior debería limpiarse porque cambió la familia.
    await waitFor(() => {
      expect(screen.queryByRole('checkbox', { name: /sdxl-detail-lora/i })).toBeNull();
    });

    // el lora del nuevo modelo debe aparecer
    expect(await screen.findByText(/flux-detail-lora/)).toBeInTheDocument();

    (submitGeneration as any).mockClear();
    fireEvent.change(await screen.findByPlaceholderText(/describe lo que quieres/i), {
      target: { value: 'change family' },
    });
    fireEvent.click(screen.getByRole('button', { name: /generar/i }));
    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });
    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.model).toBe('flux1-dev');
    expect(call.loras).toBeUndefined();
  });

  it('presets de CFG setean el slider de CFG', async () => {
    const { submitGeneration } = await import('../api');
    const onStart = vi.fn();
    render(
      <GenerationForm
        activePromptId={null}
        onStart={onStart}
        onToast={() => {}}
      />
    );

    await screen.findByText(/sdxl-base/);

    // abrir el collapsable Avanzado
    fireEvent.click(screen.getByText(/^Avanzado$/));

    const creative = await screen.findByRole('button', { name: /Creative=4/i });
    fireEvent.click(creative);

    const precise = screen.getByRole('button', { name: /Precise=10/i });
    fireEvent.click(precise);

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'test cfg preset' } });

    fireEvent.click(screen.getByRole('button', { name: /generar/i }));

    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });

    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.cfg).toBe(10);
    expect(creative).toBeInTheDocument();
  });

  it('toggle "Prioridad: al frente" envía priority:"front" en el body cuando está activo', async () => {
    const { submitGeneration } = await import('../api');
    const onStart = vi.fn();
    render(
      <GenerationForm
        activePromptId={null}
        onStart={onStart}
        onToast={() => {}}
      />
    );

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'priority on' } });
    await screen.findByText(/sdxl-base/);

    // Sin activarlo, no viaja priority en el body.
    fireEvent.click(screen.getByRole('button', { name: /generar/i }));
    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });
    let call = (submitGeneration as any).mock.calls[0][0];
    expect(call).not.toHaveProperty('priority');

    // Activar el toggle y volver a generar.
    (submitGeneration as any).mockClear();
    const priorityToggle = screen.getByTestId('priority-front') as HTMLInputElement;
    expect(priorityToggle.checked).toBe(false);
    fireEvent.click(priorityToggle);
    expect(priorityToggle.checked).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: /generar/i }));
    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });
    call = (submitGeneration as any).mock.calls[0][0];
    expect(call.priority).toBe('front');
  });

  it('campos avanzados vacios NO viajan en el payload (regresion)', async () => {
    const { submitGeneration } = await import('../api');
    const onStart = vi.fn();
    render(
      <GenerationForm
        activePromptId={null}
        onStart={onStart}
        onToast={() => {}}
      />
    );

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'test defaults' } });
    await screen.findByText(/sdxl-base/);

    fireEvent.click(screen.getByRole('button', { name: /generar/i }));

    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });

    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call).not.toHaveProperty('sampler');
    expect(call).not.toHaveProperty('scheduler');
    expect(call).not.toHaveProperty('clip_skip');
    expect(call).not.toHaveProperty('vae');
    expect(call).not.toHaveProperty('loras');
  });
});

describe('GenerationForm - variaciones xN', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    compatByName['sdxl-base'] = SAMPLE_COMPAT_SDXL;
    compatByName['illustrious-v1'] = SAMPLE_COMPAT_ILL;
    compatByName['flux1-dev'] = SAMPLE_COMPAT_FLUX;
  });

  it('x4 sin seed lock dispara 4 submits sin campo seed y avisa via onBatchQueued', async () => {
    const { submitGeneration } = await import('../api');
    let seq = 0;
    (submitGeneration as any).mockImplementation(async () => ({ prompt_id: `job-v${++seq}` }));
    const onBatchQueued = vi.fn();
    const onToast = vi.fn();
    render(
      <GenerationForm
        activePromptId={null}
        onStart={() => {}}
        onToast={onToast}
        onBatchQueued={onBatchQueued}
      />
    );

    await screen.findByText(/sdxl-base/);
    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'four variations please' } });

    const variationsSelect = screen.getByLabelText(/^Variaciones$/i) as HTMLSelectElement;
    expect(variationsSelect.value).toBe('1');
    fireEvent.change(variationsSelect, { target: { value: '4' } });
    expect(variationsSelect.value).toBe('4');

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));

    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(4);
    });

    // Cada submit es idéntico y NO incluye la propiedad `seed`.
    const calls = (submitGeneration as any).mock.calls.map((c: any[]) => c[0]);
    expect(calls).toHaveLength(4);
    for (const body of calls) {
      expect(body).not.toHaveProperty('seed');
      expect(body.prompt).toBe('four variations please');
      expect(body.model).toBe('sdxl-base');
    }

    // F12d: los 4 submits comparten el MISMO group_id no vacío (así el
    // historial los agrupa en una card-grupo y la grilla los recupera).
    const groupIds = calls.map((body: any) => body.group_id);
    expect(groupIds[0]).toBeTruthy();
    expect(typeof groupIds[0]).toBe('string');
    expect(new Set(groupIds).size).toBe(1);

    // onBatchQueued se invoca con N y el toast refleja el conteo.
    expect(onBatchQueued).toHaveBeenCalledTimes(1);
    expect(onBatchQueued).toHaveBeenCalledWith(4);
    expect(onToast).toHaveBeenCalledWith('4 variaciones encoladas', 'ok');
  });

  it('con el modo batch activo el selector de variaciones esta deshabilitado', async () => {
    render(
      <GenerationForm
        activePromptId={null}
        onStart={() => {}}
        onToast={() => {}}
      />
    );

    await screen.findByText(/sdxl-base/);

    const batchCheckbox = screen.getByRole('checkbox', {
      name: /modo batch/i,
    }) as HTMLInputElement;

    // Sin batch: el selector está visible y habilitado.
    let variationsSelect = screen.getByLabelText(/^Variaciones$/i) as HTMLSelectElement;
    expect(variationsSelect.disabled).toBe(false);

    // BUG 1 (auditoría 3-bugs): con batchMode activo el label completo se
    // oculta del DOM (no solo se deshabilita). Antes el <select> seguía
    // accesible vía label; ahora NO existe.
    fireEvent.click(batchCheckbox);
    expect(batchCheckbox.checked).toBe(true);
    expect(screen.queryByLabelText(/^Variaciones$/i)).toBeNull();

    // Al apagar el batch, vuelve a estar visible y habilitado.
    fireEvent.click(batchCheckbox);
    expect(batchCheckbox.checked).toBe(false);
    variationsSelect = screen.getByLabelText(/^Variaciones$/i) as HTMLSelectElement;
    expect(variationsSelect.disabled).toBe(false);
  });

  // BUG 1 (auditoría 3-bugs): con batchMode activo + variations=x4 + 1 sola
  // línea de prompt, el bug era que se encolaban x4 variaciones porque el if
  // variations>1 && !batchMode se seguía cumpliendo (variations=4 y batchMode=true
  // quedaban en true || false = true… no, era al revés: el `!batchMode` lo
  // desactivaba, PERO si la línea era única el batch tampoco disparaba, así
  // que caíamos al camino "1 trabajo" con la variations del state). Ahora
  // con effectiveVariations=batchMode?1:variations, se encola 1 trabajo sin
  // variations ni group_id, sin importar cuántas líneas haya.
  it('batchMode + 1 línea + variations=x4 encola 1 trabajo sin variaciones', async () => {
    const { submitGeneration } = await import('../api');
    render(
      <GenerationForm
        activePromptId={null}
        onStart={() => {}}
        onToast={() => {}}
      />
    );

    await screen.findByText(/sdxl-base/);

    // Activar batchMode.
    const batchCheckbox = screen.getByRole('checkbox', { name: /modo batch/i }) as HTMLInputElement;
    fireEvent.click(batchCheckbox);
    expect(batchCheckbox.checked).toBe(true);

    // Forzar variations=x4 (aunque el selector está oculto, dejamos el state
    // tocado para asegurarnos de que el camino efectivo gana).
    // Como el <label> ya NO se renderiza con batchMode, no podemos cambiarlo
    // por DOM. Probamos el camino "estado natural": variations arranca en 1,
    // pero también testeamos subiendo variations ANTES de activar batch y
    // dejando el selector escondido después.
    const variationsSelect = screen.queryByLabelText(/^Variaciones$/i) as HTMLSelectElement | null;
    if (variationsSelect) {
      // Si por algún motivo el selector sigue presente (no debería), lo subimos.
      fireEvent.change(variationsSelect, { target: { value: '4' } });
    } else {
      // El selector está oculto (correcto). Subimos variations antes de activar batch
      // y luego activamos batch: re-renderizamos para limpiar el selector.
      // Patrón más simple: probar la lógica con un valor de variations ya
      // elevado — lo cubrimos testeando el camino inverso más abajo.
    }

    // 1 sola línea de prompt.
    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'una sola línea, batch activo' } });

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));

    // Debe encolarse exactamente 1 trabajo (no 4), sin group_id ni variations>1.
    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });
    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.prompt).toBe('una sola línea, batch activo');
    expect(call.model).toBe('sdxl-base');
    expect(call).not.toHaveProperty('group_id');
  });

  // Variante explícita del anterior: variations=x4 ANTES de activar batchMode,
  // luego activar batch. El selector se oculta pero el state variations sigue
  // siendo 4. El handler debe forzar variations=1 cuando batch está activo.
  it('batchMode activo anula variations del state: x4 almacenado → encola 1', async () => {
    const { submitGeneration } = await import('../api');
    render(
      <GenerationForm
        activePromptId={null}
        onStart={() => {}}
        onToast={() => {}}
      />
    );

    await screen.findByText(/sdxl-base/);

    // Subir variations a x4 ANTES de activar batch (el selector sí está visible).
    const variationsSelect = screen.getByLabelText(/^Variaciones$/i) as HTMLSelectElement;
    fireEvent.change(variationsSelect, { target: { value: '4' } });
    expect(variationsSelect.value).toBe('4');

    // Activar batch: el selector de variaciones debe ocultarse del DOM.
    const batchCheckbox = screen.getByRole('checkbox', { name: /modo batch/i }) as HTMLInputElement;
    fireEvent.click(batchCheckbox);
    expect(batchCheckbox.checked).toBe(true);
    expect(screen.queryByLabelText(/^Variaciones$/i)).toBeNull();

    // Una sola línea de prompt (no se dispara batch porque lines.length === 1).
    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'uno' } });

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));

    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });
    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.prompt).toBe('uno');
    expect(call).not.toHaveProperty('group_id');
    expect(call.model).toBe('sdxl-base');
  });

  // BUG 1 (auditoría 3-bugs, parte UI): el label del selector Variaciones NO
  // se renderiza cuando batchMode está activo (mismo trato que los toggles de
  // batch y prioridad). Antes del fix el label quedaba visible aunque el
  // <select> interno estuviera disabled.
  it('el selector de variaciones NO se renderiza con batchMode activo', async () => {
    render(
      <GenerationForm
        activePromptId={null}
        onStart={() => {}}
        onToast={() => {}}
      />
    );

    await screen.findByText(/sdxl-base/);

    // Sin batchMode: el selector existe.
    expect(screen.getByLabelText(/^Variaciones$/i)).toBeInTheDocument();

    // Activar batch: el selector desaparece del DOM (no solo se oculta).
    const batchCheckbox = screen.getByRole('checkbox', { name: /modo batch/i }) as HTMLInputElement;
    fireEvent.click(batchCheckbox);
    expect(screen.queryByLabelText(/^Variaciones$/i)).toBeNull();

    // Apagar batch: vuelve a aparecer.
    fireEvent.click(batchCheckbox);
    expect(screen.getByLabelText(/^Variaciones$/i)).toBeInTheDocument();
  });
});

describe('GenerationForm - cloud (Seedream 5.0)', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    compatByName['sdxl-base'] = SAMPLE_COMPAT_SDXL;
    compatByName['illustrious-v1'] = SAMPLE_COMPAT_ILL;
    compatByName['flux1-dev'] = SAMPLE_COMPAT_FLUX;
  });

  const selectCloudModel = async () => {
    const select = screen.getByRole('combobox', { name: /Modelo/i }) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: 'cloud:seedream' } });
    return select;
  };

  it('elegir Seedream oculta LoRAs/paneles locales y muestra el select de Tamaño (2k por defecto)', async () => {
    render(
      <GenerationForm
        activePromptId={null}
        onStart={() => {}}
        onToast={() => {}}
      />
    );

    await screen.findByText(/sdxl-base/);

    // El optgroup Cloud está al final del selector con la opción fija.
    const select = screen.getByRole('combobox', { name: /Modelo/i });
    const optgroups = within(select as HTMLSelectElement).getAllByRole('group');
    const labels = optgroups.map((g) => g.getAttribute('label'));
    expect(labels[labels.length - 1]).toBe('Cloud');
    expect(within(select as HTMLSelectElement).getByRole('option', { name: 'Seedream 5.0 (Cloud)' })).toBeInTheDocument();

    await selectCloudModel();

    // Aparece el select de Tamaño con 2k por defecto.
    const sizeSelect = await screen.findByRole('combobox', { name: /Tamaño/i }) as HTMLSelectElement;
    expect(sizeSelect.value).toBe('2k');
    const sizeOptions = within(sizeSelect).getAllByRole('option').map((o) => o.textContent);
    expect(sizeOptions).toEqual(['2k', '3k', '4k']);

    // Se OCULTAN (no solo deshabilitan) los paneles que no aplican.
    expect(screen.queryByText(/^LoRAs/)).toBeNull();
    expect(screen.queryByRole('combobox', { name: /VAE/i })).toBeNull();
    expect(screen.queryByText(/^Avanzado$/)).toBeNull();
    expect(screen.queryByText(/Control \(ControlNet\)/)).toBeNull();
    expect(screen.queryByText(/^Semilla$/)).toBeNull();
    expect(screen.queryByText(/^Pasos$/)).toBeNull();
    expect(screen.queryByText(/^CFG$/)).toBeNull();
    expect(screen.queryByRole('button', { name: '1:1' })).toBeNull();
    expect(screen.queryByLabelText(/^Variaciones$/i)).toBeNull();
    expect(screen.queryByPlaceholderText(/elementos a evitar/i)).toBeNull();

    // Volver a un modelo local restaura la vista normal (reuso/selector).
    fireEvent.change(screen.getByRole('combobox', { name: /Modelo/i }), { target: { value: 'sdxl-base' } });
    expect(await screen.findByText(/^LoRAs/)).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/elementos a evitar/i)).toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: /Tamaño/i })).toBeNull();
  });

  it('generar llama a generateCloud con prompt y size, NO a la generación local, y dispara onCloudDone', async () => {
    const { generateCloud, submitGeneration } = await import('../api');
    const onToast = vi.fn();
    const onStart = vi.fn();
    const onCloudDone = vi.fn();
    render(
      <GenerationForm
        activePromptId={null}
        onStart={onStart}
        onToast={onToast}
        onCloudDone={onCloudDone}
      />
    );

    await screen.findByText(/sdxl-base/);
    await selectCloudModel();

    const sizeSelect = await screen.findByRole('combobox', { name: /Tamaño/i });
    fireEvent.change(sizeSelect, { target: { value: '4k' } });

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'a dragon over the valley' } });
    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));

    await waitFor(() => {
      expect(generateCloud).toHaveBeenCalledTimes(1);
    });
    expect(generateCloud).toHaveBeenCalledWith('a dragon over the valley', '4k');
    expect(submitGeneration).not.toHaveBeenCalled();

    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith('Imagen cloud lista: cloud-abc123.png', 'ok');
    });
    expect(onCloudDone).toHaveBeenCalledTimes(1);
    // Sin WebSocket/cola local: onStart nunca se llama.
    expect(onStart).not.toHaveBeenCalled();
  });

  it('error 503 (sin API key) muestra toast de error con el detail y no toca la generación local', async () => {
    const { generateCloud, submitGeneration } = await import('../api');
    (generateCloud as any).mockRejectedValueOnce(new Error('Proveedor cloud no configurado: falta ARK_API_KEY'));
    const onToast = vi.fn();
    const onCloudDone = vi.fn();
    render(
      <GenerationForm
        activePromptId={null}
        onStart={() => {}}
        onToast={onToast}
        onCloudDone={onCloudDone}
      />
    );

    await screen.findByText(/sdxl-base/);
    await selectCloudModel();

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'cloud without key' } });
    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));

    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith('Proveedor cloud no configurado: falta ARK_API_KEY', 'error');
    });
    expect(submitGeneration).not.toHaveBeenCalled();
    expect(onCloudDone).not.toHaveBeenCalled();
    expect(await screen.findByText('Proveedor cloud no configurado: falta ARK_API_KEY')).toBeInTheDocument();
  });

  // --- M3: adaptación de la UI por familia de arquitectura ---

  // Capacidades de una familia diffusion-only. El motor soporta LoRAs
  // (LoraLoaderModelOnly) pero aún no control/vae/clip_skip; usa los valores de
  // la spec (pisables por override). Se inyecta en el compat de sdxl-base para
  // no tocar SAMPLE_FAMILIES (romperia el conteo de optgroups).
  const CAPS_DIFFUSION_ONLY = {
    familia: 'zimage',
    all_in_one: false,
    diffusion_only: true,
    steps: 8,
    cfg: 1,
    sampler: 'res_multistep',
    scheduler: 'simple',
    supports_loras: true,
    supports_controlnet: false,
    supports_vae_override: false,
    supports_clip_skip: false,
    supports_sampler_override: false,
  };

  it('familia diffusion-only muestra LoRAs y la nota, pero oculta ControlNet/VAE', async () => {
    compatByName['sdxl-base'] = {
      ...SAMPLE_COMPAT_SDXL,
      capabilities: CAPS_DIFFUSION_ONLY,
    } as ModelCompatibility;

    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);
    await screen.findByText(/sdxl-base/);

    // La nota aparece.
    const nota = await screen.findByText(/usa su propio/i);
    expect(nota).toBeInTheDocument();

    // Los controles editables de override se pre-cargan con la spec.
    const pasosInput = screen.getByLabelText(/^Pasos$/i) as HTMLInputElement;
    const cfgInput = screen.getByLabelText(/^CFG$/i) as HTMLInputElement;
    const samplerInput = screen.getByLabelText(/^Sampler$/i) as HTMLInputElement;
    const schedulerInput = screen.getByLabelText(/^Scheduler$/i) as HTMLInputElement;
    expect(pasosInput.value).toBe('8');
    expect(cfgInput.value).toBe('1');
    expect(samplerInput.value).toBe('res_multistep');
    expect(schedulerInput.value).toBe('simple');

    // Las LoRAs SÍ se muestran (el motor las soporta); ControlNet no.
    expect(screen.queryByText(/^LoRAs/)).toBeInTheDocument();
    expect(screen.queryByText(/Control \(ControlNet\)/)).not.toBeInTheDocument();
  });

  it('familia diffusion-only con LoRA seleccionada la envía en el body', async () => {
    const { submitGeneration } = await import('../api');
    compatByName['sdxl-base'] = {
      ...SAMPLE_COMPAT_SDXL,
      capabilities: CAPS_DIFFUSION_ONLY,
    } as ModelCompatibility;

    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);
    await screen.findByText(/usa su propio/i);

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'diffusion con lora' } });

    // El picker de LoRAs se muestra (supports_loras=true); seleccionar una.
    const loraCheckbox = await screen.findByRole('checkbox', { name: /sdxl-detail-lora/i });
    fireEvent.click(loraCheckbox);

    fireEvent.click(screen.getByRole('button', { name: /generar/i }));
    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });

    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.loras).toEqual([{ name: 'sdxl-detail-lora', strength: 1 }]);
    // control sigue sin viajar en diffusion-only.
    expect(call).not.toHaveProperty('control');
  });

  it('familia diffusion-only manda los *_override con los valores editados y no los campos base avanzados', async () => {
    const { submitGeneration } = await import('../api');
    compatByName['sdxl-base'] = {
      ...SAMPLE_COMPAT_SDXL,
      capabilities: CAPS_DIFFUSION_ONLY,
    } as ModelCompatibility;

    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);
    await screen.findByText(/usa su propio/i);

    // Editar los controles de override (pre-cargados con la spec).
    fireEvent.change(screen.getByLabelText(/^Pasos$/i), { target: { value: '12' } });
    fireEvent.change(screen.getByLabelText(/^CFG$/i), { target: { value: '2.5' } });
    fireEvent.change(screen.getByLabelText(/^Sampler$/i), { target: { value: 'euler' } });
    fireEvent.change(screen.getByLabelText(/^Scheduler$/i), { target: { value: 'karras' } });

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'diffusion override' } });
    fireEvent.click(screen.getByRole('button', { name: /generar/i }));

    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });

    const call = (submitGeneration as any).mock.calls[0][0];
    // Los overrides viajan con los valores editados.
    expect(call.steps_override).toBe(12);
    expect(call.cfg_override).toBe(2.5);
    expect(call.sampler_override).toBe('euler');
    expect(call.scheduler_override).toBe('karras');
    // Los campos avanzados base NO viajan (el pipeline los ignora).
    expect(call).not.toHaveProperty('sampler');
    expect(call).not.toHaveProperty('scheduler');
    expect(call).not.toHaveProperty('clip_skip');
    expect(call).not.toHaveProperty('vae');
    expect(call).not.toHaveProperty('loras');
    expect(call).not.toHaveProperty('control');
  });

  it('familia all-in-one NO manda los *_override', async () => {
    const { submitGeneration } = await import('../api');
    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);
    await screen.findByText(/sdxl-base/);

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'all in one' } });
    fireEvent.click(screen.getByRole('button', { name: /generar/i }));

    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });

    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call).not.toHaveProperty('steps_override');
    expect(call).not.toHaveProperty('cfg_override');
    expect(call).not.toHaveProperty('sampler_override');
    expect(call).not.toHaveProperty('scheduler_override');
  });

  it('familia all-in-one sigue mostrando LoRA y ControlNet', async () => {
    compatByName['sdxl-base'] = {
      ...SAMPLE_COMPAT_SDXL,
      capabilities: { ...CAPS_DIFFUSION_ONLY, all_in_one: true, diffusion_only: false,
        supports_loras: true, supports_controlnet: true, supports_vae_override: true,
        supports_clip_skip: true, supports_sampler_override: true },
    } as ModelCompatibility;

    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={() => {}} />);
    await screen.findByText(/sdxl-base/);

    // Comportamiento de siempre: LoRAs visibles, sin nota de familia.
    expect(await screen.findByText(/sdxl-detail-lora/)).toBeInTheDocument();
    expect(screen.queryByText(/usa su propio/i)).not.toBeInTheDocument();
  });
});
