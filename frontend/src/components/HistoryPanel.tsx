import React, { useEffect, useState } from 'react';
import {
  fetchHistory,
  fetchHistoryImages,
  fetchProjects,
  imageUrl,
  submitGeneration,
  type GenerationRequest,
  type HistoryEntry,
  type CreativeProjectSummary,
} from '../api';
import CompareGrid from './CompareGrid';
import { fetchCharacters, type Character } from '../api/characters';
import { generationRequestFromHistory } from '../api/generation';

interface Props {
  onReuse: (params: GenerationRequest) => void;
  onStart: (id: string) => void;
  onToast: (msg: string, kind: 'ok' | 'error') => void;
}

const formatDate = (iso: string) =>
  new Date(iso).toLocaleString(undefined, {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });

const truncate = (text: string, max: number) =>
  text.length > max ? text.slice(0, max) + '…' : text;

const projectTrace = (params: HistoryEntry['params']) => {
  if (!params.project) return null;
  const scope = params.design_id ?? params.collection_id;
  const stage = params.project_stage === 'production' ? 'producción' : 'concepto';
  return [params.project.name, scope, stage].filter(Boolean).join(' · ');
};

interface CardProps {
  entry: HistoryEntry;
  reEjecutando: string | null;
  onReuse: (params: GenerationRequest) => void;
  onReEjecutar: (entry: HistoryEntry) => void;
  onCompare: (groupId: string) => void;
  onCopy: (text: string) => void;
}

/**
 * Resultado de agrupar el listado por `group_id` (F12d): los lotes de tamaño
 * ≥2 colapsan en una card-grupo; los de 1 y las entradas sueltas (sin
 * group_id) se renderizan como la card individual de siempre.
 * El Map preserva el orden de llegada, así que los grupos aparecen donde cayó
 * su primera entrada.
 */
type GroupedHistory = {
  items: Array<{ kind: 'single'; entry: HistoryEntry } | { kind: 'group'; groupId: string; entries: HistoryEntry[] }>;
};

const groupHistory = (entries: HistoryEntry[]): GroupedHistory => {
  const items: GroupedHistory['items'] = [];
  const byGroup = new Map<string, { kind: 'group'; groupId: string; entries: HistoryEntry[] }>();
  for (const entry of entries) {
    if (!entry.group_id) {
      items.push({ kind: 'single', entry });
      continue;
    }
    const existing = byGroup.get(entry.group_id);
    if (existing) {
      existing.entries.push(entry);
    } else {
      const group = { kind: 'group' as const, groupId: entry.group_id, entries: [entry] };
      byGroup.set(entry.group_id, group);
      items.push(group);
    }
  }
  // Los lotes de tamaño 1 no son "grupo" en la UI: caen como card individual.
  for (let i = 0; i < items.length; i++) {
    const item = items[i];
    if (item.kind === 'group' && item.entries.length === 1) {
      items[i] = { kind: 'single', entry: item.entries[0] };
    }
  }
  return { items };
};

