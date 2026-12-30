import { useCallback, useEffect, useMemo, useState } from 'react';

import {
  type ApparelDesignSpec,
  type ApparelGate,
  type AtelierDesignSummary,
  type AtelierHumanChallenge,
  type AtelierHumanDecisionPayload,
  type AtelierProject,
  type AtelierReadiness,
  type HumanApprovalKind,
  type PipelineArtifact,
  type PipelineRun,
  createAtelierHumanChallenge,
  fetchAtelierDesign,
  fetchAtelierDesigns,
  fetchAtelierProjects,
  fetchAtelierReadiness,
  fetchPipelineRuns,
  pipelineArtifactUrl,
  recordAtelierApproval,
  recordAtelierHumanApproval,
  resumePipelineRun,
} from '../api';
import AtelierCreateForm from './atelier/AtelierCreateForm';
import ReviewInbox from './atelier/ReviewInbox';
import AtelierStudio from './atelier/AtelierStudio';

interface AtelierPanelProps {
  onToast: (message: string, kind: 'ok' | 'error') => void;
  createSignal?: number;
}

const WORKFLOW_GATES: ApparelGate[] = [
  'reviewer_direction_approved',
  'reviewer_art_approved',
  'reviewer_technical_approved',
  'commercial_rights',
  'supplier_specification',
  'physical_sample',
];

const HUMAN_KIND_BY_GATE: Partial<Record<ApparelGate, HumanApprovalKind>> = {
  reviewer_direction_approved: 'direction',
  reviewer_art_approved: 'art',
  reviewer_technical_approved: 'technical',
};

const GATE_LABELS: Record<ApparelGate, { title: string; owner: string }> = {
  reviewer_direction_approved: { title: 'Dirección', owner: 'Reviewer' },
  reviewer_art_approved: { title: 'Arte seleccionado', owner: 'Reviewer' },
  reviewer_technical_approved: { title: 'Validación técnica', owner: 'Reviewer / Producción' },
  commercial_rights: { title: 'Derechos comerciales', owner: 'Legal / Cliente' },
  supplier_specification: { title: 'Ficha de proveedor', owner: 'Producción' },
  physical_sample: { title: 'Muestra física', owner: 'Proveedor / Reviewer' },
};

const STAGES = [
  'validate_design',
  'register_checkpoints',
  'direction_gate',
  'art_gate',
  'freeze_source',
  'build_master',
  'create_openraster',
  'convert_krita',
  'validate_roundtrip',
  'build_review',
  'write_delivery',
  'release',
] as const;

const STAGE_LABELS: Record<(typeof STAGES)[number], string> = {
  validate_design: 'Validar diseño',
  register_checkpoints: 'Registrar insumos',
  direction_gate: 'Aprobar dirección',
  art_gate: 'Aprobar arte',
  freeze_source: 'Congelar fuente',
  build_master: 'Construir maestros',
  create_openraster: 'Crear OpenRaster',
  convert_krita: 'Convertir en Krita',
  validate_roundtrip: 'Validar roundtrip',
  build_review: 'Tablero de revisión',
  write_delivery: 'Preparar entrega',
  release: 'Autorizar liberación',
};

const STATUS_LABELS: Record<string, string> = {
  queued: 'En cola',
  running: 'En proceso',
  paused: 'Pausado',
  blocked: 'Esperando decisión',
  completed: 'Completado',
  failed: 'Falló',
  cancelled: 'Cancelado',
  pending: 'Pendiente',
};

const ACTIVE_RUN_STATUSES = new Set(['queued', 'running', 'paused', 'blocked']);
const PREVIEW_ROLES = new Set(['review_board', 'light_master', 'dark_master', 'krita_roundtrip_export']);
const CONTEXT_KEY = 'forja:atelier-design';

const designKey = (design: Pick<AtelierDesignSummary, 'project_id' | 'design_id' | 'version'>) =>
  `${design.project_id}/${design.design_id}@${design.version}`;

