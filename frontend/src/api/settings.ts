import { request } from './client';
import type { AppSettings } from './types';

export async function fetchSettings(): Promise<AppSettings> {
  return request<AppSettings>('/settings', { method: 'GET' }, 'Error al cargar ajustes');
}

export async function updateSettings(partial: Partial<AppSettings>): Promise<AppSettings> {
  return request<AppSettings>('/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(partial),
  }, 'Error al guardar ajustes');
}
