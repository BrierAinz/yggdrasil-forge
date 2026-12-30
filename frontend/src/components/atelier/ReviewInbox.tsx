import { useCallback, useEffect, useMemo, useState } from 'react';

import {
  type AtelierReviewInboxFilters,
  type AtelierReviewInboxItem,
  type AtelierReviewInboxResponse,
  fetchAtelierReviewInbox,
} from '../../api';

interface ReviewInboxProps {
  onOpenDesign: (item: AtelierReviewInboxItem) => void;
}

const EMPTY_FILTERS = {
  collection: '',
  franchise: '',
  status: '',
  failure: '',
  revision: '',
};

const STATUS_LABELS: Record<string, string> = {
  review_pending: 'Revisión humana',
  blocked_external: 'Proveedor / muestra',
  failed: 'Falló',
  cancelled: 'Cancelado',
  release_ready: 'Liberación lista',
  queued: 'En cola',
  running: 'En proceso',
  paused: 'Pausado',
  blocked: 'Bloqueado',
  not_started: 'Sin ejecución',
};

const TECHNICAL_LABELS: Record<string, string> = {
  pending: 'Verificación pendiente',
  pass: 'Verificación superada',
  fail: 'Verificación fallida',
};

const itemKey = (item: AtelierReviewInboxItem) =>
  `${item.project_id}/${item.design_id}@${item.current_revision.design_version}`;

const shortSha = (value: string | null | undefined) => value ? `${value.slice(0, 12)}…` : '—';

