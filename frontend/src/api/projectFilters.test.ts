import { afterEach, describe, expect, it, vi } from 'vitest';

import { listImages } from './images';
import { fetchHistory } from './queue';

describe('api/filtros de proyecto', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('lista imágenes usando project como filtro exclusivo', async () => {
    const fetchMock = vi.fn(async () => new Response('[]', {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchMock);

    await listImages({ project: ' studio ', character: 'moonfern', search: 'dragon' });

    expect(fetchMock).toHaveBeenCalledWith('/api/v1/images?project=studio');
  });

  it('lista historial con paginación y proyecto', async () => {
    const fetchMock = vi.fn(async () => new Response('[]', {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchMock);

    await fetchHistory(25, 10, 'studio');

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/history?limit=25&offset=10&project=studio',
    );
  });
});
