import { useEffect, useRef, useState } from 'react';
import {
  deleteImage,
  exportStaticGallery,
  fetchProjects,
  fetchImageMetadata,
  imageUrl,
  listImages,
  upscaleImage,
  type ImageInfo,
  type ImageMetadata,
  type CreativeProjectSummary,
} from '../api';
import { fetchCharacters, type Character } from '../api/characters';
import type { GenerationRequest } from '../api';
import { generationRequestFromHistory } from '../api/generation';
import GalleryView from './gallery/GalleryView';
import { metadataToGenerationRequest, modelBasename } from './gallery/utils';

const SEARCH_DEBOUNCE_MS = 300;

interface Props {
  version: number;
  onReuse?: (params: GenerationRequest) => void;
  onToast?: (message: string) => void;
  /**
   * Callback opcional disparado tras acciones que modifican el output dir
   * (borrar, upscalear…) para que el padre pueda refrescar la lista.
   */
  onRefresh?: () => void;
}

const Gallery: React.FC<Props> = ({ version, onReuse, onToast, onRefresh }) => {
  const [images, setImages] = useState<ImageInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<ImageInfo | null>(null);
  const [scale, setScale] = useState(1);
  const [origin, setOrigin] = useState('center center');
  // Pan (arrastrar) del lightbox cuando hay zoom (scale > 1).
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const dragRef = useRef<{ startX: number; startY: number; baseX: number; baseY: number } | null>(null);
  const [metadata, setMetadata] = useState<ImageMetadata | null>(null);
  const [metadataError, setMetadataError] = useState<string | null>(null);
  // Borrado con deshacer: la imagen se quita de la UI y el borrado real (API)
  // se difiere ~5s; "Deshacer" cancela antes de que ocurra.
  const [pendingDelete, setPendingDelete] = useState<{ img: ImageInfo; index: number } | null>(null);
  const deleteTimerRef = useRef<number | null>(null);
  const [showParams, setShowParams] = useState(true);
  const [upscaling, setUpscaling] = useState(false);
  // F15b: export de la galería estática en vuelo.
  const [exporting, setExporting] = useState(false);
  // Carga inicial: mientras el primer fetch no resuelve mostramos skeletons.
  const [loading, setLoading] = useState(true);
  // Filename recién llegado al tope: se destaca ~2.5s con un glow cyan.
  const [newFilename, setNewFilename] = useState<string | null>(null);
  const prevVersionRef = useRef(version);
  const pendingNewRef = useRef(false);
  const newHighlightTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Favoritos (solo localStorage; ordena esas imágenes al frente y permite
  // filtrar por ellas). Set de filenames.
  const [favorites, setFavorites] = useState<Set<string>>(() => {
    try {
      const raw = localStorage.getItem('forja:favorites');
      return new Set(raw ? (JSON.parse(raw) as string[]) : []);
    } catch {
      return new Set();
    }
  });
  const [onlyFavorites, setOnlyFavorites] = useState(false);

  // Densidad de la grilla (tamaño de miniatura), persistida.
  const [density, setDensity] = useState<'compact' | 'comfortable' | 'large'>(() => {
    try {
      const v = localStorage.getItem('forja:density');
      return v === 'compact' || v === 'large' ? v : 'comfortable';
    } catch {
      return 'comfortable';
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem('forja:density', density);
    } catch {
      // ignorar
    }
  }, [density]);

  const toggleFavorite = (filename: string) => {
    setFavorites((prev) => {
      const next = new Set(prev);
      if (next.has(filename)) next.delete(filename);
      else next.add(filename);
      try {
        localStorage.setItem('forja:favorites', JSON.stringify([...next]));
      } catch {
        // ignorar
      }
      return next;
    });
  };

  // Buscador: searchInput refleja el textarea/input; `search` es la versión
  // debounced (300ms) que efectivamente dispara el fetch. Mantener el ref del
  // último timeout para poder cancelarlo si el usuario sigue tipeando.
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const searchDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const searchRef = useRef<HTMLInputElement | null>(null);

  // Filtro por personaje: la lista se carga una vez al montar (si falla el
  // fetch queda vacía y el select no se muestra). '' = todos los personajes.
  const [characters, setCharacters] = useState<Character[]>([]);
  const [filterCharacter, setFilterCharacter] = useState('');
  const [projects, setProjects] = useState<CreativeProjectSummary[]>([]);
  const [filterProject, setFilterProject] = useState('');

  useEffect(() => {
    let cancelled = false;
    fetchCharacters()
      .then((data) => {
        if (!cancelled) setCharacters(data);
      })
      .catch(() => {
        // Sin personajes disponibles: dejamos la lista vacía (sin select).
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchProjects()
      .then((data) => {
        if (!cancelled) setProjects(data);
      })
      .catch(() => {
        // Sin proyectos disponibles: la galería sigue funcionando como antes.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Atajo "/" (fuera de inputs) enfoca el buscador de la galería.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== '/' || e.ctrlKey || e.altKey || e.metaKey) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) {
        return;
      }
      e.preventDefault();
      searchRef.current?.focus();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Debounce: tras 300ms sin cambios en searchInput, promovemos el valor a `search`.
  useEffect(() => {
    if (searchDebounceRef.current) clearTimeout(searchDebounceRef.current);
    searchDebounceRef.current = setTimeout(() => {
      setSearch(searchInput);
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      if (searchDebounceRef.current) clearTimeout(searchDebounceRef.current);
    };
  }, [searchInput]);

  useEffect(() => {
    let cancelled = false;
    setError(null);
    const trimmed = search.trim();
    // Proyecto y personaje son filtros excluyentes; ambos ignoran búsqueda.
    // Proyecto gana para conservar la trazabilidad de la colaboración.
    const promise = filterProject
      ? listImages({ project: filterProject })
      : filterCharacter
        ? listImages({ character: filterCharacter })
        : trimmed
          ? listImages({ search: trimmed })
          : listImages();
    promise
      .then((data) => {
        if (cancelled) return;
        setImages(data);
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(String(err.message ?? err));
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [version, search, filterCharacter, filterProject]);

  const clearSearch = () => {
    setSearchInput('');
    setSearch('');
  };

  const handleSearchChange = (value: string) => {
    setSearchInput(value);
    if (value) {
      setFilterProject('');
      setFilterCharacter('');
    }
  };

  // Elegir un personaje limpia el buscador: son dos filtros distintos y
  // combinarlos confunde (el backend además prioriza el personaje).
  const handleCharacterChange = (id: string) => {
    setFilterCharacter(id);
    if (id) {
      setFilterProject('');
      setSearchInput('');
      setSearch('');
    }
  };

  const handleProjectChange = (id: string) => {
    setFilterProject(id);
    if (id) {
      setFilterCharacter('');
      setSearchInput('');
      setSearch('');
    }
  };

  // QoL: cuando `version` incrementa (nueva forja), la imagen que queda al tope
  // se destaca ~2.5s. No se dispara en la carga inicial: el ref arranca con el
  // version del primer render y solo marca pendiente si version realmente sube.
  useEffect(() => {
    if (version !== prevVersionRef.current) {
      prevVersionRef.current = version;
      pendingNewRef.current = true;
    }
    if (pendingNewRef.current && images.length > 0) {
      pendingNewRef.current = false;
      setNewFilename(images[0].filename);
      if (newHighlightTimerRef.current) clearTimeout(newHighlightTimerRef.current);
      newHighlightTimerRef.current = setTimeout(() => setNewFilename(null), 2500);
    }
  }, [version, images]);

  useEffect(
    () => () => {
      if (newHighlightTimerRef.current) clearTimeout(newHighlightTimerRef.current);
    },
    [],
  );

  // Resetear zoom y pan cada vez que cambia la imagen del visor (cualquier vía).
  useEffect(() => {
    setScale(1);
    setOrigin('center center');
    setPan({ x: 0, y: 0 });
  }, [selected?.filename]);

  useEffect(() => {
    if (!selected) {
      setMetadata(null);
      setMetadataError(null);
      setShowParams(true);
      return;
    }
    let cancelled = false;
    setMetadata(null);
    setMetadataError(null);
    fetchImageMetadata(selected.filename)
      .then((data) => {
        if (cancelled) return;
        setMetadata(data);
      })
      .catch((err) => {
        if (cancelled) return;
        setMetadataError(String((err as Error).message ?? err));
      });
    return () => {
      cancelled = true;
    };
  }, [selected]);

  // Navegación por teclado del lightbox: ←/→ recorre la galería (clamp en los
  // bordes) y Escape cierra. El listener vive solo mientras hay selección.
  useEffect(() => {
    if (!selected) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setSelected(null);
        return;
      }
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      const idx = images.findIndex((i) => i.filename === selected.filename);
      if (idx === -1) return;
      const nextIdx = e.key === 'ArrowLeft' ? idx - 1 : idx + 1;
      if (nextIdx < 0 || nextIdx >= images.length) return;
      setSelected(images[nextIdx]);
      setScale(1);
      setOrigin('center center');
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [selected, images]);

  const formatDate = (iso: string) =>
    new Date(iso).toLocaleString('es-ES', {
      dateStyle: 'short',
      timeStyle: 'short',
    });

  // Borra de verdad (API). Si falla, refresca la galería para restaurar estado.
  const commitDelete = async (img: ImageInfo) => {
    try {
      await deleteImage(img.filename);
    } catch (err) {
      const msg = String((err as Error).message ?? err);
      if (onToast) onToast(msg);
      else setError(msg);
      onRefresh?.();
    }
  };

  const handleDelete = (img: ImageInfo, e?: React.MouseEvent) => {
    e?.stopPropagation();
    // Si ya había un borrado pendiente, confirmalo (real) antes de empezar otro.
    if (deleteTimerRef.current !== null) {
      window.clearTimeout(deleteTimerRef.current);
      deleteTimerRef.current = null;
      if (pendingDelete) void commitDelete(pendingDelete.img);
    }
    const index = images.findIndex((i) => i.filename === img.filename);
    setImages((prev) => prev.filter((i) => i.filename !== img.filename));
    if (selected?.filename === img.filename) setSelected(null);
    setPendingDelete({ img, index });
    deleteTimerRef.current = window.setTimeout(() => {
      deleteTimerRef.current = null;
      setPendingDelete(null);
      void commitDelete(img);
    }, 5000);
  };

  const undoDelete = () => {
    if (deleteTimerRef.current !== null) {
      window.clearTimeout(deleteTimerRef.current);
      deleteTimerRef.current = null;
    }
    if (pendingDelete) {
      const { img, index } = pendingDelete;
      setImages((prev) => {
        const next = [...prev];
        next.splice(Math.min(index, next.length), 0, img);
        return next;
      });
    }
    setPendingDelete(null);
  };

  // Al desmontar: cancelar el timer (la imagen NO se borra; reaparece al
  // refetch). Es un "deshacer por navegación" seguro.
  useEffect(() => {
    return () => {
      if (deleteTimerRef.current !== null) window.clearTimeout(deleteTimerRef.current);
    };
  }, []);

  const handleUpscale = async (filename: string, factor: number = 2) => {
    if (upscaling) return;
    setUpscaling(true);
    try {
      const result = await upscaleImage(filename, factor);
      onToast?.(`Upscale listo: ${result.filename}`);
      // Refrescamos la galería: si el padre provee onRefresh lo invocamos
      // (típicamente bumpeando `version`), si no, relistamos localmente.
      if (onRefresh) {
        onRefresh();
      } else {
        const trimmed = search.trim();
        const data = filterProject
          ? await listImages({ project: filterProject })
          : filterCharacter
            ? await listImages({ character: filterCharacter })
            : trimmed
              ? await listImages({ search: trimmed })
              : await listImages();
        setImages(data);
      }
    } catch (err) {
      const msg = String((err as Error).message ?? err);
      if (onToast) onToast(msg);
      else setError(msg);
    } finally {
      setUpscaling(false);
    }
  };

  const handleExport = async () => {
    if (exporting) return;
    setExporting(true);
    try {
      const result = await exportStaticGallery();
      const mb = (result.size_bytes / (1024 * 1024)).toFixed(1);
      const skipped =
        result.skipped > 0 ? `, ${result.skipped} saltadas` : '';
      onToast?.(
        `Galería exportada: ${result.images} imágenes (${mb} MB${skipped}) en ${result.dest}`,
      );
    } catch (err) {
      const msg = String((err as Error).message ?? err);
      if (onToast) onToast(msg);
      else setError(msg);
    } finally {
      setExporting(false);
    }
  };

  const handleWheel = (e: React.WheelEvent<HTMLImageElement>) => {
    e.preventDefault();
    const rect = (e.currentTarget as HTMLImageElement).getBoundingClientRect();
    const x = ((e.clientX - rect.left) / rect.width) * 100;
    const y = ((e.clientY - rect.top) / rect.height) * 100;
    setOrigin(`${x}% ${y}%`);
    setScale((prev) => {
      const delta = e.deltaY > 0 ? -0.2 : 0.2;
      const next = Math.min(4, Math.max(1, parseFloat((prev + delta).toFixed(2))));
      if (next === 1) setPan({ x: 0, y: 0 });
      return next;
    });
  };

  const resetZoom = () => {
    setScale(1);
    setOrigin('center center');
    setPan({ x: 0, y: 0 });
  };

  // Zoom con los botones del visor (centrado).
  const zoomBy = (delta: number) => {
    setOrigin('center center');
    setScale((prev) => {
      const next = Math.min(4, Math.max(1, parseFloat((prev + delta).toFixed(2))));
      if (next === 1) setPan({ x: 0, y: 0 });
      return next;
    });
  };

  // Arrastre para desplazar la imagen ampliada (solo con zoom).
  const onPanStart = (e: React.MouseEvent<HTMLImageElement>) => {
    if (scale <= 1) return;
    e.preventDefault();
    dragRef.current = { startX: e.clientX, startY: e.clientY, baseX: pan.x, baseY: pan.y };
  };
  const onPanMove = (e: React.MouseEvent<HTMLImageElement>) => {
    const d = dragRef.current;
    if (!d) return;
    setPan({ x: d.baseX + (e.clientX - d.startX), y: d.baseY + (e.clientY - d.startY) });
  };
  const onPanEnd = () => {
    dragRef.current = null;
  };

  const openOriginal = (filename: string) => {
    window.open(imageUrl(filename), '_blank');
  };

  const copyName = async (filename: string) => {
    try {
      await navigator.clipboard.writeText(filename);
      onToast?.(`Nombre copiado: ${filename}`);
    } catch (err) {
      const msg = String((err as Error).message ?? err);
      if (onToast) onToast(msg);
      else setError(msg);
    }
  };

  // QoL: copia un texto arbitrario (prompt/seed del panel de parámetros) con
  // toast de confirmación reutilizando el patrón de copyName.
  const copyText = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      onToast?.('Copiado');
    } catch (err) {
      const msg = String((err as Error).message ?? err);
      if (onToast) onToast(msg);
      else setError(msg);
    }
  };

  // QoL: copia la imagen (no el nombre) al portapapeles como ClipboardItem.
  // Los PNG de la Forja son compatibles con clipboard.write en navegadores
  // modernos; si falla (permiso/soporte) avisa por toast.
  const copyImage = async (filename: string) => {
    try {
      const res = await fetch(imageUrl(filename));
      const blob = await res.blob();
      const item = new ClipboardItem({ [blob.type || 'image/png']: blob });
      await navigator.clipboard.write([item]);
      onToast?.('Imagen copiada al portapapeles');
    } catch (err) {
      const msg = String((err as Error).message ?? err);
      if (onToast) onToast(`No se pudo copiar la imagen: ${msg}`);
      else setError(msg);
    }
  };

  const handleReuseParams = () => {
    if (!metadata || !onReuse) return;
    if (metadata.history_params) {
      onReuse(generationRequestFromHistory(metadata.history_params));
    } else if (metadata.params) {
      onReuse(metadataToGenerationRequest(metadata.params));
    } else {
      return;
    }
    setSelected(null);
  };

  const renderParamsPanel = () => {
    if (metadataError) {
      return <div className="error">No se pudo leer la metadata: {metadataError}</div>;
    }
    if (!metadata) {
      return <div className="hint">Cargando parámetros…</div>;
    }
    if ((!metadata.available || !metadata.params) && !metadata.history_params) {
      return <div className="hint">Esta imagen no trae parámetros.</div>;
    }
    const historyParams = metadata.history_params;
    const project = historyParams?.project;
    if (!metadata.params && historyParams) {
      return (
        <dl className="params-grid">
          {project && (
            <>
              <dt>Proyecto</dt>
              <dd>{project.name}</dd>
              <dt>Alcance</dt>
              <dd>{historyParams.design_id ?? historyParams.collection_id ?? 'Todo el proyecto'}</dd>
              <dt>Etapa</dt>
              <dd>{historyParams.project_stage === 'production' ? 'Producción' : 'Concepto'}</dd>
            </>
          )}
          <dt>Prompt de entrada</dt>
          <dd className="params-prompt">{historyParams.prompt || <em>(vacío)</em>}</dd>
          <dt>Prompt negativo</dt>
          <dd className="params-prompt">{historyParams.negative_prompt || <em>(vacío)</em>}</dd>
        </dl>
      );
    }
    const p = metadata.params;
    if (!p) return <div className="hint">Esta imagen no trae parámetros.</div>;
    return (
      <dl className="params-grid">
        {project && (
          <>
            <dt>Proyecto</dt>
            <dd>{project.name}</dd>
            <dt>Alcance</dt>
            <dd>{historyParams?.design_id ?? historyParams?.collection_id ?? 'Todo el proyecto'}</dd>
            <dt>Etapa</dt>
            <dd>{historyParams?.project_stage === 'production' ? 'Producción' : 'Concepto'}</dd>
            <dt>Prompt de entrada</dt>
            <dd className="params-prompt">{historyParams?.prompt || <em>(vacío)</em>}</dd>
          </>
        )}
        <dt>Modelo</dt>
        <dd>{modelBasename(p.model)}</dd>
        <dt>{project ? 'Prompt preparado' : 'Prompt'}</dt>
        <dd className="params-prompt">
          {p.prompt || <em>(vacío)</em>}
          {p.prompt && (
            <button
              type="button"
              className="icon-button"
              aria-label="Copiar prompt"
              title="Copiar prompt"
              onClick={() => copyText(p.prompt)}
            >
              📋
            </button>
          )}
        </dd>
        <dt>Prompt negativo</dt>
        <dd className="params-prompt">{p.negative_prompt || <em>(vacío)</em>}</dd>
        <dt>Seed</dt>
        <dd>
          {p.seed}{' '}
          <button
            type="button"
            className="icon-button"
            aria-label="Copiar seed"
            title="Copiar seed"
            onClick={() => copyText(String(p.seed))}
          >
            📋
          </button>
        </dd>
        <dt>Steps</dt>
        <dd>{p.steps}</dd>
        <dt>CFG</dt>
        <dd>{p.cfg}</dd>
        <dt>Sampler</dt>
        <dd>{p.sampler_name}</dd>
        <dt>Scheduler</dt>
        <dd>{p.scheduler}</dd>
        <dt>Tamaño</dt>
        <dd>{p.width} × {p.height}</dd>
        {p.denoise != null && (
          <>
            <dt>Denoise</dt>
            <dd>{p.denoise}</dd>
          </>
        )}
        {p.clip_skip != null && (
          <>
            <dt>Clip skip</dt>
            <dd>{p.clip_skip}</dd>
          </>
        )}
        {p.vae && (
          <>
            <dt>VAE</dt>
            <dd>{p.vae}</dd>
          </>
        )}
        {p.loras && p.loras.length > 0 && (
          <>
            <dt>LoRAs</dt>
            <dd>
              <ul className="params-loras">
                {p.loras.map((l, i) => (
                  <li key={`${l.name}-${i}`}>
                    {l.name} <span className="muted">× {l.strength}</span>
                  </li>
                ))}
              </ul>
            </dd>
          </>
        )}
      </dl>
    );
  };

  // Orden de visualización: favoritos al frente (preservando el orden original),
  // y filtro opcional "solo favoritos".
  const base = onlyFavorites ? images.filter((i) => favorites.has(i.filename)) : images;
  const displayImages = [...base].sort(
    (a, b) => Number(favorites.has(b.filename)) - Number(favorites.has(a.filename)),
  );

  return (
    <GalleryView
      toolbar={{ searchInput, search, searchRef, clearSearch, handleSearchChange, projects,
        filterProject, handleProjectChange, characters, filterCharacter, handleCharacterChange,
        onlyFavorites, setOnlyFavorites, density, setDensity, exporting, handleExport }}
      grid={{ images, displayImages, loading, error, newFilename, favorites, toggleFavorite,
        setSelected, setScale, setOrigin, formatDate, copyImage, handleDelete, pendingDelete, undoDelete }}
      lightbox={{ selected, setSelected, images, scale, origin, pan, dragRef, handleWheel,
        resetZoom, zoomBy, onPanStart, onPanMove, onPanEnd, formatDate, favorites, toggleFavorite,
        openOriginal, copyName, copyImage, handleUpscale, upscaling,
        canReuse: Boolean((metadata?.params || metadata?.history_params) && onReuse),
        handleReuseParams, handleDelete, showParams, setShowParams, paramsPanel: renderParamsPanel() }}
    />
  );
};

export default Gallery;
