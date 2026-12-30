import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import ModelManager from './ModelManager';

vi.mock('../api', () => ({
  searchModels: vi.fn(async () => [
    {
      id: 'stabilityai/stable-diffusion-xl-base-1.0',
      downloads: 12345,
      likes: 678,
      tags: ['diffusers', 'safetensors', 'pytorch'],
    },
  ]),
  startDownload: vi.fn(async () => ({ started: true })),
  fetchDownloads: vi.fn(async () => [
    {
      download_id: 'dl-1',
      filename: 'modelo.safetensors',
      status: 'downloading',
      downloaded_bytes: 512000,
      total_bytes: 1024000,
      error: null,
    },
  ]),
}));

describe('ModelManager', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('carga y muestra el listado inicial de descargas', async () => {
    const { fetchDownloads } = await import('../api');
    render(<ModelManager onToast={() => {}} />);

    await waitFor(() => {
      expect(fetchDownloads).toHaveBeenCalled();
    });

    expect(screen.getByText('modelo.safetensors')).toBeInTheDocument();
  });

  it('busca modelos al escribir y hacer click en Buscar', async () => {
    const { searchModels } = await import('../api');
    render(<ModelManager onToast={() => {}} />);

    const input = screen.getByPlaceholderText('stabilityai/stable-diffusion-xl-base-1.0');
    fireEvent.change(input, { target: { value: 'sdxl' } });
    fireEvent.click(screen.getByRole('button', { name: /buscar/i }));

    await waitFor(() => {
      expect(searchModels).toHaveBeenCalledWith('sdxl');
    });

    expect(screen.getByText('stabilityai/stable-diffusion-xl-base-1.0')).toBeInTheDocument();
  });

  it('usa un resultado de búsqueda y descarga con la URL correcta', async () => {
    const { searchModels, startDownload, fetchDownloads } = await import('../api');
    render(<ModelManager onToast={() => {}} />);

    const input = screen.getByPlaceholderText('stabilityai/stable-diffusion-xl-base-1.0');
    fireEvent.change(input, { target: { value: 'sdxl' } });
    fireEvent.click(screen.getByRole('button', { name: /buscar/i }));

    await waitFor(() => {
      expect(screen.getByText('stabilityai/stable-diffusion-xl-base-1.0')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /usar/i }));

    const urlInput = screen.getByPlaceholderText('https://huggingface.co/.../resolve/main/modelo.safetensors');
    expect(urlInput).toHaveValue('https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/');

    const filenameInput = screen.getByPlaceholderText('modelo.safetensors');
    fireEvent.change(filenameInput, { target: { value: 'mi-modelo.safetensors' } });

    fireEvent.click(screen.getByRole('button', { name: /descargar/i }));

    await waitFor(() => {
      expect(startDownload).toHaveBeenCalledWith(
        'https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/',
        'checkpoint',
        'mi-modelo.safetensors'
      );
    });

    expect((fetchDownloads as any).mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it('refresca el listado de descargas periódicamente', async () => {
    const { fetchDownloads } = await import('../api');
    render(<ModelManager onToast={() => {}} />);

    await waitFor(() => {
      expect(fetchDownloads).toHaveBeenCalled();
    });
    const llamadasAntes = (fetchDownloads as any).mock.calls.length;

    vi.advanceTimersByTime(2100);

    await waitFor(() => {
      expect((fetchDownloads as any).mock.calls.length).toBeGreaterThan(llamadasAntes);
    });
  });
});
