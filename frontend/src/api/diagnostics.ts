import { API_BASE, request } from './client';

export interface ReadinessCheck {
  ready: boolean;
  detail?: unknown;
}

export interface ReadinessProbe {
  status: 'ready' | 'not_ready';
  ready: boolean;
  captured_at: string;
  checks: Record<string, ReadinessCheck>;
  recovery: { started_iso: string | null; run_ids: string[]; count: number };
}

export interface OperatorCapability {
  name: string;
  version: string;
  gpu: boolean;
  timeout_seconds: number;
  tools: string[];
}

export interface CapabilityProbe {
  captured_at: string;
  features: Record<string, boolean>;
  operators: OperatorCapability[];
  providers: Array<{
    capabilities: { name?: string; operations?: unknown[] };
    health: { status: string; available: boolean; reason?: string | null };
    circuit: string;
  }>;
}

export interface DiagnosticsMetrics {
  captured_at: string;
  queue: {
    scheduler: {
      started: boolean;
      workers: number;
      pending: number;
      queued_run_ids: string[];
    };
    runs_by_status: Record<string, number>;
    active: number;
    recoverable: number;
    recovered_last_start: number;
    generation: {
      jobs_by_status: Record<string, number>;
      active: number;
      failed: number;
      events: number;
    };
  };
  gpu: {
    scheduler_slot_in_use: boolean;
    scheduler_slots: number;
    telemetry_available: boolean;
    devices: Array<{
      index: number;
      name: string;
      memory_total_mib: number;
      memory_used_mib: number;
      utilization_percent: number;
    }>;
  };
  durations_seconds: {
    samples: number;
    average: number | null;
    p95: number | null;
    maximum: number | null;
  };
  errors: {
    failed_runs: number;
    failed_stages: number;
    failed_generation_jobs: number;
    failed_provider_executions: number;
  };
  storage: {
    database_bytes: number;
    artifact_count: number;
    artifact_bytes: number;
    disk_total_bytes: number;
    disk_used_bytes: number;
    disk_free_bytes: number;
  };
  cache: { count: number; bytes: number };
  timeline_events: number;
  production: {
    authority_scope: 'audit_only';
    can_satisfy_human_gate: false;
    designs: { identities: number; versions: number; collections: number };
    candidates: { runs: number; active: number; failed: number };
    failures: {
      durable_records: number;
      pipeline_runs: number;
      generation_jobs: number;
      provider_executions: number;
    };
    reviews: {
      pending: number;
      approval_decisions: number;
      verified_human_approved_decisions: number;
    };
    release: {
      blocked_latest_designs: number;
      authorized_latest_designs: number;
      records: number;
    };
    recoveries: { events: number; pipeline_runs: number; generation_jobs: number };
  };
}

export async function fetchReadiness(): Promise<ReadinessProbe> {
  return request<ReadinessProbe>(
    '/readiness',
    { method: 'GET' },
    'Error al comprobar disponibilidad',
  );
}

export async function fetchCapabilities(): Promise<CapabilityProbe> {
  return request<CapabilityProbe>(
    '/capabilities',
    { method: 'GET' },
    'Error al cargar capacidades',
  );
}

export async function fetchDiagnosticsMetrics(): Promise<DiagnosticsMetrics> {
  return request<DiagnosticsMetrics>(
    '/diagnostics/metrics',
    { method: 'GET' },
    'Error al cargar diagnósticos',
  );
}

export function supportBundleUrl(): string {
  return `${API_BASE}/diagnostics/support-bundle`;
}
