import { useCallback, useEffect, useMemo, useState } from 'react';

import {
  type SecurityAuditEvent,
  type SecurityStatus,
  connectSecuritySession,
  disconnectSecuritySession,
  fetchSecurityAudit,
  fetchSecurityStatus,
  securitySessionConnected,
} from '../api';

interface SecurityCenterProps {
  onToast?: (message: string, kind: 'ok' | 'error') => void;
}

const bytes = (value: number) => `${(value / (1024 * 1024)).toFixed(value < 10 * 1024 * 1024 ? 1 : 0)} MiB`;
const date = (value: string | null) => value
  ? new Intl.DateTimeFormat('es-MX', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))
  : 'Sin eventos';

const SecurityCenter: React.FC<SecurityCenterProps> = ({ onToast }) => {
  const [status, setStatus] = useState<SecurityStatus | null>(null);
  const [events, setEvents] = useState<SecurityAuditEvent[]>([]);
  const [filter, setFilter] = useState('');
  const [token, setToken] = useState('');
  const [connected, setConnected] = useState(securitySessionConnected);
  const [loading, setLoading] = useState(true);
  const [auditError, setAuditError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const nextStatus = await fetchSecurityStatus();
      setStatus(nextStatus);
      try {
        setEvents(await fetchSecurityAudit());
        setAuditError(null);
      } catch (reason) {
        setAuditError(reason instanceof Error ? reason.message : 'Registro no disponible');
      }
    } catch (reason) {
      onToast?.(reason instanceof Error ? reason.message : 'No se pudo comprobar seguridad', 'error');
    } finally {
      setLoading(false);
    }
  }, [onToast]);

  useEffect(() => { void refresh(); }, [refresh]);

  const filteredEvents = useMemo(() => {
    const term = filter.trim().toLowerCase();
    if (!term) return events;
    return events.filter((event) => `${event.action} ${event.target} ${event.actor} ${event.outcome}`.toLowerCase().includes(term));
  }, [events, filter]);

  const connect = () => {
    if (!token.trim()) return;
    connectSecuritySession(token);
    setToken('');
    setConnected(true);
    onToast?.('Token activo sólo durante esta sesión', 'ok');
    void refresh();
  };

  const disconnect = () => {
    disconnectSecuritySession();
    setConnected(false);
    setEvents([]);
    onToast?.('Token retirado de la sesión', 'ok');
    void refresh();
  };

  const copyEnvironment = async () => {
    if (!status) return;
    const value = [
      'FORJA_SECURITY_MODE=lan',
      `FORJA_ALLOWED_ORIGINS=${status.allowed_origins.join(',')}`,
      `FORJA_ALLOWED_HOSTS=${status.allowed_hosts.join(',')}`,
      `FORJA_MAX_JSON_BYTES=${status.max_json_bytes}`,
      `FORJA_MAX_UPLOAD_BYTES=${status.max_upload_bytes}`,
      'FORJA_AGENT_TOKEN=<crear-fuera-del-repositorio>',
    ].join('\n');
    try {
      await navigator.clipboard.writeText(value);
      onToast?.('Plantilla LAN copiada', 'ok');
    } catch {
      onToast?.('No se pudo copiar la plantilla', 'error');
    }
  };

  const posture = !status?.valid ? 'warning' : status.lan_ready ? 'lan' : 'local';

  return (
    <section className={`security-center security-center--${posture}`}>
      <div className="security-aurora" aria-hidden="true" />
      <header className="security-hero">
        <div className="security-sigil" aria-hidden="true"><span>ᛉ</span></div>
        <div>
          <span className="security-eyebrow">ACCESO Y PERMISOS</span>
          <h3>Centro de Seguridad</h3>
          <p>Consulta quién puede hacer cambios, los límites de carga y la actividad reciente.</p>
        </div>
        <div className="security-posture">
          <span>{status?.lan_ready ? 'LAN AUTENTICADA' : status?.mode === 'local' ? 'SOLO ESTE EQUIPO' : 'ATENCIÓN'}</span>
          <strong>{status?.valid ? 'Protección activa' : 'Configuración incompleta'}</strong>
          <small>{status?.token_configured ? 'Token configurado' : 'Sin token de servidor'}</small>
        </div>
      </header>

      {loading && !status ? <div className="security-loading" role="status">Comprobando el acceso…</div> : status && (
        <>
          <div className="security-metrics">
            <article><span>Modo</span><strong>{status.mode.toUpperCase()}</strong><small title={status.mutation_auth_required ? 'Bearer' : 'Loopback'}>{status.mutation_auth_required ? 'Bearer obligatorio' : 'Cambios solo desde este equipo'}</small></article>
            <article><span>Actividad</span><strong>{status.audit.events}</strong><small>{status.audit.denied} solicitudes denegadas</small></article>
            <article><span>JSON</span><strong>{bytes(status.max_json_bytes)}</strong><small>Límite por solicitud</small></article>
            <article><span>Archivos</span><strong>{bytes(status.max_upload_bytes)}</strong><small title="multipart">Límite por carga</small></article>
          </div>

          {status.recommendations.length > 0 && (
            <div className="security-recommendations">
              <div><span className="security-eyebrow">ACCESO</span><strong>{status.recommendations[0]}</strong></div>
              <button type="button" className="secondary-button" onClick={() => void copyEnvironment()}>Copiar plantilla LAN</button>
            </div>
          )}

          <div className="security-grid">
            <section className="security-card security-access">
              <div className="security-card-heading"><div><span className="security-eyebrow">ACCESO</span><h4>Sesión autenticada</h4></div><span className={`security-state ${connected ? 'ok' : ''}`}>{connected ? 'CONECTADA' : 'LOCAL'}</span></div>
              <p>El token nunca se guarda en settings ni localStorage: vive sólo en esta pestaña y desaparece al cerrarla.</p>
              <label>Token LAN<input type="password" value={token} onChange={(event) => setToken(event.target.value)} placeholder="Pegar sin exponer" autoComplete="off" /></label>
              <div className="security-actions">
                <button type="button" className="primary-button" disabled={!token.trim()} onClick={connect}>Usar durante esta sesión</button>
                {connected && <button type="button" className="secondary-button" onClick={disconnect}>Desconectar</button>}
              </div>
              <dl className="security-allowlists">
                <div><dt>Origins</dt><dd>{status.allowed_origins.join(' · ') || 'Ninguno'}</dd></div>
                <div><dt>Hosts</dt><dd>{status.allowed_hosts.join(' · ') || 'Ninguno'}</dd></div>
              </dl>
            </section>

            <section className="security-card security-journal">
              <div className="security-card-heading">
                <div><span className="security-eyebrow">TRAZABILIDAD</span><h4>Registro de cambios</h4></div>
                <button type="button" className="icon-action" onClick={() => void refresh()} aria-label="Actualizar auditoría" title="Actualizar">↻</button>
              </div>
              <label className="security-filter"><span className="sr-only">Filtrar auditoría</span><input value={filter} onChange={(event) => setFilter(event.target.value)} placeholder="Filtrar por ruta, actor o resultado…" /></label>
              {auditError ? <div className="security-audit-empty"><strong>Registro protegido</strong><span>{auditError}</span></div> : filteredEvents.length === 0 ? <div className="security-audit-empty">Aún no hay cambios para mostrar.</div> : (
                <ol className="security-events">
                  {filteredEvents.slice(0, 40).map((event) => (
                    <li key={event.event_id} className={`security-event security-event--${event.outcome}`}>
                      <span className="security-event-mark" aria-hidden="true" />
                      <div><strong>{event.action} {event.target}</strong><small>{event.actor} · {date(event.created_iso)}</small></div>
                      <span>{event.outcome === 'succeeded' ? 'OK' : event.outcome === 'denied' ? 'DENEGADO' : 'FALLO'}</span>
                    </li>
                  ))}
                </ol>
              )}
              <footer>Último evento: {date(status.audit.latest_event_iso)}</footer>
            </section>
          </div>
        </>
      )}
    </section>
  );
};

export default SecurityCenter;
