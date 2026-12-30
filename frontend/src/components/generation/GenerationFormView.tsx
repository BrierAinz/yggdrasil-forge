import type { Dispatch, FormEvent, KeyboardEvent, RefObject, SetStateAction } from 'react';
import type { GenerationPreset, Style } from '../../api';
import TagAutocomplete from '../TagAutocomplete';
import CharacterSection from './CharacterSection';
import GenerationSettingsSection, {
  type GenerationSettingsSectionProps,
} from './GenerationSettingsSection';
import ProjectContextSection from './ProjectContextSection';
import type { CharacterController } from './useCharacters';
import type { ProjectContextController } from './useProjectContext';

type Setter<T> = Dispatch<SetStateAction<T>>;

interface PresetViewModel {
  presets: GenerationPreset[];
  selectedId: string;
  setSelectedId: Setter<string>;
  showSave: boolean;
  setShowSave: Setter<boolean>;
  name: string;
  setName: Setter<string>;
  confirmDelete: boolean;
  onChange: (id: string) => void;
  onSave: () => void;
  onDelete: () => void;
}

interface StyleViewModel {
  styles: Style[];
  selectedId: string | null;
  setSelectedId: Setter<string | null>;
  selected: Style | null;
  loading: boolean;
  showSave: boolean;
  setShowSave: Setter<boolean>;
  name: string;
  setName: Setter<string>;
  onSave: () => void;
  onDelete: () => void;
}

interface PromptViewModel {
  prompt: string;
  setPrompt: Setter<string>;
  negativePrompt: string;
  setNegativePrompt: Setter<string>;
  promptRef: RefObject<HTMLTextAreaElement>;
  autoGrow: () => void;
  batchMode: boolean;
  setBatchMode: Setter<boolean>;
  priorityFront: boolean;
  setPriorityFront: Setter<boolean>;
  isCloud: boolean;
}

interface SubmitViewModel {
  isBusy: boolean;
  cloudBusy: boolean;
  isCloud: boolean;
  batchMode: boolean;
  variations: 1 | 2 | 4 | 8;
  setVariations: Setter<1 | 2 | 4 | 8>;
  disableEmptyPrompt: boolean;
  projectCloudBlocked: boolean;
  projectGateBlocked: boolean;
  error: string | null;
}

export interface GenerationFormViewProps {
  onGenerate: () => void;
  preset: PresetViewModel;
  project: ProjectContextController;
  projectCloudBlocked: boolean;
  style: StyleViewModel;
  character: CharacterController;
  prompt: PromptViewModel;
  settings: GenerationSettingsSectionProps;
  submit: SubmitViewModel;
}