const ReviewInbox: React.FC<ReviewInboxProps> = ({ onOpenDesign }) => {
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const [result, setResult] = useState<AtelierReviewInboxResponse | null>(null);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (next: AtelierReviewInboxFilters = {}) => {
    setLoading(true);
    try {
      const response = await fetchAtelierReviewInbox({ ...next, limit: 100 });
      setResult(response);
      setSelectedKey((current) => (
        current && response.items.some((item) => itemKey(item) === current)
          ? current
          : response.items[0] ? itemKey(response.items[0]) : null
      ));
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No se pudo cargar las revisiones.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const selected = useMemo(
    () => result?.items.find((item) => itemKey(item) === selectedKey) ?? null,
    [result, selectedKey],
  );

  const applyFilters = (event: React.FormEvent) => {
    event.preventDefault();
    void load(filters);
  };

  const clearFilters = () => {
    setFilters(EMPTY_FILTERS);
    void load();
  };

  return (
    <section className="atelier-card" aria-label="Revisiones de diseños">
      <div className="atelier-section-heading">
        <div>
          <span className="atelier-eyebrow">CONTROL DE CALIDAD</span>
          <h3>Revisiones de diseños</h3>
          <p>Elige un diseño para ver su origen y los cambios respecto a la versión anterior.</p>
        </div>
        <span className="atelier-metric">
          <strong>{result?.total ?? 0}</strong> resultados
        </span>
      </div>

      <div className="atelier-notice atelier-notice--warning" role="status">
        <strong title={`${result?.authority_scope ?? 'audit_only'} · can_satisfy_human_gate=false`}>Sólo lectura</strong>
        <span>Para aprobar o rechazar una versión, abre el diseño.</span>
      </div>

      <form className="atelier-decision" onSubmit={applyFilters}>
        <label>
          Colección
          <input
            value={filters.collection}
            onChange={(event) => setFilters({ ...filters, collection: event.target.value })}
            placeholder="Código de colección"
          />
        </label>
        <label>
          Franquicia
          <input
            value={filters.franchise}
            onChange={(event) => setFilters({ ...filters, franchise: event.target.value })}
            placeholder="Nombre de la franquicia"
          />
        </label>
        <label>
          Estado
          <select
            value={filters.status}
            onChange={(event) => setFilters({ ...filters, status: event.target.value })}
          >
            <option value="">Todos</option>
            {Object.entries(STATUS_LABELS).map(([value, label]) => (
              <option key={value} value={value}>{label}</option>
            ))}
          </select>
        </label>
        <label>
          Fallo
          <input
            value={filters.failure}
            onChange={(event) => setFilters({ ...filters, failure: event.target.value })}
            title="any · provider_timeout" placeholder="Código del fallo"
          />
        </label>
        <label>
          Revisión
          <input
            value={filters.revision}
            onChange={(event) => setFilters({ ...filters, revision: event.target.value })}
            placeholder="2 o rev-2"
          />
        </label>
        <div className="atelier-decision-actions">
          <button type="button" className="secondary-button" onClick={clearFilters}>Limpiar</button>
          <button type="submit" className="primary-button" disabled={loading}>
            {loading ? 'Consultando…' : 'Aplicar filtros'}
          </button>
        </div>
      </form>

      {error && (
        <div className="atelier-notice atelier-notice--error" role="alert">
          <strong>No se pueden consultar las revisiones.</strong>
          <span>{error}</span>
        </div>
      )}

      {!loading && !error && result?.items.length === 0 && (
        <div className="atelier-empty">Ninguna revisión coincide con estos filtros.</div>
      )}

      {result && result.items.length > 0 && (
        <>
          <div className="atelier-gate-grid" aria-label="Revisiones encontradas">
            {result.items.map((item) => (
              <button
                type="button"
                key={itemKey(item)}
                className={`atelier-gate ${item.status === 'failed' ? 'rejected' : item.status === 'review_pending' ? 'pending' : 'approved'}`}
                aria-pressed={itemKey(item) === selectedKey}
                onClick={() => setSelectedKey(itemKey(item))}
              >
                <span className="atelier-gate-mark">{item.current_revision.design_version}</span>
                <strong>{item.design_id} · {item.name}</strong>
                <small title={item.technical_status}>{item.collection_id} · {STATUS_LABELS[item.status] ?? item.status} · {TECHNICAL_LABELS[item.technical_status] ?? item.technical_status}</small>
              </button>
            ))}
          </div>

          {selected && (
            <div className="atelier-work-grid">
              <section className="atelier-card">
                <div className="atelier-section-heading">
                  <div>
                    <span className="atelier-eyebrow">REVISIÓN ACTUAL</span>
                    <h4>{selected.design_id}@{selected.current_revision.design_version}</h4>
                  </div>
                  <span className={`atelier-run-status ${selected.status}`}>
                    {STATUS_LABELS[selected.status] ?? selected.status}
                  </span>
                </div>
                <p>Fuente <code title={selected.current_revision.source_sha256}>{shortSha(selected.current_revision.source_sha256)}</code></p>
                <p>Paquete de revisión <code title={selected.current_revision.review_bundle_sha256 ?? ''}>{shortSha(selected.current_revision.review_bundle_sha256)}</code></p>
                <p>Revisión de origen <code>{selected.current_revision.source_revision_id ?? '—'}</code></p>
                <p>Franquicia <strong>{selected.franchise ?? 'sin datos de origen'}</strong></p>
                <p>Instantánea <code title={selected.lineage.snapshot_sha256 ?? ''}>{shortSha(selected.lineage.snapshot_sha256)}</code></p>
                <button type="button" className="secondary-button" onClick={() => onOpenDesign(selected)}>
                  Abrir diseño
                </button>
              </section>

              <section className="atelier-card">
                <div className="atelier-section-heading">
                  <div><span className="atelier-eyebrow">CAMBIOS</span><h4>Revisión anterior</h4></div>
                  <small>{selected.previous_revision ? `v${selected.previous_revision.design_version}` : 'primera versión'}</small>
                </div>
                {selected.previous_revision ? (
                  <>
                    <p>Fuente anterior <code title={selected.previous_revision.source_sha256}>{shortSha(selected.previous_revision.source_sha256)}</code></p>
                    <p>Cambió fuente: <strong>{selected.differences.source_changed ? 'sí' : 'no'}</strong></p>
                    <p>Campos: {selected.differences.changed_fields.join(', ') || 'sin cambios semánticos'}</p>
                  </>
                ) : <div className="atelier-empty">No existe una versión anterior.</div>}
                <p>Decisiones actuales: <strong>{selected.decisions.length}</strong></p>
                <p>Decisiones anteriores: <strong>{selected.previous_decisions.length}</strong></p>
                {selected.previous_decisions.map((decision) => (
                  <div className="atelier-notice" key={decision.decision_id}>
                    <strong>{decision.gate_name}: {decision.decision}</strong>
                    <small>{decision.authority} · sólo historial · {decision.created_iso}</small>
                  </div>
                ))}
              </section>

              <section className="atelier-card">
                <div className="atelier-section-heading">
                  <div><span className="atelier-eyebrow">ORIGEN</span><h4>Estado técnico</h4></div>
                  <strong title={selected.technical_status}>{TECHNICAL_LABELS[selected.technical_status] ?? selected.technical_status}</strong>
                </div>
                <p>Aprobaciones pendientes: {selected.missing_gates.join(', ') || 'ninguno'}</p>
                <p>Bloqueos de la ejecución: {selected.pipeline_missing_gates.join(', ') || 'ninguno'}</p>
                <p>Invalidaciones: <strong>{selected.invalidations.length}</strong></p>
                {selected.invalidations.map((invalidation) => (
                  <div className="atelier-notice" key={invalidation.invalidation_id}>
                    <strong>Invalidación · {invalidation.gate_name}</strong>
                    <small>{invalidation.reason} · {invalidation.created_iso}</small>
                  </div>
                ))}
                <p>Verificaciones importadas: <strong>{selected.lineage.technical_verifications}</strong></p>
                {selected.failure && (
                  <div className="atelier-notice atelier-notice--error">
                    <strong>{selected.failure.code}</strong><span>{selected.failure.message}</span>
                  </div>
                )}
                {selected.pipeline && (
                  <p>
                    Run <code>{selected.pipeline.run_id.slice(0, 12)}…</code> · {selected.pipeline.status} ·
                    {' '}{selected.pipeline.retry_history.length} {selected.pipeline.retry_history.length === 1 ? 'reintento' : 'reintentos'} ·
                    {' '}{selected.pipeline.cancel_history.length} cancelaciones ·
                    {' '}{selected.pipeline.recovery_history.length} recuperaciones ·
                    {' '}{selected.pipeline.lease_history.length} reservas ·
                    {' '}{selected.pipeline.provider_history.length} proveedores ·
                    {' '}{selected.pipeline.generation_history.length} generaciones ·
                    {' '}{selected.pipeline.gpu_lease_history.length} reservas de GPU
                  </p>
                )}
                {selected.pipeline && (
                  <div className="atelier-notice" aria-label="Historial de actividad">
                    <strong>Historial de actividad</strong>
                    {selected.pipeline.provider_history.map((entry) => (
                      <small key={entry.execution_id}>
                        Provider {entry.provider_name}/{entry.operation} · {entry.status} · {entry.created_iso}
                      </small>
                    ))}
                    {selected.pipeline.generation_history.map((entry) => (
                      <small key={entry.job_id}>
                        Generation {entry.job_id.slice(0, 12)}… · {entry.status} · intento {entry.attempt}
                        {entry.cancel_requested ? ' · cancel solicitado' : ''}
                      </small>
                    ))}
                    {selected.pipeline.gpu_lease_history.map((entry) => (
                      <small key={`${entry.resource_name}-${entry.acquired_iso}`}>
                        GPU {entry.resource_name} · owner {entry.owner_id} · fence {entry.fencing_token} · {entry.released_iso ?? 'activa'}
                      </small>
                    ))}
                    {selected.pipeline.lease_history.map((entry) => (
                      <small key={`lease-${entry.sequence}`}>
                        Lease {entry.type} · {entry.created_iso}
                      </small>
                    ))}
                    {selected.pipeline.provider_history.length === 0 &&
                      selected.pipeline.generation_history.length === 0 &&
                      selected.pipeline.gpu_lease_history.length === 0 &&
                      selected.pipeline.lease_history.length === 0 && (
                        <small>Sin eventos operativos correlacionados.</small>
                      )}
                  </div>
                )}
              </section>
            </div>
          )}
        </>
      )}
    </section>
  );
};

export default ReviewInbox;
