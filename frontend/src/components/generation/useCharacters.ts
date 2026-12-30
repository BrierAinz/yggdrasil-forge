import { useEffect, useState, type ChangeEvent, type Dispatch, type SetStateAction } from 'react';
import {
  createCharacter,
  deleteCharacter,
  fetchCharacters,
  importCharacters,
  updateCharacter,
  type Character,
} from '../../api/characters';
import type { LoraSelection } from '../../api';
import type { CharacterDraft } from '../CharacterSaveForm';

type Setter<T> = Dispatch<SetStateAction<T>>;
type Toast = (message: string, kind: 'ok' | 'error') => void;

interface CharacterOptions {
  model: string;
  setModel: Setter<string>;
  negativePrompt: string;
  selectedLoras: LoraSelection[];
  setSelectedLoras: Setter<LoraSelection[]>;
  width: number;
  setWidth: Setter<number>;
  height: number;
  setHeight: Setter<number>;
  steps: number;
  setSteps: Setter<number>;
  cfg: number;
  setCfg: Setter<number>;
  sampler: string;
  setSampler: Setter<string>;
  scheduler: string;
  setScheduler: Setter<string>;
  clipSkip: string;
  setClipSkip: Setter<string>;
  selectedVae: string;
  setSelectedVae: Setter<string>;
  seed: string;
  setSeed: Setter<string>;
  seedLocked: boolean;
  onToast: Toast;
}

