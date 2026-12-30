import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  createApparelRun,
  fetchPipelineEvents,
  pipelineArtifactUrl,
  safeRetryPipelineRun,
} from './pipelines';

describe('api/pipelines R6', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('crea apparel-v1@2 con workspace e insumos explícitos', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      deduplicated: false,
      run: { run_id: 'run', stages: [] },
    }), { status: 202, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);

    await createApparelRun({
      workspace: 'atelier/studio/SKY-004',
      apparelSpec: { project_id: 'studio', design_id: 'SKY-004' },
      paths: {
        approved_source: 'inputs/approved.png',
        restored_source: 'inputs/restored.png',
        semantic_guide: 'inputs/guide.png',
      },
    });

    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    const body = JSON.parse(String(init.body));
    expect(body.recipe_id).toBe('apparel-v1');
    expect(body.recipe_version).toBe(2);
    expect(body.gate_status).toBeUndefined();
    expect(body.inputs.checkpoint_paths).toEqual({
      approved_source: 'inputs/approved.png',
      restored_source: 'inputs/restored.png',
      semantic_guide: 'inputs/guide.png',
    });
  });

  it('construye una descarga ligada al run y digest', () => {
    expect(pipelineArtifactUrl('run one', 'a'.repeat(64))).toBe(
      `/api/v1/pipelines/runs/run%20one/artifacts/${'a'.repeat(64)}`,
    );
  });

  it('usa contratos R8 para timeline y reintento seguro', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify([]), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchMock);

    await fetchPipelineEvents('run one');
    await safeRetryPipelineRun('run one');

    const calls = fetchMock.mock.calls as unknown as Array<[string, RequestInit]>;
    expect(calls[0][0]).toBe('/api/v1/pipelines/runs/run%20one/events?limit=500');
    expect(calls[1][0]).toBe('/api/v1/pipelines/runs/run%20one/retry-safe');
    expect(calls[1][1].method).toBe('POST');
  });
});
