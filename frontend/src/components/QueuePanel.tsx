import React, { useEffect, useState } from 'react';
import {
  cancelAllJobs,
  cancelJob,
  fetchHistory,
  fetchQueue,
  submitGeneration,
  type GenerationRequest,
  type QueueState,
} from '../api';
import { generationRequestFromHistory } from '../api/generation';

interface Props {
  onToast: (msg: string, kind: 'ok' | 'error') => void;
}

const QueuePanel: React.FC<Props> = ({ onToast }) => {
  const [queue, setQueue] = useState<QueueState>({ running: [], pending: [] });
  const [loading, setLoading] = useState(true);
  const [pollError, setPollError] = useState<string | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const [clearBusy, setClearBusy] = useState(false);
  const [priorityBusyId, setPriorityBusyId] = useState<string | null>(null);

  // El sondeo de fondo NO dispara toasts. Antes cada fallo del refresh (cada
  // 3 s) mostraba "Error al consultar cola: 503" — y con ComfyUI apagado, que
  // es el estado normal hasta levantarlo, eso era un toast de error cada 3
  // segundos mientras la pestaña estuviera abierta. El fallo del poll se
  // degrada a estado inline del panel, que además se ve mejor que un toast
  // que desaparece; los toasts quedan para las acciones que inicia el usuario
  // (cancelar, priorizar), donde un error sí es respuesta a algo que hizo.
  const refresh = async () => {
    try {
      const data = await fetchQueue();
      setQueue(data);
      setPollError(null);
    } catch (err: any) {
      setPollError(err?.message ?? 'Error al consultar cola');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 3000);
    return () => clearInterval(id);
  }, []);

  const handleCancel = async (promptId: string) => {
    try {
      await cancelJob(promptId);
      onToast(`Trabajo ${promptId.slice(0, 8)} cancelado`, 'ok');
      await refresh();
    } catch (err: any) {
      onToast(err.message ?? 'Error al cancelar', 'error');
    }
  };

  // F13b: cancelación masiva. La confirmación es inline (dos pasos) para no
  // borrar toda la cola por un click accidental.
  const handleCancelAll = async () => {
    if (!confirmClear) {
      setConfirmClear(true);
      return;
    }
    setClearBusy(true);
    try {
      const res = await cancelAllJobs();
      const n = res.cancelled.length;
      const parts: string[] = [];
      if (n > 0) parts.push(`${n} pendiente${n === 1 ? '' : 's'} cancelado${n === 1 ? '' : 's'}`);
      if (res.interrupted) parts.push('interrupción solicitada para la ejecución');
      onToast(parts.length > 0 ? `Cola vaciada: ${parts.join(' + ')}` : 'La cola ya estaba vacía', 'ok');
      setConfirmClear(false);
      await refresh();
    } catch (err: any) {
      onToast(err.message ?? 'Error al cancelar la cola', 'error');
    } finally {
      setClearBusy(false);
    }
  };

  // F13b: "prioridad al frente" para un pendiente. ComfyUI no permite
  // reordenar la cola, así que se cancela el trabajo y se re-encola con
  // priority='front' reutilizando sus parámetros del historial.
  const handlePrioritize = async (promptId: string) => {
    setPriorityBusyId(promptId);
    try {
      const history = await fetchHistory(100, 0);
      const entry = history.find((e) => e.prompt_id === promptId);
      if (!entry) {
        throw new Error('Sin parámetros en el historial para re-encolar');
      }
      await cancelJob(promptId);
      const body: GenerationRequest = {
        ...generationRequestFromHistory(entry.params),
        priority: 'front',
      };
      delete (body as Partial<GenerationRequest>).group_id;
      const res = await submitGeneration(body);
      onToast(`Re-encolado al frente (${res.prompt_id.slice(0, 8)}…)`, 'ok');
      await refresh();
    } catch (err: any) {
      onToast(err.message ?? 'Error al priorizar', 'error');
    } finally {
      setPriorityBusyId(null);
    }
  };

  if (loading && queue.running.length === 0 && queue.pending.length === 0) {
    return <div className="empty empty--queue">Cargando cola…</div>;
  }

  // Estado inline del sondeo fallido: visible mientras dure, desaparece solo
  // cuando ComfyUI vuelve (el poll sigue corriendo cada 3 s).
  if (pollError && queue.running.length === 0 && queue.pending.length === 0) {
    return (
      <div className="empty empty--queue" role="status">
        No se pudo consultar la cola ({pollError}).
        <br />
        ¿Está ComfyUI levantado? (<code>forja.ps1 start</code>) — se reintenta solo.
      </div>
    );
  }

  if (queue.running.length === 0 && queue.pending.length === 0) {
    return <div className="empty empty--queue">La cola está vacía</div>;
  }

  const renderItem = (id: string, kind: 'running' | 'pending') => (
    <div key={id} className={`queue-row ${kind}`}>
      <span className="queue-id" title={id}>
        {id.slice(0, 8)}…
      </span>
      <span className={`queue-status ${kind}`}>
        {kind === 'running' ? 'En ejecución' : 'Pendiente'}
      </span>
      <span className="queue-actions">
        {kind === 'pending' && (
          <button
            type="button"
            className="icon-button prioritize-button"
            onClick={() => handlePrioritize(id)}
            disabled={priorityBusyId !== null}
            title="Prioridad: re-encolar al frente"
          >
            {priorityBusyId === id ? '…' : '↑'}
          </button>
        )}
        <button
          type="button"
          className="icon-button cancel-button"
          aria-label="Cancelar"
          onClick={() => handleCancel(id)}
          title="Cancelar"
        >
          ✕
        </button>
      </span>
    </div>
  );

  return (
    <div className="queue-panel">
      <div className="queue-header">
        <h3>Cola de trabajo</h3>
        <button
          type="button"
          className="danger-button"
          onClick={handleCancelAll}
          disabled={clearBusy}
          title={confirmClear ? 'Confirmar: cancelar TODOS los trabajos' : 'Cancelar todos los trabajos de la cola'}
        >
          {clearBusy ? 'Cancelando…' : confirmClear ? '¿Confirmar?' : 'Cancelar todo'}
        </button>
      </div>
      <div className="queue-list">
        {queue.running.map((id) => renderItem(id, 'running'))}
        {queue.pending.map((id) => renderItem(id, 'pending'))}
      </div>
    </div>
  );
};

export default QueuePanel;