const runMatchesDesign = (run: PipelineRun, design: AtelierDesignSummary) => {
  const spec = run.inputs.apparel_spec;
  if (!spec || typeof spec !== 'object') return false;
  const value = spec as Record<string, unknown>;
  return value.project_id === design.project_id
    && value.design_id === design.design_id
    && value.version === design.version;
};

const formatDate = (value: string | null | undefined) => {
  if (!value) return '—';
  return new Intl.DateTimeFormat('es-MX', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value));
};

const errorMessage = (error: Record<string, unknown> | null) => {
  if (!error) return null;
  const message = error.message;
  if (typeof message === 'string') return message;
  const gates = error.gates;
  if (Array.isArray(gates)) return `Faltan compuertas: ${gates.join(', ')}`;
  return JSON.stringify(error);
};

interface VisibleArtifact extends PipelineArtifact {
  stage: string;
}

const AtelierPanel: React.FC<AtelierPanelProps> = ({ onToast, createSignal = 0 }) => {
  const [projects, setProjects] = useState<AtelierProject[]>([]);
  const [designs, setDesigns] = useState<AtelierDesignSummary[]>([]);
  const [runs, setRuns] = useState<PipelineRun[]>([]);
  const [selectedKey, setSelectedKey] = useState<string | null>(() => {
    try { return localStorage.getItem(CONTEXT_KEY); } catch { return null; }
  });
  const [spec, setSpec] = useState<ApparelDesignSpec | null>(null);
  const [readiness, setReadiness] = useState<AtelierReadiness | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [showStudio, setShowStudio] = useState(false);
  const [gate, setGate] = useState<ApparelGate>('reviewer_direction_approved');
  const [comment, setComment] = useState('');
  const [decisionBusy, setDecisionBusy] = useState(false);
  const [humanChallenge, setHumanChallenge] = useState<AtelierHumanChallenge | null>(null);
  const [pendingHumanDecision, setPendingHumanDecision] = useState<AtelierHumanDecisionPayload | null>(null);
  const [relayRunId, setRelayRunId] = useState('');
  const [relayApprovalId, setRelayApprovalId] = useState('');
  const [compareZoom, setCompareZoom] = useState(100);
  const [compareBackground, setCompareBackground] = useState<'checker' | 'light' | 'dark'>('checker');
  const [designQuery, setDesignQuery] = useState('');

  const selected = useMemo(
    () => designs.find((design) => designKey(design) === selectedKey) ?? null,
    [designs, selectedKey],
  );
  const designRuns = useMemo(
    () => selected
      ? runs.filter((run) => run.recipe_id === 'apparel-v1' && runMatchesDesign(run, selected))
        .sort((left, right) => right.created_iso.localeCompare(left.created_iso))
      : [],
    [runs, selected],
  );
  const activeRun = designRuns[0] ?? null;

  const artifacts = useMemo<VisibleArtifact[]>(() => {
    if (!activeRun) return [];
    const unique = new Map<string, VisibleArtifact>();
    activeRun.stages.forEach((stage) => {
      stage.artifacts.forEach((artifact) => {
        if (!unique.has(artifact.digest)) unique.set(artifact.digest, { ...artifact, stage: stage.stage_id });
      });
    });
    return [...unique.values()];
  }, [activeRun]);
  const comparisonArtifacts = useMemo(
    () => artifacts.filter((artifact) => PREVIEW_ROLES.has(artifact.role)).slice(0, 2),
    [artifacts],
  );

  const refreshIndex = useCallback(async (quiet = false) => {
    if (!quiet) setRefreshing(true);
    try {
      const [nextProjects, nextDesigns, nextRuns] = await Promise.all([
        fetchAtelierProjects(),
        fetchAtelierDesigns(),
        fetchPipelineRuns(),
      ]);
      setProjects(nextProjects);
      setDesigns(nextDesigns);
      setRuns(nextRuns);
      setSelectedKey((current) => {
        if (current && nextDesigns.some((design) => designKey(design) === current)) return current;
        return nextDesigns[0] ? designKey(nextDesigns[0]) : null;
      });
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No se pudo cargar el Taller.');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  const refreshDetail = useCallback(async (design: AtelierDesignSummary) => {
    try {
      const [nextSpec, nextReadiness] = await Promise.all([
        fetchAtelierDesign(design.project_id, design.design_id, design.version),
        fetchAtelierReadiness(design.project_id, design.design_id, design.version),
      ]);
      setSpec(nextSpec);
      setReadiness(nextReadiness);
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No se pudo cargar el estado del diseño.');
    }
  }, []);

  useEffect(() => { void refreshIndex(); }, [refreshIndex]);

  useEffect(() => {
    if (createSignal > 0) setShowStudio(true);
  }, [createSignal]);

  useEffect(() => {
    setHumanChallenge(null);
    setPendingHumanDecision(null);
    setRelayRunId('');
    setRelayApprovalId('');
    if (!selected) {
      setSpec(null);
      setReadiness(null);
      return;
    }
    try { localStorage.setItem(CONTEXT_KEY, designKey(selected)); } catch { /* optional */ }
    void refreshDetail(selected);
  }, [refreshDetail, selected]);

  useEffect(() => {
    if (!selected) return;
    const timer = window.setInterval(() => {
      void Promise.all([
        fetchPipelineRuns().then(setRuns),
        fetchAtelierReadiness(selected.project_id, selected.design_id, selected.version).then(setReadiness),
      ]).catch(() => undefined);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [selected]);

  const resetHumanChallenge = () => {
    setHumanChallenge(null);
    setPendingHumanDecision(null);
    setRelayRunId('');
    setRelayApprovalId('');
  };

  const handleDecision = async (decision: 'approved' | 'rejected') => {
    if (!selected || !readiness || !spec || humanChallenge) return;
    setDecisionBusy(true);
    try {
      const linkedRun = activeRun && ACTIVE_RUN_STATUSES.has(activeRun.status) ? activeRun : null;
      const durableArtifact = gate === 'reviewer_direction_approved' || gate === 'reviewer_art_approved'
        ? spec.approved_source_sha256
        : artifacts.find((artifact) => artifact.role === 'master_manifest')?.digest
          ?? spec.approved_source_sha256;
      const payload: AtelierHumanDecisionPayload = {
        project_id: selected.project_id,
        design_id: selected.design_id,
        design_version: selected.version,
        decision,
        artifact_digest: durableArtifact,
        comment: comment.trim() || undefined,
        pipeline_run_id: linkedRun?.run_id,
      };
      const humanKind = HUMAN_KIND_BY_GATE[gate];
      if (humanKind) {
        const challenge = await createAtelierHumanChallenge(humanKind, payload);
        setHumanChallenge(challenge);
        setPendingHumanDecision(payload);
        setRelayRunId('');
        setRelayApprovalId('');
        onToast(`${GATE_LABELS[gate].title}: desafío humano creado`, 'ok');
        return;
      }
      await recordAtelierApproval({ ...payload, gate_name: gate });
      if (decision === 'approved' && linkedRun?.status === 'blocked') {
        await resumePipelineRun(linkedRun.run_id);
      }
      onToast(`${GATE_LABELS[gate].title}: decisión registrada`, 'ok');
      setComment('');
      await Promise.all([refreshDetail(selected), refreshIndex(true)]);
    } catch (reason) {
      onToast(reason instanceof Error ? reason.message : 'No se pudo registrar la decisión', 'error');
    } finally {
      setDecisionBusy(false);
    }
  };

  const handleAttestedDecision = async () => {
    if (!selected || !humanChallenge || !pendingHumanDecision) return;
    const humanKind = HUMAN_KIND_BY_GATE[humanChallenge.gate_name];
    const normalizedRunId = relayRunId.trim();
    const normalizedApprovalId = relayApprovalId.trim();
    if (!humanKind) {
      onToast('El desafío no corresponde a una compuerta humana válida', 'error');
      return;
    }
    if (!/^relay_[a-f0-9]{16}$/i.test(normalizedRunId)) {
      onToast('El Run ID de Local Relay no tiene el formato esperado', 'error');
      return;
    }
    if (!/^approval_[a-f0-9]{16}$/i.test(normalizedApprovalId)) {
      onToast('El Approval ID de Local Relay no tiene el formato esperado', 'error');
      return;
    }
    setDecisionBusy(true);
    try {
      await recordAtelierHumanApproval(humanKind, {
        ...pendingHumanDecision,
        attestation: {
          provider: 'local_relay',
          challenge_id: humanChallenge.challenge_id,
          relay_run_id: normalizedRunId,
          relay_approval_id: normalizedApprovalId,
        },
      });
      const linkedRun = pendingHumanDecision.pipeline_run_id
        ? runs.find((item) => item.run_id === pendingHumanDecision.pipeline_run_id)
        : null;
      if (pendingHumanDecision.decision === 'approved' && linkedRun?.status === 'blocked') {
        await resumePipelineRun(linkedRun.run_id);
      }
      onToast(`${GATE_LABELS[humanChallenge.gate_name].title}: decisión humana verificada`, 'ok');
      resetHumanChallenge();
      setComment('');
      await Promise.all([refreshDetail(selected), refreshIndex(true)]);
    } catch (reason) {
      onToast(
        reason instanceof Error ? reason.message : 'No se pudo verificar la atestación humana',
        'error',
      );
    } finally {
      setDecisionBusy(false);
    }
  };

  const copyText = async (value: string, label: string) => {
    try {
      await navigator.clipboard.writeText(value);
      onToast(`${label} copiado`, 'ok');
    } catch {
      onToast(`No se pudo copiar ${label.toLowerCase()}`, 'error');
    }
  };

  if (showCreate) {
    return (
      <AtelierCreateForm
        onCancel={() => setShowCreate(false)}
        onCreated={(design, run) => {
          setDesigns((current) => [design, ...current]);
          setRuns((current) => [run, ...current]);
          setSelectedKey(designKey(design));
          setShowCreate(false);
          onToast(`${design.design_id} registrado; apparel-v1@2 iniciado`, 'ok');
          void refreshIndex(true);
        }}
      />
    );
  }

  if (showStudio) {
    return (
      <AtelierStudio
        onCancel={() => setShowStudio(false)}
        onSelected={(design, run) => {
          setDesigns((current) => [design, ...current.filter((item) => designKey(item) !== designKey(design))]);
          setRuns((current) => [run, ...current.filter((item) => item.run_id !== run.run_id)]);
          setSelectedKey(designKey(design));
          setShowStudio(false);
          onToast(`${design.design_id} seleccionado; apparel-v1@2 iniciado`, 'ok');
          void refreshIndex(true);
        }}
      />
    );
  }

  return (
    <div className="atelier-shell">
      <header className="atelier-hero">
        <div>
          <span className="atelier-eyebrow">ᚹ / FORJA ATELIER</span>
          <h2>Del boceto al diseño final</h2>
          <p>Compara versiones y consulta el historial de decisiones de cada diseño.</p>
        </div>
        <div className="atelier-hero-actions">
          <span className="atelier-metric"><strong>{projects.length}</strong> {projects.length === 1 ? 'proyecto' : 'proyectos'}</span>
          <span className="atelier-metric"><strong>{designs.length}</strong> {designs.length === 1 ? 'diseño' : 'diseños'}</span>
          <button type="button" className="secondary-button" disabled={refreshing} onClick={() => void refreshIndex()}>{refreshing ? 'Actualizando…' : 'Actualizar'}</button>
          <button type="button" className="secondary-button" onClick={() => setShowCreate(true)}>Importar arte</button>
          <button type="button" className="primary-button" onClick={() => setShowStudio(true)}>Crear diseños</button>
        </div>
      </header>

      <ReviewInbox
        onOpenDesign={(item) => {
          setSelectedKey(
            `${item.project_id}/${item.design_id}@${item.current_revision.design_version}`,
          );
        }}
      />

      {error && (
        <div className="atelier-notice atelier-notice--error" role="alert">
          <strong>El Taller no puede confirmar su estado.</strong>
          <span>{error}</span>
          <small>Impacto: los datos visibles pueden estar desactualizados. Acción: comprueba el backend y vuelve a actualizar.</small>
        </div>
      )}

      {loading ? (
        <div className="atelier-empty">Cargando diseños y revisiones…</div>
      ) : designs.length === 0 ? (
        <div className="atelier-empty atelier-empty--prominent">
          <span className="atelier-eyebrow">REGISTRO VACÍO</span>
          <h3>La primera orden empieza con una idea</h3>
          <p>Describe el diseño; Forja genera candidatos y prepara el elegido para producción.</p>
          <button type="button" className="primary-button" onClick={() => setShowStudio(true)}>Crear diseños</button>
        </div>
      ) : (
        <div className="atelier-layout">
          <aside className="atelier-rail" aria-label="Diseños del Taller">
            <div className="atelier-rail-title"><span>Registro</span><small>{designs.length} versiones</small></div>
            <label className="atelier-rail-search"><span className="sr-only">Buscar diseños</span><input value={designQuery} onChange={(event) => setDesignQuery(event.target.value)} placeholder="Buscar diseño…" /></label>
            {projects.map((project) => {
              const term = designQuery.trim().toLowerCase();
              const projectDesigns = designs.filter((design) => design.project_id === project.project_id && (!term || `${design.design_id} ${design.name} ${design.collection_id}`.toLowerCase().includes(term)));
              if (projectDesigns.length === 0) return null;
              return (
                <section key={project.project_id} className="atelier-project-group">
                  <div className="atelier-project-name"><strong>{project.name}</strong><small>{project.collections} colecciones</small></div>
                  {projectDesigns.map((design) => {
                    const isSelected = selectedKey === designKey(design);
                    return (
                      <button key={designKey(design)} type="button" className={`atelier-design-link${isSelected ? ' active' : ''}`} aria-pressed={isSelected} onClick={() => setSelectedKey(designKey(design))}>
                        <span>{design.design_id}</span>
                        <strong>{design.name}</strong>
                        <small>{design.collection_id} · v{design.version}</small>
                      </button>
                    );
                  })}
                </section>
              );
            })}
          </aside>

          {selected && spec && readiness && (
            <main className="atelier-workbench">
              <section className="atelier-design-header">
                <div>
                  <span className="atelier-eyebrow">{selected.project_id} / {selected.collection_id}</span>
                  <h3>{selected.name}</h3>
                  <p><code>{selected.design_id}@{selected.version}</code> · {spec.canvas.width_px} × {spec.canvas.height_px}px · {spec.canvas.dpi} DPI</p>
                </div>
                <div className={`atelier-release ${readiness.release_ready ? 'ready' : 'blocked'}`}>
                  <span>{readiness.release_ready ? 'LIBERACIÓN AUTORIZADA' : 'LIBERACIÓN BLOQUEADA'}</span>
                  <strong>{readiness.missing_gates.length}</strong>
                  <small>{readiness.missing_gates.length === 1 ? 'compuerta pendiente' : 'compuertas pendientes'}</small>
                </div>
              </section>

              <section className="atelier-card atelier-gates-card">
                <div className="atelier-section-heading"><div><span className="atelier-eyebrow">CONTROL DE CALIDAD</span><h4>Compuertas</h4></div><small>El último registro prevalece; el historial permanece.</small></div>
                <div className="atelier-gate-grid">
                  {WORKFLOW_GATES.map((item) => {
                    const value = readiness.gate_status[item];
                    return (
                      <button
                        type="button"
                        key={item}
                        className={`atelier-gate ${value === true ? 'approved' : value === false ? 'rejected' : 'pending'}`}
                        disabled={Boolean(humanChallenge)}
                        onClick={() => {
                          setGate(item);
                          resetHumanChallenge();
                        }}
                        aria-pressed={gate === item}
                      >
                        <span className="atelier-gate-mark" aria-hidden="true">{value === true ? 'OK' : value === false ? 'NO' : '—'}</span>
                        <strong>{GATE_LABELS[item].title}</strong>
                        <small>{GATE_LABELS[item].owner}</small>
                      </button>
                    );
                  })}
                </div>
                <div className="atelier-decision">
                  <label>
                    Compuerta
                    <select
                      value={gate}
                      disabled={Boolean(humanChallenge)}
                      onChange={(event) => {
                        setGate(event.target.value as ApparelGate);
                        resetHumanChallenge();
                      }}
                    >
                      {WORKFLOW_GATES.map((item) => <option key={item} value={item}>{GATE_LABELS[item].title}</option>)}
                    </select>
                  </label>
                  <label>
                    Identidad
                    <strong>{HUMAN_KIND_BY_GATE[gate] ? 'Principal humano verificado por Local Relay' : 'Principal de servicio autenticado'}</strong>
                    <small>Loopback, proxy y token LAN solo transportan la solicitud; no conceden autoridad humana.</small>
                  </label>
                  <label className="atelier-decision-comment">
                    Comentario
                    <textarea
                      value={comment}
                      disabled={Boolean(humanChallenge)}
                      onChange={(event) => setComment(event.target.value)}
                      placeholder="Evidencia, alcance o motivo de la decisión"
                    />
                  </label>
                  {humanChallenge && pendingHumanDecision ? (
                    <>
                      <div className="atelier-notice atelier-notice--warning" role="status">
                        <strong>Atestación humana pendiente</strong>
                        <span>Solicita y decide en Local Relay exactamente la orden copiada. El recibo queda ligado al gate, versión, SHA-256, decisión, comentario, run y nonce.</span>
                        <small>Challenge <code>{humanChallenge.challenge_id}</code> · nonce <code>{humanChallenge.nonce}</code> · expira {formatDate(humanChallenge.expires_iso)}</small>
                        <button
                          type="button"
                          className="secondary-button"
                          onClick={() => void copyText(JSON.stringify(humanChallenge.relay_request, null, 2), 'Solicitud de Local Relay')}
                        >
                          Copiar solicitud de Local Relay
                        </button>
                      </div>
                      <label>
                        Run ID de Local Relay
                        <input
                          value={relayRunId}
                          onChange={(event) => setRelayRunId(event.target.value)}
                          placeholder="relay_0123456789abcdef"
                          autoComplete="off"
                        />
                      </label>
                      <label>
                        Approval ID de Local Relay
                        <input
                          value={relayApprovalId}
                          onChange={(event) => setRelayApprovalId(event.target.value)}
                          placeholder="approval_0123456789abcdef"
                          autoComplete="off"
                        />
                      </label>
                      <div className="atelier-decision-actions">
                        <button
                          type="button"
                          className="secondary-button"
                          disabled={decisionBusy}
                          onClick={() => {
                            resetHumanChallenge();
                            onToast('Desafío descartado en esta vista; expirará sin conceder autoridad', 'ok');
                          }}
                        >
                          Descartar desafío
                        </button>
                        <button
                          type="button"
                          className="primary-button"
                          disabled={decisionBusy || !relayRunId.trim() || !relayApprovalId.trim()}
                          onClick={() => void handleAttestedDecision()}
                        >
                          {decisionBusy ? 'Verificando…' : 'Validar atestación y registrar'}
                        </button>
                      </div>
                    </>
                  ) : (
                    <div className="atelier-decision-actions">
                      <button type="button" className="danger-button" disabled={decisionBusy} onClick={() => void handleDecision('rejected')}>{HUMAN_KIND_BY_GATE[gate] ? 'Crear desafío de rechazo' : 'Rechazar'}</button>
                      <button type="button" className="primary-button" disabled={decisionBusy} onClick={() => void handleDecision('approved')}>{decisionBusy ? 'Registrando…' : HUMAN_KIND_BY_GATE[gate] ? 'Crear desafío de aprobación' : 'Aprobar y continuar'}</button>
                    </div>
                  )}
                </div>
              </section>

              <div className="atelier-work-grid">
                <section className="atelier-card atelier-timeline-card">
                  <div className="atelier-section-heading"><div><span className="atelier-eyebrow">PIPELINE</span><h4>apparel-v1@2</h4></div>{activeRun && <span className={`atelier-run-status ${activeRun.status}`}>{STATUS_LABELS[activeRun.status] ?? activeRun.status}</span>}</div>
                  {activeRun ? (
                    <>
                      <div className="atelier-run-meta"><button type="button" className="copy-code" onClick={() => void copyText(activeRun.run_id, 'Run ID')} title="Copiar Run ID"><code>{activeRun.run_id.slice(0, 12)}</code><span aria-hidden="true">COPIAR</span></button><span>{formatDate(activeRun.updated_iso)}</span></div>
                      {errorMessage(activeRun.error) && <div className="atelier-notice atelier-notice--warning"><strong>La ejecución requiere atención.</strong><span>{errorMessage(activeRun.error)}</span><small>Resuelve la compuerta o herramienta indicada y reanuda desde esta misma vista.</small></div>}
                      <ol className="atelier-timeline">
                        {STAGES.map((stageName) => {
                          const stage = activeRun.stages.find((item) => item.stage_id === stageName);
                          const state = stage?.status ?? 'pending';
                          return <li key={stageName} className={state}><span aria-hidden="true" /><div><strong>{STAGE_LABELS[stageName]}</strong><small>{STATUS_LABELS[state] ?? state}{stage?.attempt ? ` · intento ${stage.attempt}` : ''}</small></div></li>;
                        })}
                      </ol>
                    </>
                  ) : <div className="atelier-empty">Este diseño aún no tiene una ejecución asociada.</div>}
                </section>

                <section className="atelier-card atelier-artifacts-card">
                  <div className="atelier-section-heading"><div><span className="atelier-eyebrow">ENTREGABLES</span><h4>Artefactos</h4></div><small>{artifacts.length} registrados</small></div>
                  {artifacts.length === 0 || !activeRun ? <div className="atelier-empty">Los maestros aparecerán aquí después de superar las primeras compuertas.</div> : (
                    <>
                      {comparisonArtifacts.length > 0 && (
                        <div className="atelier-compare">
                          <div className="atelier-compare-controls">
                            <label>Zoom sincronizado<input type="range" min="50" max="200" step="10" value={compareZoom} onChange={(event) => setCompareZoom(Number(event.target.value))} /><output>{compareZoom}%</output></label>
                            <div role="group" aria-label="Fondo de comparación">
                              {(['checker', 'light', 'dark'] as const).map((background) => <button key={background} type="button" className={compareBackground === background ? 'active' : ''} aria-pressed={compareBackground === background} onClick={() => setCompareBackground(background)}>{background === 'checker' ? 'Alfa' : background === 'light' ? 'Claro' : 'Oscuro'}</button>)}
                            </div>
                          </div>
                          <div className={`atelier-compare-grid background-${compareBackground}`}>
                            {comparisonArtifacts.map((artifact) => <figure key={artifact.digest}><div><img src={pipelineArtifactUrl(activeRun.run_id, artifact.digest)} alt={`Comparación ${artifact.role}`} loading="lazy" style={{ transform: `scale(${compareZoom / 100})` }} /></div><figcaption>{artifact.role.replaceAll('_', ' ')}</figcaption></figure>)}
                          </div>
                        </div>
                      )}
                      <div className="atelier-artifacts">
                        {artifacts.map((artifact) => {
                          const url = pipelineArtifactUrl(activeRun.run_id, artifact.digest);
                          return (
                            <article key={artifact.digest} className="atelier-artifact">
                              {PREVIEW_ROLES.has(artifact.role) && <img src={url} alt={`Vista previa ${artifact.role}`} loading="lazy" />}
                              <div><strong>{artifact.role.replaceAll('_', ' ')}</strong><small>{artifact.stage}</small><button type="button" className="copy-code" onClick={() => void copyText(artifact.digest, 'SHA-256')} title="Copiar SHA-256"><code>{artifact.digest.slice(0, 12)}…</code><span aria-hidden="true">COPIAR</span></button></div>
                              <a className="secondary-button" href={url} download>Descargar</a>
                            </article>
                          );
                        })}
                      </div>
                    </>
                  )}
                </section>
              </div>
            </main>
          )}
        </div>
      )}
    </div>
  );
};

export default AtelierPanel;
