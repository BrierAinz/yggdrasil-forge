import React, { useEffect, useState } from 'react';
import {
  type HFModel,
  type DownloadInfo,
  type ModelKind,
  searchModels,
  startDownload,
  fetchDownloads,
} from '../api';

interface ModelManagerProps {
  onToast: (msg: string, kind: 'ok' | 'error') => void;
}

const kindOptions: { value: ModelKind; label: string }[] = [
  { value: 'checkpoint', label: 'Checkpoint' },
  { value: 'lora', label: 'LoRA' },
  { value: 'vae', label: 'VAE' },
  { value: 'controlnet', label: 'ControlNet' },
];

const SUGGESTED_VAES: { label: string; url: string; filename: string }[] = [
  {
    label: 'SDXL VAE oficial (sirve para SDXL/Illustrious/Pony)',
    url: 'https://huggingface.co/stabilityai/sdxl-vae/resolve/main/sdxl_vae.safetensors',
    filename: 'sdxl_vae.safetensors',
  },
  {
    label: 'VAE ft-MSE (Stable Diffusion 1.5)',
    url: 'https://huggingface.co/stabilityai/sd-vae-ft-mse-original/resolve/main/vae-ft-mse-840000-ema-pruned.safetensors',
    filename: 'vae-ft-mse-840000.safetensors',
  },
];

// ControlNets SDXL recomendados: canny preprocesa en el motor; depth/openpose
// requieren subir el mapa ya preprocesado (multi-señal F12, preprocess vacío).
const SUGGESTED_CONTROLNETS: { label: string; url: string; filename: string }[] = [
  {
    label: 'ControlNet Depth SDXL (mapa de profundidad)',
    url: 'https://huggingface.co/diffusers/controlnet-depth-sdxl-1.0/resolve/main/diffusion_pytorch_model.fp16.safetensors',
    filename: 'controlnet-depth-sdxl.safetensors',
  },
  {
    label: 'ControlNet OpenPose SDXL (pose)',
    url: 'https://huggingface.co/thibaud/controlnet-openpose-sdxl-1.0/resolve/main/OpenPoseXL2.safetensors',
    filename: 'controlnet-openpose-sdxl.safetensors',
  },
];

const formatBytes = (n: number) => {
  if (!n) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.floor(Math.log2(n) / 10);
  const unit = units[Math.min(i, units.length - 1)];
  return `${(n / 1024 ** Math.min(i, units.length - 1)).toFixed(1)} ${unit}`;
};

