import { describe, it, expect, vi, beforeEach, beforeAll } from 'vitest';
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
];

const SAMPLE_COMPAT_SDXL: ModelCompatibility = {
  model: { name: 'sdxl-base', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 },
  arch: 'sdxl',
  loras: { compatible: [], sin_clasificar: [] },
  vaes: { compatible: [], sin_clasificar: [] },
};
(SAMPLE_COMPAT_SDXL.model as { family?: string }).family = 'sdxl';

vi.mock('../api', () => ({
  fetchFamilies: vi.fn(async () => SAMPLE_FAMILIES),
  fetchCompatible: vi.fn(async () => SAMPLE_COMPAT_SDXL),
  fetchModels: vi.fn(async () => []),
  fetchStyles: vi.fn(async () => [] as Style[]),
  submitGeneration: vi.fn(async () => ({ prompt_id: 'job-ctrl-1' })),
  cleanGenerationRequest: vi.fn((req: unknown) => req),
  uploadControlImage: vi.fn(async () => ({ image_name: 'controlnet_42.png' })),
  // Sin ControlNets instalados el selector de tipo no se muestra: estos tests
  // cubren el comportamiento "auto" (payload sin `type`).
  fetchControlNets: vi.fn(async () => []),
  listImages: vi.fn(async () => []),
  createStyle: vi.fn(),
  deleteStyle: vi.fn(),
  fetchGenerationPresets: vi.fn(async () => []),
  saveGenerationPreset: vi.fn(),
  deleteGenerationPreset: vi.fn(),
  // TagAutocomplete dispara este fetch (debounced). Lo silenciamos para
  // que no ensucie la consola ni deje rechazos pendientes entre tests.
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

// jsdom no expone URL.createObjectURL/revokeObjectURL de forma estable;
// lo polyfilleamos para que ControlSection pueda generar/revocar thumbnails.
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

function makeFile(name = 'pose.png', type = 'image/png'): File {
  return new File(['fake-bytes'], name, { type });
}

async function pickFile(file: File) {
  const input = document.querySelector('input[type="file"][data-testid="control-file-input"]') as HTMLInputElement;
  expect(input).toBeTruthy();
  Object.defineProperty(input, 'files', { value: [file], configurable: true });
  fireEvent.change(input);
  // Esperar a que el thumb aparezca (preview local inmediato) y a que el upload
  // mockeado termine (`control-uploaded` aparece solo cuando value esta aplicado).
  await screen.findByTestId('control-thumb');
  await screen.findByTestId('control-uploaded');
}

async function pickFileExpectingError(file: File) {
  const input = document.querySelector('input[type="file"][data-testid="control-file-input"]') as HTMLInputElement;
  expect(input).toBeTruthy();
  Object.defineProperty(input, 'files', { value: [file], configurable: true });
  fireEvent.change(input);
  // Tras el fallo el thumb se hace rollback (desaparece).
  await screen.findByTestId('control-thumb');
  await waitFor(() => {
    expect(screen.queryByTestId('control-thumb')).toBeNull();
  });
}

describe('GenerationForm - ControlNet (ControlSection)', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
  });

  it('sin imagen subida el payload NO incluye el campo control', async () => {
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
    fireEvent.change(textarea, { target: { value: 'no control here' } });
    await screen.findByText(/sdxl-base/);

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));

    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });
    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call).not.toHaveProperty('control');
    expect(call.prompt).toBe('no control here');
  });

  it('subir imagen llama a uploadControlImage y al generar el payload lleva control con image_name/strength/preprocess', async () => {
    const { submitGeneration, uploadControlImage } = await import('../api');
    const onStart = vi.fn();
    const onToast = vi.fn();
    render(
      <GenerationForm
        activePromptId={null}
        onStart={onStart}
        onToast={onToast}
      />
    );

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'with control' } });
    await screen.findByText(/sdxl-base/);

    // Abrir el sub-collapsable "Control (ControlNet)".
    const controlSummary = await screen.findByText(/Control \(ControlNet\)/i);
    fireEvent.click(controlSummary);

    await pickFile(makeFile('pose.png', 'image/png'));

    // uploadControlImage se llamó una vez con un File (image/png).
    expect(uploadControlImage).toHaveBeenCalledTimes(1);
    const fileArg = (uploadControlImage as any).mock.calls[0][0] as File;
    expect(fileArg).toBeInstanceOf(File);
    expect(fileArg.name).toBe('pose.png');
    expect(fileArg.type).toBe('image/png');

    // Defaults: strength 0.7, canny ON => preprocess "canny".
    const strengthSlider = screen.getByTestId('control-strength') as HTMLInputElement;
    expect(Number(strengthSlider.value)).toBeCloseTo(0.7);
    const cannyCheckbox = screen.getByTestId('control-canny') as HTMLInputElement;
    expect(cannyCheckbox.checked).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));

    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });
    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.control).toEqual({
      image_name: 'controlnet_42.png',
      strength: 0.7,
      preprocess: 'canny',
    });
    expect(onStart).toHaveBeenCalledWith('job-ctrl-1');
  });

  it('cambiar el slider de strength y apagar canny se refleja en el payload (preprocess=null)', async () => {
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
    fireEvent.change(textarea, { target: { value: 'tweak control' } });
    await screen.findByText(/sdxl-base/);

    fireEvent.click(await screen.findByText(/Control \(ControlNet\)/i));
    await pickFile(makeFile('pose.png', 'image/png'));

    const strengthSlider = screen.getByTestId('control-strength') as HTMLInputElement;
    fireEvent.change(strengthSlider, { target: { value: '1.10' } });
    expect(Number(strengthSlider.value)).toBeCloseTo(1.1);

    const cannyCheckbox = screen.getByTestId('control-canny') as HTMLInputElement;
    expect(cannyCheckbox.checked).toBe(true);
    fireEvent.click(cannyCheckbox);
    // Esperar al re-render del controlled checkbox.
    await waitFor(() => {
      expect((screen.getByTestId('control-canny') as HTMLInputElement).checked).toBe(false);
    });

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));

    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });
    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.control).toEqual({
      image_name: 'controlnet_42.png',
      strength: 1.1,
      preprocess: null,
    });
  });

  it('quitar la imagen vuelve a NO enviar control en el payload', async () => {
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
    fireEvent.change(textarea, { target: { value: 'remove control' } });
    await screen.findByText(/sdxl-base/);

    fireEvent.click(await screen.findByText(/Control \(ControlNet\)/i));
    await pickFile(makeFile('pose.png', 'image/png'));

    // Confirmamos que el preview esta visible.
    expect(screen.getByTestId('control-thumb')).toBeInTheDocument();

    // Quitar imagen.
    fireEvent.click(screen.getByTestId('control-remove'));
    await waitFor(() => {
      expect(screen.queryByTestId('control-thumb')).toBeNull();
    });

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));

    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });
    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call).not.toHaveProperty('control');
  });

  it('si el upload falla (503) emite toast de error y deja el payload SIN control', async () => {
    const { submitGeneration, uploadControlImage } = await import('../api');
    (uploadControlImage as any).mockImplementationOnce(async () => {
      const err = new Error('ComfyUI no disponible');
      throw err;
    });
    const onStart = vi.fn();
    const onToast = vi.fn();
    render(
      <GenerationForm
        activePromptId={null}
        onStart={onStart}
        onToast={onToast}
      />
    );

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'broken upload' } });
    await screen.findByText(/sdxl-base/);

    fireEvent.click(await screen.findByText(/Control \(ControlNet\)/i));
    await pickFileExpectingError(makeFile('bad.png', 'image/png'));

    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith('ComfyUI no disponible', 'error');
    });

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));
    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });
    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call).not.toHaveProperty('control');
  });

  it('chip resumen aparece cuando hay control aplicado', async () => {
    render(
      <GenerationForm
        activePromptId={null}
        onStart={() => {}}
        onToast={() => {}}
      />
    );

    await screen.findByText(/sdxl-base/);
    // Antes de subir imagen no hay chip "1" en el summary.
    const summaryAntes = screen.getByText(/Control \(ControlNet\)/i).closest('summary');
    expect(within(summaryAntes!).queryByText('1')).toBeNull();

    fireEvent.click(screen.getByText(/Control \(ControlNet\)/i));
    await pickFile(makeFile('pose.png', 'image/png'));

    // Esperar a que el control ya este aplicado (upload async).
    await waitFor(() => {
      const sum = screen.getByText(/Control \(ControlNet\)/i).closest('summary');
      expect(within(sum!).getByText('1')).toBeInTheDocument();
    });
  });
});


