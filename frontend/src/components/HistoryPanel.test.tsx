import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import HistoryPanel from './HistoryPanel';
import type { HistoryEntry } from '../api';

const sampleEntry: HistoryEntry = {
  prompt_id: 'job-xyz-789',
  params: {
    prompt: 'a majestic dragon flying over neon mountains at sunset',
    negative_prompt: 'blurry, low quality',
    model: 'sdxl-base',
    width: 1024,
    height: 1024,
    steps: 30,
    cfg: 7,
    seed: 12345,
    sampler: 'euler',
    scheduler: 'normal',
  },
  created_iso: '2026-07-16T10:30:00',
};

const mocks = vi.hoisted(() => ({
  fetchHistory: vi.fn(),
  submitGeneration: vi.fn(),
  fetchHistoryImages: vi.fn(),
  fetchHistoryByGroup: vi.fn(),
  fetchProjects: vi.fn(),
  imageUrl: vi.fn((name: string) => `/api/v1/images/${name}`),
}));

vi.mock('../api', () => ({
  fetchHistory: mocks.fetchHistory,
  submitGeneration: mocks.submitGeneration,
  fetchHistoryImages: mocks.fetchHistoryImages,
  fetchHistoryByGroup: mocks.fetchHistoryByGroup,
  fetchProjects: mocks.fetchProjects,
  imageUrl: mocks.imageUrl,
}));

vi.mock('../api/characters', () => ({
  fetchCharacters: vi.fn().mockResolvedValue([
    {
      id: 'moonfern',
      name: 'Moonfern',
      description: '',
      model: null,
      trigger: 'moonfern',
      loras: [],
      negative: '',
      defaults: {},
    },
    {
      id: 'skadi',
      name: 'Skadi',
      description: '',
      model: null,
      trigger: 'skadi',
      loras: [],
      negative: '',
      defaults: {},
    },
  ]),
}));

beforeEach(() => {
  mocks.fetchHistory.mockReset();
  mocks.submitGeneration.mockReset();
  mocks.fetchHistoryImages.mockReset();
  mocks.fetchHistoryByGroup.mockReset();
  mocks.fetchProjects.mockReset();
  mocks.fetchHistory.mockResolvedValue([sampleEntry]);
  mocks.submitGeneration.mockResolvedValue({ prompt_id: 'job-requeued-001' });
  mocks.fetchHistoryImages.mockResolvedValue({ images: [], cached: false });
  mocks.fetchHistoryByGroup.mockResolvedValue([]);
  mocks.fetchProjects.mockResolvedValue([]);
});

describe('HistoryPanel - filtro por proyecto', () => {
  it('recarga el historial usando el id del proyecto', async () => {
    mocks.fetchProjects.mockResolvedValue([
      {
        id: 'studio',
        name: 'PROMETEO × Brier Goods',
        client: 'Studio',
        status: 'active',
        collections: 2,
        designs: 18,
      },
    ]);
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    const select = await screen.findByRole('combobox', {
      name: /filtrar historial por proyecto/i,
    });
    fireEvent.change(select, { target: { value: 'studio' } });

    await waitFor(() => {
      expect(mocks.fetchHistory).toHaveBeenLastCalledWith(50, 0, 'studio');
    });
  });
});

