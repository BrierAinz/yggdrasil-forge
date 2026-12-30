import React, { useCallback, useEffect, useMemo, useState } from 'react';

import {
  fetchCapabilities,
  fetchDiagnosticsMetrics,
  fetchPipelineEvents,
  fetchPipelineRuns,
  fetchReadiness,
  safeRetryPipelineRun,
  supportBundleUrl,
  type CapabilityProbe,
  type DiagnosticsMetrics,
  type PipelineEvent,
  type PipelineRun,
  type ReadinessProbe,
} from '../api';

interface Props {
  onToast: (msg: string, kind: 'ok' | 'error') => void;
}

const formatBytes = (value: number): string => {
  if (value < 1024) return `${value} B`;
  const units = ['KiB', 'MiB', 'GiB', 'TiB'];
  let size = value / 1024;
  let unit = units[0];
  for (let index = 1; index < units.length && size >= 1024; index += 1) {
    size /= 1024;
    unit = units[index];
  }
  return `${size.toFixed(size >= 10 ? 1 : 2)} ${unit}`;
};

const formatDuration = (value: number | null): string => (
  value === null ? 'Sin muestras' : `${value.toFixed(value >= 10 ? 1 : 2)} s`
);

const statusLabel = (status: string): string => ({
  queued: 'En cola',
  running: 'Ejecutando',
  paused: 'Recuperable',
  failed: 'Falló',
  completed: 'Completada',
  blocked: 'Bloqueada',
  cancelled: 'Cancelada',
}[status] ?? status);

