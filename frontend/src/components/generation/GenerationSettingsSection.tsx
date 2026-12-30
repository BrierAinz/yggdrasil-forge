import type { Dispatch, SetStateAction } from 'react';
import type {
  CloudSize,
  LoraSelection,
  ModelCompatibility,
  ModelFamilyGroup,
} from '../../api';
import type { ArchCapabilities, ControlSpec } from '../../api/types';
import AdvancedSettings from '../AdvancedSettings';
import ControlSection from '../ControlSection';
import LoraPicker from '../LoraPicker';
import { CLOUD_MODEL_VALUE, FAMILY_EMOJI } from './constants';

type Setter<T> = Dispatch<SetStateAction<T>>;

export interface GenerationSettingsSectionProps {
  families: ModelFamilyGroup[];
  loadingModels: boolean;
  model: string;
  setModel: Setter<string>;
  isCloud: boolean;
  compatArch: string | null;
  compatFamily: string | null;
  compat: ModelCompatibility | null;
  loadingCompat: boolean;
  caps: ArchCapabilities | null;
  diffusionOnly: boolean;
  cloudSize: CloudSize;
  setCloudSize: Setter<CloudSize>;
  selectedVae: string;
  setSelectedVae: Setter<string>;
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
  seed: string;
  setSeed: Setter<string>;
  seedLocked: boolean;
  handleRandomSeed: () => void;
  toggleSeedLocked: () => void;
  showAdvanced: boolean;
  setShowAdvanced: Setter<boolean>;
  sampler: string;
  setSampler: Setter<string>;
  scheduler: string;
  setScheduler: Setter<string>;
  clipSkip: string;
  setClipSkip: Setter<string>;
  controls: (ControlSpec | null)[];
  setControls: Setter<(ControlSpec | null)[]>;
  showControl: boolean;
  setShowControl: Setter<boolean>;
  activeControls: ControlSpec[];
  onToast: (message: string, kind: 'ok' | 'error') => void;
}

