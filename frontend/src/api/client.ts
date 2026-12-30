export const API_BASE = '/api/v1';
const ACCESS_TOKEN_KEY = 'forja:accessToken';

export function getAccessToken(): string | null {
  try {
    return sessionStorage.getItem(ACCESS_TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setAccessToken(token: string | null): void {
  try {
    if (token?.trim()) sessionStorage.setItem(ACCESS_TOKEN_KEY, token.trim());
    else sessionStorage.removeItem(ACCESS_TOKEN_KEY);
  } catch {
    // Session storage is optional; callers can still operate in local mode.
  }
}

export async function apiFetch(
  input: RequestInfo | URL,
  init?: RequestInit,
): Promise<Response> {
  const token = getAccessToken();
  if (!token) return init === undefined ? fetch(input) : fetch(input, init);
  const headers = new Headers(init?.headers);
  if (token && !headers.has('Authorization') && !headers.has('X-Forja-Token')) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  return fetch(input, { ...(init ?? {}), headers });
}

async function readErrorDetail(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: string };
    return body.detail ?? fallback;
  } catch {
    return fallback;
  }
}

export async function request<T>(path: string, init: RequestInit, errorLabel: string): Promise<T> {
  const res = await apiFetch(`${API_BASE}${path}`, init);
  if (!res.ok) {
    const detail = await readErrorDetail(res, `${errorLabel}: ${res.status}`);
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}