const DiagnosticsPanel: React.FC<Props> = ({ onToast }) => {
  const [readiness, setReadiness] = useState<ReadinessProbe | null>(null);
  const [capabilities, setCapabilities] = useState<CapabilityProbe | null>(null);
  const [metrics, setMetrics] = useState<DiagnosticsMetrics | null>(null);
  const [runs, setRuns] = useState<PipelineRun[]>([]);
  const [timeline, setTimeline] = useState<PipelineEvent[]>([]);
  const [timelineRunId, setTimelineRunId] = useState<string | null>(null);
  const [busyRunId, setBusyRunId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async (announce = false) => {
    try {
      const [nextReadiness, nextCapabilities, nextMetrics, nextRuns] = await Promise.all([
        fetchReadiness(),
        fetchCapabilities(),
        fetchDiagnosticsMetrics(),
        fetchPipelineRuns(20),
      ]);
      setReadiness(nextReadiness);
      setCapabilities(nextCapabilities);
      setMetrics(nextMetrics);
      setRuns(nextRuns);
      setError(null);
      if (announce) onToast('Diagnóstico actualizado', 'ok');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No se pudo leer el diagnóstico');
    } finally {
      setLoading(false);
    }
  }, [onToast]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 15_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const loadTimeline = async (runId: string) => {
    if (timelineRunId === runId) {
      setTimelineRunId(null);
      setTimeline([]);
      return;
    }
    try {
      setTimeline(await fetchPipelineEvents(runId));
      setTimelineRunId(runId);
    } catch (reason) {
      onToast(reason instanceof Error ? reason.message : 'No se pudo abrir el timeline', 'error');
    }
  };

  const retry = async (runId: string) => {
    setBusyRunId(runId);
    try {
      await safeRetryPipelineRun(runId);
      onToast('Ejecución enviada a recuperación segura', 'ok');
      await refresh();
    } catch (reason) {
      onToast(reason instanceof Error ? reason.message : 'Reintento rechazado', 'error');
    } finally {
      setBusyRunId(null);
    }
  };

  const diskPercent = useMemo(() => {
    if (!metrics || metrics.storage.disk_total_bytes <= 0) return 0;
    return Math.min(100, Math.round(
      (metrics.storage.disk_used_bytes / metrics.storage.disk_total_bytes) * 100,
    ));
  }, [metrics]);
  const providerSummary = useMemo(() => {
    const providers = capabilities?.providers ?? [];
    return {
      healthy: providers.filter((provider) => provider.health.available).length,
      total: providers.length,
    };
  }, [capabilities]);

  if (loading && !metrics) {
    return <div className="diagnostics-loading" role="status">Leyendo sensores de la Forja…</div>;
  }

  return (
    <section className="diagnostics-panel" aria-labelledby="diagnostics-title">
      <div className="diagnostics-heading">
        <div>
          <span className="eyebrow">R8 · OBSERVABILIDAD</span>
          <h3 id="diagnostics-title">Vigía del sistema</h3>
          <p>Estado honesto, recuperación y evidencia descargable sin secretos.</p>
        </div>
        <div className="diagnostics-actions">
          <a className="secondary-button support-bundle-link" href={supportBundleUrl()} download>
            Descargar bundle
          </a>
          <button type="button" className="secondary-button" onClick={() => void refresh(true)}>
            Actualizar
          </button>
        </div>
      </div>

      {error && (
        <div className="diagnostics-warning" role="status">
          <strong>Lectura degradada.</strong><span>{error}</span>
        </div>
      )}

      <div className="diagnostics-grid">
        <article className={`diagnostic-card ${readiness?.ready ? 'healthy' : 'unhealthy'}`}>
          <span>POSTURA</span>
          <strong>{readiness?.ready ? 'Lista' : 'Requiere atención'}</strong>
          <small>{Object.values(readiness?.checks ?? {}).filter((check) => check.ready).length} de {Object.keys(readiness?.checks ?? {}).length} probes sanos</small>
        </article>
        <article className="diagnostic-card">
          <span>COLA PERSISTENTE</span>
          <strong>{metrics?.queue.active ?? 0} activas</strong>
          <small>{metrics?.queue.recoverable ?? 0} recuperables · {metrics?.queue.scheduler.workers ?? 0} workers</small>
        </article>
        <article className="diagnostic-card">
          <span>GPU</span>
          <strong>{metrics?.gpu.scheduler_slot_in_use ? 'Ocupada' : 'Disponible'}</strong>
          <small>{metrics?.gpu.telemetry_available ? `${metrics.gpu.devices[0]?.utilization_percent ?? 0}% de uso` : 'Métrica local del scheduler'}</small>
        </article>
        <article className="diagnostic-card">
          <span>DURACIÓN P95</span>
          <strong>{formatDuration(metrics?.durations_seconds.p95 ?? null)}</strong>
          <small>{metrics?.durations_seconds.samples ?? 0} ejecuciones medidas</small>
        </article>
        <article className="diagnostic-card">
          <span>ALMACENAMIENTO</span>
          <strong>{diskPercent}% usado</strong>
          <small>{formatBytes(metrics?.storage.disk_free_bytes ?? 0)} libres</small>
        </article>
        <article className="diagnostic-card">
          <span>CACHÉ</span>
          <strong>{formatBytes(metrics?.cache.bytes ?? 0)}</strong>
          <small>{metrics?.cache.count ?? 0} artefactos · {metrics?.timeline_events ?? 0} eventos</small>
        </article>
      </div>

      <section aria-labelledby="production-overview-title">
        <div className="diagnostics-section-title">
          <div><span>PRODUCCIÓN</span><h4 id="production-overview-title">Panorama productivo</h4></div>
          <small>{metrics?.production.can_satisfy_human_gate ? 'AUTORIDAD' : 'AUDIT_ONLY · SIN AUTORIDAD'}</small>
        </div>
        <div className="diagnostics-grid">
          <article className="diagnostic-card">
            <span>DISEÑOS</span>
            <strong>{metrics?.production.designs.identities ?? 0} diseños</strong>
            <small>{metrics?.production.designs.versions ?? 0} versiones · {metrics?.production.designs.collections ?? 0} colecciones</small>
          </article>
          <article className="diagnostic-card">
            <span>CANDIDATOS</span>
            <strong>{metrics?.production.candidates.runs ?? 0} children</strong>
            <small>{metrics?.production.candidates.active ?? 0} activos · {metrics?.production.candidates.failed ?? 0} fallidos</small>
          </article>
          <article className="diagnostic-card">
            <span>FALLOS</span>
            <strong>{metrics?.production.failures.durable_records ?? 0} registros</strong>
            <small>runs, generación y providers</small>
          </article>
          <article className="diagnostic-card">
            <span>REVIEW INBOX</span>
            <strong>{metrics?.production.reviews.pending ?? 0} pendientes</strong>
            <small>Última revisión · sólo lectura</small>
          </article>
          <article className="diagnostic-card">
            <span>APROBACIONES</span>
            <strong>{metrics?.production.reviews.approval_decisions ?? 0} decisiones</strong>
            <small>{metrics?.production.reviews.verified_human_approved_decisions ?? 0} humanas verificadas aprobadas</small>
          </article>
          <article className="diagnostic-card">
            <span>RELEASE BLOQUEADO</span>
            <strong>{metrics?.production.release.blocked_latest_designs ?? 0} diseños</strong>
            <small>{metrics?.production.release.authorized_latest_designs ?? 0} autorizados · {metrics?.production.release.records ?? 0} records</small>
          </article>
          <article className="diagnostic-card">
            <span>COLA GPU</span>
            <strong>{metrics?.queue.generation.active ?? 0} jobs</strong>
            <small>{metrics?.gpu.scheduler_slot_in_use ? 'Fence ocupado' : 'Fence disponible'}</small>
          </article>
          <article className="diagnostic-card">
            <span>PROVEEDORES</span>
            <strong>{providerSummary.healthy} / {providerSummary.total} sanos</strong>
            <small>Health read-only de adapters</small>
          </article>
          <article className="diagnostic-card">
            <span>ARTIFACTSTORE</span>
            <strong>{formatBytes(metrics?.storage.artifact_bytes ?? 0)}</strong>
            <small>{metrics?.storage.artifact_count ?? 0} artefactos registrados</small>
          </article>
          <article className="diagnostic-card">
            <span>RECUPERACIONES</span>
            <strong>{metrics?.production.recoveries.events ?? 0} eventos</strong>
            <small>{metrics?.production.recoveries.pipeline_runs ?? 0} runs · {metrics?.production.recoveries.generation_jobs ?? 0} jobs</small>
          </article>
        </div>
      </section>

      {(readiness?.recovery.count ?? 0) > 0 && (
        <div className="recovery-banner" role="status">
          <span className="recovery-rune" aria-hidden="true">ᚹ</span>
          <div><strong>Recuperación de arranque aplicada</strong><small>{readiness?.recovery.count} ejecución(es) quedaron pausadas y reanudables, nunca falsamente activas.</small></div>
        </div>
      )}

      <div className="diagnostics-columns">
        <section className="diagnostics-runs" aria-label="Ejecuciones persistentes">
          <div className="diagnostics-section-title"><div><span>TIMELINE</span><h4>Ejecuciones recientes</h4></div><small>{metrics?.errors.failed_runs ?? 0} fallidas</small></div>
          {runs.length === 0 ? (
            <div className="empty-state">Aún no hay ejecuciones persistentes.</div>
          ) : runs.map((run) => {
            const canRetry = run.status === 'failed' || run.status === 'paused';
            return (
              <article className={`diagnostic-run status-${run.status}`} key={run.run_id}>
                <div className="diagnostic-run-main">
                  <div><strong>{run.recipe_id}</strong><code title={run.run_id}>{run.run_id.slice(0, 10)}…</code></div>
                  <span className={`run-state ${run.status}`}>{statusLabel(run.status)}</span>
                </div>
                <div className="diagnostic-run-meta"><span>Prioridad {run.priority}</span><time dateTime={run.updated_iso}>{new Date(run.updated_iso).toLocaleString()}</time></div>
                {run.error && <p className="diagnostic-run-error">{String(run.error.message ?? run.error.code ?? 'Revisa el timeline para localizar la causa.')}</p>}
                <div className="diagnostic-run-actions">
                  <button type="button" className="secondary-button" onClick={() => void loadTimeline(run.run_id)} aria-expanded={timelineRunId === run.run_id}>
                    {timelineRunId === run.run_id ? 'Cerrar timeline' : 'Ver timeline'}
                  </button>
                  {canRetry && <button type="button" onClick={() => void retry(run.run_id)} disabled={busyRunId === run.run_id}>{busyRunId === run.run_id ? 'Verificando…' : 'Reintento seguro'}</button>}
                </div>
                {timelineRunId === run.run_id && (
                  <ol className="diagnostic-timeline">
                    {timeline.map((event) => <li key={event.sequence}><span>{event.type.replaceAll('_', ' ')}</span><small>{event.stage_id ?? 'ejecución'} · {new Date(event.created_iso).toLocaleTimeString()}</small></li>)}
                  </ol>
                )}
              </article>
            );
          })}
        </section>

        <aside className="diagnostics-capabilities" aria-label="Capacidades registradas">
          <div className="diagnostics-section-title"><div><span>CAPACIDADES</span><h4>Herramientas registradas</h4></div><small>{capabilities?.operators.length ?? 0} operadores</small></div>
          <div className="capability-list">
            {(capabilities?.operators ?? []).map((operator) => (
              <div className="capability-row" key={`${operator.name}:${operator.version}`}>
                <div><strong>{operator.name}</strong><small>v{operator.version} · timeout {operator.timeout_seconds}s</small></div>
                {operator.gpu && <span className="capability-chip">GPU</span>}
              </div>
            ))}
          </div>
          <div className="provider-list">
            {(capabilities?.providers ?? []).map((provider, index) => (
              <div className="provider-row" key={provider.capabilities.name ?? index}>
                <span className={`provider-dot ${provider.health.available ? 'online' : 'offline'}`} aria-hidden="true" />
                <div><strong>{provider.capabilities.name ?? 'Proveedor local'}</strong><small>{provider.health.available ? provider.health.status : provider.health.reason ?? 'No disponible'}</small></div>
              </div>
            ))}
          </div>
        </aside>
      </div>
    </section>
  );
};

export default DiagnosticsPanel;
