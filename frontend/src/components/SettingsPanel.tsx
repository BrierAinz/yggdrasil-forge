import React, { useEffect, useState } from 'react';
import { fetchSettings, updateSettings, type AppSettings } from '../api';

const REDUCE_MOTION_KEY = 'forja:reduceMotion';

function applyReduceMotion(value: boolean): void {
  try {
    document.documentElement.toggleAttribute('data-reduce-motion', value);
  } catch {
    /* entorno sin DOM: ignorar */
  }
}

const VRAM_OPTIONS: { value: string; label: string }[] = [
  { value: '4gb', label: '4 GB — SD 1.5 cuantizado' },
  { value: '8gb', label: '8 GB — SDXL' },
  { value: '12gb', label: '12 GB — SDXL/FLUX cuantizado' },
  { value: '24gb', label: '24 GB — FLUX completo' },
];

interface SettingsPanelProps {
  onToast?: (msg: string, kind: 'ok' | 'error') => void;
}

const SettingsPanel: React.FC<SettingsPanelProps> = ({ onToast }) => {
  const [comfyUrl, setComfyUrl] = useState('');
  const [outputDir, setOutputDir] = useState('');
  const [vramTier, setVramTier] = useState('4gb');
  const [reduceMotion, setReduceMotion] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  // Al montar: leer la preferencia persistida y aplicarla al <html>.
  useEffect(() => {
    let stored = false;
    try {
      stored = localStorage.getItem(REDUCE_MOTION_KEY) === '1';
    } catch {
      /* localStorage no disponible: default false */
    }
    setReduceMotion(stored);
    applyReduceMotion(stored);
  }, []);

  const handleReduceMotionChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const value = e.target.checked;
    setReduceMotion(value);
    try {
      localStorage.setItem(REDUCE_MOTION_KEY, value ? '1' : '0');
    } catch {
      /* localStorage no disponible: solo aplicar en memoria */
    }
    applyReduceMotion(value);
  };

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    fetchSettings()
      .then((settings) => {
        if (cancelled) return;
        setComfyUrl(settings.comfyui_url ?? '');
        setOutputDir(settings.output_dir ?? '');
        setVramTier(settings.vram_tier ?? '4gb');
      })
      .catch((err) => {
        if (cancelled) return;
        onToast?.(err.message ?? 'Error al cargar ajustes', 'error');
      })
      .finally(() => setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [onToast]);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    const payload: Partial<AppSettings> = {
      comfyui_url: comfyUrl.trim() || null,
      output_dir: outputDir.trim() || null,
      vram_tier: vramTier,
    };
    setSaving(true);
    try {
      const result = await updateSettings(payload);
      setComfyUrl(result.comfyui_url ?? '');
      setOutputDir(result.output_dir ?? '');
      setVramTier(result.vram_tier ?? '4gb');
      onToast?.('Ajustes guardados', 'ok');
    } catch (err: any) {
      onToast?.(err.message ?? 'Error al guardar ajustes', 'error');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="settings-panel">
      <h2>Ajustes</h2>
      {loading ? (
        <p className="loading">Cargando ajustes…</p>
      ) : (
        <form onSubmit={handleSave} className="settings-form">
          <label className="field">
            <span>URL de ComfyUI</span>
            <input
              type="url"
              value={comfyUrl}
              onChange={(e) => setComfyUrl(e.target.value)}
              placeholder="http://127.0.0.1:8188 (default)"
              disabled={saving}
            />
            <small>Dejar en blanco para usar el servidor integrado por defecto.</small>
          </label>

          <label className="field">
            <span>Directorio de salida</span>
            <input
              type="text"
              value={outputDir}
              onChange={(e) => setOutputDir(e.target.value)}
              placeholder="default: data/comfyui_output"
              disabled={saving}
            />
            <small>Dejar en blanco para usar el directorio por defecto.</small>
          </label>

          <label className="field">
            <span>Tier de VRAM</span>
            <select
              value={vramTier}
              onChange={(e) => setVramTier(e.target.value)}
              disabled={saving}
            >
              {VRAM_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>

          <label className="field field--checkbox" htmlFor="reduce-motion-toggle">
            <span>Reducir animaciones</span>
            <input
              id="reduce-motion-toggle"
              type="checkbox"
              checked={reduceMotion}
              onChange={handleReduceMotionChange}
              disabled={saving}
            />
            <small>
              Desactiva las animaciones y transiciones de la interfaz. Se aplica al
              instante y se recuerda en este navegador.
            </small>
          </label>

          <button type="submit" className="primary-button" disabled={saving}>
            {saving ? 'Guardando…' : 'Guardar'}
          </button>
        </form>
      )}
    </div>
  );
};

export default SettingsPanel;
