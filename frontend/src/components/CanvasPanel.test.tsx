import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import React from 'react';
import CanvasPanel from './CanvasPanel';

// jsdom no implementa canvas ni el ciclo de Image() — necesitamos:
// 1) crear una URL en cuanto se setea img.src para que el componente no falle,
// 2) disparar onload de forma síncrona para que setImgEl(img) ocurra en el test.
if (typeof URL.createObjectURL !== 'function') {
  URL.createObjectURL = vi.fn(() => 'blob:test');
}
if (typeof URL.revokeObjectURL !== 'function') {
  URL.revokeObjectURL = vi.fn();
}

// Stub window.Image: cualquier `new Image()` dispara onload sincrónicamente.
// El componente lee img.width/height para dimensionar el Stage.
class FakeImage {
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  _src = '';
  width = 512;
  height = 512;
  naturalWidth = 512;
  naturalHeight = 512;
  set src(v: string) {
    this._src = v;
    // Dispara onload en el siguiente microtask para no romper el flujo síncrono
    // del componente, pero suficientemente pronto para que el render siguiente lo vea.
    queueMicrotask(() => this.onload?.());
  }
  get src() {
    return this._src;
  }
}
(window as any).Image = FakeImage;
afterEach(() => {
  (window as any).Image = FakeImage;
});

// jsdom no implementa canvas. CanvasPanel usa `document.createElement('canvas')`
// + `getContext('2d')` + `toBlob` para construir la máscara de inpaint.
// Stubbemos eso: cualquier canvas creado devuelve un contexto fake que
// acepta las llamadas que el componente hace y cuyo toBlob resuelve con un Blob.
function installCanvasStub() {
  const fakeCtx: any = new Proxy(
    {},
    {
      get: (_t, prop) => {
        if (prop === 'fillStyle' || prop === 'strokeStyle' || prop === 'lineCap' || prop === 'lineJoin' || prop === 'lineWidth') {
          return undefined;
        }
        // Cualquier método (fillRect, beginPath, moveTo, lineTo, stroke, …) se
        // convierte en una función no-op.
        return () => {};
      },
      set: () => true,
    },
  );
  const origCreateElement = document.createElement.bind(document);
  vi.spyOn(document, 'createElement').mockImplementation((tag: string, ...rest: any[]) => {
    const el = origCreateElement(tag, ...rest) as any;
    if (String(tag).toLowerCase() === 'canvas') {
      el.getContext = () => fakeCtx;
      el.toBlob = (cb: (blob: Blob | null) => void) => {
        cb(new Blob(['mask'], { type: 'image/png' }));
      };
      el.width = 512;
      el.height = 512;
    }
    return el;
  });
}
beforeEach(() => {
  installCanvasStub();
});

// Mock react-konva: jsdom no tiene canvas. Reemplazamos Stage/Layer/Image/Line
// por elementos DOM inocuos. Stage expone un ref con getPointerPosition().
// Importante: en react-konva real, los handlers (onMouseDown, onMouseMove, …)
// reciben un objeto "Konva event" que tiene `e.evt` con el DOM event nativo
// y expone propiedades aplanadas (e.preventDefault()). Replicamos esa shape
// para que `e.evt.preventDefault()` no falle en el código del componente.
const mockGetPointer = vi.fn(() => ({ x: 10, y: 20 }));

type AnyHandler = (e: any) => void;
function wrapKonvaHandler(handler: AnyHandler | undefined): AnyHandler {
  if (!handler) return () => {};
  return (domEvent: any) => {
    const evt = domEvent ?? {};
    const flat = Object.assign({}, evt, {
      evt,
      preventDefault: () => evt.preventDefault?.(),
    });
    handler(flat);
  };
}

// Exposición de los últimos handlers vistos por el Stage mockeado, para que
// los tests puedan simular strokes sin pelearse con el batching de React DOM
// (los handlers de react-konva dependen de closures sobre `currentStroke`,
// por lo que invocar el callback más reciente es más determinista que disparar
// eventos DOM sincrónicamente).
const capturedStageHandlers: {
  onMouseDown?: AnyHandler;
  onMouseMove?: AnyHandler;
  onMouseUp?: AnyHandler;
  onMouseLeave?: AnyHandler;
} = {};