// ---------------------------------------------------------------------------
// F12b-4: cobertura multi-señal (hasta 4 slots)
// ---------------------------------------------------------------------------

describe('GenerationForm - ControlNet multi-señal (F12b)', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
  });

  it('2 señales subidas envían payload.controls[2] (no control singular)', async () => {
    const { submitGeneration, uploadControlImage } = await import('../api');
    (uploadControlImage as any)
      .mockImplementationOnce(async () => ({ image_name: 'cn_first.png' }))
      .mockImplementationOnce(async () => ({ image_name: 'cn_second.png' }));

    const onStart = vi.fn();
    render(
      <GenerationForm activePromptId={null} onStart={onStart} onToast={() => {}} />
    );

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'two signals' } });
    await screen.findByText(/sdxl-base/);

    fireEvent.click(await screen.findByText(/Control \(ControlNet\)/i));

    // Slot 0
    await pickFile(makeFile('a.png', 'image/png'));
    expect(screen.getByTestId('control-uploaded')).toBeInTheDocument();

    // Añadir segunda señal
    fireEvent.click(screen.getByTestId('control-add'));

    // Slot 1 (test-ids con sufijo -1)
    const input1 = document.querySelector('input[type="file"][data-testid="control-file-input-1"]') as HTMLInputElement;
    expect(input1).toBeTruthy();
    Object.defineProperty(input1, 'files', { value: [makeFile('b.png', 'image/png')], configurable: true });
    fireEvent.change(input1);
    await screen.findByTestId('control-thumb-1');
    await screen.findByTestId('control-uploaded-1');

    // Chip debe mostrar 2 señales activas
    await waitFor(() => {
      const sum = screen.getByText(/Control \(ControlNet\)/i).closest('summary');
      expect(within(sum!).getByText('2')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));
    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });

    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call).not.toHaveProperty('control');
    expect(call.controls).toHaveLength(2);
    expect(call.controls[0]).toEqual({
      image_name: 'cn_first.png',
      strength: 0.7,
      preprocess: 'canny',
    });
    expect(call.controls[1]).toEqual({
      image_name: 'cn_second.png',
      strength: 0.7,
      preprocess: 'canny',
    });
  });

  it('4 señales subidas envían payload.controls[4] y ocultan el botón añadir', async () => {
    const { submitGeneration, uploadControlImage } = await import('../api');
    for (let i = 0; i < 4; i++) {
      (uploadControlImage as any).mockImplementationOnce(async () => ({
        image_name: `cn_${i}.png`,
      }));
    }

    render(
      <GenerationForm activePromptId={null} onStart={() => {}} onToast={() => {}} />
    );

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'four signals' } });
    await screen.findByText(/sdxl-base/);
    fireEvent.click(await screen.findByText(/Control \(ControlNet\)/i));

    for (let i = 0; i < 4; i++) {
      const tid = i === 0 ? 'control-file-input' : `control-file-input-${i}`;
      const input = document.querySelector(`input[type="file"][data-testid="${tid}"]`) as HTMLInputElement;
      expect(input).toBeTruthy();
      Object.defineProperty(input, 'files', { value: [makeFile(`${i}.png`, 'image/png')], configurable: true });
      fireEvent.change(input);
      const thumbTid = i === 0 ? 'control-thumb' : `control-thumb-${i}`;
      const uploadedTid = i === 0 ? 'control-uploaded' : `control-uploaded-${i}`;
      await screen.findByTestId(thumbTid);
      await screen.findByTestId(uploadedTid);

      if (i < 3) {
        fireEvent.click(screen.getByTestId('control-add'));
      }
    }

    // Con 4 slots no debe existir el botón de añadir
    expect(screen.queryByTestId('control-add')).toBeNull();

    // Chip debe mostrar 4
    await waitFor(() => {
      const sum = screen.getByText(/Control \(ControlNet\)/i).closest('summary');
      expect(within(sum!).getByText('4')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));
    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });

    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.controls).toHaveLength(4);
    expect(call.controls.map((c: any) => c.image_name)).toEqual([
      'cn_0.png',
      'cn_1.png',
      'cn_2.png',
      'cn_3.png',
    ]);
  });

  it('quitar una señal intermedia compacta los slots y reenvía 2 señales', async () => {
    const { submitGeneration, uploadControlImage } = await import('../api');
    for (let i = 0; i < 3; i++) {
      (uploadControlImage as any).mockImplementationOnce(async () => ({
        image_name: `cn_${i}.png`,
      }));
    }

    render(
      <GenerationForm activePromptId={null} onStart={() => {}} onToast={() => {}} />
    );

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'remove middle' } });
    await screen.findByText(/sdxl-base/);
    fireEvent.click(await screen.findByText(/Control \(ControlNet\)/i));

    for (let i = 0; i < 3; i++) {
      const tid = i === 0 ? 'control-file-input' : `control-file-input-${i}`;
      const input = document.querySelector(`input[type="file"][data-testid="${tid}"]`) as HTMLInputElement;
      Object.defineProperty(input, 'files', { value: [makeFile(`${i}.png`, 'image/png')], configurable: true });
      fireEvent.change(input);
      const uploadedTid = i === 0 ? 'control-uploaded' : `control-uploaded-${i}`;
      await screen.findByTestId(uploadedTid);
      if (i < 2) fireEvent.click(screen.getByTestId('control-add'));
    }

    // Quitar el slot del medio (índice 1)
    fireEvent.click(screen.getByTestId('control-remove-1'));

    // Ahora deben quedar 2 slots: el original 0 y el que era 2 (reindexado a 1)
    await waitFor(() => {
      expect(screen.queryByTestId('control-slot-2')).toBeNull();
    });
    expect(screen.getByTestId('control-slot')).toBeInTheDocument();
    expect(screen.getByTestId('control-slot-1')).toBeInTheDocument();

    // Chip debe mostrar 2
    await waitFor(() => {
      const sum = screen.getByText(/Control \(ControlNet\)/i).closest('summary');
      expect(within(sum!).getByText('2')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));
    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });

    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.controls).toHaveLength(2);
    expect(call.controls[0].image_name).toBe('cn_0.png');
    expect(call.controls[1].image_name).toBe('cn_2.png'); // compactado
  });

  it('upload fallido en slot 1 solo limpia ese slot y deja la otra señal intacta', async () => {
    const { submitGeneration, uploadControlImage } = await import('../api');
    (uploadControlImage as any)
      .mockImplementationOnce(async () => ({ image_name: 'cn_ok.png' }))
      .mockImplementationOnce(async () => {
        throw new Error('ComfyUI no disponible');
      });

    const onToast = vi.fn();
    render(
      <GenerationForm activePromptId={null} onStart={() => {}} onToast={onToast} />
    );

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'partial failure' } });
    await screen.findByText(/sdxl-base/);
    fireEvent.click(await screen.findByText(/Control \(ControlNet\)/i));

    // Slot 0 OK
    await pickFile(makeFile('ok.png', 'image/png'));

    // Añadir slot 1 y hacer que falle
    fireEvent.click(screen.getByTestId('control-add'));
    const input1 = document.querySelector('input[type="file"][data-testid="control-file-input-1"]') as HTMLInputElement;
    Object.defineProperty(input1, 'files', { value: [makeFile('bad.png', 'image/png')], configurable: true });
    fireEvent.change(input1);

    // Aparece el thumb y luego desaparece por rollback
    await screen.findByTestId('control-thumb-1');
    await waitFor(() => {
      expect(screen.queryByTestId('control-thumb-1')).toBeNull();
    });

    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith('ComfyUI no disponible', 'error');
    });

    // Slot 0 sigue intacto
    expect(screen.getByTestId('control-thumb')).toBeInTheDocument();
    expect(screen.getByTestId('control-uploaded')).toBeInTheDocument();

    // Chip vuelve a 1
    await waitFor(() => {
      const sum = screen.getByText(/Control \(ControlNet\)/i).closest('summary');
      expect(within(sum!).getByText('1')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));
    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });

    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.control).toEqual({
      image_name: 'cn_ok.png',
      strength: 0.7,
      preprocess: 'canny',
    });
    expect(call).not.toHaveProperty('controls');
  });

  it('strength y canny por slot se reflejan en controls[]', async () => {
    const { submitGeneration, uploadControlImage } = await import('../api');
    (uploadControlImage as any)
      .mockImplementationOnce(async () => ({ image_name: 'cn_a.png' }))
      .mockImplementationOnce(async () => ({ image_name: 'cn_b.png' }));

    render(
      <GenerationForm activePromptId={null} onStart={() => {}} onToast={() => {}} />
    );

    const textarea = await screen.findByPlaceholderText(/describe lo que quieres/i);
    fireEvent.change(textarea, { target: { value: 'per-slot params' } });
    await screen.findByText(/sdxl-base/);
    fireEvent.click(await screen.findByText(/Control \(ControlNet\)/i));

    await pickFile(makeFile('a.png', 'image/png'));
    fireEvent.click(screen.getByTestId('control-add'));

    const input1 = document.querySelector('input[type="file"][data-testid="control-file-input-1"]') as HTMLInputElement;
    Object.defineProperty(input1, 'files', { value: [makeFile('b.png', 'image/png')], configurable: true });
    fireEvent.change(input1);
    await screen.findByTestId('control-uploaded-1');

    // Ajustar slot 0: strength 1.20, canny OFF
    const s0 = screen.getByTestId('control-strength') as HTMLInputElement;
    fireEvent.change(s0, { target: { value: '1.20' } });
    const c0 = screen.getByTestId('control-canny') as HTMLInputElement;
    fireEvent.click(c0);
    await waitFor(() => {
      expect((screen.getByTestId('control-canny') as HTMLInputElement).checked).toBe(false);
    });

    // Ajustar slot 1: strength 0.35, canny ON (default)
    const s1 = screen.getByTestId('control-strength-1') as HTMLInputElement;
    fireEvent.change(s1, { target: { value: '0.35' } });

    fireEvent.click(screen.getByRole('button', { name: /^generar$/i }));
    await waitFor(() => {
      expect(submitGeneration).toHaveBeenCalledTimes(1);
    });

    const call = (submitGeneration as any).mock.calls[0][0];
    expect(call.controls).toHaveLength(2);
    expect(call.controls[0]).toEqual({
      image_name: 'cn_a.png',
      strength: 1.2,
      preprocess: null,
    });
    expect(call.controls[1]).toEqual({
      image_name: 'cn_b.png',
      strength: 0.35,
      preprocess: 'canny',
    });
  });
});