export default function GenerationFormView(props: GenerationFormViewProps) {
  const { onGenerate, preset, project, projectCloudBlocked, style, character, prompt, settings, submit } = props;
  const onFormSubmit = (event: FormEvent) => {
    event.preventDefault();
    onGenerate();
  };
  const onPromptKeyDown = (event: KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && event.ctrlKey) {
      event.preventDefault();
      onGenerate();
    }
  };

  return (
    <form className="generation-form" onSubmit={onFormSubmit}>
      <h2>Nueva forja</h2>

      <label>
        Preset
        <div className="style-row">
          <select aria-label="Preset" value={preset.selectedId} onChange={(event) => preset.onChange(event.target.value)}>
            <option value="">— ninguno —</option>
            {preset.presets.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
          </select>
          <button type="button" className="icon-button" disabled={!preset.selectedId} onClick={preset.onDelete}
            aria-label={preset.confirmDelete ? 'Confirmar borrado' : 'Borrar preset'}
            title={preset.confirmDelete ? 'Confirmar borrado' : 'Borrar preset'}>
            {preset.confirmDelete ? '¿?' : '🗑'}
          </button>
        </div>
      </label>
      <div className="style-save-row">
        {!preset.showSave ? (
          <button type="button" className="secondary-button" onClick={() => preset.setShowSave(true)}>💾 Guardar preset</button>
        ) : (
          <div className="mini-form">
            <input autoFocus type="text" placeholder="Nombre del preset" value={preset.name}
              onChange={(event) => preset.setName(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') { event.preventDefault(); preset.onSave(); }
                if (event.key === 'Escape') { preset.setShowSave(false); preset.setName(''); }
              }} />
            <button type="button" className="secondary-button" onClick={preset.onSave}>Confirmar</button>
            <button type="button" className="secondary-button"
              onClick={() => { preset.setShowSave(false); preset.setName(''); }}>Cancelar</button>
          </div>
        )}
      </div>

      <ProjectContextSection project={project} cloudBlocked={projectCloudBlocked} />

      <label>
        Estilo
        <div className="style-row">
          <select value={style.selectedId ?? ''}
            onChange={(event) => style.setSelectedId(event.target.value === '' ? null : event.target.value)}
            disabled={style.loading}>
            <option value="">Sin estilo</option>
            {style.styles.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
          </select>
          {style.selected && !style.selected.builtin && (
            <button type="button" className="icon-button" aria-label="Borrar estilo"
              title="Borrar estilo" onClick={style.onDelete}>🗑</button>
          )}
        </div>
        {style.loading && <span className="hint">Cargando estilos…</span>}
      </label>

      <CharacterSection character={character} isBusy={submit.isBusy} />

      <div className="style-save-row">
        {!style.showSave ? (
          <button type="button" className="secondary-button" onClick={() => style.setShowSave(true)}>💾 Guardar estilo actual</button>
        ) : (
          <div className="mini-form">
            <input type="text" placeholder="Nombre del estilo" value={style.name}
              onChange={(event) => style.setName(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') { event.preventDefault(); style.onSave(); }
                if (event.key === 'Escape') { style.setShowSave(false); style.setName(''); }
              }} />
            <button type="button" className="secondary-button" onClick={style.onSave}>Confirmar</button>
            <button type="button" className="secondary-button"
              onClick={() => { style.setShowSave(false); style.setName(''); }}>Cancelar</button>
          </div>
        )}
      </div>

      <label>
        Prompt
        <TagAutocomplete value={prompt.prompt} onChange={prompt.setPrompt} onKeyDown={onPromptKeyDown}
          renderInput={(inputProps) => (
            <textarea {...inputProps} ref={prompt.promptRef} className="prompt-textarea" rows={4}
              onInput={prompt.autoGrow} placeholder="Describe lo que quieres crear..." required />
          )} />
        <div className="prompt-toolbar">
          <span className="prompt-char-count">{prompt.prompt.length} caracteres</span>
          {prompt.prompt !== '' && (
            <button type="button" className="icon-button prompt-clear" onClick={() => prompt.setPrompt('')}
              aria-label="Limpiar prompt" title="Limpiar prompt">✕</button>
          )}
        </div>
      </label>
      {!prompt.isCloud && (
        <label className="batch-checkbox">
          <input type="checkbox" checked={prompt.batchMode}
            onChange={(event) => prompt.setBatchMode(event.target.checked)} />
          Modo batch (una línea = un trabajo)
        </label>
      )}
      {!prompt.isCloud && (
        <label className="batch-checkbox">
          <input type="checkbox" data-testid="priority-front" checked={prompt.priorityFront}
            onChange={(event) => prompt.setPriorityFront(event.target.checked)} />
          Prioridad: al frente
        </label>
      )}
      {!prompt.isCloud && (
        <label>
          Prompt negativo
          <TagAutocomplete value={prompt.negativePrompt} onChange={prompt.setNegativePrompt}
            renderInput={(inputProps) => <input {...inputProps} type="text" placeholder="Elementos a evitar..." />} />
        </label>
      )}

      <GenerationSettingsSection {...settings} />

      <button type="submit" className={`primary-button${submit.isBusy || submit.cloudBusy ? ' is-forging' : ''}`}
        disabled={submit.isBusy || submit.disableEmptyPrompt || submit.projectCloudBlocked || submit.projectGateBlocked}
        title={submit.projectCloudBlocked
          ? 'Los proyectos creativos requieren el motor local'
          : submit.projectGateBlocked
            ? 'El proyecto no supera todavía sus compuertas'
            : submit.disableEmptyPrompt && !submit.isBusy
              ? 'Escribí un prompt para generar'
              : undefined}>
        {submit.isCloud
          ? submit.cloudBusy ? 'Generando en la nube…' : 'Generar'
          : submit.isBusy ? 'Generando…' : 'Generar'}
      </button>
      {!submit.isCloud && !submit.batchMode && (
        <label className="variations-row" title="Cantidad de variaciones a encolar (cada una con seed aleatoria)">
          <span>Variaciones</span>
          <select aria-label="Variaciones" value={submit.variations}
            onChange={(event) => submit.setVariations(Number(event.target.value) as 1 | 2 | 4 | 8)}
            disabled={submit.batchMode}>
            <option value={1}>x1</option><option value={2}>x2</option>
            <option value={4}>x4</option><option value={8}>x8</option>
          </select>
        </label>
      )}
      {submit.error && <div className="error">{submit.error}</div>}
    </form>
  );
}
