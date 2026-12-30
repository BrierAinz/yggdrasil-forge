import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import AtelierCreateForm from './AtelierCreateForm';

const mocks = vi.hoisted(() => ({
  registerAtelierProject: vi.fn(),
  registerAtelierCollection: vi.fn(),
  registerAtelierDesign: vi.fn(),
  uploadAtelierAsset: vi.fn(),
  createApparelRun: vi.fn(),
}));

vi.mock('../../api', () => mocks);

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockReset());
  mocks.registerAtelierProject.mockResolvedValue({ registered: true });
  mocks.registerAtelierCollection.mockResolvedValue({ registered: true });
  mocks.registerAtelierDesign.mockResolvedValue({ version: 1, fingerprint: 'f'.repeat(64) });
  mocks.uploadAtelierAsset.mockImplementation(async (_project, _design, role) => ({
    project_id: 'studio',
    design_id: 'SKY-004',
    role,
    original_name: `${role}.png`,
    workspace: 'atelier/studio/SKY-004',
    path: `inputs/${role}.png`,
    sha256: role === 'approved_source' ? 'a'.repeat(64) : 'b'.repeat(64),
    size_bytes: 10,
  }));
  mocks.createApparelRun.mockResolvedValue({ run: { run_id: 'run', stages: [] } });
});

describe('AtelierCreateForm', () => {
  it('registra, sube tres insumos e inicia apparel-v1', async () => {
    const onCreated = vi.fn();
    render(<AtelierCreateForm onCancel={vi.fn()} onCreated={onCreated} />);

    fireEvent.change(screen.getByLabelText('Proyecto ID'), { target: { value: 'studio' } });
    fireEvent.change(screen.getByLabelText('Nombre del proyecto'), { target: { value: 'Studio' } });
    fireEvent.change(screen.getByLabelText('Colección ID'), { target: { value: 'ANI-SKY-01' } });
    fireEvent.change(screen.getByLabelText('Nombre de colección'), { target: { value: 'Sky Atlas' } });
    fireEvent.change(screen.getByLabelText('Diseño ID'), { target: { value: 'SKY-004' } });
    fireEvent.change(screen.getByLabelText('Nombre del diseño'), { target: { value: 'ASHEN HEIR' } });
    const image = new File(['image'], 'input.png', { type: 'image/png' });
    fireEvent.change(screen.getByLabelText(/Fuente aprobada/), { target: { files: [image] } });
    fireEvent.change(screen.getByLabelText(/Restauración maestra/), { target: { files: [image] } });
    fireEvent.change(screen.getByLabelText(/Guía semántica/), { target: { files: [image] } });
    fireEvent.submit(screen.getByRole('button', { name: 'Registrar e iniciar' }).closest('form')!);

    await waitFor(() => expect(mocks.createApparelRun).toHaveBeenCalled());
    expect(mocks.uploadAtelierAsset).toHaveBeenCalledTimes(3);
    expect(mocks.registerAtelierDesign).toHaveBeenCalledWith(expect.objectContaining({
      approved_source_sha256: 'a'.repeat(64),
      gate_status: {},
    }));
    expect(mocks.createApparelRun).toHaveBeenCalledWith(expect.objectContaining({
      workspace: 'atelier/studio/SKY-004',
    }));
    expect(onCreated).toHaveBeenCalled();
  });
});
