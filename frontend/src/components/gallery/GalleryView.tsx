import type {
  Dispatch,
  MouseEvent,
  ReactNode,
  RefObject,
  SetStateAction,
  WheelEvent,
} from 'react';
import {
  imageUrl,
  jpegUrl,
  type CreativeProjectSummary,
  type ImageInfo,
} from '../../api';
import type { Character } from '../../api/characters';
import { relativeDate } from './utils';

type Density = 'compact' | 'comfortable' | 'large';
type Setter<T> = Dispatch<SetStateAction<T>>;

interface ToolbarModel {
  searchInput: string;
  search: string;
  searchRef: RefObject<HTMLInputElement>;
  clearSearch: () => void;
  handleSearchChange: (value: string) => void;
  projects: CreativeProjectSummary[];
  filterProject: string;
  handleProjectChange: (id: string) => void;
  characters: Character[];
  filterCharacter: string;
  handleCharacterChange: (id: string) => void;
  onlyFavorites: boolean;
  setOnlyFavorites: Setter<boolean>;
  density: Density;
  setDensity: Setter<Density>;
  exporting: boolean;
  handleExport: () => void;
}

interface GridModel {
  images: ImageInfo[];
  displayImages: ImageInfo[];
  loading: boolean;
  error: string | null;
  newFilename: string | null;
  favorites: Set<string>;
  toggleFavorite: (filename: string) => void;
  setSelected: Setter<ImageInfo | null>;
  setScale: Setter<number>;
  setOrigin: Setter<string>;
  formatDate: (iso: string) => string;
  copyImage: (filename: string) => Promise<void>;
  handleDelete: (image: ImageInfo, event?: MouseEvent) => void;
  pendingDelete: { img: ImageInfo; index: number } | null;
  undoDelete: () => void;
}

interface LightboxModel {
  selected: ImageInfo | null;
  setSelected: Setter<ImageInfo | null>;
  images: ImageInfo[];
  scale: number;
  origin: string;
  pan: { x: number; y: number };
  dragRef: RefObject<{ startX: number; startY: number; baseX: number; baseY: number } | null>;
  handleWheel: (event: WheelEvent<HTMLImageElement>) => void;
  resetZoom: () => void;
  zoomBy: (delta: number) => void;
  onPanStart: (event: MouseEvent<HTMLImageElement>) => void;
  onPanMove: (event: MouseEvent<HTMLImageElement>) => void;
  onPanEnd: () => void;
  formatDate: (iso: string) => string;
  favorites: Set<string>;
  toggleFavorite: (filename: string) => void;
  openOriginal: (filename: string) => void;
  copyName: (filename: string) => Promise<void>;
  copyImage: (filename: string) => Promise<void>;
  handleUpscale: (filename: string, factor?: number) => Promise<void>;
  upscaling: boolean;
  canReuse: boolean;
  handleReuseParams: () => void;
  handleDelete: (image: ImageInfo, event?: MouseEvent) => void;
  showParams: boolean;
  setShowParams: Setter<boolean>;
  paramsPanel: ReactNode;
}

interface Props {
  toolbar: ToolbarModel;
  grid: GridModel;
  lightbox: LightboxModel;
}

