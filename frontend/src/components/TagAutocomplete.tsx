import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { fetchTagSuggestions, type TagSuggestion } from '../api';

const MIN_SEGMENT = 2;
const DEBOUNCE_MS = 250;
const DEFAULT_LIMIT = 8;

export interface TagAutocompleteInputProps {
  value: string;
  onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => void;
  onKeyDown: (e: React.KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => void;
  onBlur: (e: React.FocusEvent<HTMLInputElement | HTMLTextAreaElement>) => void;
  placeholder?: string;
  rows?: number;
  id?: string;
  disabled?: boolean;
  className?: string;
  'aria-autocomplete'?: 'list';
  'aria-expanded'?: boolean;
  'aria-controls'?: string;
  'aria-activedescendant'?: string;
  autoComplete?: string;
}

export interface TagAutocompleteProps {
  value: string;
  onChange: (value: string) => void;
  renderInput: (props: TagAutocompleteInputProps) => React.ReactNode;
  /** Limite de sugerencias a pedir. Por defecto 8. */
  limit?: number;
  /** onKeyDown extra del consumidor (ej. Ctrl+Enter para generar). Solo se invoca cuando
   *  el dropdown esta cerrado O cuando la tecla no la intercepta el componente. Asi no
   *  se rompe Ctrl+Enter. */
  onKeyDown?: (e: React.KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => void;
}

/** Devuelve el segmento "en edicion": lo que viene despues de la ultima coma (o salto
 *  de linea) en todo el texto, sin espacios. Cuando el usuario escribe justo despues
 *  de una coma, este segmento coincide con lo que esta editando; si esta editando un
 *  bloque previo, igualmente le sugerimos tags coherentes con lo ultimo. */
function currentSegment(value: string): string {
  const lastSep = Math.max(value.lastIndexOf(','), value.lastIndexOf('\n'));
  const start = lastSep + 1;
  return value.slice(start).trimStart();
}

/** Reemplaza el ultimo segmento (desde la ultima coma/salto de linea hasta donde termina
 *  el texto) por `tag + ", "`. Si no hay coma previa, antepone ", ". */
function replaceLastSegment(value: string, tag: string): string {
  const lastSep = Math.max(value.lastIndexOf(','), value.lastIndexOf('\n'));
  const needsLeading = lastSep === -1;
  const head = needsLeading ? '' : value.slice(0, lastSep + 1);
  // Despues del separador va un espacio (formato "a, b, c"). Si el usuario ya
  // escribio un espacio justo despues de la coma, lo respetamos.
  const tailStart = needsLeading ? 0 : lastSep + 1;
  const tailRaw = value.slice(tailStart);
  const tailSpaces = tailRaw.match(/^\s*/)?.[0] ?? '';
  return `${head}${tailSpaces}${tag}, `;
}

const TagAutocomplete: React.FC<TagAutocompleteProps> = ({
  value,
  onChange,
  renderInput,
  limit = DEFAULT_LIMIT,
  onKeyDown: externalKeyDown,
}) => {
  const [suggestions, setSuggestions] = useState<TagSuggestion[]>([]);
  const [highlight, setHighlight] = useState(0);
  const [open, setOpen] = useState(false);

  const wrapRef = useRef<HTMLDivElement | null>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const reqIdRef = useRef(0);

  const segment = useMemo(() => currentSegment(value), [value]);

  // Debounce + fetch cuando hay un segmento valido.
  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    if (abortRef.current) abortRef.current.abort();

    const q = segment;
    if (q.length < MIN_SEGMENT) {
      setSuggestions([]);
      setOpen(false);
      setHighlight(0);
      return;
    }

    const myReq = ++reqIdRef.current;
    debounceRef.current = setTimeout(() => {
      const ac = new AbortController();
      abortRef.current = ac;
      fetchTagSuggestions(q, limit)
        .then((res) => {
          if (ac.signal.aborted || myReq !== reqIdRef.current) return;
          setSuggestions(res);
          setHighlight(0);
          setOpen(res.length > 0);
        })
        .catch(() => {
          if (ac.signal.aborted || myReq !== reqIdRef.current) return;
          setSuggestions([]);
          setOpen(false);
        });
    }, DEBOUNCE_MS);

    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, [segment, limit]);

  // Cerrar con click afuera.
  useEffect(() => {
    if (!open) return;
    const onDocMouseDown = (e: MouseEvent) => {
      if (!wrapRef.current) return;
      if (!wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', onDocMouseDown);
    return () => document.removeEventListener('mousedown', onDocMouseDown);
  }, [open]);

  const accept = useCallback(
    (tag: string) => {
      const next = replaceLastSegment(value, tag);
      onChange(next);
      // Tras aceptar, no hay mas sugerencias hasta que el usuario siga tipeando.
      setSuggestions([]);
      setOpen(false);
      setHighlight(0);
    },
    [value, onChange]
  );

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      // Atajos del dropdown (solo si esta abierto).
      if (open && suggestions.length > 0) {
        if (e.key === 'ArrowDown') {
          e.preventDefault();
          setHighlight((h) => (h + 1) % suggestions.length);
          return;
        }
        if (e.key === 'ArrowUp') {
          e.preventDefault();
          setHighlight((h) => (h - 1 + suggestions.length) % suggestions.length);
          return;
        }
        if (e.key === 'Enter' || e.key === 'Tab') {
          // Ctrl+Enter NO lo interceptamos: cae al else y se delega al consumidor.
          if (e.key === 'Enter' && e.ctrlKey) {
            // delega
          } else {
            e.preventDefault();
            const choice = suggestions[highlight];
            if (choice) accept(choice.tag);
            return;
          }
        }
        if (e.key === 'Escape') {
          e.preventDefault();
          setOpen(false);
          return;
        }
      }
      // Si esta cerrado o la tecla no es nuestra: delega al consumidor (Ctrl+Enter etc).
      if (externalKeyDown) externalKeyDown(e);
    },
    [open, suggestions, highlight, accept, externalKeyDown]
  );

  const handleChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      onChange(e.target.value);
    },
    [onChange]
  );

  const handleBlur = useCallback(
    (_e: React.FocusEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      // El click-afuera ya cierra; no cerramos en blur para no chocar con el mousedown
      // del item del dropdown (que pasa antes de que el blur dispare el handler de cierre).
    },
    []
  );

  const listId = 'tag-autocomplete-list';

  const rendered = renderInput({
    value,
    onChange: handleChange,
    onKeyDown: handleKeyDown,
    onBlur: handleBlur,
    'aria-autocomplete': 'list',
    'aria-expanded': open,
    'aria-controls': open ? listId : undefined,
    'aria-activedescendant': open ? `${listId}-${highlight}` : undefined,
    autoComplete: 'off',
  });

  return (
    <div className="tag-autocomplete" ref={wrapRef}>
      {rendered}
      {open && suggestions.length > 0 && (
        <ul className="tag-autocomplete-dropdown" role="listbox" id={listId}>
          {suggestions.map((s, i) => (
            <li
              key={`${s.tag}-${i}`}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === highlight}
              className={i === highlight ? 'tag-suggestion active' : 'tag-suggestion'}
              onMouseDown={(e) => {
                // mousedown (no click) para que el textarea no pierda el foco antes de aceptar.
                e.preventDefault();
                accept(s.tag);
              }}
              onMouseEnter={() => setHighlight(i)}
            >
              <span className="tag-suggestion-name">{s.tag}</span>
              <span className="tag-suggestion-count">{s.count}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

export default TagAutocomplete;