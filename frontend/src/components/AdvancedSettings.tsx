import React from 'react';

export type SamplerId =
  | 'euler'
  | 'euler_ancestral'
  | 'dpmpp_2m'
  | 'dpmpp_2m_sde'
  | 'dpmpp_sde'
  | 'ddim'
  | 'uni_pc'
  | 'lcm';

export type SchedulerId = 'normal' | 'karras' | 'exponential' | 'sgm_uniform';

export const SAMPLERS: SamplerId[] = [
  'euler',
  'euler_ancestral',
  'dpmpp_2m',
  'dpmpp_2m_sde',
  'dpmpp_sde',
  'ddim',
  'uni_pc',
  'lcm',
];

export const SCHEDULERS: SchedulerId[] = ['normal', 'karras', 'exponential', 'sgm_uniform'];

export interface CfgPreset {
  id: string;
  label: string;
  value: number;
}

export const CFG_PRESETS: CfgPreset[] = [
  { id: 'creative', label: 'Creative', value: 4 },
  { id: 'balanced', label: 'Balanced', value: 7 },
  { id: 'precise', label: 'Precise', value: 10 },
];

export interface StepsPreset {
  id: string;
  label: string;
  value: number;
}

export const STEPS_PRESETS: StepsPreset[] = [
  { id: 'fast', label: 'Fast', value: 15 },
  { id: 'balanced', label: 'Balanced', value: 30 },
  { id: 'high', label: 'High', value: 45 },
];

interface Props {
  sampler: string;
  onSamplerChange: (v: string) => void;
  scheduler: string;
  onSchedulerChange: (v: string) => void;
  clipSkip: string;
  onClipSkipChange: (v: string) => void;
  // Presets de CFG/Pasos: opcionales. Cuando se omiten (p.ej. CanvasPanel,
  // que tiene sus propios sliders cfg/steps), se renderiza solo la fila
  // de sampler/scheduler/clip_skip.
  cfg?: number;
  onCfgPreset?: (v: number) => void;
  steps?: number;
  onStepsPreset?: (v: number) => void;
  // M3: flags de visibilidad por familia de arquitectura. Por defecto se
  // muestra todo (comportamiento histórico all-in-one); las familias
  // diffusion-only pasan false para ocultar lo que el motor ignora.
  showSampler?: boolean;
  showClipSkip?: boolean;
}

const AdvancedSettings: React.FC<Props> = ({
  sampler,
  onSamplerChange,
  scheduler,
  onSchedulerChange,
  clipSkip,
  onClipSkipChange,
  cfg,
  onCfgPreset,
  steps,
  onStepsPreset,
  showSampler = true,
  showClipSkip = true,
}) => {
  const showPresets = cfg != null && onCfgPreset && steps != null && onStepsPreset;
  return (
    <div className="advanced-settings">
      {showSampler && (
        <div className="row two-col">
          <label title="Algoritmo de sampling">
            Sampler
            <select value={sampler} onChange={(e) => onSamplerChange(e.target.value)}>
              <option value="">(por defecto)</option>
              {SAMPLERS.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
          <label title="Planificador de ruido">
            Scheduler
            <select value={scheduler} onChange={(e) => onSchedulerChange(e.target.value)}>
              <option value="">(por defecto)</option>
              {SCHEDULERS.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}

      {showClipSkip && (
        <label title="Cuantas capas del text encoder saltarse. 1-12">
          CLIP Skip
          <input
            type="number"
            min={1}
            max={12}
            step={1}
            value={clipSkip}
            onChange={(e) => onClipSkipChange(e.target.value)}
            placeholder="(vacío = por defecto)"
          />
        </label>
      )}

      {showPresets && (
        <>
          <div className="preset-row">
            <span className="preset-label">CFG</span>
            {CFG_PRESETS.map((p) => {
              const active = cfg === p.value;
              return (
                <button
                  key={p.id}
                  type="button"
                  className="secondary-button chip-toggle"
                  onClick={() => onCfgPreset!(p.value)}
                  style={
                    active
                      ? { backgroundColor: 'var(--cyan)', color: '#0d0d0d', borderColor: 'var(--cyan)' }
                      : undefined
                  }
                >
                  {p.label}={p.value}
                </button>
              );
            })}
          </div>

          <div className="preset-row">
            <span className="preset-label">Pasos</span>
            {STEPS_PRESETS.map((p) => {
              const active = steps === p.value;
              return (
                <button
                  key={p.id}
                  type="button"
                  className="secondary-button chip-toggle"
                  onClick={() => onStepsPreset!(p.value)}
                  style={
                    active
                      ? { backgroundColor: 'var(--cyan)', color: '#0d0d0d', borderColor: 'var(--cyan)' }
                      : undefined
                  }
                >
                  {p.label}={p.value}
                </button>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
};

export default AdvancedSettings;