export default function GenerationSettingsSection(props: GenerationSettingsSectionProps) {
  const {
    families, loadingModels, model, setModel, isCloud, compatArch, compatFamily,
    compat, loadingCompat, caps, diffusionOnly, cloudSize, setCloudSize,
    selectedVae, setSelectedVae, selectedLoras, setSelectedLoras,
    width, setWidth, height, setHeight, steps, setSteps, cfg, setCfg,
    seed, setSeed, seedLocked, handleRandomSeed, toggleSeedLocked,
    showAdvanced, setShowAdvanced, sampler, setSampler, scheduler, setScheduler,
    clipSkip, setClipSkip, controls, setControls, showControl, setShowControl,
    activeControls, onToast,
  } = props;

  return (
    <>
      <label>
        Modelo
        <select
          value={model}
          onChange={(event) => setModel(event.target.value)}
          disabled={loadingModels || families.length === 0}
          required
          className="model-family-select"
        >
          {families.length === 0 && !loadingModels && (
            <option value="">(sin modelos registrados)</option>
          )}
          {families.map((family) => (
            <optgroup key={family.family} label={family.label}>
              {family.models.map((entry) => (
                <option key={entry.name} value={entry.name}>
                  {`${entry.name} — ${entry.quantization}, VRAM min ${entry.vram_min_gb} GB`}
                </option>
              ))}
            </optgroup>
          ))}
          <optgroup label="Cloud">
            <option value={CLOUD_MODEL_VALUE}>Seedream 5.0 (Cloud)</option>
          </optgroup>
        </select>
        {loadingModels && <span className="hint">Cargando modelos…</span>}
        {!loadingModels && !isCloud && compatArch && (
          <span className="hint">Arquitectura detectada: <strong>{compatArch}</strong></span>
        )}
      </label>

      {!isCloud && diffusionOnly && caps && (
        <>
          <p className="arch-note">
            {FAMILY_EMOJI[caps.familia ?? compatFamily ?? ''] ?? '🧬'}{' '}
            Esta familia (<strong>{caps.familia ?? compatFamily ?? 'desconocida'}</strong>) usa su propio
            pipeline optimizado. Valores recomendados pre-cargados abajo: podés
            ajustarlos y viajan como override de la spec.
            LoRAs y ControlNet todavía no están soportados para esta familia.
          </p>
          <div className="advanced-settings">
            <div className="row two-col">
              <label title="Pasos de sampling del pipeline de la familia (override de la spec)">
                Pasos
                <input
                  type="number"
                  min={1}
                  max={100}
                  step={1}
                  value={steps}
                  onChange={(event) => setSteps(Number(event.target.value))}
                />
              </label>
              <label title="Adherencia al prompt del pipeline de la familia (override de la spec)">
                CFG
                <input
                  type="number"
                  min={1}
                  max={20}
                  step={0.5}
                  value={cfg}
                  onChange={(event) => setCfg(Number(event.target.value))}
                />
              </label>
            </div>
            <div className="row two-col">
              <label title="Algoritmo de sampling (override de la spec; la familia acepta cualquier sampler de ComfyUI)">
                Sampler
                <input
                  type="text"
                  value={sampler}
                  onChange={(event) => setSampler(event.target.value)}
                  placeholder="(spec por defecto)"
                />
              </label>
              <label title="Planificador de ruido (override de la spec)">
                Scheduler
                <input
                  type="text"
                  value={scheduler}
                  onChange={(event) => setScheduler(event.target.value)}
                  placeholder="(spec por defecto)"
                />
              </label>
            </div>
          </div>
        </>
      )}

      {isCloud ? (
        <label>
          Tamaño
          <select
            value={cloudSize}
            onChange={(event) => setCloudSize(event.target.value as CloudSize)}
          >
            <option value="2k">2k</option>
            <option value="3k">3k</option>
            <option value="4k">4k</option>
          </select>
        </label>
      ) : (
        <>
          {(!caps || caps.supports_vae_override) && (
            <label>
              VAE
              <select
                value={selectedVae}
                onChange={(event) => setSelectedVae(event.target.value)}
                disabled={!compat || loadingCompat}
              >
                <option value="">VAE del checkpoint</option>
                {compat?.vaes.compatible.map((vae) => (
                  <option key={vae.name} value={vae.name}>{vae.name}</option>
                ))}
                {compat?.vaes.sin_clasificar.map((vae) => (
                  <option key={`u-${vae.name}`} value={vae.name}>⚠ {vae.name} (sin clasificar)</option>
                ))}
              </select>
              {loadingCompat && <span className="hint">Cargando compatibilidad…</span>}
            </label>
          )}

          {(!caps || caps.supports_loras) && (
            <details className="collapsible" open={selectedLoras.length > 0}>
              <summary>
                LoRAs {selectedLoras.length > 0 && <span className="chip chip-run">{selectedLoras.length}</span>}
              </summary>
              <LoraPicker
                bucket={compat?.loras ?? null}
                selected={selectedLoras}
                onChange={setSelectedLoras}
                disabled={loadingCompat}
              />
            </details>
          )}

          <div className="aspect-ratio-row">
            {[
              { label: '1:1', width: 1024, height: 1024 },
              { label: '3:4', width: 896, height: 1152 },
              { label: '4:3', width: 1152, height: 896 },
              { label: '16:9', width: 1344, height: 768 },
              { label: '9:16', width: 768, height: 1344 },
            ].map((preset) => {
              const active = width === preset.width && height === preset.height;
              return (
                <button
                  key={preset.label}
                  type="button"
                  className={`secondary-button aspect-preset${active ? ' active' : ''}`}
                  aria-pressed={active}
                  onClick={() => {
                    setWidth(preset.width);
                    setHeight(preset.height);
                  }}
                >
                  {preset.label}
                </button>
              );
            })}
          </div>

          <div className="row two-col">
            <label>
              Ancho
              <input type="range" min={512} max={2048} step={64} value={width}
                onChange={(event) => setWidth(Number(event.target.value))} />
              <span className="range-value">{width}px</span>
            </label>
            <label>
              Alto
              <input type="range" min={512} max={2048} step={64} value={height}
                onChange={(event) => setHeight(Number(event.target.value))} />
              <span className="range-value">{height}px</span>
            </label>
          </div>

          <div className="row two-col">
            <label title="Pasos de sampling. 20-35 tipico; mas pasos = mas detalle y mas lento">
              Pasos
              <input type="range" min={1} max={100} step={1} value={steps}
                onChange={(event) => setSteps(Number(event.target.value))} />
              <span className="range-value">{steps}</span>
            </label>
            <label title="Adherencia al prompt. 5-8 tipico; alto = mas literal, puede quemar">
              CFG
              <input type="range" min={1} max={20} step={0.5} value={cfg}
                onChange={(event) => setCfg(Number(event.target.value))} />
              <span className="range-value">{cfg}</span>
            </label>
          </div>

          <label className="seed-row" title="Misma seed + mismos parametros = misma imagen. Vacio = aleatoria">
            Semilla
            <input type="number" value={seed} onChange={(event) => setSeed(event.target.value)}
              placeholder="Aleatoria" min={0} />
            <button type="button" className="icon-button" onClick={handleRandomSeed}
              aria-label="Seed aleatoria" title="Seed aleatoria">🎲</button>
            <button type="button" className="icon-button" onClick={toggleSeedLocked}
              title="Fijar seed entre generaciones" aria-label="Fijar seed entre generaciones">
              {seedLocked ? '🔒' : '🔓'}
            </button>
          </label>

          <details
            className="collapsible"
            open={showAdvanced}
            onToggle={(event) => setShowAdvanced((event.target as HTMLDetailsElement).open)}
          >
            <summary>Avanzado</summary>
            <AdvancedSettings
              sampler={sampler}
              onSamplerChange={setSampler}
              scheduler={scheduler}
              onSchedulerChange={setScheduler}
              clipSkip={clipSkip}
              onClipSkipChange={setClipSkip}
              cfg={cfg}
              onCfgPreset={setCfg}
              steps={steps}
              onStepsPreset={setSteps}
              showSampler={!caps || caps.supports_sampler_override}
              showClipSkip={!caps || caps.supports_clip_skip}
            />
            {(!caps || caps.supports_controlnet) && (
              <details
                className="collapsible collapsible-nested"
                open={showControl || activeControls.length > 0}
                onToggle={(event) => setShowControl((event.target as HTMLDetailsElement).open)}
              >
                <summary>
                  Control (ControlNet) {activeControls.length > 0 && <span className="chip chip-run">{activeControls.length}</span>}
                </summary>
                <ControlSection value={controls} onChange={setControls} onToast={onToast} />
              </details>
            )}
          </details>
        </>
      )}
    </>
  );
}
