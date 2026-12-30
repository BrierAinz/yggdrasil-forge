import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import Gallery from './Gallery';
import type { ImageInfo, ImageMetadata, GenerationRequest } from '../api';

const sampleImage: ImageInfo = {
  filename: 'dragon_20260718.png',
  size_bytes: 1024,
  modified_iso: '2026-07-18T10:00:00',
};

const sampleMetadata: ImageMetadata = {
  available: true,
  params: {
    model: 'C:/models/sdxl/dreamshaperXL.safetensors',
    prompt: 'a majestic dragon flying over neon mountains',
    negative_prompt: 'blurry, low quality',
    seed: 987654321,
    steps: 28,
    cfg: 7.5,
    sampler_name: 'euler',
    scheduler: 'normal',
    denoise: null,
    width: 1024,
    height: 768,
    clip_skip: 2,
    vae: 'sdxl_vae.safetensors',
    loras: [
      { name: 'detail_tweaker', strength: 0.8 },
      { name: 'film_grain', strength: 0.4 },
    ],
  },
};

const unavailableMetadata: ImageMetadata = { available: false };

const mocks = vi.hoisted(() => ({
  listImages: vi.fn(),
  fetchImageMetadata: vi.fn(),
  upscaleImage: vi.fn(),
  exportStaticGallery: vi.fn(),
  fetchProjects: vi.fn(),
}));

vi.mock('../api', () => ({
  listImages: mocks.listImages,
  fetchImageMetadata: mocks.fetchImageMetadata,
  upscaleImage: mocks.upscaleImage,
  exportStaticGallery: mocks.exportStaticGallery,
  fetchProjects: mocks.fetchProjects,
  imageUrl: (filename: string) => `/api/v1/images/${filename}`,
  jpegUrl: (filename: string) => `/api/v1/images/${filename}?format=jpeg&quality=90`,
}));

beforeEach(() => {
  mocks.listImages.mockReset();
  mocks.fetchImageMetadata.mockReset();
  mocks.upscaleImage.mockReset();
  mocks.exportStaticGallery.mockReset();
  mocks.fetchProjects.mockReset();
  mocks.listImages.mockResolvedValue([sampleImage]);
  mocks.fetchProjects.mockResolvedValue([]);
});

