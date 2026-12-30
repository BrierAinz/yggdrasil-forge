import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, act } from '@testing-library/react';
import ProgressPanel from './ProgressPanel';

const createMockWebSocket = () => ({
  close: vi.fn(),
  send: vi.fn(),
});

vi.mock('../api', () => ({
  openProgressSocket: vi.fn((promptId: string, onMessage: (ev: any) => void) => {
    const ws = createMockWebSocket();
    (ws as any).simulate = (ev: any) => onMessage(ev);
    return ws;
  }),
}));

describe('ProgressPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('no renderiza nada si no hay promptId', () => {
    const { container } = render(<ProgressPanel promptId={null} onDone={() => {}} />);
    expect(container.firstChild).toBeNull();
  });

  it('muestra el estado inicial de espera en cola', () => {
    render(<ProgressPanel promptId="abc123" onDone={() => {}} />);
    expect(screen.getByText('Progreso')).toBeInTheDocument();
    expect(screen.getByText('⏳ En cola')).toBeInTheDocument();
    expect(screen.getByText('Esperando en cola…')).toBeInTheDocument();
  });

  it('actualiza la barra de progreso al recibir evento de progreso', async () => {
    const { openProgressSocket } = await import('../api');
    render(<ProgressPanel promptId="abc123" onDone={() => {}} />);
    const ws = (openProgressSocket as any).mock.results[0].value;

    act(() => ws.simulate({ type: 'progress', value: 40, max: 100, message: 'Procesando…' }));

    expect(screen.getByText('🔄 Progresando')).toBeInTheDocument();
    expect(screen.getByText('40% (40/100)')).toBeInTheDocument();
    expect(screen.getByText('Procesando…')).toBeInTheDocument();
  });

  it('llama a onDone y cierra el socket cuando termina la ejecución', async () => {
    const onDone = vi.fn();
    const { openProgressSocket } = await import('../api');
    render(<ProgressPanel promptId="abc123" onDone={onDone} />);
    const ws = (openProgressSocket as any).mock.results[0].value;

    act(() => ws.simulate({ type: 'executed', message: 'Listo' }));

    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
    expect(ws.close).toHaveBeenCalled();
  });

  it('cierra el socket al recibir un error', async () => {
    const { openProgressSocket } = await import('../api');
    render(<ProgressPanel promptId="abc123" onDone={() => {}} />);
    const ws = (openProgressSocket as any).mock.results[0].value;

    act(() => ws.simulate({ type: 'error', message: 'Falló' }));

    expect(screen.getByText('❌ Error')).toBeInTheDocument();
    expect(ws.close).toHaveBeenCalled();
  });
});
