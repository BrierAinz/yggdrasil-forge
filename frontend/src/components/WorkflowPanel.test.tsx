import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import WorkflowPanel from './WorkflowPanel';
import type { WorkflowInfo } from '../api';

// Mock ReactFlow so we don't depend on its DOM/SVG machinery in jsdom.
// We expose `onNodeClick` so the test can simulate clicking a node.
vi.mock('@xyflow/react', async () => {
  const React = await import('react');
  const MockReactFlow = (props: {
    nodes: { id: string }[];
    onNodeClick?: (event: unknown, node: { id: string }) => void;
  }) =>
    React.createElement(
      'div',
      { 'data-testid': 'mock-reactflow' },
      props.nodes.map((n) =>
        React.createElement(
          'button',
          {
            key: n.id,
            'data-testid': `node-${n.id}`,
            onClick: () => props.onNodeClick?.({}, { id: n.id }),
          },
          n.id
        )
      )
    );
  return {
    ReactFlow: MockReactFlow,
    Background: () => null,
    Controls: () => null,
    Handle: () => null,
    Position: { Left: 'left', Right: 'right', Top: 'top', Bottom: 'bottom' },
  };
});

const workflows: WorkflowInfo[] = [
  { name: 'txt2img_base', builtin: true, has_placeholders: true },
  { name: 'my_custom', builtin: false, has_placeholders: false },
];

const fakeGraph = {
  '4': {
    class_type: 'KSampler',
    _meta: { title: 'KSampler' },
    inputs: {
      seed: '{{seed}}',
      steps: 28,
      cfg: 7,
      sampler_name: 'euler_ancestral',
      model: ['1', 0],
    },
  },
  '1': {
    class_type: 'CheckpointLoaderSimple',
    _meta: { title: 'Load Checkpoint' },
    inputs: { ckpt_name: '{{model}}' },
  },
};

const fetchWorkflowMock = vi.fn(async (name: string) => ({
  name,
  builtin: name !== 'my_custom',
  // El backend sirve el contenido crudo del archivo tal cual. El panel
  // aplica prepareContent() que reescribe {{name}} -> «name» en el texto.
  content: JSON.stringify(fakeGraph, null, 2),
}));
const createWorkflowMock = vi.fn(async (name: string, graph: unknown) => ({
  name,
  builtin: false,
  content: JSON.stringify(graph, null, 2),
}));
const runWorkflowMock = vi.fn(async (name: string) => ({ prompt_id: `pid-${name}-123` }));
const fetchWorkflowsMock = vi.fn(async () => workflows);

vi.mock('../api', () => ({
  fetchWorkflows: () => fetchWorkflowsMock(),
  fetchWorkflow: (name: string) => fetchWorkflowMock(name),
  createWorkflow: (name: string, graph: unknown) => createWorkflowMock(name, graph),
  runWorkflow: (name: string) => runWorkflowMock(name),
}));

describe('WorkflowPanel (integration)', () => {
  beforeEach(() => {
    fetchWorkflowMock.mockClear();
    createWorkflowMock.mockClear();
    runWorkflowMock.mockClear();
    fetchWorkflowsMock.mockClear();
  });

  it('carga el workflow seleccionado y al clickear un nodo renderiza su editor', async () => {
    render(<WorkflowPanel onToast={() => {}} />);

    await waitFor(() => {
      expect(screen.getByRole('option', { name: /txt2img_base/ })).toBeInTheDocument();
    });

    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'txt2img_base' } });

    await waitFor(() => {
      expect(screen.getByTestId('mock-reactflow')).toBeInTheDocument();
    });
    expect(fetchWorkflowMock).toHaveBeenCalledWith('txt2img_base');

    // Click on node 4
    fireEvent.click(screen.getByTestId('node-4'));

    await waitFor(() => {
      expect(screen.getByTestId('placeholder-seed')).toBeInTheDocument();
    });
    expect(screen.getByTestId('input-steps')).toHaveValue(28);
    expect(screen.getByTestId('placeholder-seed').textContent).toBe('{{seed}}');
    // The connection "model" should be rendered read-only
    expect(screen.getByTestId('connection-model').textContent).toBe('[1, 0]');
  });

  it('editar un literal actualiza el grafo en memoria y habilita Guardar', async () => {
    const onToast = vi.fn();
    render(<WorkflowPanel onToast={onToast} />);

    await waitFor(() => screen.getByRole('option', { name: /my_custom/ }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'my_custom' } });

    await waitFor(() => screen.getByTestId('node-4'));
    fireEvent.click(screen.getByTestId('node-4'));

    const stepsInput = await screen.findByTestId('input-steps');
    expect(stepsInput).toHaveValue(28);

    // Antes de editar: Guardar deshabilitado (no hay cambios)
    const saveBtn = screen.getByRole('button', { name: 'Guardar' });
    expect(saveBtn).toBeDisabled();

    fireEvent.change(stepsInput, { target: { value: '40' } });

    await waitFor(() => {
      expect(saveBtn).not.toBeDisabled();
    });
    expect(screen.getByText('cambios sin guardar')).toBeInTheDocument();
  });

  it('Guardar invoca createWorkflow y Ejecutar invoca runWorkflow', async () => {
    const onToast = vi.fn();
    render(<WorkflowPanel onToast={onToast} />);

    await waitFor(() => screen.getByRole('option', { name: /my_custom/ }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'my_custom' } });
    await waitFor(() => screen.getByTestId('node-4'));
    fireEvent.click(screen.getByTestId('node-4'));

    // Edit steps so the graph is dirty
    fireEvent.change(screen.getByTestId('input-steps'), { target: { value: '40' } });

    fireEvent.click(screen.getByRole('button', { name: 'Guardar' }));

    await waitFor(() => {
      expect(createWorkflowMock).toHaveBeenCalledTimes(1);
    });
    const callArgs = createWorkflowMock.mock.calls[0] as [string, Record<string, { inputs: Record<string, unknown> }>];
    expect(callArgs[0]).toBe('my_custom');
    expect(callArgs[1]['4'].inputs).toMatchObject({ steps: 40 });
    // Placeholders round-trip back to {{name}} form
    expect(callArgs[1]['4'].inputs.seed).toBe('{{seed}}');
    expect(callArgs[1]['1'].inputs.ckpt_name).toBe('{{model}}');

    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith(expect.stringContaining('actualizado'), 'ok');
    });

    // Run
    fireEvent.click(screen.getByRole('button', { name: 'Ejecutar' }));
    await waitFor(() => {
      expect(runWorkflowMock).toHaveBeenCalledWith('my_custom');
    });
    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith(expect.stringContaining('pid-my_custom'), 'ok');
    });
  });

  it('Ejecutar con placeholders propaga el error 422 al toast', async () => {
    runWorkflowMock.mockRejectedValueOnce(new Error('Este workflow tiene placeholders; ejecutalo desde el formulario'));
    const onToast = vi.fn();
    render(<WorkflowPanel onToast={onToast} />);

    await waitFor(() => screen.getByRole('option', { name: /txt2img_base/ }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'txt2img_base' } });
    await waitFor(() => screen.getByTestId('node-4'));

    fireEvent.click(screen.getByRole('button', { name: 'Ejecutar' }));
    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith(
        expect.stringContaining('placeholders'),
        'error'
      );
    });
  });
});