export function useCharacters(options: CharacterOptions) {
  const {
    model,
    setModel,
    negativePrompt,
    selectedLoras,
    setSelectedLoras,
    width,
    setWidth,
    height,
    setHeight,
    steps,
    setSteps,
    cfg,
    setCfg,
    sampler,
    setSampler,
    scheduler,
    setScheduler,
    clipSkip,
    setClipSkip,
    selectedVae,
    setSelectedVae,
    seed,
    setSeed,
    seedLocked,
    onToast,
  } = options;

  const [characters, setCharacters] = useState<Character[]>([]);
  const [selectedCharacterId, setSelectedCharacterId] = useState<string | null>(null);
  const [selectedVariantId, setSelectedVariantId] = useState('');
  const [showVariants, setShowVariants] = useState(false);
  const [variantLabel, setVariantLabel] = useState('');
  const [variantPromptAdd, setVariantPromptAdd] = useState('');
  const [showCharacterSave, setShowCharacterSave] = useState(false);
  const [editingCharacter, setEditingCharacter] = useState(false);

  useEffect(() => {
    fetchCharacters()
      .then(setCharacters)
      .catch((error) => console.error('Error cargando personajes:', error));
  }, []);

  const selectedCharacter = characters.find(
    (character) => character.id === selectedCharacterId,
  ) ?? null;

  const handleSelectCharacter = (id: string | null) => {
    setSelectedCharacterId(id);
    setSelectedVariantId('');
    if (id === null) return;
    const character = characters.find((entry) => entry.id === id);
    if (!character) return;

    if (character.model) setModel(character.model);
    if (character.loras.length > 0) setSelectedLoras(character.loras);

    const defaults = character.defaults ?? {};
    if (typeof defaults.width === 'number') setWidth(defaults.width);
    if (typeof defaults.height === 'number') setHeight(defaults.height);
    if (typeof defaults.steps === 'number') setSteps(defaults.steps);
    if (typeof defaults.cfg === 'number') setCfg(defaults.cfg);
    if (typeof defaults.sampler === 'string') setSampler(defaults.sampler);
    if (typeof defaults.scheduler === 'string') setScheduler(defaults.scheduler);
    if (typeof defaults.clip_skip === 'number') setClipSkip(String(defaults.clip_skip));
    if (typeof defaults.vae === 'string') setSelectedVae(defaults.vae);
    if (
      typeof defaults.seed === 'number'
      && Number.isInteger(defaults.seed)
      && defaults.seed >= 0
      && !seedLocked
      && seed === ''
    ) {
      setSeed(String(defaults.seed));
    }
  };

  const characterDefaults = (): Record<string, number | string> => {
    const defaults: Record<string, number | string> = { width, height, steps, cfg };
    if (sampler !== '') defaults.sampler = sampler;
    if (scheduler !== '') defaults.scheduler = scheduler;
    const clipNumber = clipSkip === '' ? Number.NaN : Number(clipSkip);
    if (Number.isInteger(clipNumber) && clipNumber >= 1 && clipNumber <= 12) {
      defaults.clip_skip = clipNumber;
    }
    if (selectedVae !== '') defaults.vae = selectedVae;
    if (seedLocked && seed !== '') {
      const seedNumber = Number(seed);
      if (Number.isInteger(seedNumber) && seedNumber >= 0) defaults.seed = seedNumber;
    }
    return defaults;
  };

  const characterSummary = [
    model || 'sin checkpoint',
    `${selectedLoras.length} LoRA(s)`,
    `${width}×${height}`,
    `${steps} pasos`,
    `CFG ${cfg}`,
  ].join(' · ');

  const handleSaveCharacter = async (draft: CharacterDraft) => {
    try {
      const created = await createCharacter({
        name: draft.name,
        trigger: draft.trigger,
        description: draft.description,
        model: model || null,
        loras: selectedLoras,
        negative: negativePrompt.trim(),
        defaults: characterDefaults(),
      });
      setCharacters((previous) => [...previous, created]);
      setSelectedCharacterId(created.id);
      setShowCharacterSave(false);
      onToast('Personaje guardado', 'ok');
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      onToast(message, 'error');
    }
  };

  const handleUpdateCharacter = async (draft: CharacterDraft) => {
    if (!selectedCharacterId) return;
    try {
      const updated = await updateCharacter(selectedCharacterId, {
        name: draft.name,
        trigger: draft.trigger,
        description: draft.description,
        model: model || null,
        loras: selectedLoras,
        negative: negativePrompt.trim(),
        defaults: characterDefaults(),
      });
      setCharacters((previous) => previous.map(
        (character) => (character.id === updated.id ? updated : character),
      ));
      setEditingCharacter(false);
      onToast('Personaje actualizado', 'ok');
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      onToast(message, 'error');
    }
  };

  const handleDeleteCharacter = async (id: string) => {
    const character = characters.find((entry) => entry.id === id);
    if (!character || !window.confirm(`¿Borrar el personaje "${character.name}"?`)) return;
    try {
      await deleteCharacter(id);
      setCharacters((previous) => previous.filter((entry) => entry.id !== id));
      setSelectedCharacterId(null);
      onToast('Personaje borrado', 'ok');
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      onToast(message, 'error');
    }
  };

  const saveVariants = async (variants: Character['variants']) => {
    if (!selectedCharacter) return;
    try {
      const updated = await updateCharacter(selectedCharacter.id, { variants });
      setCharacters((previous) => previous.map(
        (character) => (character.id === updated.id ? updated : character),
      ));
    } catch (error) {
      onToast(error instanceof Error ? error.message : String(error), 'error');
    }
  };

  const handleAddVariant = async () => {
    const label = variantLabel.trim();
    if (!label || !selectedCharacter) return;
    await saveVariants([
      ...selectedCharacter.variants,
      { id: '', label, prompt_add: variantPromptAdd.trim(), loras: [] },
    ]);
    setVariantLabel('');
    setVariantPromptAdd('');
    onToast('Variante agregada', 'ok');
  };

  const handleRemoveVariant = async (variantId: string) => {
    if (!selectedCharacter) return;
    await saveVariants(selectedCharacter.variants.filter((variant) => variant.id !== variantId));
    if (selectedVariantId === variantId) setSelectedVariantId('');
  };

  const handleExportCharacters = () => {
    const blob = new Blob([JSON.stringify(characters, null, 2)], {
      type: 'application/json',
    });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = 'personajes-forja.json';
    anchor.click();
    URL.revokeObjectURL(url);
    onToast(`${characters.length} personaje(s) exportado(s)`, 'ok');
  };

  const handleImportFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    try {
      const parsed: unknown = JSON.parse(await file.text());
      const list = Array.isArray(parsed)
        ? parsed
        : (parsed as { characters?: unknown } | null)?.characters;
      if (!Array.isArray(list)) {
        throw new Error('el archivo no contiene una lista de personajes');
      }
      const result = await importCharacters(list);
      setCharacters(await fetchCharacters());
      const parts = [`${result.imported.length} importado(s)`];
      if (result.skipped.length) parts.push(`${result.skipped.length} ya existían`);
      if (result.errors.length) parts.push(`${result.errors.length} con error`);
      onToast(parts.join(', '), result.errors.length ? 'error' : 'ok');
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      onToast(`Error al importar: ${message}`, 'error');
    }
  };

  return {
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
  };
}

export type CharacterController = ReturnType<typeof useCharacters>;
