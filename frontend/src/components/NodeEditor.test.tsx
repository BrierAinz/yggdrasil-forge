import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import NodeEditor, { describeNodeInputs, coerceLiteral, isPlaceholderString, placeholderName } from './NodeEditor';
import type { ComfyNode } from './NodeEditor';

interface NodeLike {
  inputs: Record<string, unknown>;
  class_type: string;
  _meta?: { title?: string };
}

function makeNode(inputs: Record<string, unknown>): NodeLike {
  return {
    class_type: 'KSampler',
    _meta: { title: 'KSampler' },
    inputs,
  };
}

describe('NodeEditor helpers', () => {
  it('isPlaceholderString reconoce strings «name»', () => {
    expect(isPlaceholderString('«foo»')).toBe(true);
    expect(isPlaceholderString('«positive_prompt»')).toBe(true);
    expect(isPlaceholderString('plain string')).toBe(false);
    expect(isPlaceholderString('«with-dash»')).toBe(false);
    expect(isPlaceholderString(42)).toBe(false);
  });

  it('placeholderName extrae el nombre del marcador', () => {
    expect(placeholderName('«seed»')).toBe('seed');
    expect(placeholderName('no')).toBeNull();
    expect(placeholderName(123)).toBeNull();
  });

  it('describeNodeInputs devuelve rows ordenados alfabeticamente', () => {
    const node = makeNode({
      steps: 28,
      text: 'hello',
      clip: ['1', 1],
      seed_ref: '«seed»',
    });
    const rows = describeNodeInputs(node as ComfyNode);
    const keys = rows.map((r) => r.key);
    expect(keys).toEqual(['clip', 'seed_ref', 'steps', 'text']);
    const clipRow = rows.find((r) => r.key === 'clip')!;
    expect(clipRow.kind).toBe('connection');
    const seedRow = rows.find((r) => r.key === 'seed_ref')!;
    expect(seedRow.kind).toBe('placeholder');
    expect(seedRow.displayValue).toBe('seed');
  });

  it('coerceLiteral preserva el tipo original', () => {
    expect(coerceLiteral('42', 0)).toBe(42);
    expect(coerceLiteral('abc', 0)).toBe(0); // invalido -> original
    expect(coerceLiteral('true', false)).toBe(true);
    expect(coerceLiteral('false', true)).toBe(false);
    expect(coerceLiteral('other', true)).toBe(true); // no togglea silenciosamente
    expect(coerceLiteral('hi', 'whatever')).toBe('hi');
  });
});

describe('NodeEditor render', () => {
  it('muestra inputs editables para literales (string/number/bool)', () => {
    const node = makeNode({
      text: 'hello world',
      steps: 28,
      denoise: true,
    });
    render(<NodeEditor nodeId="4" node={node as ComfyNode} onChange={() => {}} />);

    expect(screen.getByTestId('input-text')).toBeInTheDocument();
    expect(screen.getByTestId('input-text')).toHaveValue('hello world');
    expect(screen.getByTestId('input-steps')).toBeInTheDocument();
    expect(screen.getByTestId('input-steps')).toHaveValue(28);
    expect(screen.getByTestId('input-denoise')).toBeInTheDocument();
    expect(screen.getByTestId('input-denoise')).toBeChecked();
  });

  it('renderiza conexiones y placeholders como read-only (sin <input>)', () => {
    const node = makeNode({
      clip: ['1', 1],
      model: ['1', 0],
      seed_ref: '«seed»',
      positive_prompt_ref: '«positive_prompt»',
    });
    render(<NodeEditor nodeId="2" node={node as ComfyNode} onChange={() => {}} />);

    const placeholders = screen.getAllByTestId(/^placeholder-/);
    expect(placeholders).toHaveLength(2);
    // Filas ordenadas alfabeticamente: positive_prompt_ref antes que seed_ref.
    expect(placeholders[0].textContent).toBe('{{positive_prompt}}');
    expect(placeholders[1].textContent).toBe('{{seed}}');
    placeholders.forEach((el) => {
      expect(el.querySelector('input')).toBeNull();
    });

    const connections = screen.getAllByTestId(/^connection-/);
    expect(connections).toHaveLength(2);
    connections.forEach((el) => {
      expect(el.querySelector('input')).toBeNull();
    });
  });

  it('editar un literal invoca onChange con (nodeId, key, rawValue)', () => {
    const onChange = vi.fn();
    const node = makeNode({
      text: 'old',
      steps: 20,
      denoise: false,
    });
    render(<NodeEditor nodeId="4" node={node as ComfyNode} onChange={onChange} />);

    fireEvent.change(screen.getByTestId('input-text'), { target: { value: 'new prompt' } });
    expect(onChange).toHaveBeenCalledWith('4', 'text', 'new prompt');

    fireEvent.change(screen.getByTestId('input-steps'), { target: { value: '40' } });
    expect(onChange).toHaveBeenCalledWith('4', 'steps', '40');

    fireEvent.click(screen.getByTestId('input-denoise'));
    expect(onChange).toHaveBeenCalledWith('4', 'denoise', 'true');
  });

  it('muestra el class_type como chip y el id del nodo', () => {
    const node = makeNode({ text: 'x' });
    render(<NodeEditor nodeId="42" node={node as ComfyNode} onChange={() => {}} />);
    // Aparece dos veces: en el <h3> del titulo y en el chip del subtitulo.
    expect(screen.getAllByText('KSampler').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/id: 42/)).toBeInTheDocument();
  });
});