describe('HistoryPanel', () => {
  it('renderiza entradas con prompt, seed y botón Reusar', async () => {
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    await waitFor(() => {
      expect(screen.getByText(/a majestic dragon/)).toBeInTheDocument();
    });

    expect(screen.getByText(/sdxl-base/)).toBeInTheDocument();
    expect(screen.getByText(/seed 12345/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /reusar/i })).toBeInTheDocument();
  });

  it('click en Reusar invoca onReuse con los params completos', async () => {
    const onReuse = vi.fn();
    render(<HistoryPanel onReuse={onReuse} onStart={() => {}} onToast={() => {}} />);

    const button = await screen.findByRole('button', { name: /reusar/i });
    fireEvent.click(button);

    expect(onReuse).toHaveBeenCalledTimes(1);
    expect(onReuse).toHaveBeenCalledWith(sampleEntry.params);
  });

  it('muestra el botón Re-ejecutar por entrada', async () => {
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    expect(
      await screen.findByRole('button', { name: /re-ejecutar/i })
    ).toBeInTheDocument();
  });

  it('click en Re-ejecutar llama submitGeneration con los params de la entrada y onStart con el prompt_id devuelto', async () => {
    const onStart = vi.fn();
    const onToast = vi.fn();
    render(
      <HistoryPanel onReuse={() => {}} onStart={onStart} onToast={onToast} />
    );

    const button = await screen.findByRole('button', { name: /re-ejecutar/i });
    fireEvent.click(button);

    await waitFor(() => {
      expect(mocks.submitGeneration).toHaveBeenCalledTimes(1);
    });
    expect(mocks.submitGeneration).toHaveBeenCalledWith(sampleEntry.params);

    await waitFor(() => {
      expect(onStart).toHaveBeenCalledTimes(1);
    });
    expect(onStart).toHaveBeenCalledWith('job-requeued-001');

    // Toast de confirmación.
    expect(onToast).toHaveBeenCalledWith('Trabajo re-encolado', 'ok');
  });

  it('re-ejecuta un proyecto con prompt humano, ids y compuertas, sin duplicar la expansión', async () => {
    const projectEntry: HistoryEntry = {
      ...sampleEntry,
      params: {
        ...sampleEntry.params,
        prompt: 'a fire-bearing figure',
        negative_prompt: 'blurry',
        project_id: 'studio',
        collection_id: 'originales',
        design_id: 'chispa',
        project_stage: 'concept',
        prepared_prompt: 'wearable art, a fire-bearing figure, standalone artwork',
        prepared_negative_prompt: 'blurry, t-shirt mockup, watermark',
        project: {
          id: 'studio',
          name: 'PROMETEO × Brier Goods',
          stage: 'concept',
          collection_id: 'originales',
          design_id: 'chispa',
        },
      },
    };
    mocks.fetchHistory.mockResolvedValue([projectEntry]);
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    expect(await screen.findByText('PROMETEO × Brier Goods · chispa · concepto'))
      .toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /re-ejecutar/i }));

    await waitFor(() => expect(mocks.submitGeneration).toHaveBeenCalledTimes(1));
    expect(mocks.submitGeneration).toHaveBeenCalledWith(expect.objectContaining({
      prompt: 'a fire-bearing figure',
      negative_prompt: 'blurry',
      project_id: 'studio',
      collection_id: 'originales',
      design_id: 'chispa',
      project_stage: 'concept',
    }));
    const request = mocks.submitGeneration.mock.calls[0][0];
    expect(request).not.toHaveProperty('project');
    expect(request).not.toHaveProperty('prepared_prompt');
    expect(request).not.toHaveProperty('prepared_negative_prompt');
  });

  it('una entrada de proyecto antigua recupera sus ids y no salta compuertas', async () => {
    const legacyEntry: HistoryEntry = {
      ...sampleEntry,
      params: {
        ...sampleEntry.params,
        prompt: 'wearable art, old prepared prompt',
        project: {
          id: 'studio',
          name: 'PROMETEO × Brier Goods',
          stage: 'concept',
          collection_id: 'originales',
          design_id: 'chispa',
        },
      },
    };
    mocks.fetchHistory.mockResolvedValue([legacyEntry]);
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    fireEvent.click(await screen.findByRole('button', { name: /re-ejecutar/i }));
    await waitFor(() => expect(mocks.submitGeneration).toHaveBeenCalledTimes(1));
    expect(mocks.submitGeneration).toHaveBeenCalledWith(expect.objectContaining({
      prompt: 'wearable art, old prepared prompt',
      project_id: 'studio',
      collection_id: 'originales',
      design_id: 'chispa',
      project_stage: 'concept',
    }));
  });

  it('si submitGeneration falla, emite toast de error y NO llama onStart', async () => {
    mocks.submitGeneration.mockImplementationOnce(async () => {
      throw new Error('backend caído');
    });
    const onStart = vi.fn();
    const onToast = vi.fn();
    render(
      <HistoryPanel onReuse={() => {}} onStart={onStart} onToast={onToast} />
    );

    const button = await screen.findByRole('button', { name: /re-ejecutar/i });
    fireEvent.click(button);

    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith('backend caído', 'error');
    });
    expect(onStart).not.toHaveBeenCalled();
  });

  it('entrada con images del listado muestra el thumbnail sin llamar fetchHistoryImages', async () => {
    mocks.fetchHistory.mockResolvedValue([
      { ...sampleEntry, images: ['Forja_00027_.png', 'Forja_00028_.png'] },
    ]);
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    const img = await screen.findByRole('img');
    expect(img).toHaveAttribute('src', '/api/v1/images/Forja_00027_.png');

    // El thumbnail es un link a la imagen completa en pestaña nueva.
    const link = screen.getByTitle(/abrir imagen completa/i);
    expect(link).toHaveAttribute('href', '/api/v1/images/Forja_00027_.png');
    expect(link).toHaveAttribute('target', '_blank');

    // Ya venía del listado: no hace falta el fetch extra.
    expect(mocks.fetchHistoryImages).not.toHaveBeenCalled();
  });

  it('entrada sin images pide fetchHistoryImages una vez y muestra el thumbnail al resolver', async () => {
    mocks.fetchHistoryImages.mockResolvedValue({
      images: ['Forja_00031_.png'],
      cached: true,
    });
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    await waitFor(() => {
      expect(mocks.fetchHistoryImages).toHaveBeenCalledTimes(1);
    });
    expect(mocks.fetchHistoryImages).toHaveBeenCalledWith('job-xyz-789');

    const img = await screen.findByRole('img');
    expect(img).toHaveAttribute('src', '/api/v1/images/Forja_00031_.png');
  });

  it('entrada con group_id muestra Comparar lote y al clickear abre la grilla comparativa', async () => {
    const grouped = { ...sampleEntry, group_id: 'grp-lote-9' };
    mocks.fetchHistory.mockResolvedValue([grouped]);
    mocks.fetchHistoryByGroup.mockResolvedValue([
      grouped,
      { ...grouped, prompt_id: 'job-xyz-790', params: { ...grouped.params, seed: 54321 } },
    ]);

    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    const compareBtn = await screen.findByRole('button', { name: /comparar lote/i });
    fireEvent.click(compareBtn);

    await waitFor(() => {
      expect(mocks.fetchHistoryByGroup).toHaveBeenCalledWith('grp-lote-9');
    });
    expect(await screen.findByText(/comparando variaciones/i)).toBeInTheDocument();
    expect(screen.getByText(/2 variaciones/)).toBeInTheDocument();

    // Volver restaura el listado.
    fireEvent.click(screen.getByRole('button', { name: /volver al historial/i }));
    expect(await screen.findByText(/historial/i)).toBeInTheDocument();
  });

  it('entrada sin group_id no muestra el botón Comparar lote', async () => {
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    await screen.findByRole('button', { name: /reusar/i });
    expect(screen.queryByRole('button', { name: /comparar lote/i })).not.toBeInTheDocument();
  });

  it('3 entradas con el mismo group_id colapsan en UNA card-grupo con chip x3 y botón Comparar, junto a una entrada suelta', async () => {
    const mkVariation = (id: string, seed: number): HistoryEntry => ({
      ...sampleEntry,
      prompt_id: id,
      group_id: 'grp-lote-3',
      params: { ...sampleEntry.params, seed },
    });
    const loose: HistoryEntry = {
      ...sampleEntry,
      prompt_id: 'job-suelto-1',
      params: { ...sampleEntry.params, prompt: 'a lone wanderer crossing the frozen fjord' },
    };
    mocks.fetchHistory.mockResolvedValue([
      mkVariation('job-grp-1', 111),
      loose,
      mkVariation('job-grp-2', 222),
      mkVariation('job-grp-3', 333),
    ]);

    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    // La card-grupo: chip "x3" y botón "Comparar".
    expect(await screen.findByText('x3')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^comparar$/i })).toBeInTheDocument();

    // El prompt del lote aparece una sola vez (las 3 entradas colapsaron).
    expect(screen.getAllByText(/a majestic dragon/).length).toBe(1);

    // La entrada suelta sigue como card individual (con su Re-ejecutar).
    expect(screen.getByRole('button', { name: /re-ejecutar/i })).toBeInTheDocument();

    // Comparar abre la grilla con el group_id del lote.
    fireEvent.click(screen.getByRole('button', { name: /^comparar$/i }));
    await waitFor(() => {
      expect(mocks.fetchHistoryByGroup).toHaveBeenCalledWith('grp-lote-3');
    });

    // Volver restaura el listado con la card-grupo.
    fireEvent.click(screen.getByRole('button', { name: /volver al historial/i }));
    expect(await screen.findByText('x3')).toBeInTheDocument();
  });

  it('respuesta vacía de fetchHistoryImages no muestra thumbnail ni rompe la entrada', async () => {
    mocks.fetchHistoryImages.mockResolvedValue({ images: [], cached: false });
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    await waitFor(() => {
      expect(mocks.fetchHistoryImages).toHaveBeenCalledTimes(1);
    });

    // La entrada sigue renderizada y sin ningún <img>.
    expect(screen.getByText(/a majestic dragon/)).toBeInTheDocument();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });
});

