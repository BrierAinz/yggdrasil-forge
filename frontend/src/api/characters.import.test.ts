import { describe, expect, it, vi } from 'vitest';
import { importCharacters } from './characters';

describe('importCharacters API', () => {
  it('manda characters + overwrite en el body y devuelve el resumen', async () => {
    const resumen = { imported: ['moonfern'], skipped: [], errors: [] };
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => resumen } as Response));
    vi.stubGlobal('fetch', fetchMock);

    const chars = [{ name: 'Moonfern', trigger: 'moonfern' }];
    await expect(importCharacters(chars, true)).resolves.toEqual(resumen);

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/characters/import',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ characters: chars, overwrite: true }),
      }),
    );
  });

  it('overwrite por defecto es false', async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => ({ imported: [], skipped: [], errors: [] }) } as Response));
    vi.stubGlobal('fetch', fetchMock);

    await importCharacters([{ name: 'X' }]);

    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    const body = JSON.parse(init.body as string);
    expect(body.overwrite).toBe(false);
  });

  it('propaga el detail del backend en el error', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 400, json: async () => ({ detail: 'se esperaba una lista' }) } as Response)));
    await expect(importCharacters([{ name: 'X' }])).rejects.toThrow('se esperaba una lista');
  });
});
