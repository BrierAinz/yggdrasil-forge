import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import CharacterSaveForm from './CharacterSaveForm';

const defaultProps = () => ({
  resumen: 'Checkpoint: sdxl-base + 2 LoRAs',
  onSave: vi.fn(),
  onCancel: vi.fn(),
});

describe('CharacterSaveForm', () => {
  it('el botón guardar arranca deshabilitado (nombre vacío)', () => {
    render(<CharacterSaveForm {...defaultProps()} />);
    expect(screen.getByRole('button', { name: 'Guardar personaje' })).toBeDisabled();
  });

  it('al escribir un nombre, el botón se habilita', () => {
    render(<CharacterSaveForm {...defaultProps()} />);
    fireEvent.change(screen.getByLabelText('Nombre del personaje'), {
      target: { value: 'Moonfern' },
    });
    expect(screen.getByRole('button', { name: 'Guardar personaje' })).toBeEnabled();
  });

  it('guardar llama onSave con los 3 campos trimeados', () => {
    const props = defaultProps();
    render(<CharacterSaveForm {...props} />);
    fireEvent.change(screen.getByLabelText('Nombre del personaje'), {
      target: { value: '  Moonfern  ' },
    });
    fireEvent.change(screen.getByLabelText('Trigger del personaje'), {
      target: { value: '  moonfern_xl  ' },
    });
    fireEvent.change(screen.getByLabelText('Descripción del personaje'), {
      target: { value: '  guerrera nórdica  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar personaje' }));
    expect(props.onSave).toHaveBeenCalledWith({
      name: 'Moonfern',
      trigger: 'moonfern_xl',
      description: 'guerrera nórdica',
    });
  });

  it('cancelar llama onCancel', () => {
    const props = defaultProps();
    render(<CharacterSaveForm {...props} />);
    fireEvent.click(screen.getByRole('button', { name: 'Cancelar' }));
    expect(props.onCancel).toHaveBeenCalledTimes(1);
    expect(props.onSave).not.toHaveBeenCalled();
  });

  it('Enter en el input de nombre guarda', () => {
    const props = defaultProps();
    render(<CharacterSaveForm {...props} />);
    const input = screen.getByLabelText('Nombre del personaje');
    fireEvent.change(input, { target: { value: 'Moonfern' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(props.onSave).toHaveBeenCalledWith({
      name: 'Moonfern',
      trigger: '',
      description: '',
    });
  });

  it('Escape cancela', () => {
    const props = defaultProps();
    render(<CharacterSaveForm {...props} />);
    fireEvent.keyDown(screen.getByLabelText('Nombre del personaje'), { key: 'Escape' });
    expect(props.onCancel).toHaveBeenCalledTimes(1);
    expect(props.onSave).not.toHaveBeenCalled();
  });

  it('con disabled=true el botón guardar sigue deshabilitado aunque haya nombre', () => {
    const props = { ...defaultProps(), disabled: true };
    render(<CharacterSaveForm {...props} />);
    fireEvent.change(screen.getByLabelText('Nombre del personaje'), {
      target: { value: 'Moonfern' },
    });
    expect(screen.getByRole('button', { name: 'Guardar personaje' })).toBeDisabled();
  });

  it('se muestra el texto que llega en `resumen`', () => {
    render(<CharacterSaveForm {...defaultProps()} />);
    expect(screen.getByText('Checkpoint: sdxl-base + 2 LoRAs')).toBeInTheDocument();
  });
});