export default function GalleryView({ toolbar, grid, lightbox }: Props) {
  return (
    <div className="gallery">
      <h2>Galería</h2>

      <div className="gallery-toolbar">
        <div className="gallery-search" role="search">
          <input ref={toolbar.searchRef} type="search" className="gallery-search-input"
            placeholder="Buscar por prompt, modelo…  (/)" value={toolbar.searchInput}
            onChange={(event) => toolbar.handleSearchChange(event.target.value)}
            aria-label="Buscar en la galería" />
          {toolbar.searchInput && (
            <button type="button" className="gallery-search-clear" onClick={toolbar.clearSearch}
              aria-label="Limpiar búsqueda" title="Limpiar búsqueda">✕</button>
          )}
        </div>
        {toolbar.projects.length > 0 && (
          <select className="gallery-character-filter" aria-label="Filtrar por proyecto"
            value={toolbar.filterProject}
            onChange={(event) => toolbar.handleProjectChange(event.target.value)}>
            <option value="">— Todos los proyectos —</option>
            {toolbar.projects.map((project) => (
              <option key={project.id} value={project.id}>{project.name}</option>
            ))}
          </select>
        )}
        {toolbar.characters.length > 0 && (
          <select className="gallery-character-filter" aria-label="Filtrar por personaje"
            value={toolbar.filterCharacter}
            onChange={(event) => toolbar.handleCharacterChange(event.target.value)}>
            <option value="">— Todos los personajes —</option>
            {toolbar.characters.map((character) => (
              <option key={character.id} value={character.id}>{character.name}</option>
            ))}
          </select>
        )}
        <button type="button"
          className={`gallery-export fav-filter${toolbar.onlyFavorites ? ' active' : ''}`}
          onClick={() => toolbar.setOnlyFavorites((active) => !active)}
          aria-pressed={toolbar.onlyFavorites}
          title={toolbar.onlyFavorites ? 'Mostrar todas' : 'Mostrar solo favoritas'}>
          {toolbar.onlyFavorites ? '★ Favoritas' : '☆ Favoritas'}
        </button>
        <div className="density-control" role="group" aria-label="Tamaño de miniaturas">
          <button type="button" className={toolbar.density === 'compact' ? 'active' : ''}
            onClick={() => toolbar.setDensity('compact')} aria-label="Compacto" title="Compacto">▪▪▪</button>
          <button type="button" className={toolbar.density === 'comfortable' ? 'active' : ''}
            onClick={() => toolbar.setDensity('comfortable')} aria-label="Cómodo" title="Cómodo">▪▪</button>
          <button type="button" className={toolbar.density === 'large' ? 'active' : ''}
            onClick={() => toolbar.setDensity('large')} aria-label="Grande" title="Grande">▪</button>
        </div>
        <button type="button" className="gallery-export" onClick={toolbar.handleExport}
          disabled={toolbar.exporting || grid.images.length === 0} aria-busy={toolbar.exporting}
          title="Genera un sitio estático compartible con toda la galería">
          {toolbar.exporting ? 'Exportando…' : 'Exportar galería'}
        </button>
      </div>

      {grid.error && <div className="error">{grid.error}</div>}
      {grid.images.length === 0 && !grid.error && !grid.loading && (
        toolbar.filterProject ? <p className="empty empty--project">Este proyecto todavía no tiene imágenes</p>
          : toolbar.filterCharacter ? <p className="empty empty--character">Este personaje todavía no tiene imágenes</p>
            : toolbar.search.trim() ? <p className="empty empty--search">Nada coincide con la búsqueda</p>
              : <p className="empty empty--gallery">Aún no hay imágenes. Lanza tu primera forja.</p>
      )}
      {grid.loading && grid.images.length === 0 && !grid.error && (
        <div className="gallery-grid" aria-hidden="true">
          {Array.from({ length: 8 }, (_, index) => <div key={index} className="skeleton-card" />)}
        </div>
      )}

      <div className={`gallery-grid density-${toolbar.density}`}>
        {grid.displayImages.map((image) => (
          <article key={image.filename}
            className={grid.newFilename === image.filename ? 'gallery-card gallery-card--new' : 'gallery-card'}
            onClick={() => { grid.setSelected(image); grid.setScale(1); grid.setOrigin('center center'); }}>
            <button type="button" className={`fav-thumb${grid.favorites.has(image.filename) ? ' active' : ''}`}
              aria-label={grid.favorites.has(image.filename) ? 'Quitar de favoritos' : 'Marcar favorita'}
              aria-pressed={grid.favorites.has(image.filename)}
              title={grid.favorites.has(image.filename) ? 'Quitar de favoritos' : 'Favorita'}
              onClick={(event) => { event.stopPropagation(); grid.toggleFavorite(image.filename); }}>
              {grid.favorites.has(image.filename) ? '★' : '☆'}
            </button>
            <div className="card-actions">
              <a className="card-action" href={imageUrl(image.filename)} download={image.filename}
                aria-label="Descargar PNG" title="Descargar PNG"
                onClick={(event) => event.stopPropagation()}>⬇</a>
              <button type="button" className="card-action" aria-label="Copiar imagen" title="Copiar imagen"
                onClick={(event) => { event.stopPropagation(); void grid.copyImage(image.filename); }}>⧉</button>
              <button type="button" className="card-action card-action--danger" aria-label="Borrar imagen"
                title="Borrar" onClick={(event) => grid.handleDelete(image, event)}>🗑</button>
            </div>
            <img loading="lazy" src={imageUrl(image.filename)} alt={image.filename} />
            <div className="meta">
              <div className="filename">{image.filename}</div>
              <div className="date" title={grid.formatDate(image.modified_iso)}>{relativeDate(image.modified_iso)}</div>
            </div>
          </article>
        ))}
      </div>

      {grid.pendingDelete && (
        <div className="undo-bar" role="status" aria-live="polite">
          <span>Imagen borrada</span>
          <button type="button" className="undo-bar-action" onClick={grid.undoDelete}>Deshacer</button>
        </div>
      )}

      {lightbox.selected && (() => {
        const selected = lightbox.selected;
        const currentIndex = lightbox.images.findIndex((image) => image.filename === selected.filename);
        const goRelative = (delta: number) => {
          const next = currentIndex + delta;
          if (next >= 0 && next < lightbox.images.length) lightbox.setSelected(lightbox.images[next]);
        };
        return (
          <div className="lightbox" onClick={() => lightbox.setSelected(null)}>
            {currentIndex > 0 && (
              <button type="button" className="lightbox-nav lightbox-nav-prev" aria-label="Imagen anterior"
                title="Anterior (←)" onClick={(event) => { event.stopPropagation(); goRelative(-1); }}>‹</button>
            )}
            {currentIndex < lightbox.images.length - 1 && (
              <button type="button" className="lightbox-nav lightbox-nav-next" aria-label="Imagen siguiente"
                title="Siguiente (→)" onClick={(event) => { event.stopPropagation(); goRelative(1); }}>›</button>
            )}
            <figure className="lightbox-content" onClick={(event) => event.stopPropagation()}>
              <img src={imageUrl(selected.filename)} alt={selected.filename}
                onWheel={lightbox.handleWheel} onDoubleClick={lightbox.resetZoom}
                onMouseDown={lightbox.onPanStart} onMouseMove={lightbox.onPanMove}
                onMouseUp={lightbox.onPanEnd} onMouseLeave={lightbox.onPanEnd} draggable={false}
                style={{
                  transform: `translate(${lightbox.pan.x}px, ${lightbox.pan.y}px) scale(${lightbox.scale})`,
                  transformOrigin: lightbox.origin,
                  transition: lightbox.dragRef.current ? 'none' : 'transform 0.15s ease',
                  cursor: lightbox.scale > 1 ? (lightbox.dragRef.current ? 'grabbing' : 'grab') : 'default',
                }} />
              <div className="lightbox-zoom" onClick={(event) => event.stopPropagation()}>
                <button type="button" aria-label="Alejar" title="Alejar"
                  onClick={() => lightbox.zoomBy(-0.25)} disabled={lightbox.scale <= 1}>−</button>
                <button type="button" onClick={lightbox.resetZoom} title="Restablecer zoom">
                  {Math.round(lightbox.scale * 100)}%
                </button>
                <button type="button" aria-label="Acercar" title="Acercar"
                  onClick={() => lightbox.zoomBy(0.25)} disabled={lightbox.scale >= 4}>+</button>
              </div>
              <figcaption>
                <strong>{selected.filename}</strong><span>{lightbox.formatDate(selected.modified_iso)}</span>
                {lightbox.images.length > 1 && (
                  <span className="lightbox-counter">{currentIndex + 1} / {lightbox.images.length}</span>
                )}
              </figcaption>
              <div className="lightbox-actions">
                <button type="button" aria-pressed={lightbox.favorites.has(selected.filename)}
                  onClick={() => lightbox.toggleFavorite(selected.filename)}>
                  {lightbox.favorites.has(selected.filename) ? '★ Favorita' : '☆ Favorita'}
                </button>
                <button type="button" onClick={() => lightbox.openOriginal(selected.filename)}>Abrir original</button>
                <button type="button" onClick={() => lightbox.copyName(selected.filename)}>Copiar nombre</button>
                <button type="button" onClick={() => lightbox.copyImage(selected.filename)}>Copiar imagen</button>
                <button type="button" onClick={() => lightbox.handleUpscale(selected.filename, 2)}
                  disabled={lightbox.upscaling} aria-busy={lightbox.upscaling}>
                  {lightbox.upscaling ? 'Upscaleando…' : 'Upscale x2'}
                </button>
                <a className="button-link" href={jpegUrl(selected.filename)} download>Descargar JPEG</a>
                {lightbox.canReuse && (
                  <button type="button" onClick={lightbox.handleReuseParams}>Reusar parámetros</button>
                )}
                <button type="button" className="danger" onClick={() => lightbox.handleDelete(selected)}>Borrar</button>
              </div>
              <section className="params-panel">
                <button type="button" className="params-toggle" aria-expanded={lightbox.showParams}
                  onClick={() => lightbox.setShowParams((visible) => !visible)}>
                  {lightbox.showParams ? '▾' : '▸'} Parámetros
                </button>
                {lightbox.showParams && <div className="params-body">{lightbox.paramsPanel}</div>}
              </section>
            </figure>
          </div>
        );
      })()}
    </div>
  );
}
