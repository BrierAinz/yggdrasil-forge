import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SecurityCenter from './SecurityCenter';

const mocks = vi.hoisted(() => ({
  fetchSecurityStatus: vi.fn(),
  fetchSecurityAudit: vi.fn(),
  securitySessionConnected: vi.fn(),
  connectSecuritySession: vi.fn(),
  disconnectSecuritySession: vi.fn(),
}));

vi.mock('../api', () => mocks);

beforeEach(() => {
  Object.values(mocks).forEach((mock) => mock.mockReset());
  mocks.securitySessionConnected.mockReturnValue(false);
  mocks.fetchSecurityStatus.mockResolvedValue({
    mode: 'local',
    valid: true,
    allowed_origins: ['http://localhost:5173'],
    allowed_hosts: ['localhost'],
    max_json_bytes: 2 * 1024 * 1024,
    max_upload_bytes: 132 * 1024 * 1024,
    token_configured: false,
    recommendations: ['En modo local, solo puedes hacer cambios desde este equipo.'],
    mutation_auth_required: false,
    lan_ready: false,
    audit: { events: 1, denied: 0, latest_event_iso: '2026-08-04T12:00:00Z' },
  });
  mocks.fetchSecurityAudit.mockResolvedValue([{
    event_id: 'event-1',
    event_type: 'http.mutation',
    actor: 'local:loopback',
    action: 'PUT',
    target: '/api/v1/settings',
    outcome: 'succeeded',
    request_id: 'request-1',
    details: { status_code: 200 },
    created_iso: '2026-08-04T12:00:00Z',
  }]);
});

describe('SecurityCenter', () => {
  it('muestra postura, límites y journal sin exponer un token', async () => {
    render(<SecurityCenter />);

    expect(await screen.findByText('SOLO ESTE EQUIPO')).toBeInTheDocument();
    expect(screen.getByText('2.0 MiB')).toBeInTheDocument();
    expect(screen.getByText('PUT /api/v1/settings')).toBeInTheDocument();
    expect(screen.getByText('OK')).toBeInTheDocument();
  });

  it('conecta un token sólo para la sesión y recarga el journal', async () => {
    const onToast = vi.fn();
    render(<SecurityCenter onToast={onToast} />);
    await screen.findByText('SOLO ESTE EQUIPO');

    fireEvent.change(screen.getByLabelText('Token LAN'), { target: { value: 'session-secret' } });
    fireEvent.click(screen.getByRole('button', { name: 'Usar durante esta sesión' }));

    expect(mocks.connectSecuritySession).toHaveBeenCalledWith('session-secret');
    expect(onToast).toHaveBeenCalledWith('Token activo sólo durante esta sesión', 'ok');
    await waitFor(() => expect(mocks.fetchSecurityStatus).toHaveBeenCalledTimes(2));
  });
});
