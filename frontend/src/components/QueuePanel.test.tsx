import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, waitFor, fireEvent } from '@testing-library/react';
import QueuePanel from './QueuePanel';

const mocks = vi.hoisted(() => ({
  fetchQueue: vi.fn(),
  cancelJob: vi.fn(),
  cancelAllJobs: vi.fn(),
  fetchHistory: vi.fn(),
  submitGeneration: vi.fn(),
}));

vi.mock('../api', () => ({
  fetchQueue: mocks.fetchQueue,
  cancelJob: mocks.cancelJob,
  cancelAllJobs: mocks.cancelAllJobs,
  fetchHistory: mocks.fetchHistory,
  submitGeneration: mocks.submitGeneration,
}));

const RUNNING_ID = '11111111-2222-3333-4444-555555555555';
const PENDING_ID = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee';

describe('QueuePanel', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.fetchQueue.mockReset();
    mocks.cancelJob.mockReset();
    mocks.cancelAllJobs.mockReset();
    mocks.fetchHistory.mockReset();
    mocks.submitGeneration.mockReset();
    mocks.fetchQueue.mockResolvedValue({ running: [RUNNING_ID], pending: [PENDING_ID] });
    mocks.cancelJob.mockResolvedValue({ cancelled: true });
    mocks.cancelAllJobs.mockResolvedValue({ cancelled: [PENDING_ID], interrupted: true });
    mocks.fetchHistory.mockResolvedValue([]);
    mocks.submitGeneration.mockResolvedValue({ prompt_id: 'nuevo-id' });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('muestra los IDs acortados y el estado de cada trabajo', async () => {
    render(<QueuePanel onToast={() => {}} />);

    await waitFor(() => {
      expect(screen.getByText(/11111111…/)).toBeInTheDocument();
    });

    expect(screen.getByText(/aaaaaaaa…/)).toBeInTheDocument();
    expect(screen.getAllByText(/en ejecución/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/pendiente/i).length).toBeGreaterThanOrEqual(1);
  });

  it('click en cancelar invoca cancelJob con el id completo', async () => {
    render(<QueuePanel onToast={() => {}} />);

    await waitFor(() => {
      expect(screen.getByText(/11111111…/)).toBeInTheDocument();
    });

    // Título exacto "Cancelar" (las filas), no el "Cancelar todos..." del header.
    const cancelButtons = screen.getAllByTitle('Cancelar');
    fireEvent.click(cancelButtons[0]);

    await waitFor(() => {
      expect(mocks.cancelJob).toHaveBeenCalled();
    });

    expect(mocks.cancelJob.mock.calls[0][0]).toBe(RUNNING_ID);
  });

  it('Cancelar todo pide confirmación y recién al segundo click llama cancelAllJobs', async () => {
    const onToast = vi.fn();
    render(<QueuePanel onToast={onToast} />);

    const btn = await screen.findByRole('button', { name: /cancelar todo/i });
    fireEvent.click(btn);
    expect(mocks.cancelAllJobs).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: /¿confirmar\?/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /¿confirmar\?/i }));
    await waitFor(() => {
      expect(mocks.cancelAllJobs).toHaveBeenCalledTimes(1);
    });
    expect(onToast).toHaveBeenCalledWith(
      expect.stringMatching(/cola vaciada.*interrupción solicitada/i),
      'ok',
    );
  });

  it('priorizar un pendiente lo cancela y re-encola con priority front y su misma seed', async () => {
    mocks.fetchHistory.mockResolvedValue([
      {
        prompt_id: PENDING_ID,
        params: { prompt: 'gato', seed: 777, model: 'sdxl-base' },
        created_iso: '2026-07-18T19:00:00',
      },
    ]);
    const onToast = vi.fn();
    render(<QueuePanel onToast={onToast} />);

    const upBtn = await screen.findByTitle(/re-encolar al frente/i);
    fireEvent.click(upBtn);

    await waitFor(() => {
      expect(mocks.submitGeneration).toHaveBeenCalledTimes(1);
    });
    expect(mocks.cancelJob).toHaveBeenCalledWith(PENDING_ID);
    const body = mocks.submitGeneration.mock.calls[0][0];
    expect(body.priority).toBe('front');
    expect(body.seed).toBe(777);
    expect(onToast).toHaveBeenCalledWith(expect.stringMatching(/re-encolado al frente/i), 'ok');
  });

  it('priorizar sin entrada en el historial emite toast de error y no re-encola', async () => {
    mocks.fetchHistory.mockResolvedValue([]);
    const onToast = vi.fn();
    render(<QueuePanel onToast={onToast} />);

    const upBtn = await screen.findByTitle(/re-encolar al frente/i);
    fireEvent.click(upBtn);

    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith(expect.stringMatching(/sin parámetros/i), 'error');
    });
    expect(mocks.submitGeneration).not.toHaveBeenCalled();
  });

  it('el sondeo fallido muestra estado inline y NO dispara toasts', async () => {
    // Con ComfyUI apagado (el estado normal hasta levantarlo) cada poll
    // fallaba y disparaba un toast: uno cada 3 segundos mientras la pestaña
    // estuviera abierta. El fallo del sondeo de fondo se degrada al panel;
    // el toast queda para acciones que inicia el usuario.
    mocks.fetchQueue.mockRejectedValue(new Error('Error al consultar cola: 503'));
    const onToast = vi.fn();
    render(<QueuePanel onToast={onToast} />);

    await waitFor(() => {
      expect(screen.getByText(/No se pudo consultar la cola/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/503/)).toBeInTheDocument();

    // Dejar pasar varios ciclos de poll: sigue sin haber NINGÚN toast.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(onToast).not.toHaveBeenCalled();
  });

  it('cuando ComfyUI vuelve, el estado inline desaparece solo', async () => {
    mocks.fetchQueue.mockRejectedValueOnce(new Error('Error al consultar cola: 503'));
    render(<QueuePanel onToast={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText(/No se pudo consultar la cola/i)).toBeInTheDocument();
    });

    // El siguiente poll (mock por defecto) responde bien.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3_500);
    });
    await waitFor(() => {
      expect(screen.queryByText(/No se pudo consultar la cola/i)).toBeNull();
    });
    expect(screen.getByText(`${RUNNING_ID.slice(0, 8)}…`)).toBeInTheDocument();
  });
});
