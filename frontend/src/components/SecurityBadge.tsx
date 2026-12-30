import { useEffect, useState } from 'react';

import { type SecurityStatus, fetchSecurityStatus } from '../api';

interface SecurityBadgeProps {
  onOpen: () => void;
}

const SecurityBadge: React.FC<SecurityBadgeProps> = ({ onOpen }) => {
  const [status, setStatus] = useState<SecurityStatus | null>(null);
  const [offline, setOffline] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const refresh = async () => {
      try {
        const next = await fetchSecurityStatus();
        if (!cancelled) {
          setStatus(next);
          setOffline(false);
        }
      } catch {
        if (!cancelled) setOffline(true);
      }
    };
    void refresh();
    const timer = window.setInterval(refresh, 30_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  const state = offline ? 'offline' : !status?.valid ? 'warning' : status.lan_ready ? 'lan' : 'local';
  const label = offline
    ? 'API sin respuesta'
    : status?.lan_ready
      ? 'LAN protegida'
      : status?.mode === 'local'
        ? 'Local protegido'
        : 'Revisar seguridad';

  return (
    <button
      type="button"
      className={`security-badge security-badge--${state}`}
      onClick={onOpen}
      aria-label={`${label}. Abrir Centro de Seguridad`}
      title="Centro de Seguridad"
    >
      <span className="security-badge__pulse" aria-hidden="true" />
      <span><strong>{label}</strong><small>{status?.audit.events ?? 0} eventos auditados</small></span>
    </button>
  );
};

export default SecurityBadge;