vi.mock('react-konva', () => {
  const Stage = React.forwardRef<any, any>(function Stage(
    {
      children,
      onMouseDown,
      onMouseMove,
      onMouseUp,
      onMouseLeave,
      onTouchStart,
      onTouchMove,
      onTouchEnd,
      ...rest
    },
    ref,
  ) {
    React.useImperativeHandle(ref, () => ({
      getPointerPosition: mockGetPointer,
    }));
    capturedStageHandlers.onMouseDown = onMouseDown;
    capturedStageHandlers.onMouseMove = onMouseMove;
    capturedStageHandlers.onMouseUp = onMouseUp;
    capturedStageHandlers.onMouseLeave = onMouseLeave;
    return (
      <div data-testid="konva-stage" {...rest}>
        <div
          data-testid="konva-stage-surface"
          onMouseDown={wrapKonvaHandler(onMouseDown)}
          onMouseMove={wrapKonvaHandler(onMouseMove)}
          onMouseUp={wrapKonvaHandler(onMouseUp)}
          onMouseLeave={wrapKonvaHandler(onMouseLeave)}
          onTouchStart={wrapKonvaHandler(onTouchStart)}
          onTouchMove={wrapKonvaHandler(onTouchMove)}
          onTouchEnd={wrapKonvaHandler(onTouchEnd)}
        >
          {children}
        </div>
      </div>
    );
  });
  const Layer = ({ children, listening, ...rest }: any) => (
    <div data-testid="konva-layer" data-listening={listening} {...rest}>
      {children}
    </div>
  );
  const Image = (_props: any) => <span data-testid="konva-image" />;
  const Line = (_props: any) => <span data-testid="konva-line" />;
  return { Stage, Layer, Image, Line };
});

// Mock '../api' usando vi.importActual para que submitImg2Img/submitInpaint
// corran la implementación real (que arma el FormData). Solo mockeamos
// fetchCompatible: el panel lo llama para hidratar compat cuando el usuario
// tipea un checkpoint, y queremos datos de fixture estables.
vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return {
    ...actual,
    fetchCompatible: vi.fn(),
  };
});

// El panel carga la biblioteca de personajes al montar. Mockeado para que no
// se cuele un fetch a /api/v1/characters entre las llamadas que los tests
// esperan a /generate/img2img e /inpaint. Devuelve vacío por defecto; el test
// de personaje lo sobreescribe.
vi.mock('../api/characters', () => ({
  fetchCharacters: vi.fn(async () => []),
  // El CharacterPicker pide la miniatura al elegir un personaje.
  fetchCharacterThumbnail: vi.fn(async () => null),
}));

// Mock fetch global: capturamos el FormData que viaja en el body del POST
// a /api/v1/generate/img2img (e /inpaint). Devolvemos una Response ok con
// un prompt_id fijo. Por defecto OK; tests específicos sobreescriben
// mockImplementation para simular errores.
const fetchCalls: { url: string; body: FormData }[] = [];
const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === 'string' ? input : (input as URL).toString();
  const body = (init?.body as FormData) ?? new FormData();
  fetchCalls.push({ url, body });
  return new Response(JSON.stringify({ prompt_id: 'fetch-test-id' }), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
});
vi.stubGlobal('fetch', fetchMock);

import { fetchCompatible } from '../api';
const mockedFetchCompatible = fetchCompatible as unknown as ReturnType<typeof vi.fn>;

function makeFile(name = 'test.png', type = 'image/png'): File {
  return new File(['fake-bytes'], name, { type });
}

async function loadImageIntoDropzone(file: File) {
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  Object.defineProperty(input, 'files', {
    value: [file],
    configurable: true,
  });
  fireEvent.change(input);
  // Esperar a que onload de FakeImage dispare setImgEl y se rerenderice el Stage.
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
}

function formDataToObject(fd: FormData): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of fd.entries()) {
    out[k] = typeof v === 'string' ? v : '<blob>';
  }
  return out;
}

