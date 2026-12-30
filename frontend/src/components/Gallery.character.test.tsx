import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import Gallery from './Gallery';
import type { ImageInfo } from '../api';
import type { Character } from '../api/characters';

const sampleImage: ImageInfo = {
  filename: 'moonfern_20260729.png',
  size_bytes: 2048,
  modified_iso: '2026-07-29T12:00:00',
};

const sampleCharacter: Character = {
  id: 'moonfern',
  name: 'Moonfern',
  description: 'Personaje de prueba',
  model: null,
  trigger: 'moonfern',
  loras: [],
  negative: '',
  defaults: {},
  variants: [],
};

const mocks = vi.hoisted(() => ({
  listImages: vi.fn(),
  fetchImageMetadata: vi.fn(),
  upscaleImage: vi.fn(),
  exportStaticGallery: vi.fn(),
  fetchCharacters: vi.fn(),
  fetchProjects: vi.fn(),
}));

vi.mock('../api', () => ({
  listImages: mocks.listImages,
  fetchImageMetadata: mocks.fetchImageMetadata,
  upscaleImage: mocks.upscaleImage,
  exportStaticGallery: mocks.exportStaticGallery,
  fetchProjects: mocks.fetchProjects,
  imageUrl: (filename: string) => `/api/v1/images/${filename}`,
  jpegUrl: (filename: string) => `/api/v1/images/${filename}?format=jpeg&quality=90`,
}));

vi.mock('../api/characters', () => ({
  fetchCharacters: mocks.fetchCharacters,
}));

beforeEach(() => {
  mocks.listImages.mockReset();
  mocks.fetchImageMetadata.mockReset();
  mocks.upscaleImage.mockReset();
  mocks.exportStaticGallery.mockReset();
  mocks.fetchCharacters.mockReset();
  mocks.fetchProjects.mockReset();
  mocks.listImages.mockResolvedValue([sampleImage]);
  mocks.fetchCharacters.mockResolvedValue([sampleCharacter]);
  mocks.fetchProjects.mockResolvedValue([]);
});

describe('Gallery - filtro por proyecto', () => {
  it('envía el id del proyecto y limpia el filtro de personaje', async () => {
    mocks.fetchProjects.mockResolvedValue([
      {
        id: 'studio',
        name: 'PROMETEO × Brier Goods',
        client: 'Studio',
        status: 'active',
        collections: 2,
        designs: 18,
      },
    ]);
    render(<Gallery version={0} />);

    const characterSelect = await screen.findByRole('combobox', {
      name: /filtrar por personaje/i,
    });
    fireEvent.change(characterSelect, { target: { value: 'moonfern' } });

    const projectSelect = await screen.findByRole('combobox', {
      name: /filtrar por proyecto/i,
    });
    fireEvent.change(projectSelect, { target: { value: 'studio' } });

    await waitFor(() => {
      expect(mocks.listImages).toHaveBeenLastCalledWith({ project: 'studio' });
    });
    expect(characterSelect).toHaveValue('');
  });
});

describe('Gallery - filtro por personaje', () => {
  it('muestra el select con una opción por personaje cuando fetchCharacters devuelve datos', async () => {
    render(<Gallery version={0} />);

    const select = await screen.findByRole('combobox', {
      name: /filtrar por personaje/i,
    });
    expect(select).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /todos los personajes/i })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Moonfern' })).toBeInTheDocument();
  });

  it('al elegir un personaje, listImages se llama con { character: id } (el dato viaja)', async () => {
    render(<Gallery version={0} />);

    // Carga inicial sin filtro.
    await waitFor(() => {
      expect(mocks.listImages).toHaveBeenCalledTimes(1);
    });

    const select = await screen.findByRole('combobox', {
      name: /filtrar por personaje/i,
    });
    fireEvent.change(select, { target: { value: 'moonfern' } });

    // Test central: el id elegido en la UI debe viajar como argumento real.
    await waitFor(() => {
      expect(mocks.listImages).toHaveBeenCalledWith(
        expect.objectContaining({ character: 'moonfern' }),
      );
    });
    // Y no se mezcla con search (precedencia de character).
    const lastCall = mocks.listImages.mock.calls.at(-1)?.[0];
    expect(lastCall).not.toHaveProperty('search');
  });

  it('volver a "Todos los personajes" relista sin filtro', async () => {
    render(<Gallery version={0} />);

    const select = await screen.findByRole('combobox', {
      name: /filtrar por personaje/i,
    });
    fireEvent.change(select, { target: { value: 'moonfern' } });
    await waitFor(() => {
      expect(mocks.listImages).toHaveBeenCalledWith({ character: 'moonfern' });
    });

    fireEvent.change(select, { target: { value: '' } });
    await waitFor(() => {
      expect(mocks.listImages).toHaveBeenLastCalledWith();
    });
  });

  it('con el personaje elegido y lista vacía muestra "Este personaje todavía no tiene imágenes"', async () => {
    mocks.listImages.mockResolvedValue([]);
    render(<Gallery version={0} />);

    const select = await screen.findByRole('combobox', {
      name: /filtrar por personaje/i,
    });
    fireEvent.change(select, { target: { value: 'moonfern' } });

    expect(
      await screen.findByText(/Este personaje todavía no tiene imágenes/i),
    ).toBeInTheDocument();
  });

  it('sin personajes el select no aparece', async () => {
    mocks.fetchCharacters.mockResolvedValue([]);
    render(<Gallery version={0} />);

    // Esperamos a que la carga inicial de imágenes termine.
    await waitFor(() => {
      expect(mocks.listImages).toHaveBeenCalled();
    });

    expect(
      screen.queryByRole('combobox', { name: /filtrar por personaje/i }),
    ).not.toBeInTheDocument();
  });

  it('si fetchCharacters falla, la galería sigue funcionando sin select', async () => {
    mocks.fetchCharacters.mockRejectedValue(new Error('backend caído'));
    render(<Gallery version={0} />);

    await waitFor(() => {
      expect(mocks.listImages).toHaveBeenCalled();
    });

    expect(
      screen.queryByRole('combobox', { name: /filtrar por personaje/i }),
    ).not.toBeInTheDocument();
    // La imagen se renderiza igual.
    expect(await screen.findByAltText('moonfern_20260729.png')).toBeInTheDocument();
  });
});