const HistoryCard: React.FC<CardProps> = ({ entry, reEjecutando, onReuse, onReEjecutar, onCompare, onCopy }) => {
  // Si el listado ya trajo la cache de imágenes, se usa directo; si no, se pide
  // una sola vez al montar la entrada.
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
    <div className="history-card">
      <div className="history-card-body">
        {first && (
          <a
            className="history-thumb-link"
            href={imageUrl(first)}
            target="_blank"
            rel="noopener noreferrer"
            title="Abrir imagen completa"
          >
            <img className="history-thumb" src={imageUrl(first)} alt={entry.params.prompt} />
          </a>
        )}
        <div className="history-card-info">
          <div className="history-prompt" title={entry.params.prompt}>
            {truncate(entry.params.prompt, 80)}{' '}
            <button
              type="button"
              className="icon-button"
              aria-label="Copiar prompt"
              title="Copiar prompt"
              onClick={() => onCopy(entry.params.prompt)}
            >
              📋
            </button>
          </div>
          <div className="history-meta">
            <span>{entry.params.model}</span>
            <span>
              seed {entry.params.seed}{' '}
              <button
                type="button"
                className="icon-button"
                aria-label="Copiar seed"
                title="Copiar seed"
                onClick={() => onCopy(String(entry.params.seed))}
              >
                📋
              </button>
            </span>
            <span>{formatDate(entry.created_iso)}</span>
            {projectTrace(entry.params) && (
              <span className="history-project-context">{projectTrace(entry.params)}</span>
            )}
          </div>
          <div className="history-actions">
            <button
              type="button"
              className="secondary-button"
              onClick={() => onReuse(generationRequestFromHistory(entry.params))}
            >
              Reusar
            </button>
            <button
              type="button"
              className="secondary-button"
              onClick={() => onReEjecutar(entry)}
              disabled={reEjecutando !== null}
            >
              {reEjecutando === entry.prompt_id ? 'Encolando…' : 'Re-ejecutar'}
            </button>
            {entry.group_id && (
              <button
                type="button"
                className="secondary-button"
                title="Ver el lote de variaciones lado a lado"
                onClick={() => onCompare(entry.group_id!)}
              >
                Comparar lote
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

interface GroupCardProps {
  groupId: string;
  entries: HistoryEntry[];
  onReuse: (params: GenerationRequest) => void;
  onCompare: (groupId: string) => void;
}

/**
 * Card-grupo (F12d): un lote de variaciones (≥2 con el mismo group_id) se
 * muestra como UNA card: thumbnail de la primera entrada, chip "xN", prompt
 * truncado, botón "Comparar" (abre la grilla) y Reusar.
 */
const GroupCard: React.FC<GroupCardProps> = ({ groupId, entries, onReuse, onCompare }) => {
  const first = entries[0];
  const [images, setImages] = useState<string[] | null>(
    first.images && first.images.length > 0 ? first.images : null,
  );

  useEffect(() => {
    if (first.images) return;
    let cancelled = false;
    fetchHistoryImages(first.prompt_id)
      .then((res) => {
        if (!cancelled) setImages(res.images);
      })
      .catch(() => {
        /* sin thumbnail si falla */
      });
    return () => {
      cancelled = true;
    };
    // Una sola vez por grupo (usa la primera entrada como thumbnail).
  }, [first.prompt_id]);

  const thumb = images && images.length > 0 ? images[0] : null;

  return (
    <div className="history-card history-card-group">
      <div className="history-card-body">
        {thumb && (
          <a
            className="history-thumb-link"
            href={imageUrl(thumb)}
            target="_blank"
            rel="noopener noreferrer"
            title="Abrir imagen completa"
          >
            <img className="history-thumb" src={imageUrl(thumb)} alt={first.params.prompt} />
          </a>
        )}
        <div className="history-card-info">
          <div className="history-prompt" title={first.params.prompt}>
            <span className="group-chip">x{entries.length}</span>{' '}
            {truncate(first.params.prompt, 80)}
          </div>
          <div className="history-meta">
            <span>{first.params.model}</span>
            <span>{formatDate(first.created_iso)}</span>
            {projectTrace(first.params) && (
              <span className="history-project-context">{projectTrace(first.params)}</span>
            )}
          </div>
          <div className="history-actions">
            <button
              type="button"
              className="secondary-button"
              onClick={() => onReuse(generationRequestFromHistory(first.params))}
            >
              Reusar
            </button>
            <button
              type="button"
              className="secondary-button"
              title="Ver el lote de variaciones lado a lado"
              onClick={() => onCompare(groupId)}
            >
              Comparar
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

const HistoryPanel: React.FC<Props> = ({ onReuse, onStart, onToast }) => {
  const [entries, setEntries] = useState<HistoryEntry[]>([]);
  // Mientras el primer fetch no resuelve mostramos filas skeleton.
  const [loading, setLoading] = useState(true);
  const [reEjecutando, setReEjecutando] = useState<string | null>(null);
  // Lote en comparación: mientras está seteado, el panel muestra la grilla
  // comparativa en lugar del listado.
  const [compareGroupId, setCompareGroupId] = useState<string | null>(null);
  // Filtro por personaje (F-personaje): la biblioteca se carga una vez al
  // montar; '' significa "todos" (sin filtro).
  const [characters, setCharacters] = useState<Character[]>([]);
  const [filtroCharacter, setFiltroCharacter] = useState<string>('');
  const [projects, setProjects] = useState<CreativeProjectSummary[]>([]);
  const [filtroProject, setFiltroProject] = useState<string>('');

  useEffect(() => {
    let cancelled = false;
    fetchCharacters()
      .then((list) => {
        if (!cancelled) setCharacters(list);
      })
      .catch(() => {
        /* sin biblioteca no hay filtro: no es un error bloqueante */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchProjects()
      .then((list) => {
        if (!cancelled) setProjects(list);
      })
      .catch(() => {
        // Sin proyectos disponibles: el historial conserva su flujo general.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // QoL: copiar prompt/seed al portapapeles desde las tarjetas del historial.
  const handleCopy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      onToast('Copiado', 'ok');
    } catch (err: any) {
      onToast(err.message ?? 'No se pudo copiar', 'error');
    }
  };

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    fetchHistory(50, 0, filtroProject || undefined)
      .then((data) => {
        if (!cancelled) setEntries(data);
      })
      .catch((err: any) => {
        if (!cancelled) onToast(err.message ?? 'Error al cargar historial', 'error');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [filtroProject]);

  const handleReEjecutar = async (entry: HistoryEntry) => {
    if (reEjecutando) return;
    setReEjecutando(entry.prompt_id);
    try {
      const res = await submitGeneration(generationRequestFromHistory(entry.params));
      onToast('Trabajo re-encolado', 'ok');
      onStart(res.prompt_id);
    } catch (err: any) {
      onToast(err.message ?? 'Error al re-encolar', 'error');
    } finally {
      setReEjecutando(null);
    }
  };

  if (compareGroupId) {
    return (
      <div className="history-panel">
        <CompareGrid
          groupId={compareGroupId}
          onReuse={onReuse}
          onToast={onToast}
          onClose={() => setCompareGroupId(null)}
        />
      </div>
    );
  }

  // El filtro es un envoltorio sobre las entradas: se aplica ANTES de
  // groupHistory() para que los lotes solo colapsen entre matches.
  const filteredEntries =
    filtroCharacter === ''
      ? entries
      : entries.filter((entry) => entry.params.character === filtroCharacter);

  return (
    <div className="history-panel">
      <h3>Historial</h3>
      {projects.length > 0 && (
        <select
          className="character-filter"
          aria-label="Filtrar historial por proyecto"
          value={filtroProject}
          onChange={(e) => {
            setFiltroProject(e.target.value);
            if (e.target.value) setFiltroCharacter('');
          }}
        >
          <option value="">— Todos los proyectos —</option>
          {projects.map((project) => (
            <option key={project.id} value={project.id}>
              {project.name}
            </option>
          ))}
        </select>
      )}
      {characters.length > 0 && (
        <select
          className="character-filter"
          aria-label="Filtrar por personaje"
          value={filtroCharacter}
          onChange={(e) => {
            setFiltroCharacter(e.target.value);
            if (e.target.value) setFiltroProject('');
          }}
        >
          <option value="">— Todos —</option>
          {characters.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      )}
      {loading && entries.length === 0 ? (
        <div className="history-list" aria-hidden="true">
          {Array.from({ length: 4 }, (_, i) => (
            <div key={i} className="skeleton-row" />
          ))}
        </div>
      ) : entries.length === 0 ? (
        <div className="empty empty--history">
          {filtroProject
            ? 'Este proyecto todavía no tiene generaciones.'
            : 'Aún no hay generaciones'}
        </div>
      ) : filteredEntries.length === 0 ? (
        <div className="empty empty--history">
          No hay generaciones de este personaje.
        </div>
      ) : (
        <div className="history-list">
          {/* La posición entra en la key porque `prompt_id` NO es único en la
              práctica: el historial real tenía 97 entradas con el mismo id y
              React avisaba de claves duplicadas, que "puede duplicar u omitir"
              elementos. Aquellas eran basura de tests (ya purgada, y el
              conftest ahora aísla el archivo), pero la UI no debería romperse
              por un dato repetido que no controla. */}
          {groupHistory(filteredEntries).items.map((item, idx) =>
            item.kind === 'group' ? (
              <GroupCard
                key={`group-${item.groupId}`}
                groupId={item.groupId}
                entries={item.entries}
                onReuse={onReuse}
                onCompare={setCompareGroupId}
              />
            ) : (
              <HistoryCard
                key={`${item.entry.prompt_id}-${idx}`}
                entry={item.entry}
                reEjecutando={reEjecutando}
                onReuse={onReuse}
                onReEjecutar={handleReEjecutar}
                onCompare={setCompareGroupId}
                onCopy={handleCopy}
              />
            ),
          )}
        </div>
      )}
    </div>
  );
};

export default HistoryPanel;
