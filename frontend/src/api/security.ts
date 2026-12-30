import { getAccessToken, request, setAccessToken } from './client';

export interface SecurityAuditSummary {
  events: number;
  denied: number;
  latest_event_iso: string | null;
}

export interface SecurityStatus {
  mode: 'local' | 'lan' | 'invalid';
  valid: boolean;
  allowed_origins: string[];
  allowed_hosts: string[];
  max_json_bytes: number;
  max_upload_bytes: number;
  token_configured: boolean;
  recommendations: string[];
  mutation_auth_required: boolean;
  lan_ready: boolean;
  audit: SecurityAuditSummary;
}

export interface SecurityAuditEvent {
  event_id: string;
  event_type: string;
  actor: string;
  action: string;
  target: string;
  outcome: 'succeeded' | 'failed' | 'denied';
  request_id: string;
  details: Record<string, unknown>;
  created_iso: string;
}

export async function fetchSecurityStatus(): Promise<SecurityStatus> {
  return request<SecurityStatus>(
    '/security/status',
    { method: 'GET' },
    'Error al comprobar seguridad',
  );
}

export async function fetchSecurityAudit(limit = 100): Promise<SecurityAuditEvent[]> {
  return request<SecurityAuditEvent[]>(
    `/security/audit?limit=${limit}`,
    { method: 'GET' },
    'Error al cargar auditoría',
  );
}

export function securitySessionConnected(): boolean {
  return Boolean(getAccessToken());
}

export function connectSecuritySession(token: string): void {
  setAccessToken(token);
}

export function disconnectSecuritySession(): void {
  setAccessToken(null);
}
