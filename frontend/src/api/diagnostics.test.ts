import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  fetchCapabilities,
  fetchDiagnosticsMetrics,
  fetchReadiness,
  supportBundleUrl,
} from './diagnostics';

describe('api/diagnostics R8', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('consulta los tres probes públicos y expone el bundle', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ ready: true }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchMock);

    await Promise.all([
      fetchReadiness(),
      fetchCapabilities(),
      fetchDiagnosticsMetrics(),
    ]);

    const calls = fetchMock.mock.calls as unknown as Array<[string, RequestInit?]>;
    expect(calls.map(([url]) => url)).toEqual([
      '/api/v1/readiness',
      '/api/v1/capabilities',
      '/api/v1/diagnostics/metrics',
    ]);
    expect(supportBundleUrl()).toBe('/api/v1/diagnostics/support-bundle');
  });
});
