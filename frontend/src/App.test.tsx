import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import App from './App';

vi.mock('./api', () => ({ fetchQueue: vi.fn(async () => ({ running: [], pending: [] })) }));
vi.mock('./components/AtelierPanel', () => ({ default: () => <div>Panel Taller</div> }));
vi.mock('./components/GenerationForm', () => ({ default: () => <div>Formulario Crear</div> }));
vi.mock('./components/ProgressPanel', () => ({ default: () => null }));
vi.mock('./components/Gallery', () => ({ default: () => <div>Panel Galería</div> }));
vi.mock('./components/QueuePanel', () => ({ default: () => <div>Panel Cola</div> }));
vi.mock('./components/DiagnosticsPanel', () => ({ default: () => <div>Panel Diagnóstico</div> }));
vi.mock('./components/HistoryPanel', () => ({ default: () => <div>Panel Historial</div> }));
vi.mock('./components/ModelManager', () => ({ default: () => <div>Panel Modelos</div> }));
vi.mock('./components/WorkflowPanel', () => ({ default: () => <div>Panel Workflows</div> }));
vi.mock('./components/CanvasPanel', () => ({ default: () => <div>Panel Canvas</div> }));
vi.mock('./components/SettingsPanel', () => ({ default: () => <div>Panel Ajustes</div> }));
vi.mock('./components/SecurityBadge', () => ({ default: ({ onOpen }: { onOpen: () => void }) => <button onClick={onOpen}>Estado seguro</button> }));
vi.mock('./components/SecurityCenter', () => ({ default: () => <div>Centro seguro</div> }));

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

describe('App R7 shell', () => {
  it('expone seis áreas, inicia en Taller y conserva Crear', async () => {
    render(<App />);

    expect(await screen.findByText('Panel Taller')).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Áreas principales' })).toBeInTheDocument();
    expect(screen.getAllByRole('button').filter((button) => button.closest('.command-nav'))).toHaveLength(6);
    expect(screen.getByRole('button', { name: /Demo CPU/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Crear\s*Prompt y variaciones/ }));
    expect(screen.getByText('NUEVA IMAGEN')).toBeInTheDocument();
    expect(screen.getByText('Describe la escena, elige un estilo y genera la imagen.')).toBeInTheDocument();
    expect(screen.getByText('Formulario Crear')).toBeInTheDocument();
    expect(screen.getByText('Panel Galería')).toBeInTheDocument();
  });

  it('cambia de área con 1..5 fuera de campos editables', async () => {
    render(<App />);

    fireEvent.keyDown(window, { key: '3' });
    expect(screen.getByRole('heading', { name: 'Biblioteca' })).toBeInTheDocument();
    expect(await screen.findByText('Panel Galería')).toBeInTheDocument();
  });

  it('abre la paleta con Ctrl+K y navega al Centro de Seguridad', async () => {
    render(<App />);
    await screen.findByText('Panel Taller');

    fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
    expect(screen.getByRole('dialog', { name: 'Paleta de comandos' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('option', { name: /Centro de Seguridad/ }));

    expect(screen.getByText('Centro seguro')).toBeInTheDocument();
    expect(screen.getByText('Panel Ajustes')).toBeInTheDocument();
  });
});
