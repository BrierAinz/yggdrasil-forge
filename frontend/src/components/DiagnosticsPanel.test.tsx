import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import DiagnosticsPanel from './DiagnosticsPanel';

const mocks = vi.hoisted(() => ({
  fetchReadiness: vi.fn(),
  fetchCapabilities: vi.fn(),
  fetchDiagnosticsMetrics: vi.fn(),
  fetchPipelineRuns: vi.fn(),
  fetchPipelineEvents: vi.fn(),
  safeRetryPipelineRun: vi.fn(),
  supportBundleUrl: vi.fn(() => '/api/v1/diagnostics/support-bundle'),
}));

vi.mock('../api', () => mocks);

const RUN_ID = '1234567890abcdef';

describe('DiagnosticsPanel R8', () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => mock.mockClear());
    mocks.supportBundleUrl.mockReturnValue('/api/v1/diagnostics/support-bundle');
    mocks.fetchReadiness.mockResolvedValue({
      status: 'ready',
      ready: true,
      captured_at: '2026-08-04T13:00:00Z',
      checks: {
        database: { ready: true },
        scheduler: { ready: true },
      },
      recovery: { started_iso: '2026-08-04T13:00:00Z', run_ids: [RUN_ID], count: 1 },
    });
    mocks.fetchCapabilities.mockResolvedValue({
      captured_at: '2026-08-04T13:00:00Z',
      features: { safe_retry: true },
      operators: [{
        name: 'core_echo', version: '1', gpu: false, timeout_seconds: 300, tools: [],
      }],
      providers: [{
        capabilities: { name: 'comfyui' },
        health: { status: 'offline', available: false, reason: 'No iniciado' },
        circuit: 'closed',
      }],
    });
    mocks.fetchDiagnosticsMetrics.mockResolvedValue({
      captured_at: '2026-08-04T13:00:00Z',
      queue: {
        scheduler: { started: true, workers: 2, pending: 1, queued_run_ids: [RUN_ID] },
        runs_by_status: { failed: 1 }, active: 1, recoverable: 2, recovered_last_start: 1,
        generation: { jobs_by_status: { queued: 1 }, active: 1, failed: 0, events: 2 },
      },
      gpu: { scheduler_slot_in_use: false, scheduler_slots: 1, telemetry_available: false, devices: [] },
      durations_seconds: { samples: 2, average: 2, p95: 3.5, maximum: 3.5 },
      errors: { failed_runs: 1, failed_stages: 1, failed_generation_jobs: 0, failed_provider_executions: 0 },
      storage: {
        database_bytes: 100,
        artifact_count: 2,
        artifact_bytes: 1024,
        disk_total_bytes: 10_000,
        disk_used_bytes: 2_500,
        disk_free_bytes: 7_500,
      },
      cache: { count: 1, bytes: 512 },
      timeline_events: 8,
      production: {
        authority_scope: 'audit_only',
        can_satisfy_human_gate: false,
        designs: { identities: 4, versions: 6, collections: 2 },
        candidates: { runs: 12, active: 2, failed: 1 },
        failures: { durable_records: 3, pipeline_runs: 1, generation_jobs: 1, provider_executions: 1 },
        reviews: { pending: 2, approval_decisions: 5, verified_human_approved_decisions: 2 },
        release: { blocked_latest_designs: 4, authorized_latest_designs: 0, records: 0 },
        recoveries: { events: 3, pipeline_runs: 2, generation_jobs: 1 },
      },
    });
    mocks.fetchPipelineRuns.mockResolvedValue([{
      run_id: RUN_ID,
      recipe_id: 'apparel-v1',
      recipe_version: 2,
      inputs: {},
      workspace: 'atelier/test',
      status: 'failed',
      priority: 4,
      created_iso: '2026-08-04T12:00:00Z',
      updated_iso: '2026-08-04T12:01:00Z',
      error: { code: 'operator_timeout', message: 'Tiempo agotado' },
      lease_active: false,
      stages: [],
    }]);
    mocks.fetchPipelineEvents.mockResolvedValue([{
      sequence: 1,
      run_id: RUN_ID,
      stage_id: 'render',
      type: 'operator_timed_out',
      payload: {},
      created_iso: '2026-08-04T12:01:00Z',
    }]);
    mocks.safeRetryPipelineRun.mockResolvedValue({ run_id: RUN_ID, status: 'queued' });
  });

  it('muestra probes, métricas, recuperación, capacidades y bundle', async () => {
    render(<DiagnosticsPanel onToast={() => {}} />);

    expect(await screen.findByRole('heading', { name: 'Vigía del sistema' })).toBeInTheDocument();
    expect(screen.getByText('Lista')).toBeInTheDocument();
    expect(screen.getByText('1 activas')).toBeInTheDocument();
    expect(screen.getByText('3.50 s')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Panorama productivo' })).toBeInTheDocument();
    expect(screen.getAllByText('4 diseños')).toHaveLength(2);
    expect(screen.getByText('2 pendientes')).toBeInTheDocument();
    expect(screen.getByText('AUDIT_ONLY · SIN AUTORIDAD')).toBeInTheDocument();
    expect(screen.getByText('0 / 1 sanos')).toBeInTheDocument();
    expect(screen.getByText(/Recuperación de arranque aplicada/)).toBeInTheDocument();
    expect(screen.getByText('core_echo')).toBeInTheDocument();
    expect(screen.getByText('comfyui')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Descargar bundle' })).toHaveAttribute(
      'href',
      '/api/v1/diagnostics/support-bundle',
    );
  });

  it('abre timeline y ejecuta el reintento seguro', async () => {
    const onToast = vi.fn();
    render(<DiagnosticsPanel onToast={onToast} />);

    fireEvent.click(await screen.findByRole('button', { name: 'Ver timeline' }));
    expect(await screen.findByText('operator timed out')).toBeInTheDocument();
    expect(mocks.fetchPipelineEvents).toHaveBeenCalledWith(RUN_ID);

    fireEvent.click(screen.getByRole('button', { name: 'Reintento seguro' }));
    await waitFor(() => expect(mocks.safeRetryPipelineRun).toHaveBeenCalledWith(RUN_ID));
    expect(onToast).toHaveBeenCalledWith(
      'Ejecución enviada a recuperación segura',
      'ok',
    );
  });
});
