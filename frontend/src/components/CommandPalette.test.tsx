import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import CommandPalette from './CommandPalette';

describe('CommandPalette', () => {
  it('filtra acciones y navega con teclado', () => {
    const onClose = vi.fn();
    const onNavigate = vi.fn();
    render(<CommandPalette queueCount={3} onClose={onClose} onNavigate={onNavigate} onNewOrder={vi.fn()} />);

    const search = screen.getByPlaceholderText('Escribe una acción…');
    fireEvent.change(search, { target: { value: 'seguridad' } });
    fireEvent.keyDown(search, { key: 'Enter' });

    expect(onNavigate).toHaveBeenCalledWith('settings');
    expect(onClose).toHaveBeenCalled();
  });

  it('abre una nueva orden como acción directa', () => {
    const onNewOrder = vi.fn();
    render(<CommandPalette queueCount={0} onClose={vi.fn()} onNavigate={vi.fn()} onNewOrder={onNewOrder} />);

    fireEvent.click(screen.getByRole('option', { name: /Nueva orden de Taller/ }));

    expect(onNewOrder).toHaveBeenCalled();
  });

  it('abre el Vigía desde la búsqueda de diagnóstico', () => {
    const onNavigate = vi.fn();
    render(<CommandPalette queueCount={0} onClose={vi.fn()} onNavigate={onNavigate} onNewOrder={vi.fn()} />);

    const search = screen.getByPlaceholderText('Escribe una acción…');
    fireEvent.change(search, { target: { value: 'vigia' } });
    fireEvent.click(screen.getByRole('option', { name: /Abrir Vigía del sistema/ }));

    expect(onNavigate).toHaveBeenCalledWith('operations');
  });
});
