import { useEffect, useRef, useState } from 'react';
import { openProgressSocket, type ProgressEvent } from '../api';

interface Props {
  promptId: string | null;
  onDone: () => void;
}

const ProgressPanel: React.FC<Props> = ({ promptId, onDone }) => {
  const [event, setEvent] = useState<ProgressEvent | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    if (!promptId) {
      setEvent(null);
      setPreview(null);
      return;
    }

    setEvent({ type: 'queued', message: 'Esperando en cola…' });

    const ws = openProgressSocket(promptId, (ev) => {
      if (ev.type === 'preview') {
        setPreview(ev.value as string);
        return;
      }
      setEvent(ev);
      if (ev.type === 'executed') {
        ws.close();
        onDone();
      }
      if (ev.type === 'error') {
        ws.close();
        onDone();
      }
    });

    wsRef.current = ws;

    return () => {
      ws.close();
      wsRef.current = null;
    };
  }, [promptId, onDone]);

  if (!event) return null;

  const progress =
    event.type === 'progress' && typeof event.value === 'number' && event.max !== undefined
      ? { value: event.value, max: event.max }
      : null;

  return (
    <div className="progress-panel">
      <h3>Progreso</h3>
      <div className={`status ${event.type}`}>
        {event.type === 'queued' && '⏳ En cola'}
        {event.type === 'executing' && '⚙️ Ejecutando'}
        {event.type === 'progress' && '🔄 Progresando'}
        {event.type === 'executed' && '✅ Completado'}
        {event.type === 'error' && '❌ Error'}
      </div>
      {event.node && <div className="node">Nodo: {event.node}</div>}
      {progress && (
        <>
          <progress value={progress.value} max={progress.max} />
          <div className="progress-text">
            {Math.round((progress.value / progress.max) * 100)}% ({progress.value}/{progress.max})
          </div>
        </>
      )}
      {preview && (
        <img className="live-preview" src={preview} alt="Preview en vivo" />
      )}
      {event.message && <div className="message">{event.message}</div>}
    </div>
  );
};

export default ProgressPanel;
