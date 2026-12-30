import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ReviewInbox from './ReviewInbox';

const mocks = vi.hoisted(() => ({
  fetchAtelierReviewInbox: vi.fn(),
}));

vi.mock('../../api', () => mocks);

const item = {
  project_id: 'studio',
  collection_id: 'ANI-SKY-01',
  franchise: 'Sky Atlas',
  design_id: 'SKY-002',
  name: 'GOLDEN VERTICAL',
  status: 'review_pending',
  technical_status: 'pass',
  failure: null,
  current_revision: {
    design_version: 2,
    source_sha256: 'a'.repeat(64),
    fingerprint: 'b'.repeat(64),
    created_iso: '2026-08-10T10:00:00Z',
    source_revision_id: 'archive-rev-2',
    source_revision_ordinal: 2,
    review_bundle_sha256: 'c'.repeat(64),
  },
  previous_revision: {
    design_version: 1,
    source_sha256: 'd'.repeat(64),
    fingerprint: 'e'.repeat(64),
    created_iso: '2026-08-09T10:00:00Z',
    source_revision_id: 'archive-rev-1',
    source_revision_ordinal: 1,
    review_bundle_sha256: 'f'.repeat(64),
  },
  differences: {
    has_previous_revision: true,
    source_changed: true,
    changed_fields: ['approved_source_sha256'],
  },
  lineage: {
    status: 'promoted',
    promotion_id: 'promotion-2',
    snapshot_sha256: '1'.repeat(64),
    source_revision_id: 'archive-rev-2',
    source_revision_ordinal: 2,
    review_bundle_sha256: 'c'.repeat(64),
    technical_verifications: 1,
  },
  missing_gates: ['reviewer_art_approved'],
  pipeline_missing_gates: [],
  release_ready: false,
  decisions: [],
  previous_decisions: [{
    decision_id: 'decision-1',
    gate_name: 'reviewer_art_approved',
    decision: 'rejected',
    authority: 'reviewer',
    actor_id: 'reviewer',
    actor_type: 'human',
    assurance_level: 'verified',
    artifact_digest: 'd'.repeat(64),
    comment: 'Revisar borde',
    created_iso: '2026-08-09T11:00:00Z',
  }],
  invalidations: [{
    invalidation_id: 'invalidation-1',
    gate_name: 'reviewer_art_approved',
    reason: 'new_revision',
    created_iso: '2026-08-10T10:00:00Z',
  }],
  pipeline: {
    run_id: '2'.repeat(32),
    status: 'blocked',
    lease_active: false,
    stages: [],
    retry_history: [{ sequence: 1, type: 'retry', stage_id: null, created_iso: '2026-08-10T10:01:00Z' }],
    cancel_history: [],
    recovery_history: [{ sequence: 2, type: 'run_recovered', stage_id: null, created_iso: '2026-08-10T10:02:00Z' }],
    lease_history: [],
    provider_history: [],
    generation_history: [],
    generation_event_history: [],
    gpu_lease_history: [],
  },
};

const response = {
  schema: 'forja-review-inbox/1',
  authority_scope: 'audit_only',
  can_satisfy_human_gate: false,
  filters: {},
  total: 1,
  returned: 1,
  items: [item],
};

beforeEach(() => {
  mocks.fetchAtelierReviewInbox.mockReset().mockResolvedValue(response);
});

describe('ReviewInbox', () => {
  it('muestra lineage e historial sin controles de aprobación', async () => {
    const onOpenDesign = vi.fn();
    render(<ReviewInbox onOpenDesign={onOpenDesign} />);

    expect(await screen.findByRole('button', { name: /GOLDEN VERTICAL/ })).toBeInTheDocument();
    expect(screen.getByText('Verificación superada')).toBeInTheDocument();
    expect(screen.getByText('Sólo lectura')).toBeInTheDocument();
    expect(screen.getByTitle('audit_only · can_satisfy_human_gate=false')).toBeInTheDocument();
    expect(screen.getByLabelText('Historial de actividad')).toBeInTheDocument();
    expect(screen.getByText(/new_revision/)).toBeInTheDocument();
    expect(screen.getByText(/1 reintento/)).toBeInTheDocument();
    expect(screen.getByText('archive-rev-2')).toBeInTheDocument();
    expect(screen.getByText(/reviewer_art_approved: rejected/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /aprobar/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /rechazar/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Abrir diseño' }));
    expect(onOpenDesign).toHaveBeenCalledWith(item);
  });

  it('consulta filtros en el servidor', async () => {
    render(<ReviewInbox onOpenDesign={vi.fn()} />);
    await screen.findByRole('button', { name: /GOLDEN VERTICAL/ });

    fireEvent.change(screen.getByLabelText('Colección'), { target: { value: 'SKY wave 1' } });
    fireEvent.change(screen.getByLabelText('Estado'), { target: { value: 'review_pending' } });
    fireEvent.change(screen.getByLabelText('Revisión'), { target: { value: 'rev-2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Aplicar filtros' }));

    await waitFor(() => expect(mocks.fetchAtelierReviewInbox).toHaveBeenLastCalledWith({
      collection: 'SKY wave 1',
      franchise: '',
      status: 'review_pending',
      failure: '',
      revision: 'rev-2',
      limit: 100,
    }));
  });
});
