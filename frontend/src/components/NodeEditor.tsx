import React from 'react';

export interface ComfyNode {
  inputs: Record<string, unknown>;
  class_type: string;
  _meta?: { title?: string };
}

export type NodeInputRow = {
  key: string;
  kind: 'string' | 'number' | 'boolean' | 'placeholder' | 'connection' | 'other';
  rawValue: unknown;
  displayValue: string;
};

export function isConnection(v: unknown): v is [string | number, number] {
  return Array.isArray(v) && v.length === 2 && (typeof v[0] === 'string' || typeof v[0] === 'number') && typeof v[1] === 'number';
}

const PLACEHOLDER_RE = /^«(\w+)»$/;

export function placeholderName(v: unknown): string | null {
  if (typeof v !== 'string') return null;
  const m = PLACEHOLDER_RE.exec(v);
  return m ? m[1] : null;
}

export function isPlaceholderString(v: unknown): boolean {
  return typeof v === 'string' && PLACEHOLDER_RE.test(v);
}

export function describeNodeInputs(node: ComfyNode | undefined): NodeInputRow[] {
  if (!node) return [];
  const entries = Object.entries(node.inputs);
  entries.sort(([a], [b]) => a.localeCompare(b));
  return entries.map(([key, value]) => {
    if (isConnection(value)) {
      return { key, kind: 'connection', rawValue: value, displayValue: `[${value[0]}, ${value[1]}]` };
    }
    if (isPlaceholderString(value)) {
      return { key, kind: 'placeholder', rawValue: value, displayValue: placeholderName(value) ?? '' };
    }
    if (typeof value === 'number') {
      return { key, kind: 'number', rawValue: value, displayValue: String(value) };
    }
    if (typeof value === 'boolean') {
      return { key, kind: 'boolean', rawValue: value, displayValue: String(value) };
    }
    if (typeof value === 'string') {
      return { key, kind: 'string', rawValue: value, displayValue: value };
    }
    return { key, kind: 'other', rawValue: value, displayValue: JSON.stringify(value) };
  });
}

export interface NodeEditorProps {
  nodeId: string;
  node: ComfyNode;
  onChange: (nodeId: string, key: string, rawValue: string) => void;
}

/**
 * Coerces an edited string back to the JSON type the original input had.
 * - number → Number(raw) when finite, otherwise keep the original.
 * - boolean → only the literal strings 'true' / 'false' are accepted;
 *   anything else keeps the original (we never silently toggle a bool from
 *   a text field — booleans are rendered as checkboxes).
 */
export function coerceLiteral(raw: string, original: unknown): unknown {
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

export const NodeEditor: React.FC<NodeEditorProps> = ({ nodeId, node, onChange }) => {
  const rows = describeNodeInputs(node);
  return (
    <div data-testid="node-editor">
      <h3 className="workflow-editor-title">
        {node._meta?.title ?? node.class_type}
      </h3>
      <p className="workflow-editor-subtitle">
        <span className="chip">{node.class_type}</span>{' '}
        <span className="hint">id: {nodeId}</span>
      </p>
      <div className="workflow-editor-fields">
        {rows.map((row) => (
          <label key={row.key} className="workflow-editor-row">
            <span className="workflow-editor-key">{row.key}</span>
            {row.kind === 'placeholder' ? (
              <span
                className="workflow-editor-readonly placeholder"
                data-testid={`placeholder-${row.key}`}
                aria-readonly="true"
              >
                {`{{${row.displayValue}}}`}
              </span>
            ) : row.kind === 'connection' ? (
              <span
                className="workflow-editor-readonly connection"
                data-testid={`connection-${row.key}`}
                aria-readonly="true"
              >
                {row.displayValue}
              </span>
            ) : row.kind === 'boolean' ? (
              <input
                type="checkbox"
                checked={Boolean(row.rawValue)}
                onChange={(e) => onChange(nodeId, row.key, e.target.checked ? 'true' : 'false')}
                data-testid={`input-${row.key}`}
              />
            ) : row.kind === 'number' ? (
              <input
                type="number"
                value={row.displayValue}
                onChange={(e) => onChange(nodeId, row.key, e.target.value)}
                data-testid={`input-${row.key}`}
              />
            ) : (
              <input
                type="text"
                value={row.displayValue}
                onChange={(e) => onChange(nodeId, row.key, e.target.value)}
                data-testid={`input-${row.key}`}
              />
            )}
          </label>
        ))}
      </div>
    </div>
  );
};

export default NodeEditor;
