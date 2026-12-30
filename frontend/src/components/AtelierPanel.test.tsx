import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import AtelierPanel from './AtelierPanel';

const mocks = vi.hoisted(() => ({
  fetchAtelierProjects: vi.fn(),
  fetchAtelierDesigns: vi.fn(),
  fetchAtelierDesign: vi.fn(),
  fetchAtelierReadiness: vi.fn(),
  fetchAtelierReviewInbox: vi.fn(),
  fetchPipelineRuns: vi.fn(),
  recordAtelierApproval: vi.fn(),
  createAtelierHumanChallenge: vi.fn(),
  recordAtelierHumanApproval: vi.fn(),
  resumePipelineRun: vi.fn(),
  fetchAtelierStudioBatches: vi.fn(),
  fetchAtelierStudioBatch: vi.fn(),
  createAtelierStudioBatch: vi.fn(),
  selectAtelierStudioCandidate: vi.fn(),
}));

vi.mock('../api', () => ({
  ...mocks,
  pipelineArtifactUrl: (runId: string, digest: string) => `/artifact/${runId}/${digest}`,
}));

const design = {
  project_id: 'studio',
  collection_id: 'ANI-SKY-01',
  design_id: 'SKY-004',
  version: 1,
  name: 'ASHEN HEIR',
  fingerprint: 'f'.repeat(64),
  created_iso: '2026-08-04T10:00:00Z',
};

const run = {
  run_id: 'a'.repeat(32),
  recipe_id: 'apparel-v1',
  recipe_version: 2,
  inputs: { apparel_spec: { project_id: 'studio', design_id: 'SKY-004', version: 1 } },
  workspace: 'atelier/studio/SKY-004',
  status: 'blocked',
  priority: 0,
  created_iso: '2026-08-04T10:00:00Z',
  updated_iso: '2026-08-04T10:01:00Z',
  error: { code: 'missing_gates', gates: ['reviewer_art_approved'] },
  lease_active: false,
  stages: [{
    id: 1,
    stage_id: 'validate_design',
    operator: 'apparel_validate_design',
    attempt: 1,
    status: 'completed',
    outputs: {},
    error: null,
    artifacts: [{
      digest: 'c'.repeat(64),
      role: 'review_board',
      kind: 'output',
      path: 'artifacts/review-board.png',
    }],
    started_iso: '2026-08-04T10:00:00Z',
    finished_iso: '2026-08-04T10:00:01Z',
  }],
};

beforeEach(() => {
  localStorage.clear();
  mocks.fetchAtelierProjects.mockReset().mockResolvedValue([{
    project_id: 'studio',
    name: 'Studio × Brier Goods',
    collections: 1,
    designs: 1,
    source_manifest: null,
    policy: {},
    created_iso: '2026-08-04T10:00:00Z',
    updated_iso: '2026-08-04T10:00:00Z',
  }]);
  mocks.fetchAtelierDesigns.mockReset().mockResolvedValue([design]);
  mocks.fetchPipelineRuns.mockReset().mockResolvedValue([run]);
  mocks.fetchAtelierDesign.mockReset().mockResolvedValue({
    ...design,
    approved_source_sha256: 'b'.repeat(64),
    canvas: { width_px: 5316, height_px: 5906, dpi: 300, maximum_dimension_cm: 50.0041, artwork_maximum_cm: 45 },
    colorways: ['light_garment', 'dark_garment'],
    print_methods: ['DTG', 'DTF'],
    gate_status: {},
  });
  mocks.fetchAtelierReadiness.mockReset().mockResolvedValue({
    project_id: 'studio',
    design_id: 'SKY-004',
    design_version: 1,
    required_gates: ['reviewer_art_approved', 'reviewer_technical_approved', 'commercial_rights', 'supplier_specification', 'physical_sample'],
    gate_status: { reviewer_direction_approved: true },
    missing_gates: ['reviewer_art_approved', 'reviewer_technical_approved', 'commercial_rights', 'supplier_specification', 'physical_sample'],
    release_ready: false,
    approvals: [],
  });
  mocks.fetchAtelierReviewInbox.mockReset().mockResolvedValue({
    schema: 'forja-review-inbox/1',
    authority_scope: 'audit_only',
    can_satisfy_human_gate: false,
    filters: {},
    total: 0,
    returned: 0,
    items: [],
  });
  mocks.recordAtelierApproval.mockReset().mockResolvedValue({ approval_id: 'approval' });
  mocks.createAtelierHumanChallenge.mockReset().mockResolvedValue({
    provider: 'local_relay',
    challenge_id: 'c'.repeat(32),
    nonce: 'd'.repeat(32),
    gate_name: 'reviewer_art_approved',
    expires_iso: '2026-08-04T10:15:00Z',
    relay_request: {
      action: `forja:apparel:human-decision:v1:${'e'.repeat(64)}`,
      risk: 'privileged',
      reason: 'Exact apparel decision',
      requested_by: 'forja:local:loopback',
      ttl_seconds: 900,
    },
  });
  mocks.recordAtelierHumanApproval.mockReset().mockResolvedValue({ approval_id: 'approval' });
  mocks.resumePipelineRun.mockReset().mockResolvedValue(run);
  mocks.fetchAtelierStudioBatches.mockReset().mockResolvedValue([]);
  mocks.fetchAtelierStudioBatch.mockReset();
  mocks.createAtelierStudioBatch.mockReset();
  mocks.selectAtelierStudioCandidate.mockReset();
});