const ModelManager: React.FC<ModelManagerProps> = ({ onToast }) => {
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<HFModel[]>([]);
  const [searching, setSearching] = useState(false);
  const [url, setUrl] = useState('');
  const [kind, setKind] = useState<ModelKind>('checkpoint');
  const [filename, setFilename] = useState('');
  const [downloads, setDownloads] = useState<DownloadInfo[]>([]);

  const handleSearch = async () => {
    setSearching(true);
    try {
      const models = await searchModels(query);
      setResults(models);
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Error de búsqueda', 'error');
    } finally {
      setSearching(false);
    }
  };

  const handleUse = (id: string) => {
    setUrl(`https://huggingface.co/${id}/resolve/main/`);
  };

  const handleDownload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!url.trim()) return;
    try {
      await startDownload(url.trim(), kind, filename.trim() || undefined);
      onToast('Descarga iniciada', 'ok');
      setUrl('');
      setFilename('');
      const list = await fetchDownloads();
      setDownloads(list);
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Error al iniciar descarga', 'error');
    }
  };

  useEffect(() => {
    fetchDownloads().then(setDownloads).catch(() => {});
    const id = setInterval(() => {
      fetchDownloads().then(setDownloads).catch(() => {});
    }, 2000);
    return () => clearInterval(id);
  }, []);

  return (
    <div className="model-manager">
      <section className="model-section">
        <h3>Buscar en Hugging Face</h3>
        <div className="search-row">
          <input
            type="text"
            placeholder="stabilityai/stable-diffusion-xl-base-1.0"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && handleSearch()}
          />
          <button className="primary-button" onClick={handleSearch} disabled={searching}>
            {searching ? 'Buscando...' : 'Buscar'}
          </button>
        </div>

        {results.length > 0 && (
          <div className="search-results">
            {results.map((m) => (
              <div key={m.id} className="model-row">
                <div className="model-info">
                  <div className="model-id">{m.id}</div>
                  <div className="model-meta">
                    <span title="Descargas">⬇ {m.downloads.toLocaleString()}</span>
                    <span title="Likes">♥ {m.likes.toLocaleString()}</span>
                    <span className="model-tags">{m.tags.slice(0, 5).join(' · ')}</span>
                  </div>
                </div>
                <button className="secondary-button" onClick={() => handleUse(m.id)}>
                  Usar
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="model-section">
        <h3>Descargar</h3>
        <div className="suggested-vaes">
          <span className="suggested-label">VAEs recomendados:</span>
          {SUGGESTED_VAES.map((v) => (
            <button
              key={v.filename}
              type="button"
              className="secondary-button"
              title={v.url}
              onClick={() => {
                setUrl(v.url);
                setKind('vae');
                setFilename(v.filename);
              }}
            >
              {v.label}
            </button>
          ))}
        </div>
        <div className="suggested-vaes">
          <span className="suggested-label">ControlNets recomendados:</span>
          {SUGGESTED_CONTROLNETS.map((c) => (
            <button
              key={c.filename}
              type="button"
              className="secondary-button"
              title={c.url}
              onClick={() => {
                setUrl(c.url);
                setKind('controlnet');
                setFilename(c.filename);
              }}
            >
              {c.label}
            </button>
          ))}
        </div>
        <form onSubmit={handleDownload} className="download-form">
          <label>
            URL completa
            <input
              type="text"
              placeholder="https://huggingface.co/.../resolve/main/modelo.safetensors"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              required
            />
          </label>
          <label>
            Tipo
            <select value={kind} onChange={(e) => setKind(e.target.value as ModelKind)}>
              {kindOptions.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Nombre de archivo (opcional)
            <input
              type="text"
              placeholder="modelo.safetensors"
              value={filename}
              onChange={(e) => setFilename(e.target.value)}
            />
          </label>
          <button className="primary-button" type="submit" disabled={!url.trim()}>
            Descargar
          </button>
        </form>
      </section>

      {downloads.length > 0 && (
        <section className="model-section">
          <h3>Descargas</h3>
          <div className="download-list">
            {downloads.map((d) => (
              <div key={d.download_id} className="download-row">
                <div className="download-header">
                  <span className="download-name" title={d.filename}>
                    {d.filename}
                  </span>
                  <span className={`chip chip-${d.status === 'completed' ? 'ok' : d.status === 'error' ? 'err' : 'run'}`}>
                    {d.status}
                  </span>
                </div>
                {d.status === 'downloading' && d.total_bytes !== null && d.total_bytes > 0 && (
                  <progress value={d.downloaded_bytes} max={d.total_bytes} />
                )}
                {d.status === 'downloading' && (d.total_bytes === null || d.total_bytes === 0) && (
                  <progress />
                )}
                <div className="download-sizes">
                  {d.total_bytes !== null && d.total_bytes > 0 && (
                    <span>
                      {formatBytes(d.downloaded_bytes)} / {formatBytes(d.total_bytes)} · {' '}
                      {Math.round((d.downloaded_bytes / d.total_bytes) * 100)}%
                    </span>
                  )}
                  {d.total_bytes === null && d.status === 'downloading' && (
                    <span>{formatBytes(d.downloaded_bytes)} descargados</span>
                  )}
                </div>
                {d.error && <div className="error">{d.error}</div>}
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
};

export default ModelManager;