describe('Gallery - lightbox params panel', () => {
  it('al abrir el lightbox pide metadata y muestra los parámetros principales', async () => {
    mocks.fetchImageMetadata.mockResolvedValue(sampleMetadata);

    render(<Gallery version={0} />);

    await waitFor(() => {
      expect(screen.getByRole('img')).toBeInTheDocument();
    });

    // Abrimos el lightbox clickeando el thumbnail.
    fireEvent.click(screen.getByRole('img'));

    // El panel Parámetros debe llamar a fetchImageMetadata.
    await waitFor(() => {
      expect(mocks.fetchImageMetadata).toHaveBeenCalledWith('dragon_20260718.png');
    });

    // Mostramos el basename del modelo (sin ruta ni extensión) y los campos clave.
    expect(await screen.findByText('dreamshaperXL')).toBeInTheDocument();
    expect(screen.getByText(/a majestic dragon flying/)).toBeInTheDocument();
    expect(screen.getByText(/blurry, low quality/)).toBeInTheDocument();
    expect(screen.getByText('987654321')).toBeInTheDocument();
    expect(screen.getByText('28')).toBeInTheDocument();
    expect(screen.getByText('7.5')).toBeInTheDocument();
    expect(screen.getByText('euler')).toBeInTheDocument();
    expect(screen.getByText('normal')).toBeInTheDocument();
    expect(screen.getByText('1024 × 768')).toBeInTheDocument();
    expect(screen.getByText('2')).toBeInTheDocument(); // clip_skip
    expect(screen.getByText('sdxl_vae.safetensors')).toBeInTheDocument();

    // LoRAs: cada nombre y su strength.
    expect(screen.getByText(/detail_tweaker/)).toBeInTheDocument();
    expect(screen.getByText(/× 0\.8/)).toBeInTheDocument();
    expect(screen.getByText(/film_grain/)).toBeInTheDocument();
    expect(screen.getByText(/× 0\.4/)).toBeInTheDocument();
  });

  it('muestra "Esta imagen no trae parámetros" cuando available=false', async () => {
    mocks.fetchImageMetadata.mockResolvedValue(unavailableMetadata);

    render(<Gallery version={0} />);

    fireEvent.click(await screen.findByRole('img'));

    await waitFor(() => {
      expect(screen.getByText(/Esta imagen no trae parámetros/)).toBeInTheDocument();
    });
  });

  it('Reusar parámetros llama onReuse con el shape GenerationRequest correcto', async () => {
    mocks.fetchImageMetadata.mockResolvedValue(sampleMetadata);

    const onReuse = vi.fn();
    render(<Gallery version={0} onReuse={onReuse} />);

    fireEvent.click(await screen.findByRole('img'));

    const reuseBtn = await screen.findByRole('button', { name: /reusar parámetros/i });
    fireEvent.click(reuseBtn);

    expect(onReuse).toHaveBeenCalledTimes(1);

    const received: GenerationRequest = onReuse.mock.calls[0][0];
    // Mapping: ruta → basename sin extensión, sampler_name → sampler, etc.
    expect(received.model).toBe('dreamshaperXL');
    expect(received.prompt).toBe(sampleMetadata.params!.prompt);
    expect(received.negative_prompt).toBe(sampleMetadata.params!.negative_prompt);
    expect(received.seed).toBe(sampleMetadata.params!.seed);
    expect(received.steps).toBe(sampleMetadata.params!.steps);
    expect(received.cfg).toBe(sampleMetadata.params!.cfg);
    expect(received.sampler).toBe(sampleMetadata.params!.sampler_name);
    expect(received.scheduler).toBe(sampleMetadata.params!.scheduler);
    expect(received.width).toBe(sampleMetadata.params!.width);
    expect(received.height).toBe(sampleMetadata.params!.height);
    expect(received.clip_skip).toBe(2);
    expect(received.vae).toBe('sdxl_vae.safetensors');
    expect(received.loras).toEqual([
      { name: 'detail_tweaker', strength: 0.8 },
      { name: 'film_grain', strength: 0.4 },
    ]);
  });

  it('reusa una imagen de proyecto con prompt humano e ids, sin reenviar la expansión', async () => {
    const projectMetadata: ImageMetadata = {
      ...sampleMetadata,
      history_params: {
        ...sampleMetadata.params!,
        prompt: 'a fire-bearing figure',
        negative_prompt: 'blurry',
        project_id: 'studio',
        collection_id: 'originales',
        design_id: 'chispa',
        project_stage: 'concept',
        prepared_prompt: sampleMetadata.params!.prompt,
        prepared_negative_prompt: sampleMetadata.params!.negative_prompt,
        project: {
          id: 'studio',
          name: 'PROMETEO × Brier Goods',
          stage: 'concept',
          collection_id: 'originales',
          design_id: 'chispa',
        },
      },
    };
    mocks.fetchImageMetadata.mockResolvedValue(projectMetadata);
    const onReuse = vi.fn();
    render(<Gallery version={0} onReuse={onReuse} />);

    fireEvent.click(await screen.findByRole('img'));
    expect(await screen.findByText('PROMETEO × Brier Goods')).toBeInTheDocument();
    expect(screen.getByText('Prompt de entrada')).toBeInTheDocument();
    expect(screen.getByText('Prompt preparado')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /reusar parámetros/i }));

    const request: GenerationRequest = onReuse.mock.calls[0][0];
    expect(request).toMatchObject({
      prompt: 'a fire-bearing figure',
      negative_prompt: 'blurry',
      project_id: 'studio',
      collection_id: 'originales',
      design_id: 'chispa',
      project_stage: 'concept',
    });
    expect(request).not.toHaveProperty('project');
    expect(request).not.toHaveProperty('prepared_prompt');
    expect(request).not.toHaveProperty('prepared_negative_prompt');
  });

  it('expone un link de descarga JPEG en el lightbox', async () => {
    mocks.fetchImageMetadata.mockResolvedValue(unavailableMetadata);

    render(<Gallery version={0} />);

    fireEvent.click(await screen.findByRole('img'));

    const link = await screen.findByRole('link', { name: /descargar jpeg/i });
    expect(link.getAttribute('href')).toBe(
      '/api/v1/images/dragon_20260718.png?format=jpeg&quality=90'
    );
    expect(link.getAttribute('download')).not.toBeNull();
  });
});

