import { useEffect, useMemo, useState } from 'react';
import {
  ReactFlow,
  Background,
  Controls,
  Node,
  Edge,
  Handle,
  Position,
  NodeProps,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import {
  createWorkflow,
  fetchWorkflow,
  fetchWorkflows,
  runWorkflow,
  WorkflowInfo,
} from '../api';
import NodeEditor from './NodeEditor';

const TRUNCATE = 24;

interface ComfyNode {
  inputs: Record<string, unknown>;
  class_type: string;
  _meta?: { title?: string };
}

type ComfyGraph = Record<string, ComfyNode>;

interface FieldRow {
  key: string;
  value: string;
  placeholder: boolean;
}

type ComfyNodeData = { label: string; fields: FieldRow[]; [key: string]: unknown };

const NAME_RE = /^[a-zA-Z0-9_-]{1,50}$/;
const PLACEHOLDER_RE = /^«(\w+)»$/;

function isConnection(v: unknown): v is [string | number, number] {
  return Array.isArray(v) && v.length === 2 && (typeof v[0] === 'string' || typeof v[0] === 'number') && typeof v[1] === 'number';
}

function isPlaceholderString(v: unknown): boolean {
  return typeof v === 'string' && PLACEHOLDER_RE.test(v);
}

function placeholderName(v: unknown): string | null {
  if (typeof v !== 'string') return null;
  const m = PLACEHOLDER_RE.exec(v);
  return m ? m[1] : null;
}

function stringValue(v: unknown): string {
  if (typeof v === 'string') return v;
  if (typeof v === 'number' || typeof v === 'boolean') return String(v);
  return JSON.stringify(v);
}

function truncate(text: string, max: number): string {
  if (text.length <= max) return text;
  return text.slice(0, max - 1) + '…';
}

function prepareContent(content: string): string {
  return content
    .replace(/"\{\{(\w+)\}\}"/g, '"«$1»"')
    .replace(/\{\{(\w+)\}\}/g, '"«$1»"');
}

function graphHasPlaceholders(graph: ComfyGraph): boolean {
  for (const node of Object.values(graph)) {
    for (const v of Object.values(node.inputs)) {
      if (isPlaceholderString(v)) return true;
    }
  }
  return false;
}

function coerceLiteral(raw: string, original: unknown): unknown {
  if (typeof original === 'boolean') {
    if (raw === 'true') return true;
    if (raw === 'false') return false;
    return original;
  }
  if (typeof original === 'number') {
    const n = Number(raw);
    return Number.isFinite(n) ? n : original;
  }
  return raw;
}

function encodeGraphForSave(graph: ComfyGraph): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [id, node] of Object.entries(graph)) {
    const inputs: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(node.inputs)) {
      const name = placeholderName(v);
      inputs[k] = name ? `{{${name}}}` : v;
    }
    out[id] = {
      inputs,
      class_type: node.class_type,
      ...(node._meta ? { _meta: node._meta } : {}),
    };
  }
  return out;
}

function buildReactFlowNodesEdges(graph: ComfyGraph): { nodes: Node<ComfyNodeData>[]; edges: Edge[] } {
  const ids = Object.keys(graph);
  const depths = new Map<string, number>();

  function depth(id: string): number {
    if (depths.has(id)) return depths.get(id)!;
    const node = graph[id];
    if (!node) return 0;
    let maxParent = -1;
    for (const v of Object.values(node.inputs)) {
      if (isConnection(v)) {
        const parent = String(v[0]);
        maxParent = Math.max(maxParent, depth(parent));
      }
    }
    const d = maxParent === -1 ? 0 : maxParent + 1;
    depths.set(id, d);
    return d;
  }

  ids.forEach((id) => depth(id));

  const byDepth = new Map<number, string[]>();
  ids.forEach((id) => {
    const d = depths.get(id) ?? 0;
    if (!byDepth.has(d)) byDepth.set(d, []);
    byDepth.get(d)!.push(id);
  });

  const nodes: Node<ComfyNodeData>[] = [];
  const edges: Edge[] = [];

  for (const [d, idsAtDepth] of byDepth.entries()) {
    idsAtDepth.forEach((id, index) => {
      const node = graph[id];
      const fields: FieldRow[] = Object.entries(node.inputs)
        .filter(([, v]) => !isConnection(v))
        .map(([k, v]) => {
          const s = stringValue(v);
          const placeholder = isPlaceholderString(v);
          return { key: k, value: truncate(s, TRUNCATE), placeholder };
        });

      nodes.push({
        id,
        type: 'comfyNode',
        position: { x: d * 300, y: index * 160 },
        data: {
          label: node._meta?.title ?? node.class_type,
          fields,
        },
      });

      for (const [k, v] of Object.entries(node.inputs)) {
        if (isConnection(v)) {
          edges.push({
            id: `${String(v[0])}-${id}-${k}`,
            source: String(v[0]),
            target: id,
            label: k,
            animated: true,
          });
        }
      }
    });
  }

  return { nodes, edges };
}

