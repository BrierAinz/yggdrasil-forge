import React, { useEffect, useState } from 'react';
import {
  fetchHistoryByGroup,
  fetchHistoryImages,
  imageUrl,
  type GenerationRequest,
  type HistoryEntry,
} from '../api';
import { generationRequestFromHistory } from '../api/generation';

interface Props {
  /** Lote de variaciones a comparar (`group_id` compartido, backend F12c). */
  groupId: string;
  onReuse: (params: GenerationRequest) => void;
  onToast: (msg: string, kind: 'ok' | 'error') => void;
  onClose: () => void;
}

const formatDate = (iso: string) =>
  new Date(iso).toLocaleString(undefined, {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });

const truncate = (text: string, max: number) =>
  text.length > max ? text.slice(0, max) + '…' : text;

interface CellProps {
  entry: HistoryEntry;
  index: number;
  onReuse: (params: GenerationRequest) => void;
}

/**
 * Celda de la grilla: thumbnail de la variación + seed + acciones.
 * Misma convención que HistoryCard: si el listado ya trajo `images` se usan
 * directo; si no, se pide una sola vez al montar.
 */
const CompareCell: React.FC<CellProps> = ({ entry, index, onReuse }) => {
  const [images, setImages] = useState<string[] | null>(
    entry.images && entry.images.length > 0 ? entry.images : null,
  );

  useEffect(() => {
    if (entry.images) return;
    let cancelled = false;
    fetchHistoryImages(entry.prompt_id)
      .then((res) => {
        if (!cancelled) setImages(res.images);
      })
      .catch(() => {
        /* sin thumbnail si falla */
      });
    return () => {
      cancelled = true;
    };
    // Una sola vez por entrada (prompt_id es estable).
  }, [entry.prompt_id]);

  const first = images && images.length > 0 ? images[0] : null;

  return (
    <div className="compare-cell" data-testid={`compare-cell-${index}`}>
      {first ? (
        <a
          className="compare-thumb-link"
          href={imageUrl(first)}
          target="_blank"
          rel="noopener noreferrer"
          title="Abrir imagen completa"
        >
          <img className="compare-thumb" src={imageUrl(first)} alt={entry.params.prompt} />
        </a>
      ) : (
        <div className="compare-thumb compare-thumb-empty">sin imagen</div>
      )}
      <div className="compare-cell-meta">
        <span>#{index + 1}</span>
        <span>seed {entry.params.seed}</span>
        <span>{formatDate(entry.created_iso)}</span>
      </div>
      <button
        type="button"
        className="secondary-button"
        onClick={() => onReuse(generationRequestFromHistory(entry.params))}
      >
        Reusar
      </button>
    </div>
  );
};

/**
 * Grilla comparativa de un lote de variaciones (F12d).
 * Carga las entradas del `group_id` vía `fetchHistoryByGroup` (orden de
 * creación) y las muestra lado a lado para comparar seeds/resultados.
 */
const CompareGrid: React.FC<Props> = ({ groupId, onReuse, onToast, onClose }) => {
  const [entries, setEntries] = useState<HistoryEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchHistoryByGroup(groupId)
      .then((data) => {
        if (!cancelled) setEntries(data);
      })
      .catch((err: any) => {
        if (cancelled) return;
        const msg = err.message ?? 'Error al cargar el lote de variaciones';
        setError(msg);
        onToast(msg, 'error');
      });
    return () => {
      cancelled = true;
    };
  }, [groupId]);

  const firstPrompt = entries && entries.length > 0 ? entries[0].params.prompt : '';

  return (
    <div className="compare-panel">
      <div className="compare-header">
        <div className="compare-header-info">
          <h3>Comparando variaciones</h3>
          {entries && (
            <span className="compare-header-meta" title={firstPrompt}>
              {entries.length} {entries.length === 1 ? 'variación' : 'variaciones'}
              {firstPrompt ? ` — ${truncate(firstPrompt, 60)}` : ''}
            </span>
          )}
        </div>
        <button type="button" className="secondary-button" onClick={onClose}>
          Volver al historial
        </button>
      </div>
      {error && <div className="error">{error}</div>}
      {entries === null && !error ? (
        <div className="empty empty--queue">Cargando lote…</div>
      ) : entries !== null && entries.length === 0 ? (
        <div className="empty empty--compare">No hay variaciones en este lote</div>
      ) : (
        <div className="compare-grid">
          {(entries ?? []).map((entry, i) => (
            <CompareCell key={entry.prompt_id} entry={entry} index={i} onReuse={onReuse} />
          ))}
        </div>
      )}
    </div>
  );
};

export default CompareGrid;
