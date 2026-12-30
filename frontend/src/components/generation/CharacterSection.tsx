import CharacterPicker from '../CharacterPicker';
import CharacterSaveForm from '../CharacterSaveForm';
import type { CharacterController } from './useCharacters';

interface Props {
  character: CharacterController;
  isBusy: boolean;
}

export default function CharacterSection({ character, isBusy }: Props) {
  const {
    characters,
    selectedCharacter,
    selectedCharacterId,
    selectedVariantId,
    showVariants,
    variantLabel,
    variantPromptAdd,
    showCharacterSave,
    editingCharacter,
    characterSummary,
    setSelectedVariantId,
    setShowVariants,
    setVariantLabel,
    setVariantPromptAdd,
    setShowCharacterSave,
    setEditingCharacter,
    handleSelectCharacter,
    handleSaveCharacter,
    handleUpdateCharacter,
    handleDeleteCharacter,
    handleAddVariant,
    handleRemoveVariant,
    handleExportCharacters,
    handleImportFile,
  } = character;

  return (
    <>
      <label>
        Personaje
        <CharacterPicker
          characters={characters}
          selectedId={selectedCharacterId}
          onSelect={handleSelectCharacter}
          onDelete={handleDeleteCharacter}
          disabled={isBusy}
        />
      </label>

      {selectedCharacter && selectedCharacter.variants.length > 0 && (
        <label>
          Variante
          <select
            aria-label="Variante"
            value={selectedVariantId}
            onChange={(event) => setSelectedVariantId(event.target.value)}
            disabled={isBusy}
          >
            <option value="">— Sin variante —</option>
            {selectedCharacter.variants.map((variant) => (
              <option key={variant.id} value={variant.id}>{variant.label}</option>
            ))}
          </select>
        </label>
      )}

      {selectedCharacter && (
        <div className="variant-manage">
          <button
            type="button"
            className="secondary-button"
            onClick={() => setShowVariants((visible) => !visible)}
            disabled={isBusy}
          >
            🎭 Variantes ({selectedCharacter.variants.length})
          </button>
          {showVariants && (
            <div className="mini-form">
              {selectedCharacter.variants.length > 0 && (
                <ul className="variant-list">
                  {selectedCharacter.variants.map((variant) => (
                    <li key={variant.id}>
                      <strong>{variant.label}</strong>
                      {variant.prompt_add && <span className="muted"> — {variant.prompt_add}</span>}
                      <button
                        type="button"
                        className="icon-button"
                        aria-label={`Quitar variante ${variant.label}`}
                        onClick={() => handleRemoveVariant(variant.id)}
                        disabled={isBusy}
                      >
                        ✕
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              <input
                type="text"
                aria-label="Label de la variante"
                placeholder="Label (ej. Traje formal)"
                value={variantLabel}
                onChange={(event) => setVariantLabel(event.target.value)}
              />
              <input
                type="text"
                aria-label="Prompt de la variante"
                placeholder="Prompt a sumar (ej. business suit, office)"
                value={variantPromptAdd}
                onChange={(event) => setVariantPromptAdd(event.target.value)}
              />
              <button
                type="button"
                className="primary-button"
                onClick={handleAddVariant}
                disabled={isBusy || variantLabel.trim() === ''}
              >
                Agregar variante
              </button>
            </div>
          )}
        </div>
      )}

      <div className="style-save-row">
        {showCharacterSave ? (
          <CharacterSaveForm
            resumen={characterSummary}
            onSave={handleSaveCharacter}
            onCancel={() => setShowCharacterSave(false)}
            disabled={isBusy}
          />
        ) : editingCharacter && selectedCharacter ? (
          <CharacterSaveForm
            resumen={characterSummary}
            inicial={{
              name: selectedCharacter.name,
              trigger: selectedCharacter.trigger,
              description: selectedCharacter.description,
            }}
            submitLabel="Actualizar personaje"
            onSave={handleUpdateCharacter}
            onCancel={() => setEditingCharacter(false)}
            disabled={isBusy}
          />
        ) : (
          <>
            <button
              type="button"
              className="secondary-button"
              onClick={() => setShowCharacterSave(true)}
              disabled={isBusy}
            >
              🎭 Guardar como personaje
            </button>
            {selectedCharacter && (
              <button
                type="button"
                className="secondary-button"
                onClick={() => setEditingCharacter(true)}
                disabled={isBusy}
              >
                ✎ Actualizar personaje
              </button>
            )}
            {characters.length > 0 && (
              <button
                type="button"
                className="secondary-button"
                onClick={handleExportCharacters}
                disabled={isBusy}
                title="Descargar todos los personajes como JSON"
              >
                ⬇ Exportar
              </button>
            )}
            <label
              className="secondary-button"
              style={{ cursor: isBusy ? 'default' : 'pointer' }}
              title="Importar personajes desde un JSON"
            >
              ⬆ Importar
              <input
                type="file"
                accept="application/json,.json"
                onChange={handleImportFile}
                disabled={isBusy}
                style={{ display: 'none' }}
                aria-label="Importar personajes"
              />
            </label>
          </>
        )}
      </div>
    </>
  );
}
