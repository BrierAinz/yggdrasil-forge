import { describe, it, expect, vi, beforeEach } from 'vitest';
import { submitGeneration, fetchStyles, imageUrl } from './api';
import type { GenerationRequest } from './api';

describe('api', () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it('submitGeneration lanza Error con el detail cuando la respuesta es 422 {detail: "x"}', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({
      status: 422,
      ok: false,
      json: async () => ({ detail: 'x' }),
    } as Response)));

    const req: GenerationRequest = {
      prompt: 'test',
      negative_prompt: '',
      model: 'model.safetensors',
      width: 512,
      height: 512,
      steps: 20,
      cfg: 7,
      seed: 0,
    };

    await expect(submitGeneration(req)).rejects.toThrow('x');
  });

  it('fetchStyles devuelve body.styles', async () => {
    const styles = [{ id: '1', name: 'Fantasía', positive_suffix: '', negative: '', description: '', builtin: true }];
    vi.stubGlobal('fetch', vi.fn(async () => ({
      status: 200,
      ok: true,
      json: async () => ({ styles }),
    } as Response)));

    const result = await fetchStyles();
    expect(result).toEqual(styles);
  });

  it('imageUrl arma la ruta /api/v1/images/<filename>', () => {
    expect(imageUrl('a.png')).toBe('/api/v1/images/a.png');
  });
});
