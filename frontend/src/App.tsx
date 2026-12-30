import { LandscapePanel } from './components/LandscapePanel';
import React, { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';

import { type GenerationRequest, fetchQueue } from './api';
import CommandPalette from './components/CommandPalette';
import ErrorBoundary from './components/ErrorBoundary';
import Gallery from './components/Gallery';
import GenerationForm from './components/GenerationForm';
import HistoryPanel from './components/HistoryPanel';
import ProgressPanel from './components/ProgressPanel';
import QueuePanel from './components/QueuePanel';
import SecurityBadge from './components/SecurityBadge';
import SecurityCenter from './components/SecurityCenter';
import SettingsPanel from './components/SettingsPanel';

const AtelierPanel = lazy(() => import('./components/AtelierPanel'));
const CanvasPanel = lazy(() => import('./components/CanvasPanel'));
const DiagnosticsPanel = lazy(() => import('./components/DiagnosticsPanel'));
const ModelManager = lazy(() => import('./components/ModelManager'));
const WorkflowPanel = lazy(() => import('./components/WorkflowPanel'));

type Area = 'demo' | 'create' | 'atelier' | 'library' | 'operations' | 'settings';
type LibraryTab = 'gallery' | 'history' | 'models' | 'workflows';
type CreateSurface = 'results' | 'canvas';

const AREAS: { key: Area; label: string; description: string }[] = [
  { key: 'create', label: 'Crear', description: 'Prompt y variaciones' },
  { key: 'atelier', label: 'Taller', description: 'Diseños y entregables' },
  { key: 'library', label: 'Biblioteca', description: 'Archivo creativo' },
  { key: 'operations', label: 'Operaciones', description: 'Cola, Vigía y recuperación' },
  { key: 'settings', label: 'Ajustes', description: 'Sistema y rutas' },
  { key: 'demo', label: 'Demo CPU', description: 'Paisajes sin modelos' },
];

const LIBRARY_TABS: { key: LibraryTab; label: string }[] = [
  { key: 'gallery', label: 'Galería' },
  { key: 'history', label: 'Historial' },
  { key: 'models', label: 'Modelos' },
  { key: 'workflows', label: 'Workflows' },
];

interface Toast {
  id: number;
  msg: string;
  kind: 'ok' | 'error';
}

const ACTIVE_AREA_KEY = 'forja:activeArea';
const LEGACY_TAB_KEY = 'forja:activeTab';

const initialArea = (): Area => {
  if (window.location.hash === '#demo') return 'demo';
  try {
    const saved = localStorage.getItem(ACTIVE_AREA_KEY);
    if (saved && AREAS.some((area) => area.key === saved)) return saved as Area;
    const legacy = localStorage.getItem(LEGACY_TAB_KEY);
    if (legacy === 'queue') return 'operations';
    if (legacy === 'settings') return 'settings';
    if (legacy && ['gallery', 'history', 'models', 'workflows'].includes(legacy)) return 'library';
  } catch {
    // Storage is optional.
  }
  return 'atelier';
};

const initialLibraryTab = (): LibraryTab => {
  try {
    const legacy = localStorage.getItem(LEGACY_TAB_KEY);
    if (legacy && LIBRARY_TABS.some((tab) => tab.key === legacy)) return legacy as LibraryTab;
  } catch {
    // Storage is optional.
  }
  return 'gallery';
};

const App: React.FC = () => {
  const [activePromptId, setActivePromptId] = useState<string | null>(null);
  const [galleryVersion, setGalleryVersion] = useState(0);
  const [activeArea, setActiveArea] = useState<Area>(initialArea);
  const [libraryTab, setLibraryTab] = useState<LibraryTab>(initialLibraryTab);
  const [createSurface, setCreateSurface] = useState<CreateSurface>('results');
  const [reuseParams, setReuseParams] = useState<Partial<GenerationRequest> | undefined>();
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [queueCount, setQueueCount] = useState(0);
  const [showHelp, setShowHelp] = useState(false);
  const [showCommand, setShowCommand] = useState(false);
  const [atelierCreateSignal, setAtelierCreateSignal] = useState(0);
  const toastIdRef = useRef(0);

  const dismissToast = useCallback((id: number) => {
    setToasts((previous) => previous.filter((toast) => toast.id !== id));
  }, []);

  const showToast = useCallback((message: string, kind: 'ok' | 'error' = 'ok') => {
    const id = ++toastIdRef.current;
    setToasts((previous) => [...previous, { id, msg: message, kind }]);
    window.setTimeout(() => {
      setToasts((previous) => previous.filter((toast) => toast.id !== id));
    }, 4000);
  }, []);

  useEffect(() => {
    let cancelled = false;
    const poll = async () => {
      try {
        const queue = await fetchQueue();
        if (!cancelled) {
          setQueueCount((queue.running?.length ?? 0) + (queue.pending?.length ?? 0));
        }
      } catch {
        // ComfyUI can be intentionally offline.
      }
    };
    void poll();
    const timer = window.setInterval(poll, 4000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    try { localStorage.setItem(ACTIVE_AREA_KEY, activeArea); } catch { /* optional */ }
  }, [activeArea]);

  useEffect(() => {
    try { localStorage.setItem(LEGACY_TAB_KEY, libraryTab); } catch { /* optional */ }
  }, [libraryTab]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setShowCommand((visible) => !visible);
        return;
      }
      if (event.ctrlKey || event.altKey || event.metaKey) return;
      const target = event.target as HTMLElement | null;
      if (target && (
        target.tagName === 'INPUT'
        || target.tagName === 'TEXTAREA'
        || target.tagName === 'SELECT'
        || target.isContentEditable
      )) return;
      if (event.key === '?') {
        setShowHelp((visible) => !visible);
        return;
      }
      if (event.key === 'Escape') {
        setShowHelp(false);
        setShowCommand(false);
      }
      const index = Number(event.key) - 1;
      if (Number.isInteger(index) && index >= 0 && index < AREAS.length) {
        setActiveArea(AREAS[index].key);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const handleDone = useCallback(() => {
    setActivePromptId(null);
    setGalleryVersion((version) => version + 1);
    try {
      if (
        typeof Notification !== 'undefined'
        && Notification.permission === 'granted'
        && document.hidden
      ) {
        new Notification('Yggdrasil Forge', { body: 'Tu forja está lista.' });
      }
    } catch {
      // Notifications are optional.
    }
  }, []);

  const handleReuse = useCallback((params: GenerationRequest) => {
    setReuseParams({ ...params });
    setCreateSurface('results');
    setActiveArea('create');
  }, []);

  const handleStart = useCallback((id: string) => {
    setActivePromptId(id);
    setActiveArea('operations');
    try {
      if (typeof Notification !== 'undefined' && Notification.permission === 'default') {
        void Notification.requestPermission();
      }
    } catch {
      // Notifications are optional.
    }
  }, []);

  const handleCloudDone = useCallback(() => {
    setGalleryVersion((version) => version + 1);
    setLibraryTab('gallery');
    setActiveArea('library');
  }, []);

  const handleBatchQueued = useCallback((count: number) => {
    showToast(`${count} trabajos encolados`, 'ok');
    setActiveArea('operations');
  }, [showToast]);

  const navigateFromCommand = useCallback((area: Area, tab?: LibraryTab) => {
    if (tab) setLibraryTab(tab);
    setActiveArea(area);
  }, []);

  const startAtelierOrder = useCallback(() => {
    setActiveArea('atelier');
    setAtelierCreateSignal((signal) => signal + 1);
  }, []);

  const renderLibrary = () => (
    <section className="panel workspace-panel">
      <div className="workspace-heading">
        <div><span>ARCHIVO CREATIVO</span><h2>Biblioteca</h2></div>
        <p>Imágenes, decisiones pasadas y herramientas reutilizables.</p>
      </div>
      <div className="tabs" role="tablist" aria-label="Secciones de Biblioteca">
        {LIBRARY_TABS.map((tab) => (
          <button key={tab.key} type="button" role="tab" aria-selected={libraryTab === tab.key} className={libraryTab === tab.key ? 'active' : ''} onClick={() => setLibraryTab(tab.key)}>{tab.label}</button>
        ))}
      </div>
      <div className="tab-content" key={libraryTab}>
        {libraryTab === 'gallery' && <Gallery version={galleryVersion} onReuse={handleReuse} onToast={showToast} onRefresh={() => setGalleryVersion((version) => version + 1)} />}
        {libraryTab === 'history' && <HistoryPanel onReuse={handleReuse} onStart={handleStart} onToast={showToast} />}
        {libraryTab === 'models' && <ModelManager onToast={showToast} />}
        {libraryTab === 'workflows' && <WorkflowPanel onToast={showToast} />}
      </div>
    </section>
  );

  return (
    <div className="app app--r6 app--r7">
      <header className="app-header app-header--r6">
        <div className="brand-lockup">
          <span className="brand-mark" aria-hidden="true">ᚹ</span>
          <div><h1>Yggdrasil Forge</h1><p className="subtitle">Sistema creativo local-first · Release 1.0</p></div>
        </div>
        <nav className="command-nav" aria-label="Áreas principales">
          {AREAS.map((area, index) => (
            <button key={area.key} type="button" className={activeArea === area.key ? 'active' : ''} aria-current={activeArea === area.key ? 'page' : undefined} onClick={() => setActiveArea(area.key)}>
              <span className="command-number">0{index + 1}</span>
              <span><strong>{area.label}</strong><small>{area.description}</small></span>
              {area.key === 'operations' && queueCount > 0 && <b className="command-badge" aria-label={`${queueCount} en cola`}>{queueCount}</b>}
            </button>
          ))}
        </nav>
        <div className="header-tools">
          <SecurityBadge onOpen={() => setActiveArea('settings')} />
          <button type="button" className="command-trigger" aria-label="Abrir paleta de comandos" aria-keyshortcuts="Control+K Meta+K" onClick={() => setShowCommand(true)}><span>Comandos</span><kbd>Ctrl K</kbd></button>
          <button type="button" className="help-button" aria-label="Atajos de teclado" title="Atajos de teclado (?)" onClick={() => setShowHelp(true)}>?</button>
        </div>
      </header>

      {activePromptId && (
        <div className="global-progress" aria-label="Ejecución activa">
          <ProgressPanel promptId={activePromptId} onDone={handleDone} />
        </div>
      )}

      <main className="workspace">
        <ErrorBoundary resetKey={activeArea} contexto={`el área "${activeArea}"`}>
          <Suspense fallback={<div className="workspace-loading" role="status">Cargando módulo…</div>}>
          {activeArea === 'create' && (
            <div className="app-grid create-workspace">
              <section className="panel generation-column">
                <div className="workspace-heading workspace-heading--compact"><div><span>NUEVA IMAGEN</span><h2>Crear</h2></div><p>Describe la escena, elige un estilo y genera la imagen.</p></div>
                <GenerationForm activePromptId={activePromptId} onStart={handleStart} initialParams={reuseParams} onToast={showToast} onBatchQueued={handleBatchQueued} onCloudDone={handleCloudDone} />
              </section>
              <section className="panel gallery-column">
                <div className="tabs" role="tablist" aria-label="Superficies de creación">
                  <button type="button" role="tab" aria-selected={createSurface === 'results'} className={createSurface === 'results' ? 'active' : ''} onClick={() => setCreateSurface('results')}>Resultados</button>
                  <button type="button" role="tab" aria-selected={createSurface === 'canvas'} className={createSurface === 'canvas' ? 'active' : ''} onClick={() => setCreateSurface('canvas')}>Canvas</button>
                </div>
                <div className="tab-content" key={createSurface}>
                  {createSurface === 'results' && <Gallery version={galleryVersion} onReuse={handleReuse} onToast={showToast} onRefresh={() => setGalleryVersion((version) => version + 1)} />}
                  {createSurface === 'canvas' && <CanvasPanel onToast={showToast} onQueued={handleStart} />}
                </div>
              </section>
            </div>
          )}
          {activeArea === 'atelier' && <section className="panel workspace-panel workspace-panel--atelier"><AtelierPanel onToast={showToast} createSignal={atelierCreateSignal} /></section>}
          {activeArea === 'demo' && <LandscapePanel />}
          {activeArea === 'library' && renderLibrary()}
          {activeArea === 'operations' && (
            <section className="panel workspace-panel">
              <div className="workspace-heading"><div><span>CONTROL LOCAL</span><h2>Operaciones</h2></div><p>Cola, Vigía del sistema y acciones recuperables.</p></div>
              <QueuePanel onToast={showToast} />
              <DiagnosticsPanel onToast={showToast} />
            </section>
          )}
          {activeArea === 'settings' && (
            <section className="panel workspace-panel">
              <div className="workspace-heading"><div><span>CONFIGURACIÓN</span><h2>Ajustes</h2></div><p>Rutas, GPU y conexión con herramientas locales.</p></div>
              <SecurityCenter onToast={showToast} />
              <SettingsPanel onToast={showToast} />
            </section>
          )}
          </Suspense>
        </ErrorBoundary>
      </main>

      {toasts.length > 0 && <div className="toast-stack">{toasts.map((toast) => <div key={toast.id} className={`toast ${toast.kind}`} role="status" aria-live={toast.kind === 'error' ? 'assertive' : 'polite'} aria-atomic="true" onClick={() => dismissToast(toast.id)} title="Cerrar">{toast.msg}</div>)}</div>}

      {showCommand && <CommandPalette queueCount={queueCount} onClose={() => setShowCommand(false)} onNavigate={navigateFromCommand} onNewOrder={startAtelierOrder} />}

      {showHelp && (
        <div className="help-overlay" onClick={() => setShowHelp(false)}>
          <div className="help-modal" role="dialog" aria-modal="true" aria-label="Atajos de teclado" onClick={(event) => event.stopPropagation()}>
            <h2>Atajos de teclado</h2>
            <ul className="help-list">
              <li><kbd>1</kbd>…<kbd>5</kbd><span>Cambiar de área</span></li>
              <li><kbd>Ctrl</kbd>+<kbd>K</kbd><span>Abrir paleta de comandos</span></li>
              <li><kbd>Ctrl</kbd>+<kbd>Enter</kbd><span>Generar</span></li>
              <li><kbd>←</kbd> <kbd>→</kbd><span>Imagen anterior / siguiente</span></li>
              <li><kbd>/</kbd><span>Buscar en la galería</span></li>
              <li><kbd>Esc</kbd><span>Cerrar visor o diálogo</span></li>
              <li><kbd>?</kbd><span>Mostrar u ocultar ayuda</span></li>
            </ul>
            <button type="button" className="secondary-button" onClick={() => setShowHelp(false)}>Cerrar</button>
          </div>
        </div>
      )}
    </div>
  );
};

export default App;
