import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import AtelierStudio from './AtelierStudio';

const mocks = vi.hoisted(() => ({
  fetchAtelierStudioBatches: vi.fn(),
  fetchAtelierStudioBatch: vi.fn(),
  createAtelierStudioBatch: vi.fn(),
  selectAtelierStudioCandidate: vi.fn(),
}));

vi.mock('../../api', () => mocks);

const completedBatch = {
  run_id: 'a'.repeat(32),
  recipe_id: 'design-batch-v1',
  recipe_version: 7,
  status: 'completed',
  brief: 'original frost raven insignia',
  requested: 3,
  completed: 1,
  failed: 0,
  candidates: [{
    index: 1,
    direction: 'sharp asymmetrical raven crest',
    prompt: 'prompt',
    model: 'model.safetensors',
    seed: 42,
    sha256: 'b'.repeat(64),
    attempts: 1,
    qa: {},
    source_url: '/source.png',
    technical_url: '/candidate-normalized.png',
  }],
  review_board_url: '/board.jpg',
  manifest_url: '/manifest.json',
  error: null,
  studio: { project_id: 'brier-playeras', collection_id: 'conceptos' },
};

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockReset());
  mocks.fetchAtelierStudioBatches.mockResolvedValue([]);
  mocks.createAtelierStudioBatch.mockResolvedValue({
    run_id: completedBatch.run_id,
    status: 'queued',
    status_url: `/api/v1/atelier/studio/batches/${completedBatch.run_id}`,
  });
  mocks.fetchAtelierStudioBatch.mockResolvedValue(completedBatch);
  mocks.selectAtelierStudioCandidate.mockResolvedValue({
    deduplicated: false,
    source: { design_batch_run_id: completedBatch.run_id, candidate_index: 1, sha256: 'b'.repeat(64) },
    design: {
      project_id: 'brier-playeras',
      collection_id: 'conceptos',
      design_id: 'FORJA-AAAAAAAA-01',
      version: 1,
      name: 'sharp asymmetrical raven crest',
      fingerprint: 'c'.repeat(64),
      created_iso: '2026-08-08T10:00:00Z',
    },
    run: { run_id: 'd'.repeat(32), stages: [] },
    approvals: [],
  });
});

describe('AtelierStudio', () => {
  it('convierte un brief en candidatos y selecciona el elegido sin aprobarlo', async () => {
    const onSelected = vi.fn();
    render(<AtelierStudio onCancel={vi.fn()} onSelected={onSelected} />);

    const brief = await screen.findByRole('textbox', { name: /Brief creativo/ });
    fireEvent.change(brief, { target: { value: 'original frost raven insignia' } });
    fireEvent.click(screen.getByRole('button', { name: 'Crear diseños' }));

    await waitFor(() => expect(mocks.createAtelierStudioBatch).toHaveBeenCalledWith(
      expect.objectContaining({
        brief: 'original frost raven insignia',
        count: 5,
        project_id: 'brier-playeras',
      }),
    ));
    expect(await screen.findByAltText(/Candidato 1/)).toHaveAttribute('src', '/candidate-normalized.png');

    fireEvent.click(screen.getByRole('button', { name: 'Seleccionar para revisión' }));

    await waitFor(() => expect(mocks.selectAtelierStudioCandidate).toHaveBeenCalledWith(
      completedBatch.run_id,
      1,
    ));
    expect(onSelected).toHaveBeenCalledWith(
      expect.objectContaining({ design_id: 'FORJA-AAAAAAAA-01' }),
      expect.objectContaining({ run_id: 'd'.repeat(32) }),
    );
  });

  it('recupera un lote reciente sin volver a generarlo', async () => {
    mocks.fetchAtelierStudioBatches.mockResolvedValue([completedBatch]);

    render(<AtelierStudio onCancel={vi.fn()} onSelected={vi.fn()} />);

    expect(await screen.findByText('original frost raven insignia')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Seleccionar para revisión' })).toBeInTheDocument();
    expect(mocks.createAtelierStudioBatch).not.toHaveBeenCalled();
  });

  it('explica un lote terminal sin candidatos en vez de fingir que sigue trabajando', async () => {
    mocks.fetchAtelierStudioBatches.mockResolvedValue([{
      ...completedBatch,
      status: 'failed',
      completed: 0,
      failed: 3,
      candidates: [],
      error: { message: '3 de 3 candidatos fallaron' },
    }]);

    render(<AtelierStudio onCancel={vi.fn()} onSelected={vi.fn()} />);

    expect(await screen.findByText('Sin candidatos con QA técnica')).toBeInTheDocument();
    expect(screen.queryByText('Forjando candidatos')).not.toBeInTheDocument();
  });
});