beforeEach(() => {
  fetchCalls.length = 0;
  fetchMock.mockClear();
  fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : (input as URL).toString();
    const body = (init?.body as FormData) ?? new FormData();
    fetchCalls.push({ url, body });
    return new Response(JSON.stringify({ prompt_id: 'fetch-test-id' }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  });
  mockedFetchCompatible.mockReset();
  mockedFetchCompatible.mockResolvedValue({
    model: { name: 'sdxl-base', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 },
    arch: 'sdxl',
    loras: {
      compatible: [{ name: 'sdxl-detail-lora', kind: 'lora', quantization: 'fp16', vram_min_gb: 4 }],
      sin_clasificar: [{ name: 'mystery-lora', kind: 'lora', quantization: 'fp16', vram_min_gb: 4 }],
    },
    vaes: {
      compatible: [{ name: 'sdxl-vae', kind: 'vae', quantization: 'fp16', vram_min_gb: 1 }],
      sin_clasificar: [],
    },
  });
  mockGetPointer.mockReturnValue({ x: 10, y: 20 });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('CanvasPanel', () => {
  it('renderiza el dropzone y los controles iniciales deshabilitados', async () => {
    render(<CanvasPanel />);

    await act(async () => {
      await Promise.resolve();
    });

    expect(screen.getByRole('button', { name: /suelta o haz clic para cargar una imagen/i })).toBeInTheDocument();
    expect(screen.getByText(/arrastra una imagen o haz clic para seleccionar/i)).toBeInTheDocument();

    // Botón principal deshabilitado hasta tener archivo + prompt.
    const submitBtn = screen.getByRole('button', { name: /generar desde imagen/i });
    expect(submitBtn).toBeDisabled();

    // Acciones secundarias también deshabilitadas sin imagen.
    expect(screen.getByRole('button', { name: /quitar/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /máscara/i })).toBeDisabled();
  });

  it('carga una imagen por el input file y al enviar hace POST a /img2img con prompt y denoise', async () => {
    const onQueued = vi.fn();
    const onToast = vi.fn();
    render(<CanvasPanel onQueued={onQueued} onToast={onToast} />);

    await loadImageIntoDropzone(makeFile());

    // Tras cargar, aparece el Stage mockeado y se habilitan los botones.
    expect(await screen.findByTestId('konva-stage')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /quitar/i })).not.toBeDisabled();
    expect(screen.getByRole('button', { name: /máscara/i })).not.toBeDisabled();

    // Llenar prompt.
    const promptBox = screen.getByPlaceholderText(/describe qué quieres generar/i);
    fireEvent.change(promptBox, { target: { value: 'un atardecer cyberpunk' } });

    // Ajustar denoise.
    const denoise = screen.getByRole('slider', { name: /denoise/i });
    fireEvent.change(denoise, { target: { value: '0.5' } });

    const submitBtn = screen.getByRole('button', { name: /generar desde imagen/i });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(fetchCalls.length).toBe(1);
    });

    // Debe ir al endpoint img2img (no inpaint).
    expect(fetchCalls[0].url).toMatch(/\/api\/v1\/generate\/img2img$/);

    const fields = formDataToObject(fetchCalls[0].body);
    expect(fields.prompt).toBe('un atardecer cyberpunk');
    expect(fields.denoise).toBe('0.5');
    expect(fields.negative_prompt).toBeUndefined();
    // El componente tiene sliders cfg/steps propios que siempre se envian.
    expect(fields.cfg).toBe('7');
    expect(fields.steps).toBe('30');
    // Sin settings avanzados del UI, esos campos NO van en el FormData.
    expect(fields.sampler).toBeUndefined();
    expect(fields.scheduler).toBeUndefined();
    expect(fields.clip_skip).toBeUndefined();
    expect(fields.vae).toBeUndefined();
    expect(fields.loras).toBeUndefined();
    // Archivo y FormData en sí.
    expect(fetchCalls[0].body.get('image')).toBeInstanceOf(File);

    // Callbacks de notificación.
    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith('Trabajo encolado', 'ok');
    });
    expect(onQueued).toHaveBeenCalledWith('fetch-test-id');
  });

  it('activar modo máscara y enviar hace POST a /inpaint (no /img2img)', async () => {
    const onToast = vi.fn();
    render(<CanvasPanel onToast={onToast} />);

    await loadImageIntoDropzone(makeFile());
    await screen.findByTestId('konva-stage');

    // Activar máscara.
    const maskBtn = screen.getByRole('button', { name: /máscara/i });
    fireEvent.click(maskBtn);
    // El botón ahora muestra el check.
    expect(screen.getByRole('button', { name: /✓ máscara/i })).toBeInTheDocument();

    // Pintar un trazo en el Stage mockeado para que strokes > 0. Devolvemos
    // coordenadas distintas en cada llamada a getPointerPosition() para que
    // moveStroke() realmente extienda el currentStroke.
    mockGetPointer
      .mockReturnValueOnce({ x: 5, y: 5 })
      .mockReturnValueOnce({ x: 15, y: 15 })
      .mockReturnValueOnce({ x: 25, y: 25 });

    // Invocamos los handlers más recientes del Stage mockeado. Hacemos un
    // `act` por evento para que React rerenderice y la closure de `moveStroke`
    // capture el `currentStroke` actualizado tras `startStroke`.
    const domEvent = { preventDefault: () => {} } as any;
    await act(async () => {
      capturedStageHandlers.onMouseDown!({ evt: domEvent, preventDefault: () => {} });
    });
    await act(async () => {
      capturedStageHandlers.onMouseMove!({ evt: domEvent, preventDefault: () => {} });
    });
    await act(async () => {
      capturedStageHandlers.onMouseMove!({ evt: domEvent, preventDefault: () => {} });
    });
    await act(async () => {
      capturedStageHandlers.onMouseUp!(undefined as any);
    });

    // Tras el trazo, debe aparecer el botón "Generar inpaint".
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /generar inpaint/i })).toBeInTheDocument();
    });

    // Prompt + submit.
    const promptBox = screen.getByPlaceholderText(/describe qué quieres generar/i);
    fireEvent.change(promptBox, { target: { value: 'repintar el cielo' } });
    fireEvent.change(screen.getByPlaceholderText(/opcional: elementos a evitar/i), {
      target: { value: 'nieve' },
    });

    const submitBtn = screen.getByRole('button', { name: /generar inpaint/i });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(fetchCalls.length).toBe(1);
    });

    expect(fetchCalls[0].url).toMatch(/\/api\/v1\/generate\/inpaint$/);

    const fields = formDataToObject(fetchCalls[0].body);
    expect(fields.prompt).toBe('repintar el cielo');
    expect(fields.negative_prompt).toBe('nieve');
    // Archivo + máscara como Blob.
    expect(fetchCalls[0].body.get('image')).toBeInstanceOf(File);
    expect(fetchCalls[0].body.get('mask')).toBeInstanceOf(Blob);

    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith('Inpaint encolado', 'ok');
    });
  });

  it('si el backend rechaza, muestra el error y avisa por toast con kind=error', async () => {
    fetchMock.mockImplementationOnce(async () => {
      return new Response(JSON.stringify({ detail: '503: backend caído' }), {
        status: 503,
        headers: { 'Content-Type': 'application/json' },
      });
    });

    const onToast = vi.fn();
    render(<CanvasPanel onToast={onToast} />);

    await loadImageIntoDropzone(makeFile());
    await screen.findByTestId('konva-stage');

    fireEvent.change(screen.getByPlaceholderText(/describe qué quieres generar/i), {
      target: { value: 'algo' },
    });
    fireEvent.click(screen.getByRole('button', { name: /generar desde imagen/i }));

    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith('503: backend caído', 'error');
    });
    expect(screen.getByText('503: backend caído')).toBeInTheDocument();
  });

  it('elegir sampler + lora + vae y enviar produce un FormData con esos campos', async () => {
    render(<CanvasPanel />);

    await loadImageIntoDropzone(makeFile());
    await screen.findByTestId('konva-stage');

    // Tipear checkpoint dispara fetchCompatible.
    const checkpointInput = screen.getByLabelText(/checkpoint para LoRAs y VAE/i);
    fireEvent.change(checkpointInput, { target: { value: 'sdxl-base' } });
    await waitFor(() => {
      expect(mockedFetchCompatible).toHaveBeenCalledWith('sdxl-base');
    });

    // Abrir el <details> "Avanzado" para acceder a sampler/lora/etc.
    const advancedSummary = screen.getByText('Avanzado', { selector: 'summary' });
    fireEvent.click(advancedSummary);

    // Elegir sampler.
    const samplerSelect = screen.getByLabelText(/sampler/i) as HTMLSelectElement;
    fireEvent.change(samplerSelect, { target: { value: 'dpmpp_2m' } });

    // Elegir VAE.
    const vaeSelect = screen.getByLabelText(/^VAE$/i) as HTMLSelectElement;
    await waitFor(() => {
      // El select se habilita tras cargar compat.
      expect(vaeSelect).not.toBeDisabled();
    });
    fireEvent.change(vaeSelect, { target: { value: 'sdxl-vae' } });

    // Marcar el LoRA compatible.
    const loraCheckbox = await screen.findByRole('checkbox', { name: /sdxl-detail-lora/i });
    fireEvent.click(loraCheckbox);

    // Prompt + enviar.
    fireEvent.change(screen.getByPlaceholderText(/describe qué quieres generar/i), {
      target: { value: 'un retrato' },
    });
    fireEvent.click(screen.getByRole('button', { name: /generar desde imagen/i }));

    await waitFor(() => {
      expect(fetchCalls.length).toBe(1);
    });

    const fields = formDataToObject(fetchCalls[0].body);
    // sampler, vae presentes como strings.
    expect(fields.sampler).toBe('dpmpp_2m');
    expect(fields.vae).toBe('sdxl-vae');
    // loras viaja como STRING JSON con {name, strength}.
    expect(fields.loras).toBe(JSON.stringify([{ name: 'sdxl-detail-lora', strength: 1.0 }]));
    // El resto sigue como antes.
    expect(fields.prompt).toBe('un retrato');
    expect(fields.denoise).toBeDefined();
  });

  it('clip_skip numerico va como string en el FormData', async () => {
    render(<CanvasPanel />);

    await loadImageIntoDropzone(makeFile());
    await screen.findByTestId('konva-stage');

    // Abrir Avanzado.
    fireEvent.click(screen.getByText('Avanzado', { selector: 'summary' }));

    const clipSkipInput = screen.getByLabelText(/CLIP Skip/i) as HTMLInputElement;
    fireEvent.change(clipSkipInput, { target: { value: '2' } });

    fireEvent.change(screen.getByPlaceholderText(/describe qué quieres generar/i), {
      target: { value: 'algo' },
    });
    fireEvent.click(screen.getByRole('button', { name: /generar desde imagen/i }));

    await waitFor(() => {
      expect(fetchCalls.length).toBe(1);
    });

    const fields = formDataToObject(fetchCalls[0].body);
    expect(fields.clip_skip).toBe('2');
  });

  it('clip_skip vacio o fuera de 1..12 NO se envia en el FormData', async () => {
    render(<CanvasPanel />);

    await loadImageIntoDropzone(makeFile());
    await screen.findByTestId('konva-stage');

    fireEvent.click(screen.getByText('Avanzado', { selector: 'summary' }));

    const clipSkipInput = screen.getByLabelText(/CLIP Skip/i) as HTMLInputElement;
    fireEvent.change(clipSkipInput, { target: { value: '99' } });

    fireEvent.change(screen.getByPlaceholderText(/describe qué quieres generar/i), {
      target: { value: 'algo' },
    });
    fireEvent.click(screen.getByRole('button', { name: /generar desde imagen/i }));

    await waitFor(() => {
      expect(fetchCalls.length).toBe(1);
    });

    const fields = formDataToObject(fetchCalls[0].body);
    expect(fields.clip_skip).toBeUndefined();
  });

  it('sin settings avanzados, el FormData NO contiene sampler/scheduler/clip_skip/vae/loras', async () => {
    render(<CanvasPanel />);

    await loadImageIntoDropzone(makeFile());
    await screen.findByTestId('konva-stage');

    // El usuario envia sin tocar nada de Avanzado.
    fireEvent.change(screen.getByPlaceholderText(/describe qué quieres generar/i), {
      target: { value: 'rapido y limpio' },
    });
    fireEvent.click(screen.getByRole('button', { name: /generar desde imagen/i }));

    await waitFor(() => {
      expect(fetchCalls.length).toBe(1);
    });

    const fields = formDataToObject(fetchCalls[0].body);
    expect(fields.sampler).toBeUndefined();
    expect(fields.scheduler).toBeUndefined();
    expect(fields.clip_skip).toBeUndefined();
    expect(fields.vae).toBeUndefined();
    expect(fields.loras).toBeUndefined();
    // Pero cfg/steps SI se envian (sliders propios del canvas, no son avanzados opcionales).
    expect(fields.cfg).toBe('7');
    expect(fields.steps).toBe('30');
  });

  it('elegir un personaje manda su id en el FormData y precarga su checkpoint', async () => {
    const { fetchCharacters } = await import('../api/characters');
    (fetchCharacters as any).mockResolvedValueOnce([
      {
        id: 'moonfern',
        name: 'Moonfern',
        description: '',
        model: 'moonfern.safetensors',
        trigger: 'moonfern',
        loras: [],
        negative: 'blurry',
        defaults: {},
      },
    ]);

    render(<CanvasPanel />);
    await loadImageIntoDropzone(makeFile());
    await screen.findByTestId('konva-stage');

    // Elegir el personaje en el selector.
    const sel = await screen.findByRole('combobox', { name: 'Personaje' });
    fireEvent.change(sel, { target: { value: 'moonfern' } });

    // Precarga el checkpoint en el input (para que se vea qué se usará).
    await waitFor(() => {
      expect((screen.getByLabelText(/checkpoint/i) as HTMLInputElement).value).toBe(
        'moonfern.safetensors'
      );
    });

    fireEvent.change(screen.getByPlaceholderText(/describe qué quieres generar/i), {
      target: { value: 'sentada en un café' },
    });
    fireEvent.click(screen.getByRole('button', { name: /generar desde imagen/i }));

    await waitFor(() => {
      expect(fetchCalls.length).toBe(1);
    });
    const fields = formDataToObject(fetchCalls[0].body);
    // El id viaja; el backend resuelve trigger/negativo/LoRAs con él.
    expect(fields.character).toBe('moonfern');
  });

  // BUG 3 (auditoría 3-bugs): clearImage debe revocar la MISMA URL que creó
  // handleFile (la que usa el <img>), no una URL recién creada como hacía el
  // código anterior (URL.revokeObjectURL(URL.createObjectURL(file)) — revocaba
  // una URL distinta y dejaba la real sin liberar). Además, cargar una segunda
  // imagen debe revocar la URL de la primera.
  it('clearImage revoca la URL que creó handleFile (no crea una nueva para revocar)', async () => {
    const createSpy = vi.fn((blob: Blob | MediaSource) => `blob:spy-${createSpy.mock.calls.length}`);
    const revokeSpy = vi.fn();
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    URL.createObjectURL = createSpy as any;
    URL.revokeObjectURL = revokeSpy as any;

    try {
      const onToast = vi.fn();
      render(<CanvasPanel onToast={onToast} />);

      await loadImageIntoDropzone(makeFile('a.png'));
      await screen.findByTestId('konva-stage');

      expect(createSpy).toHaveBeenCalledTimes(1);
      const urlA = createSpy.mock.results[0].value;
      expect(typeof urlA).toBe('string');

      expect(revokeSpy).not.toHaveBeenCalled();

      fireEvent.click(screen.getByRole('button', { name: /quitar/i }));

      expect(revokeSpy).toHaveBeenCalledTimes(1);
      expect(revokeSpy).toHaveBeenCalledWith(urlA);
    } finally {
      URL.createObjectURL = originalCreate;
      URL.revokeObjectURL = originalRevoke;
    }
  });

  it('cargar imagen B habiendo A revoca la URL de A antes de crear la de B', async () => {
    const createSpy = vi.fn((blob: Blob | MediaSource) => `blob:spy-${createSpy.mock.calls.length}`);
    const revokeSpy = vi.fn();
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    URL.createObjectURL = createSpy as any;
    URL.revokeObjectURL = revokeSpy as any;

    try {
      render(<CanvasPanel />);

      await loadImageIntoDropzone(makeFile('a.png'));
      await screen.findByTestId('konva-stage');

      const urlA = createSpy.mock.results[0].value;

      await loadImageIntoDropzone(makeFile('b.png'));
      await act(async () => {
        await new Promise((r) => setTimeout(r, 0));
      });

      expect(createSpy).toHaveBeenCalledTimes(2);
      expect(revokeSpy).toHaveBeenCalledTimes(1);
      expect(revokeSpy).toHaveBeenCalledWith(urlA);
      const urlB = createSpy.mock.results[1].value;
      expect(urlB).not.toBe(urlA);
    } finally {
      URL.createObjectURL = originalCreate;
      URL.revokeObjectURL = originalRevoke;
    }
  });

  it('desmontar el panel con una imagen cargada revoca su URL (cleanup)', async () => {
    const createSpy = vi.fn((blob: Blob | MediaSource) => `blob:spy-${createSpy.mock.calls.length}`);
    const revokeSpy = vi.fn();
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    URL.createObjectURL = createSpy as any;
    URL.revokeObjectURL = revokeSpy as any;

    try {
      const { unmount } = render(<CanvasPanel />);
      await loadImageIntoDropzone(makeFile('a.png'));
      await screen.findByTestId('konva-stage');

      const urlA = createSpy.mock.results[0].value;
      expect(revokeSpy).not.toHaveBeenCalled();

      unmount();

      expect(revokeSpy).toHaveBeenCalledWith(urlA);
    } finally {
      URL.createObjectURL = originalCreate;
      URL.revokeObjectURL = originalRevoke;
    }
  });
});
