import { afterEach, describe, expect, it, vi } from 'vitest';

import { fetchProject, fetchProjectReadiness, fetchProjects } from './projects';


describe('api/projects', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('lista los resúmenes del registro', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      projects: [{
        id: 'studio', name: 'Studio', status: 'active', collections: 2, designs: 18,
      }],
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchProjects()).resolves.toHaveLength(1);
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/projects', { method: 'GET' });
  });

  it('codifica el id al cargar el manifiesto', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      id: 'studio uno', name: 'Studio', collections: [],
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);

    await fetchProject('studio uno');
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/projects/studio%20uno', { method: 'GET' });
  });

  it('envía etapa y selección al evaluar compuertas', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      project_id: 'studio',
      stage: 'production',
      collection_id: 'originales',
      design_id: 'chispa',
      required_gates: [],
      gate_status: {},
      missing_gates: [],
      ready: true,
    }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);

    await fetchProjectReadiness('studio', 'production', 'originales', 'chispa');
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/projects/studio/readiness?stage=production&collection_id=originales&design_id=chispa',
      { method: 'GET' },
    );
  });
});
