import React, { useState } from 'react';

export interface CharacterDraft {
  name: string;
  trigger: string;
  description: string;
}

interface Props {
  /** Resumen de lo que se va a guardar del formulario actual. */
  resumen: string;
  onSave: (draft: CharacterDraft) => void;
  onCancel: () => void;
  disabled?: boolean;
  /** Valores de arranque: se usa al EDITAR un personaje existente. */
  inicial?: CharacterDraft;
  /** Texto del botón de confirmar. Por defecto, el de creación. */
  submitLabel?: string;
}

export default function CharacterSaveForm({
  resumen,
  onSave,
  onCancel,
  disabled,
  inicial,
  submitLabel = 'Guardar personaje',
}: Props) {
  const [name, setName] = useState(inicial?.name ?? '');
  const [trigger, setTrigger] = useState(inicial?.trigger ?? '');
  const [description, setDescription] = useState(inicial?.description ?? '');

  const canSave = name.trim() !== '' && !disabled;

  const handleSave = () => {
    if (name.trim() === '' || disabled) return;
    onSave({
      name: name.trim(),
      trigger: trigger.trim(),
      description: description.trim(),
    });
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      if (name.trim() !== '') handleSave();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      onCancel();
    }
  };

  return (
    <div className="mini-form character-save-form">
      <input
        type="text"
        aria-label="Nombre del personaje"
        placeholder="Nombre del personaje"
        value={name}
        onChange={(e) => setName(e.target.value)}
        onKeyDown={handleKeyDown}
      />
      <input
        type="text"
        aria-label="Trigger del personaje"
        placeholder="Trigger (palabra clave del LoRA)"
        value={trigger}
        onChange={(e) => setTrigger(e.target.value)}
        onKeyDown={handleKeyDown}
      />
      <input
        type="text"
        aria-label="Descripción del personaje"
        placeholder="Descripción (opcional)"
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        onKeyDown={handleKeyDown}
      />
      <p className="character-resumen">{resumen}</p>
      <button
        type="button"
        className="primary-button"
        onClick={handleSave}
        disabled={!canSave}
      >
        {submitLabel}
      </button>
      <button type="button" className="secondary-button" onClick={onCancel}>
        Cancelar
      </button>
    </div>
  );
}