describe('Gallery - botón Upscale x2 del lightbox', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('click en "Upscale x2" llama upscaleImage con el filename y factor 2, y dispara el refresco', async () => {
    mocks.fetchImageMetadata.mockResolvedValue(sampleMetadata);
    mocks.upscaleImage.mockResolvedValue({
      filename: 'dragon_20260718_up2x.png',
      width: 2048,
      height: 1536,
    });
    // Tras el éxito el padre bumpea version; simulamos galerías refreshed.
    mocks.listImages.mockResolvedValue([
      sampleImage,
      { ...sampleImage, filename: 'dragon_20260718_up2x.png' },
    ]);

    const onRefresh = vi.fn();
    const onToast = vi.fn();
    render(
      <Gallery version={0} onRefresh={onRefresh} onToast={onToast} />
    );

    // Carga inicial.
    await waitFor(() => {
      expect(mocks.listImages).toHaveBeenCalled();
    });
    // Abrimos lightbox clickeando el thumbnail por alt text (estable,
    // no se confunde si la lista crece tras el reload posterior).
    fireEvent.click(screen.getByAltText('dragon_20260718.png'));

    const btn = await screen.findByRole('button', { name: /upscale x2/i });
    fireEvent.click(btn);

    // Llamada al endpoint con el filename correcto y factor 2.
    await waitFor(() => {
      expect(mocks.upscaleImage).toHaveBeenCalledWith(
        'dragon_20260718.png',
        2,
      );
    });

    // Refresco disparado vía callback del padre (o vía re-fetch local
    // si onRefresh no se hubiera pasado; acá sí se pasa).
    await waitFor(() => {
      expect(onRefresh).toHaveBeenCalledTimes(1);
    });

    // Toast confirma que terminó.
    expect(onToast).toHaveBeenCalledWith(
      'Upscale listo: dragon_20260718_up2x.png',
    );
  });

  it('muestra "Upscaleando…" y deshabilita el botón mientras corre', async () => {
    mocks.fetchImageMetadata.mockResolvedValue(sampleMetadata);
    // Pending que sólo resolvemos manualmente para inspeccionar el estado.
    let resolver: (v: { filename: string; width: number; height: number }) => void = () => {};
    mocks.upscaleImage.mockImplementation(
      () => new Promise((res) => { resolver = res; })
    );

    render(<Gallery version={0} />);
    fireEvent.click(await screen.findByAltText('dragon_20260718.png'));

    const btn = await screen.findByRole('button', { name: /upscale x2/i });
    fireEvent.click(btn);

    // Estado de carga visible para el usuario.
    const busyBtn = await screen.findByRole('button', { name: /upscaleando/i });
    expect(busyBtn).toBeDisabled();
    expect(busyBtn.getAttribute('aria-busy')).toBe('true');

    // Resolvemos para no dejar la promesa colgada.
    resolver({ filename: 'dragon_20260718_up2x.png', width: 2048, height: 1536 });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /upscale x2/i })).not.toBeDisabled();
    });
  });
});

describe('Gallery - exportar galería', () => {
  it('click en Exportar galería llama exportStaticGallery y emite toast con el resumen', async () => {
    mocks.exportStaticGallery.mockResolvedValue({
      dest: 'exports/gallery',
      title: 'Yggdrasil Forge — Galería',
      images: 14,
      skipped: 0,
      size_bytes: 19825614,
    });
    const onToast = vi.fn();
    render(<Gallery version={0} onToast={onToast} />);

    const btn = await screen.findByRole('button', { name: /exportar galería/i });
    fireEvent.click(btn);

    await waitFor(() => {
      expect(mocks.exportStaticGallery).toHaveBeenCalledTimes(1);
    });
    expect(onToast).toHaveBeenCalledWith(expect.stringMatching(/14 imágenes/));
  });

  it('si el export falla emite el mensaje de error', async () => {
    mocks.exportStaticGallery.mockRejectedValue(new Error('backend caído'));
    const onToast = vi.fn();
    render(<Gallery version={0} onToast={onToast} />);

    fireEvent.click(await screen.findByRole('button', { name: /exportar galería/i }));

    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith(expect.stringMatching(/backend caído/));
    });
  });
});

describe('Gallery - buscador', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('el input de búsqueda dispara listImages con el search tras el debounce de 300ms', async () => {
    render(<Gallery version={0} />);

    // La carga inicial ya consumió un mock (sin search).
    await waitFor(() => {
      expect(mocks.listImages).toHaveBeenCalledTimes(1);
    });

    const input = screen.getByPlaceholderText(/buscar por prompt, modelo/i) as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'dragon' } });

    // El debounce es 300ms; con shouldAdvanceTime el wall-clock avanza,
    // esperamos con margen suficiente para que el segundo fetch se dispare.
    await waitFor(
      () => {
        expect(mocks.listImages).toHaveBeenCalledTimes(2);
      },
      { timeout: 1000 }
    );
    expect(mocks.listImages).toHaveBeenLastCalledWith({ search: 'dragon' });
  });

  it('el botón limpiar resetea la búsqueda y vuelve a listar sin filtro', async () => {
    mocks.listImages.mockResolvedValue([]);

    render(<Gallery version={0} />);

    await waitFor(() => {
      expect(mocks.listImages).toHaveBeenCalledTimes(1);
    });

    const input = screen.getByPlaceholderText(/buscar por prompt, modelo/i) as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'nothing' } });

    await waitFor(
      () => {
        expect(mocks.listImages).toHaveBeenCalledTimes(2);
      },
      { timeout: 1000 }
    );
    expect(mocks.listImages).toHaveBeenLastCalledWith({ search: 'nothing' });

    // El mensaje contextual debe aparecer porque la lista viene vacía.
    expect(await screen.findByText(/Nada coincide con la búsqueda/i)).toBeInTheDocument();

    const clearBtn = screen.getByRole('button', { name: /limpiar búsqueda/i });
    fireEvent.click(clearBtn);

    // El clear setea search='' sincrónicamente (no pasa por debounce);
    // el effect dispara listImages() sin args (string vacío → falsy).
    await waitFor(
      () => {
        expect(mocks.listImages).toHaveBeenCalledTimes(3);
      },
      { timeout: 1000 }
    );
    expect(mocks.listImages).toHaveBeenLastCalledWith();
  });
});