describe('AtelierPanel', () => {
  it('muestra diseño, estado honesto, compuertas y timeline', async () => {
    render(<AtelierPanel onToast={vi.fn()} />);

    expect((await screen.findAllByText('ASHEN HEIR')).length).toBeGreaterThan(0);
    expect(await screen.findByText('LIBERACIÓN BLOQUEADA')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Arte seleccionado/ })).toBeInTheDocument();
    expect(screen.getByText('Validar diseño')).toBeInTheDocument();
    expect(screen.getByText(/Faltan compuertas/)).toBeInTheDocument();
    expect(screen.getByLabelText('Zoom sincronizado')).toHaveValue('100');
    expect(screen.getByRole('link', { name: 'Descargar' })).toHaveAttribute(
      'href',
      `/artifact/${'a'.repeat(32)}/${'c'.repeat(64)}`,
    );
    expect(screen.getByRole('button', { name: 'Crear diseños' })).toBeInTheDocument();
  });

  it('crea el desafío, verifica el receipt humano y después reanuda el run', async () => {
    const onToast = vi.fn();
    render(<AtelierPanel onToast={onToast} />);
    await screen.findByText('LIBERACIÓN BLOQUEADA');

    fireEvent.click(screen.getByRole('button', { name: /Arte seleccionado/ }));
    fireEvent.change(screen.getByLabelText('Comentario'), { target: { value: 'A3 validado' } });
    fireEvent.click(screen.getByRole('button', { name: 'Crear desafío de aprobación' }));

    await waitFor(() => expect(mocks.createAtelierHumanChallenge).toHaveBeenCalled());
    expect(mocks.createAtelierHumanChallenge).toHaveBeenCalledWith('art', expect.objectContaining({
      decision: 'approved',
      artifact_digest: 'b'.repeat(64),
      pipeline_run_id: 'a'.repeat(32),
      comment: 'A3 validado',
    }));
    expect(mocks.recordAtelierHumanApproval).not.toHaveBeenCalled();
    expect(mocks.resumePipelineRun).not.toHaveBeenCalled();
    expect(await screen.findByText('Atestación humana pendiente')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Run ID de Local Relay'), {
      target: { value: `relay_${'1'.repeat(16)}` },
    });
    fireEvent.change(screen.getByLabelText('Approval ID de Local Relay'), {
      target: { value: `approval_${'2'.repeat(16)}` },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Validar atestación y registrar' }));

    await waitFor(() => expect(mocks.recordAtelierHumanApproval).toHaveBeenCalled());
    expect(mocks.recordAtelierHumanApproval).toHaveBeenCalledWith('art', expect.objectContaining({
      decision: 'approved',
      artifact_digest: 'b'.repeat(64),
      pipeline_run_id: 'a'.repeat(32),
      comment: 'A3 validado',
      attestation: {
        provider: 'local_relay',
        challenge_id: 'c'.repeat(32),
        relay_run_id: `relay_${'1'.repeat(16)}`,
        relay_approval_id: `approval_${'2'.repeat(16)}`,
      },
    }));
    expect(mocks.recordAtelierApproval).not.toHaveBeenCalled();
    expect(mocks.resumePipelineRun).toHaveBeenCalledWith('a'.repeat(32));
    expect(onToast).toHaveBeenCalledWith(
      'Arte seleccionado: decisión humana verificada',
      'ok',
    );
  });
});