function ComfyNodeComponent({ data }: NodeProps<Node<ComfyNodeData>>) {
  const label = data.label;
  const fields = data.fields;

  return (
    <div className="comfy-node" style={{ minWidth: 180, maxWidth: 260, padding: 8, border: '1px solid #444', borderRadius: 6, background: '#1e1e1e', color: '#eee', fontSize: 12 }}>
      <Handle type="target" position={Position.Left} style={{ width: 8, height: 8, background: '#888' }} />
      <div style={{ fontWeight: 600, marginBottom: 6, borderBottom: '1px solid #444', paddingBottom: 4 }}>{label}</div>
      <ul style={{ margin: 0, padding: 0, listStyle: 'none' }}>
        {fields.map((f) => (
          <li key={f.key} style={{ display: 'flex', justifyContent: 'space-between', gap: 8, marginBottom: 2 }}>
            <span style={{ opacity: 0.7 }}>{f.key}</span>
            <span style={{ color: f.placeholder ? '#22d3ee' : '#eee', fontStyle: f.placeholder ? 'italic' : 'normal' }}>
              {f.value}
            </span>
          </li>
        ))}
      </ul>
      <Handle type="source" position={Position.Right} style={{ width: 8, height: 8, background: '#888' }} />
    </div>
  );
}

const nodeTypes = { comfyNode: ComfyNodeComponent };

export interface WorkflowPanelProps {
  onToast?: (msg: string, kind: 'ok' | 'error') => void;
}

