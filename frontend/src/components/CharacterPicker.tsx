import React, { useEffect, useState } from 'react';
import type { Character } from '../api/characters';
import { fetchCharacterThumbnail } from '../api/characters';
import { imageUrl } from '../api/images';

interface Props {
  characters: Character[];
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  onDelete?: (id: string) => void;
  disabled?: boolean;
}

export default function CharacterPicker({
  characters,
  selectedId,
  onSelect,
  onDelete,
  disabled = false,
}: Props): React.ReactElement {
  const [thumb, setThumb] = useState<string | null>(null);

  useEffect(() => {
    if (selectedId === null) {
      setThumb(null);
      return;
    }
    let cancelled = false;
    fetchCharacterThumbnail(selectedId).then((t) => {
      if (!cancelled) setThumb(t);
    });
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  if (characters.length === 0) {
    return <p className="hint">No hay personajes guardados todavía.</p>;
  }

  const selected = characters.find((c) => c.id === selectedId) ?? null;

  return (
    <div className="character-picker">
      <select
        aria-label="Personaje"
        value={selectedId ?? ''}
        disabled={disabled}
        onChange={(e) => onSelect(e.target.value === '' ? null : e.target.value)}
      >
        <option value="">— Ninguno —</option>
        {characters.map((c) => (
          <option key={c.id} value={c.id}>
            {c.name}
          </option>
        ))}
      </select>

      {selected && selected.description !== '' && (
        <p className="character-desc">{selected.description}</p>
      )}
      {selected && selected.trigger !== '' && (
        <span className="character-trigger-chip">Trigger: {selected.trigger}</span>
      )}
      {selected && thumb !== null && (
        <img
          className="character-thumb"
          src={imageUrl(thumb)}
          alt={`Miniatura de ${selected.name}`}
        />
      )}
      {onDelete && selected && (
        <button
          type="button"
          className="icon-button"
          aria-label="Borrar personaje"
          disabled={disabled}
          onClick={() => onDelete(selected.id)}
        >
          Borrar
        </button>
      )}
    </div>
  );
}
