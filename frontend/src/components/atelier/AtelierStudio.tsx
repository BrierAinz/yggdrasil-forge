import { useCallback, useEffect, useMemo, useState } from 'react';

import {
  type AtelierDesignSummary,
  type AtelierStudioBatch,
  type AtelierStudioSelectionResult,
  type PipelineRun,
  createAtelierStudioBatch,
  fetchAtelierStudioBatch,
  fetchAtelierStudioBatches,
  selectAtelierStudioCandidate,
} from '../../api';

interface AtelierStudioProps {
  onCancel: () => void;
  onSelected: (design: AtelierDesignSummary, run: PipelineRun) => void;
}

const ACTIVE = new Set(['queued', 'running', 'retrying']);

const errorText = (error: Record<string, unknown> | null): string | null => {
  if (!error) return null;
  const message = error.message;
  return typeof message === 'string' ? message : JSON.stringify(error);
};

const AtelierStudio: React.FC<AtelierStudioProps> = ({ onCancel, onSelected }) => {
  const [brief, setBrief] = useState('');
  const [count, setCount] = useState(5);
  const [product, setProduct] = useState('black t-shirt');
  const [projectId, setProjectId] = useState('brier-playeras');
  const [projectName, setProjectName] = useState('Brier Playeras');
  const [collectionId, setCollectionId] = useState('conceptos');
  const [collectionName, setCollectionName] = useState('Conceptos');
  const [batches, setBatches] = useState<AtelierStudioBatch[]>([]);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [selecting, setSelecting] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const activeBatch = useMemo(
    () => batches.find((batch) => batch.run_id === activeRunId) ?? null,
    [activeRunId, batches],
  );

  const mergeBatch = useCallback((batch: AtelierStudioBatch) => {
    setBatches((current) => [batch, ...current.filter((item) => item.run_id !== batch.run_id)]);
  }, []);

  useEffect(() => {
    let alive = true;
    void fetchAtelierStudioBatches()
      .then((items) => {
        if (!alive) return;
        setBatches(items);
        setActiveRunId((current) => current ?? items[0]?.run_id ?? null);
        setError(null);
      })
      .catch((reason) => {
        if (alive) setError(reason instanceof Error ? reason.message : 'No se pudo abrir el estudio.');
      })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    if (!activeBatch || !ACTIVE.has(activeBatch.status)) return;
    const refresh = () => {
      void fetchAtelierStudioBatch(activeBatch.run_id)
        .then((batch) => {
          mergeBatch(batch);
          setError(null);
        })
        .catch((reason) => setError(
          reason instanceof Error ? reason.message : 'No se pudo actualizar el lote.',
        ));
    };
    const timer = window.setInterval(refresh, 2500);
    return () => window.clearInterval(timer);
  }, [activeBatch, mergeBatch]);

  const handleCreate = async (event: React.FormEvent) => {
    event.preventDefault();
    setCreating(true);
    setError(null);
    try {
      const created = await createAtelierStudioBatch({
        brief: brief.trim(),
        count,
        product,
        project_id: projectId,
        project_name: projectName,
        collection_id: collectionId,
        collection_name: collectionName,
      });
      const batch = await fetchAtelierStudioBatch(created.run_id);
      mergeBatch(batch);
      setActiveRunId(created.run_id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No se pudo crear el lote.');
    } finally {
      setCreating(false);
    }
  };

  const handleSelect = async (index: number) => {
    if (!activeBatch) return;
    setSelecting(index);
    setError(null);
    try {
      const result: AtelierStudioSelectionResult = await selectAtelierStudioCandidate(
        activeBatch.run_id,
        index,
      );
      onSelected(result.design, result.run);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No se pudo preparar el diseño.');
    } finally {
      setSelecting(null);
    }
  };

  if (loading) return <div className="atelier-empty">Abriendo la mesa de diseño…</div>;

  return (
    <div className="atelier-studio">
      <header className="atelier-studio-header">
        <div>
          <span className="atelier-eyebrow">FORJA STUDIO / DOS ACCIONES</span>
          <h2>De una idea a revisión</h2>
          <p>Forja genera, limpia y valida técnicamente. Tú eliges una pieza para revisarla.</p>
        </div>
        <button type="button" className="secondary-button" onClick={onCancel}>Volver al Taller</button>
      </header>

      {error && (
        <div className="atelier-notice atelier-notice--error" role="alert">
          <strong>La automatización se detuvo.</strong>
          <span>{error}</span>
          <small>El lote persiste: puedes volver o actualizar sin perder candidatos terminados.</small>
        </div>
      )}

      {!activeBatch ? (
        <form className="atelier-studio-brief" onSubmit={handleCreate}>
          <div className="atelier-studio-step"><span>01</span><strong>Describe la idea</strong></div>
          <label className="atelier-studio-prompt">
            Brief creativo
            <textarea
              required
              minLength={3}
              maxLength={4000}
              value={brief}
              onChange={(event) => setBrief(event.target.value)}
              placeholder="Ej. un lobo de escarcha original, agresivo y elegante, para streetwear oscuro"
            />
            <small>Describe tema, energía, composición y lo que debe evitarse. No necesitas escribir prompts técnicos.</small>
          </label>
          <div className="atelier-studio-quick-settings">
            <label>Candidatos<select value={count} onChange={(event) => setCount(Number(event.target.value))}><option value={3}>3</option><option value={4}>4</option><option value={5}>5</option><option value={6}>6</option><option value={10}>10</option></select></label>
            <label>Producto<input value={product} onChange={(event) => setProduct(event.target.value)} /></label>
          </div>
          <details className="atelier-studio-advanced">
            <summary>Destino y colección</summary>
            <div>
              <label>Proyecto ID<input required pattern="[A-Za-z0-9][A-Za-z0-9_-]{0,63}" value={projectId} onChange={(event) => setProjectId(event.target.value)} /></label>
              <label>Proyecto<input required value={projectName} onChange={(event) => setProjectName(event.target.value)} /></label>
              <label>Colección ID<input required pattern="[A-Za-z0-9][A-Za-z0-9_-]{0,63}" value={collectionId} onChange={(event) => setCollectionId(event.target.value)} /></label>
              <label>Colección<input required value={collectionName} onChange={(event) => setCollectionName(event.target.value)} /></label>
            </div>
          </details>
          <div className="atelier-studio-action">
            <div><strong>Acción 1</strong><span>Generar, aislar fondo, normalizar impresión y construir tablero.</span></div>
            <button type="submit" className="primary-button" disabled={creating || brief.trim().length < 3}>{creating ? 'Encendiendo la Forja…' : 'Crear diseños'}</button>
          </div>
        </form>
      ) : (
        <div className="atelier-studio-results">
          <div className="atelier-studio-progress">
            <div>
              <span className="atelier-eyebrow">LOTE {activeBatch.run_id.slice(0, 8)}</span>
              <h3>{activeBatch.brief}</h3>
              <p>{activeBatch.completed} de {activeBatch.requested} candidatos listos · {activeBatch.failed} descartados · estado {activeBatch.status}</p>
            </div>
            <div className="atelier-studio-progress-actions">
              <progress max={activeBatch.requested || 1} value={activeBatch.completed} />
              <button type="button" className="secondary-button" onClick={() => setActiveRunId(null)}>Nueva idea</button>
            </div>
          </div>

          {errorText(activeBatch.error) && (
            <div className="atelier-notice atelier-notice--warning">
              <strong>El lote terminó con una incidencia.</strong><span>{errorText(activeBatch.error)}</span>
              <small>Los candidatos visibles superaron QA técnica y pueden seleccionarse.</small>
            </div>
          )}

          {!errorText(activeBatch.error) && activeBatch.failed > 0 && activeBatch.candidates.length > 0 && (
            <div className="atelier-notice atelier-notice--warning">
              <strong>La QA descartó {activeBatch.failed} candidato(s).</strong>
              <span>Las piezas visibles sí superaron la validación y pueden elegirse.</span>
            </div>
          )}

          {activeBatch.candidates.length === 0 ? (
            <div className="atelier-empty atelier-studio-waiting">
              {ACTIVE.has(activeBatch.status) ? (
                <>
                  <span className="atelier-studio-pulse" aria-hidden="true" />
                  <strong>Forjando candidatos</strong>
                  <p>Puedes salir de esta vista. El trabajo continúa y aparecerá aquí al volver.</p>
                </>
              ) : (
                <>
                  <strong>Sin candidatos con QA técnica</strong>
                  <p>La QA detuvo las propuestas de este lote. Inicia una nueva idea con un sujeto más concreto.</p>
                </>
              )}
            </div>
          ) : (
            <div className="atelier-studio-grid">
              {activeBatch.candidates.map((candidate) => (
                <article className="atelier-studio-candidate" key={candidate.index}>
                  <div className="atelier-studio-candidate-image">
                    {candidate.technical_url
                      ? <img src={candidate.technical_url} alt={`Candidato ${candidate.index}: ${candidate.direction}`} />
                      : <span>Vista previa pendiente</span>}
                    <span className="atelier-studio-index">{String(candidate.index).padStart(2, '0')}</span>
                  </div>
                  <div className="atelier-studio-candidate-copy">
                    <strong>{candidate.direction}</strong>
                    <small>{candidate.model || 'Modelo automático'} · seed {candidate.seed ?? 'auto'} · {candidate.attempts} intento(s)</small>
                  </div>
                  {candidate.selection ? (
                    <div className="atelier-studio-selected"><span>SELECCIONADO</span><strong>{candidate.selection.design_id}</strong><small>apparel-v1 · {candidate.selection.status}</small></div>
                  ) : (
                    <button type="button" className="primary-button" disabled={selecting !== null} onClick={() => void handleSelect(candidate.index)}>{selecting === candidate.index ? 'Seleccionando…' : 'Seleccionar para revisión'}</button>
                  )}
                </article>
              ))}
            </div>
          )}

          {activeBatch.review_board_url && <a className="secondary-button atelier-studio-board" href={activeBatch.review_board_url} target="_blank" rel="noreferrer">Abrir tablero comparativo</a>}
          <div className="atelier-studio-action atelier-studio-action--next">
            <div><strong>Acción 2</strong><span>Seleccionar fija el SHA-256 e inicia apparel-v1 bloqueado por revisión humana.</span></div>
            <small>Seleccionar no aprueba dirección, arte, técnica, derechos, proveedor ni muestra física.</small>
          </div>
        </div>
      )}

      {batches.length > 0 && !activeBatch && (
        <nav className="atelier-studio-recent" aria-label="Lotes recientes">
          <span>Recientes</span>
          {batches.slice(0, 6).map((batch) => <button type="button" key={batch.run_id} onClick={() => setActiveRunId(batch.run_id)}>{batch.brief.slice(0, 46)} <small>{batch.completed}/{batch.requested}</small></button>)}
        </nav>
      )}
    </div>
  );
};

export default AtelierStudio;
