import { describe, expect, it, vi } from 'vitest';
import { deleteGenerationPreset, fetchGenerationPresets, saveGenerationPreset } from './generationPresets';

describe('generationPresets API', () => {
  it('carga presets desde body.presets', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ presets: [{ id: '1', name: 'Test', params: { model: 'm' } }] }) } as Response)));
    await expect(fetchGenerationPresets()).resolves.toEqual([{ id: '1', name: 'Test', params: { model: 'm' } }]);
  });

  it('guarda con nombre y params', async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => ({ id: '1', name: 'Test', params: { model: 'm' } }) } as Response));
    vi.stubGlobal('fetch', fetchMock);
    await saveGenerationPreset('Test', { model: 'm' });
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/generation-presets', expect.objectContaining({ method: 'POST', body: JSON.stringify({ name: 'Test', params: { model: 'm' } }) }));
  });

  it('borra por id', async () => {
    const fetchMock = vi.fn(async () => ({ ok: true } as Response));
    vi.stubGlobal('fetch', fetchMock);
    await deleteGenerationPreset('preset/1');
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/generation-presets/preset%2F1', { method: 'DELETE' });
  });
});
