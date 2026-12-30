import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import CompareGrid from './CompareGrid';
import type { HistoryEntry } from '../api';

const makeEntry = (n: number, overrides: Partial<HistoryEntry> = {}): HistoryEntry => ({
  prompt_id: `var-${n}`,
  params: {
    prompt: 'gato samurái bajo la lluvia neón',
    negative_prompt: '',
    model: 'sdxl-base',
    width: 1024,
    height: 1024,
    steps: 30,
    cfg: 7,
    seed: 1000 + n,
  },
  created_iso: `2026-07-18T20:0${n}:00`,
  group_id: 'grp-lote-1',
  images: [`Forja_0000${n}_.png`],
  ...overrides,
});

const mocks = vi.hoisted(() => ({
  fetchHistoryByGroup: vi.fn(),
  fetchHistoryImages: vi.fn(),
  imageUrl: vi.fn((name: string) => `/api/v1/images/${name}`),
}));

vi.mock('../api', () => ({
  fetchHistoryByGroup: mocks.fetchHistoryByGroup,
  fetchHistoryImages: mocks.fetchHistoryImages,
  imageUrl: mocks.imageUrl,
}));

beforeEach(() => {
  mocks.fetchHistoryByGroup.mockReset();
  mocks.fetchHistoryImages.mockReset();
  mocks.fetchHistoryByGroup.mockResolvedValue([makeEntry(1), makeEntry(2), makeEntry(3), makeEntry(4)]);
  mocks.fetchHistoryImages.mockResolvedValue({ images: [], cached: false });
});

describe('CompareGrid', () => {
  it('carga el lote por group_id y renderiza una celda por variación', async () => {
    render(
      <CompareGrid groupId="grp-lote-1" onReuse={() => {}} onToast={() => {}} onClose={() => {}} />
    );

    await waitFor(() => {
      expect(mocks.fetchHistoryByGroup).toHaveBeenCalledWith('grp-lote-1');
    });

    for (let i = 0; i < 4; i++) {
      expect(await screen.findByTestId(`compare-cell-${i}`)).toBeInTheDocument();
    }
    expect(screen.getByText(/4 variaciones/)).toBeInTheDocument();
    // Cada celda muestra su seed.
    expect(screen.getByText('seed 1001')).toBeInTheDocument();
    expect(screen.getByText('seed 1004')).toBeInTheDocument();
  });

  it('usa las images del listado sin pedir fetchHistoryImages y linkea la imagen completa', async () => {
    render(
      <CompareGrid groupId="grp-lote-1" onReuse={() => {}} onToast={() => {}} onClose={() => {}} />
    );

    const imgs = await screen.findAllByRole('img');
    expect(imgs).toHaveLength(4);
    expect(imgs[0]).toHaveAttribute('src', '/api/v1/images/Forja_00001_.png');
    expect(mocks.fetchHistoryImages).not.toHaveBeenCalled();
  });

  it('Reusar de una celda entrega los params de ESA variación', async () => {
    const onReuse = vi.fn();
    render(
      <CompareGrid groupId="grp-lote-1" onReuse={onReuse} onToast={() => {}} onClose={() => {}} />
    );

    const buttons = await screen.findAllByRole('button', { name: /reusar/i });
    fireEvent.click(buttons[2]);

    expect(onReuse).toHaveBeenCalledTimes(1);
    expect(onReuse.mock.calls[0][0].seed).toBe(1003);
  });

  it('el botón Volver llama onClose', async () => {
    const onClose = vi.fn();
    render(
      <CompareGrid groupId="grp-lote-1" onReuse={() => {}} onToast={() => {}} onClose={onClose} />
    );

    fireEvent.click(await screen.findByRole('button', { name: /volver al historial/i }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('si la carga del lote falla, muestra el error y emite toast', async () => {
    mocks.fetchHistoryByGroup.mockRejectedValueOnce(new Error('lote no disponible'));
    const onToast = vi.fn();
    render(
      <CompareGrid groupId="grp-roto" onReuse={() => {}} onToast={onToast} onClose={() => {}} />
    );

    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith('lote no disponible', 'error');
    });
    expect(screen.getByText(/lote no disponible/)).toBeInTheDocument();
  });

  it('lote vacío muestra el estado vacío en lugar de la grilla', async () => {
    mocks.fetchHistoryByGroup.mockResolvedValueOnce([]);
    render(
      <CompareGrid groupId="grp-vacio" onReuse={() => {}} onToast={() => {}} onClose={() => {}} />
    );

    expect(await screen.findByText(/no hay variaciones en este lote/i)).toBeInTheDocument();
  });
});
