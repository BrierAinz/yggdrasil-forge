import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import CharacterPicker from './CharacterPicker';
import type { Character } from '../api/characters';
import { fetchCharacterThumbnail } from '../api/characters';

vi.mock('../api/characters', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/characters')>();
  return {
    ...actual,
    fetchCharacterThumbnail: vi.fn(() => Promise.resolve(null)),
  };
});

const mockedFetchThumb = vi.mocked(fetchCharacterThumbnail);

const CHARACTERS: Character[] = [
  {
    id: 'char-1',
    name: 'Astrid',
    description: 'Guerrera nórdica de trenzas rojas',
    model: 'sdxl-base',
    trigger: 'astrid_viking',
    loras: [{ name: 'astrid-lora', strength: 0.8 }],
    negative: 'blurry, low quality',
    defaults: { steps: 30, sampler: 'euler_a' },
    variants: [],
  },
  {
    id: 'char-2',
    name: 'Bjorn',
    description: '',
    model: null,
    trigger: '',
    loras: [],
    negative: '',
    defaults: {},
    variants: [],
  },
];

describe('CharacterPicker', () => {
  it('sin personajes muestra el mensaje vacío', () => {
    render(
      <CharacterPicker characters={[]} selectedId={null} onSelect={() => {}} />,
    );
    expect(
      screen.getByText('No hay personajes guardados todavía.'),
    ).toBeTruthy();
    expect(screen.queryByLabelText('Personaje')).toBeNull();
  });

  it('lista los nombres de los 2 personajes', () => {
    render(
      <CharacterPicker
        characters={CHARACTERS}
        selectedId={null}
        onSelect={() => {}}
      />,
    );
    expect(screen.getByRole('option', { name: 'Astrid' })).toBeTruthy();
    expect(screen.getByRole('option', { name: 'Bjorn' })).toBeTruthy();
    expect(screen.getByRole('option', { name: '— Ninguno —' })).toBeTruthy();
  });

  it('elegir uno en el select llama onSelect con su id', () => {
    const onSelect = vi.fn();
    render(
      <CharacterPicker
        characters={CHARACTERS}
        selectedId={null}
        onSelect={onSelect}
      />,
    );
    fireEvent.change(screen.getByLabelText('Personaje'), {
      target: { value: 'char-1' },
    });
    expect(onSelect).toHaveBeenCalledWith('char-1');
  });

  it('elegir "— Ninguno —" llama onSelect con null', () => {
    const onSelect = vi.fn();
    render(
      <CharacterPicker
        characters={CHARACTERS}
        selectedId="char-1"
        onSelect={onSelect}
      />,
    );
    fireEvent.change(screen.getByLabelText('Personaje'), {
      target: { value: '' },
    });
    expect(onSelect).toHaveBeenCalledWith(null);
  });

  it('con uno seleccionado que tiene trigger, se ve el texto del trigger', () => {
    render(
      <CharacterPicker
        characters={CHARACTERS}
        selectedId="char-1"
        onSelect={() => {}}
      />,
    );
    expect(screen.getByText('Trigger: astrid_viking')).toBeTruthy();
    expect(
      screen.getByText('Guerrera nórdica de trenzas rojas'),
    ).toBeTruthy();
  });

  it('el botón de borrar llama onDelete con el id seleccionado', () => {
    const onDelete = vi.fn();
    render(
      <CharacterPicker
        characters={CHARACTERS}
        selectedId="char-1"
        onSelect={() => {}}
        onDelete={onDelete}
      />,
    );
    fireEvent.click(screen.getByLabelText('Borrar personaje'));
    expect(onDelete).toHaveBeenCalledWith('char-1');
  });

  it('con disabled, el select está deshabilitado', () => {
    render(
      <CharacterPicker
        characters={CHARACTERS}
        selectedId="char-1"
        onSelect={() => {}}
        disabled
      />,
    );
    const select = screen.getByLabelText('Personaje') as HTMLSelectElement;
    expect(select.disabled).toBe(true);
  });
});


describe('CharacterPicker — miniatura', () => {
  it('al seleccionar un personaje con thumbnail aparece la imagen con su nombre en el alt', async () => {
    mockedFetchThumb.mockResolvedValue('Forja_0001_.png');
    render(
      <CharacterPicker
        characters={CHARACTERS}
        selectedId="char-1"
        onSelect={() => {}}
      />,
    );
    const img = await screen.findByRole('img');
    expect(img.getAttribute('alt')).toContain('Astrid');
    expect(img.getAttribute('src')).toBe('/api/v1/images/Forja_0001_.png');
  });

  it('si no hay thumbnail (null) no aparece ninguna imagen', async () => {
    mockedFetchThumb.mockResolvedValue(null);
    render(
      <CharacterPicker
        characters={CHARACTERS}
        selectedId="char-1"
        onSelect={() => {}}
      />,
    );
    // esperar a que el fetch se resuelva antes de afirmar
    await screen.findByText('Trigger: astrid_viking');
    expect(screen.queryByRole('img')).toBeNull();
  });
});
