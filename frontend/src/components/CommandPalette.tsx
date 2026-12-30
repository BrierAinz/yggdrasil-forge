import { useEffect, useMemo, useRef, useState } from 'react';

export type CommandArea = 'create' | 'atelier' | 'library' | 'operations' | 'settings';
export type CommandLibraryTab = 'gallery' | 'history' | 'models' | 'workflows';

interface CommandPaletteProps {
  queueCount: number;
  onClose: () => void;
  onNavigate: (area: CommandArea, tab?: CommandLibraryTab) => void;
  onNewOrder: () => void;
}

interface PaletteCommand {
  id: string;
  title: string;
  hint: string;
  keywords: string;
  shortcut?: string;
  run: () => void;
}

const normalize = (value: string) => value
  .normalize('NFD')
  .replace(/[\u0300-\u036f]/g, '')
  .toLowerCase();

const CommandPalette: React.FC<CommandPaletteProps> = ({
  queueCount,
  onClose,
  onNavigate,
  onNewOrder,
}) => {
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const commands = useMemo<PaletteCommand[]>(() => [
    { id: 'create', title: 'Crear una imagen', hint: 'Prompt, referencias y variaciones', keywords: 'crear generar prompt imagen', shortcut: '1', run: () => onNavigate('create') },
    { id: 'new-order', title: 'Nueva orden de Taller', hint: 'Registrar diseño e iniciar apparel-v1@2', keywords: 'taller orden apparel diseno', run: onNewOrder },
    { id: 'atelier', title: 'Abrir Taller', hint: 'Diseños, gates y entregables', keywords: 'atelier taller gates proyectos', shortcut: '2', run: () => onNavigate('atelier') },
    { id: 'gallery', title: 'Buscar en Galería', hint: 'Abrir el archivo visual', keywords: 'biblioteca galeria imagenes buscar', shortcut: '3', run: () => onNavigate('library', 'gallery') },
    { id: 'history', title: 'Abrir Historial', hint: 'Prompts y ejecuciones anteriores', keywords: 'biblioteca historial prompts', run: () => onNavigate('library', 'history') },
    { id: 'models', title: 'Gestionar Modelos', hint: 'Checkpoints, LoRAs y descargas', keywords: 'biblioteca modelos lora checkpoint', run: () => onNavigate('library', 'models') },
    { id: 'workflows', title: 'Editar Workflows', hint: 'Recetas visuales de ComfyUI', keywords: 'biblioteca workflow comfyui nodos', run: () => onNavigate('library', 'workflows') },
    { id: 'operations', title: 'Ver Operaciones', hint: `${queueCount} trabajos activos o pendientes`, keywords: 'cola operaciones ejecutar cancelar', shortcut: '4', run: () => onNavigate('operations') },
    { id: 'diagnostics', title: 'Abrir Vigía del sistema', hint: 'Diagnóstico, métricas y recuperación segura', keywords: 'vigia diagnostico observabilidad metricas gpu soporte recuperar', run: () => onNavigate('operations') },
    { id: 'security', title: 'Centro de Seguridad', hint: 'Modo, token, límites y auditoría', keywords: 'ajustes seguridad token lan auditoria', shortcut: '5', run: () => onNavigate('settings') },
  ], [onNavigate, onNewOrder, queueCount]);
  const filtered = useMemo(() => {
    const term = normalize(query.trim());
    if (!term) return commands;
    return commands.filter((command) => normalize(`${command.title} ${command.hint} ${command.keywords}`).includes(term));
  }, [commands, query]);

  useEffect(() => inputRef.current?.focus(), []);
  useEffect(() => setActiveIndex(0), [query]);

  const select = (command: PaletteCommand | undefined) => {
    if (!command) return;
    command.run();
    onClose();
  };

  return (
    <div className="command-overlay" role="presentation" onMouseDown={onClose}>
      <section
        className="command-palette"
        role="dialog"
        aria-modal="true"
        aria-label="Paleta de comandos"
        onMouseDown={(event) => event.stopPropagation()}
        onKeyDown={(event) => {
          if (event.key === 'Escape') onClose();
          if (event.key === 'ArrowDown') {
            event.preventDefault();
            setActiveIndex((index) => Math.min(index + 1, filtered.length - 1));
          }
          if (event.key === 'ArrowUp') {
            event.preventDefault();
            setActiveIndex((index) => Math.max(index - 1, 0));
          }
          if (event.key === 'Enter') {
            event.preventDefault();
            select(filtered[activeIndex]);
          }
        }}
      >
        <header>
          <span className="command-sigil" aria-hidden="true">ᚹ</span>
          <div><strong>Comando de Forja</strong><small>Navega sin romper el flujo</small></div>
          <kbd>Esc</kbd>
        </header>
        <label className="command-search">
          <span className="sr-only">Buscar acción</span>
          <input ref={inputRef} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Escribe una acción…" autoComplete="off" />
        </label>
        <div className="command-results" role="listbox" aria-label="Acciones disponibles">
          {filtered.map((command, index) => (
            <button
              key={command.id}
              type="button"
              role="option"
              aria-selected={index === activeIndex}
              className={index === activeIndex ? 'active' : ''}
              onMouseEnter={() => setActiveIndex(index)}
              onClick={() => select(command)}
            >
              <span><strong>{command.title}</strong><small>{command.hint}</small></span>
              {command.shortcut && <kbd>{command.shortcut}</kbd>}
            </button>
          ))}
          {filtered.length === 0 && <p className="command-empty">No hay acciones para “{query}”.</p>}
        </div>
        <footer><span><kbd>↑</kbd><kbd>↓</kbd> mover</span><span><kbd>Enter</kbd> abrir</span></footer>
      </section>
    </div>
  );
};

export default CommandPalette;
