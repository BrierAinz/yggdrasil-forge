import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import SettingsPanel from './SettingsPanel';

vi.mock('../api', () => ({
  fetchSettings: vi.fn(async () => ({
    comfyui_url: 'http://127.0.0.1:8188',
    output_dir: 'data/comfyui_output',
    vram_tier: '8gb',
  })),
  updateSettings: vi.fn(async (payload) => ({
    ...payload,
    comfyui_url: payload.comfyui_url ?? '',
    output_dir: payload.output_dir ?? '',
    vram_tier: payload.vram_tier ?? '4gb',
  })),
}));

describe('SettingsPanel', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('carga y muestra los ajustes iniciales', async () => {
    const { fetchSettings } = await import('../api');
    render(<SettingsPanel />);

    await waitFor(() => {
      expect(fetchSettings).toHaveBeenCalled();
    });

    expect(screen.getByDisplayValue('http://127.0.0.1:8188')).toBeInTheDocument();
    expect(screen.getByDisplayValue('data/comfyui_output')).toBeInTheDocument();
    expect(screen.getByDisplayValue('8 GB — SDXL')).toBeInTheDocument();
  });

  it('guarda los ajustes editados al enviar el formulario', async () => {
    const { fetchSettings, updateSettings } = await import('../api');
    const onToast = vi.fn();
    render(<SettingsPanel onToast={onToast} />);

    await waitFor(() => {
      expect(fetchSettings).toHaveBeenCalled();
    });

    const urlInput = screen.getByPlaceholderText('http://127.0.0.1:8188 (default)');
    fireEvent.change(urlInput, { target: { value: 'http://localhost:8288' } });

    const outputInput = screen.getByPlaceholderText('default: data/comfyui_output');
    fireEvent.change(outputInput, { target: { value: '/tmp/salida' } });

    fireEvent.click(screen.getByRole('button', { name: /guardar/i }));

    await waitFor(() => {
      expect(updateSettings).toHaveBeenCalled();
    });

    expect(updateSettings).toHaveBeenCalledWith({
      comfyui_url: 'http://localhost:8288',
      output_dir: '/tmp/salida',
      vram_tier: '8gb',
    });
    expect(onToast).toHaveBeenCalledWith('Ajustes guardados', 'ok');
  });

  it('cambia el tier de VRAM y lo envía al guardar', async () => {
    const { fetchSettings, updateSettings } = await import('../api');
    render(<SettingsPanel />);

    await waitFor(() => {
      expect(fetchSettings).toHaveBeenCalled();
    });

    const select = screen.getByDisplayValue('8 GB — SDXL');
    fireEvent.change(select, { target: { value: '24gb' } });

    fireEvent.click(screen.getByRole('button', { name: /guardar/i }));

    await waitFor(() => {
      expect(updateSettings).toHaveBeenCalled();
    });

    expect(updateSettings).toHaveBeenCalledWith({
      comfyui_url: 'http://127.0.0.1:8188',
      output_dir: 'data/comfyui_output',
      vram_tier: '24gb',
    });
  });

  it('notifica error cuando fetchSettings falla', async () => {
    const { fetchSettings } = await import('../api');
    (fetchSettings as any).mockRejectedValueOnce(new Error('Servidor no disponible'));
    const onToast = vi.fn();
    render(<SettingsPanel onToast={onToast} />);

    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith('Servidor no disponible', 'error');
    });
  });
});