export default function WorkflowPanel({ onToast }: WorkflowPanelProps) {
  const [workflows, setWorkflows] = useState<WorkflowInfo[]>([]);
  const [selected, setSelected] = useState<string>('');
  const [graph, setGraph] = useState<ComfyGraph | null>(null);
  const [savedSnapshot, setSavedSnapshot] = useState<string>('');
  const [builtin, setBuiltin] = useState<boolean>(false);
  const [selectedNodeId, setSelectedNodeId] = useState<string>('');
  const [error, setError] = useState<string>('');
  const [saveAsName, setSaveAsName] = useState<string>('');
  const [showSaveAs, setShowSaveAs] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [running, setRunning] = useState<boolean>(false);

  useEffect(() => {
    fetchWorkflows().then(setWorkflows).catch((e) => setError(String(e.message ?? e)));
  }, []);

  useEffect(() => {
    if (!selected) {
      setGraph(null);
      setSavedSnapshot('');
      setBuiltin(false);
      setSelectedNodeId('');
      return;
    }
    fetchWorkflow(selected)
      .then((wf) => {
        const prepared = prepareContent(wf.content);
        const parsed: ComfyGraph = JSON.parse(prepared);
        setGraph(parsed);
        setSavedSnapshot(JSON.stringify(parsed));
        setBuiltin(wf.builtin);
        setSelectedNodeId('');
        setError('');
      })
      .catch((e) => setError(`Error al parsear workflow: ${e.message ?? e}`));
  }, [selected]);

  const { nodes, edges } = useMemo(() => {
    if (!graph) return { nodes: [] as Node<ComfyNodeData>[], edges: [] as Edge[] };
    return buildReactFlowNodesEdges(graph);
  }, [graph]);

  const options = useMemo(
    () =>
      workflows.map((w) => ({
        value: w.name,
        label: w.builtin ? `${w.name} 🔒` : w.name,
      })),
    [workflows]
  );

  const dirty = graph != null && JSON.stringify(graph) !== savedSnapshot;
  const hasPlaceholders = graph != null && graphHasPlaceholders(graph);
  const selectedNode = selectedNodeId && graph ? graph[selectedNodeId] : undefined;

  const updateInput = (nodeId: string, key: string, rawValue: string) => {
    if (!graph) return;
    const node = graph[nodeId];
    if (!node) return;
    const original = node.inputs[key];
    if (original === undefined) return;
    setGraph({
      ...graph,
      [nodeId]: {
        ...node,
        inputs: {
          ...node.inputs,
          [key]: coerceLiteral(rawValue, original),
        },
      },
    });
  };

  const handleSaveAs = async () => {
    if (!graph) return;
    const name = saveAsName.trim();
    if (!NAME_RE.test(name)) {
      onToast?.('Nombre inválido (^[a-zA-Z0-9_-]{1,50}$)', 'error');
      return;
    }
    setSaving(true);
    try {
      const saved = await createWorkflow(name, encodeGraphForSave(graph));
      onToast?.(`Workflow "${saved.name}" guardado`, 'ok');
      setShowSaveAs(false);
      setSaveAsName('');
      const list = await fetchWorkflows();
      setWorkflows(list);
      setSelected(saved.name);
    } catch (e: any) {
      onToast?.(e?.message ?? 'Error al guardar workflow', 'error');
    } finally {
      setSaving(false);
    }
  };

  const handleSave = async () => {
    if (!graph || !selected) return;
    setSaving(true);
    try {
      const saved = await createWorkflow(selected, encodeGraphForSave(graph));
      onToast?.(`Workflow "${saved.name}" actualizado`, 'ok');
      setSavedSnapshot(JSON.stringify(graph));
      const list = await fetchWorkflows();
      setWorkflows(list);
    } catch (e: any) {
      onToast?.(e?.message ?? 'Error al guardar workflow', 'error');
    } finally {
      setSaving(false);
    }
  };

  const handleRun = async () => {
    if (!selected) return;
    setRunning(true);
    try {
      const result = await runWorkflow(selected);
      onToast?.(`Ejecutando: ${result.prompt_id}`, 'ok');
    } catch (e: any) {
      onToast?.(e?.message ?? 'Error al ejecutar workflow', 'error');
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="workflow-panel">
      <div className="workflow-controls">
        <label className="workflow-select">
          <span>Workflow</span>
          <select value={selected} onChange={(e) => setSelected(e.target.value)}>
            <option value="">— seleccionar —</option>
            {options.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        <div className="workflow-actions">
          {builtin ? (
            <button
              type="button"
              className="secondary-button"
              onClick={() => {
                setSaveAsName(selected);
                setShowSaveAs(true);
              }}
              disabled={!graph || saving}
            >
              Guardar como…
            </button>
          ) : (
            <button
              type="button"
              className="secondary-button"
              onClick={handleSave}
              disabled={!graph || !dirty || saving}
            >
              {saving ? 'Guardando…' : 'Guardar'}
            </button>
          )}
          <button
            type="button"
            className="primary-button"
            onClick={handleRun}
            disabled={!graph || running}
          >
            {running ? 'Ejecutando…' : 'Ejecutar'}
          </button>
        </div>
        {dirty && <span className="workflow-dirty">cambios sin guardar</span>}
        {hasPlaceholders && !dirty && (
          <span className="workflow-placeholder-hint">placeholders sin resolver</span>
        )}
      </div>

      {error && <div className="error">{error}</div>}

      <div className="workflow-body">
        <div className="workflow-graph">
          <ReactFlow
            nodes={nodes}
            edges={edges}
            fitView
            nodeTypes={nodeTypes}
            onNodeClick={(_, node) => setSelectedNodeId(node.id)}
          >
            <Background />
            <Controls />
          </ReactFlow>
        </div>
        <aside className="workflow-editor" data-testid="workflow-editor">
          {!selectedNodeId || !selectedNode ? (
            <p className="hint">Hacé click en un nodo para editar sus inputs.</p>
          ) : (
            <NodeEditor nodeId={selectedNodeId} node={selectedNode} onChange={updateInput} />
          )}
        </aside>
      </div>

      {showSaveAs && (
        <div className="workflow-saveas">
          <label>
            <span>Nombre del workflow custom</span>
            <input
              type="text"
              value={saveAsName}
              onChange={(e) => setSaveAsName(e.target.value)}
              placeholder="mi_workflow"
              maxLength={50}
              disabled={saving}
              data-testid="saveas-name"
            />
            <small>Caracteres: a-z A-Z 0-9 _ - (1 a 50)</small>
          </label>
          <div className="workflow-saveas-actions">
            <button
              type="button"
              className="secondary-button"
              onClick={() => setShowSaveAs(false)}
              disabled={saving}
            >
              Cancelar
            </button>
            <button
              type="button"
              className="primary-button"
              onClick={handleSaveAs}
              disabled={saving || !NAME_RE.test(saveAsName.trim())}
            >
              {saving ? 'Guardando…' : 'Guardar'}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