describe('HistoryPanel — filtro por personaje', () => {
  const entryMoonfern: HistoryEntry = {
    ...sampleEntry,
    prompt_id: 'job-moonfern-1',
    params: {
      ...sampleEntry.params,
      prompt: 'moonfern portrait under aurora skies',
      character: 'moonfern',
    },
  };
  const entrySinPersonaje: HistoryEntry = {
    ...sampleEntry,
    prompt_id: 'job-suelto-2',
    params: {
      ...sampleEntry.params,
      prompt: 'a quiet forest shrine at dawn',
    },
  };

  beforeEach(() => {
    mocks.fetchHistory.mockResolvedValue([entryMoonfern, entrySinPersonaje]);
  });

  it('por defecto se ven todas las entradas', async () => {
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    expect(await screen.findByText(/moonfern portrait/)).toBeInTheDocument();
    expect(screen.getByText(/quiet forest shrine/)).toBeInTheDocument();
  });

  it('elegir un personaje en el selector deja solo sus entradas', async () => {
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    const select = await screen.findByLabelText('Filtrar por personaje');
    fireEvent.change(select, { target: { value: 'moonfern' } });

    await waitFor(() => {
      expect(screen.getByText(/moonfern portrait/)).toBeInTheDocument();
    });
    expect(screen.queryByText(/quiet forest shrine/)).not.toBeInTheDocument();
  });

  it('volver a "— Todos —" muestra todas las entradas de nuevo', async () => {
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    const select = await screen.findByLabelText('Filtrar por personaje');
    fireEvent.change(select, { target: { value: 'moonfern' } });
    await waitFor(() => {
      expect(screen.queryByText(/quiet forest shrine/)).not.toBeInTheDocument();
    });

    fireEvent.change(select, { target: { value: '' } });

    await waitFor(() => {
      expect(screen.getByText(/moonfern portrait/)).toBeInTheDocument();
    });
    expect(screen.getByText(/quiet forest shrine/)).toBeInTheDocument();
  });

  it('si el filtro no matchea ninguna entrada, muestra el vacío honesto', async () => {
    render(<HistoryPanel onReuse={() => {}} onStart={() => {}} onToast={() => {}} />);

    const select = await screen.findByLabelText('Filtrar por personaje');
    fireEvent.change(select, { target: { value: 'skadi' } });

    expect(
      await screen.findByText(/no hay generaciones de este personaje/i)
    ).toBeInTheDocument();
    expect(screen.queryByText(/moonfern portrait/)).not.toBeInTheDocument();
  });
});
