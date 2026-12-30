import { beforeEach, describe, expect, it, vi } from 'vitest';

import { apiFetch, setAccessToken } from './client';

beforeEach(() => {
  sessionStorage.clear();
  vi.restoreAllMocks();
});

describe('apiFetch security session', () => {
  it('propaga el token sólo desde sessionStorage', async () => {
    setAccessToken('lan-secret');
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}'));

    await apiFetch('/api/v1/settings', { method: 'PUT' });

    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer lan-secret');
    expect(localStorage.getItem('forja:accessToken')).toBeNull();
  });

  it('no reemplaza un header de autorización explícito', async () => {
    setAccessToken('session-secret');
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}'));

    await apiFetch('/api/v1/agent/health', {
      headers: { Authorization: 'Bearer explicit-secret' },
    });

    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer explicit-secret');
  });
});
