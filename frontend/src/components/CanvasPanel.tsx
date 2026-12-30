import { useState, useRef, useCallback, useEffect } from 'react';
import { Stage, Layer, Image as KonvaImage, Line } from 'react-konva';
import {
  submitImg2Img,
  submitInpaint,
  fetchCompatible,
  type LoraSelection,
  type ModelCompatibility,
  type Img2ImgParams,
  type InpaintParams,
} from '../api';
import { fetchCharacters, type Character } from '../api/characters';
import AdvancedSettings from './AdvancedSettings';
import CharacterPicker from './CharacterPicker';
import LoraPicker from './LoraPicker';

interface CanvasPanelProps {
  onToast?: (msg: string, kind: 'ok' | 'error') => void;
  onQueued?: (promptId: string) => void;
}

interface Point {
  x: number;
  y: number;
}

/**
 * Toma los strings crudos del UI y devuelve:
 * - clip_skip: número 1..12 si el usuario puso algo válido, sino undefined
 * - cfg/steps: siempre presentes (defaults sensatos si el usuario no movio sliders)
 * - sampler/scheduler/vae: el string si no esta vacio, sino undefined
 * - loras: el array solo si tiene al menos uno
 * De este modo submitImg2Img/submitInpaint solo envian los campos
 * que el usuario configuro (no pisamos defaults del backend).
 */
function buildAdvancedParams(
  sampler: string,
  scheduler: string,
  clipSkip: string,
  cfg: number,
  steps: number,
  selectedVae: string,
  selectedLoras: LoraSelection[]
): Pick<Img2ImgParams, 'sampler' | 'scheduler' | 'clip_skip' | 'cfg' | 'steps' | 'vae' | 'loras'> {
  const out: Pick<Img2ImgParams, 'sampler' | 'scheduler' | 'clip_skip' | 'cfg' | 'steps' | 'vae' | 'loras'> = {
    cfg,
    steps,
  };
  if (sampler !== '') out.sampler = sampler;
  if (scheduler !== '') out.scheduler = scheduler;
  const clipNum = clipSkip === '' ? NaN : Number(clipSkip);
  if (clipSkip !== '' && Number.isInteger(clipNum) && clipNum >= 1 && clipNum <= 12) {
    out.clip_skip = clipNum;
  }
  if (selectedVae !== '') out.vae = selectedVae;
  if (selectedLoras.length > 0) out.loras = selectedLoras;
  return out;
}

export default function CanvasPanel({ onToast, onQueued }: CanvasPanelProps) {
  const [file, setFile] = useState<File | null>(null);
  const [imgEl, setImgEl] = useState<HTMLImageElement | null>(null);
  const [prompt, setPrompt] = useState('');
  const [negative, setNegative] = useState('');
  const [denoise, setDenoise] = useState(0.75);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [maskMode, setMaskMode] = useState(false);
  const [brushSize, setBrushSize] = useState(30);
  const [strokes, setStrokes] = useState<Point[][]>([]);
  const [currentStroke, setCurrentStroke] = useState<Point[] | null>(null);
  // Settings avanzados (checkpoint + sampler/scheduler/clip_skip/vae/loras).
  // El canvas SIEMPRE tiene sliders cfg/steps propios (a diferencia de
  // GenerationForm, que también tiene presets), así que cfg/steps son
  // números fijos aqui, no strings vacíos.
  const [model, setModel] = useState('');
  // Personajes: en el Canvas aportan checkpoint + LoRAs + trigger + negativo.
  // El id viaja en el body y el backend resuelve el resto; además se precarga
  // el checkpoint en el input para que el usuario vea qué se va a usar.
  const [characters, setCharacters] = useState<Character[]>([]);
  const [selectedCharacterId, setSelectedCharacterId] = useState<string | null>(null);
  const [compat, setCompat] = useState<ModelCompatibility | null>(null);
  const [compatArch, setCompatArch] = useState<string | null>(null);
  const [selectedLoras, setSelectedLoras] = useState<LoraSelection[]>([]);
  const [selectedVae, setSelectedVae] = useState('');
  const [sampler, setSampler] = useState('');
  const [scheduler, setScheduler] = useState('');
  const [clipSkip, setClipSkip] = useState('');
  const [cfg, setCfg] = useState(7);
  const [steps, setSteps] = useState(30);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const stageRef = useRef<any>(null);
  // BUG 3 (auditoría 3-bugs): la URL que usa <img> debe guardarse en un ref
  // para poder revocarla en clearImage, al reemplazar la imagen y al
  // desmontar. Antes clearImage hacía URL.revokeObjectURL(URL.createObjectURL(file))
  // — revocaba una URL recién creada y dejaba sin revocar la real, fugas por
  // cada imagen cargada.
  const objectUrlRef = useRef<string | null>(null);
  const stageWidth = imgEl ? Math.min(512, imgEl.width) : 0;
  const stageHeight = imgEl ? Math.round((imgEl.height / imgEl.width) * stageWidth) : 0;

  // Cuando cambia el checkpoint, pedir compatibilidad. Limpiar LoRAs/VAE
  // si cambia la arquitectura (mismo patrón que GenerationForm).
  useEffect(() => {
    if (!model) {
      setCompat(null);
      setCompatArch(null);
      return;
    }
    let cancelled = false;
    fetchCompatible(model)
      .then((data) => {
        if (cancelled) return;
        setCompat(data);
        const newArch = data.arch ?? null;
        setCompatArch((prev) => {
          if (prev !== null && prev !== newArch) {
            setSelectedLoras([]);
            setSelectedVae('');
          }
          return newArch;
        });
      })
      .catch((err) => {
        if (cancelled) return;
        setCompat(null);
        setCompatArch(null);
        setSelectedLoras([]);
        setSelectedVae('');
        console.error('Error cargando compatibilidad (canvas):', err);
      });
    return () => {
      cancelled = true;
    };
  }, [model]);

  useEffect(() => {
    fetchCharacters()
      .then(setCharacters)
      .catch((err) => console.error('Error cargando personajes (canvas):', err));
  }, []);

  const handleSelectCharacter = useCallback(
    (id: string | null) => {
      setSelectedCharacterId(id);
      if (id === null) return;
      const c = characters.find((ch) => ch.id === id);
      // Precargar el checkpoint del personaje dispara el useEffect de compat
      // (LoRAs/VAE), igual que si el usuario lo tipeara. El resto (trigger,
      // negativo, LoRAs propias) lo resuelve el backend con el id.
      if (c?.model) setModel(c.model);
    },
    [characters]
  );

  const clearImage = useCallback(() => {
    if (objectUrlRef.current) {
      URL.revokeObjectURL(objectUrlRef.current);
      objectUrlRef.current = null;
    }
    setFile(null);
    setImgEl(null);
    setStrokes([]);
    setCurrentStroke(null);
    setMaskMode(false);
  }, []);

  const handleFile = useCallback((f: File) => {
    if (!f.type.startsWith('image/')) {
      setError('El archivo debe ser una imagen');
      onToast?.('El archivo debe ser una imagen', 'error');
      return;
    }
    setError(null);
    setFile(f);
    setStrokes([]);
    setCurrentStroke(null);
    // Reemplazar la imagen = revocar la URL anterior antes de crear la nueva.
    if (objectUrlRef.current) {
      URL.revokeObjectURL(objectUrlRef.current);
      objectUrlRef.current = null;
    }
    const url = URL.createObjectURL(f);
    objectUrlRef.current = url;
    const img = new window.Image();
    img.src = url;
    img.onload = () => setImgEl(img);
  }, [onToast]);

  const handleDrop = useCallback((e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    const f = e.dataTransfer.files?.[0];
    if (f) handleFile(f);
  }, [handleFile]);

  const handleDragOver = useCallback((e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
  }, []);

  const handleClick = useCallback(() => {
    inputRef.current?.click();
  }, []);

  const handleChange = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (f) handleFile(f);
  }, [handleFile]);

  const toggleMaskMode = useCallback(() => {
    setMaskMode((prev) => !prev);
  }, []);

  const clearMask = useCallback(() => {
    setStrokes([]);
    setCurrentStroke(null);
  }, []);

  const getStagePointer = (e: any): Point | null => {
    const stage = stageRef.current;
    if (!stage) return null;
    const pointer = stage.getPointerPosition();
    if (!pointer) return null;
    return { x: pointer.x, y: pointer.y };
  };

  const startStroke = useCallback((e: any) => {
    if (!maskMode) return;
    e.evt.preventDefault();
    const pos = getStagePointer(e);
    if (!pos) return;
    setCurrentStroke([pos]);
  }, [maskMode]);

  const moveStroke = useCallback((e: any) => {
    if (!maskMode || !currentStroke) return;
    e.evt.preventDefault();
    const pos = getStagePointer(e);
    if (!pos) return;
    setCurrentStroke((prev) => (prev ? [...prev, pos] : [pos]));
  }, [maskMode, currentStroke]);

  const endStroke = useCallback(() => {
    if (!currentStroke || currentStroke.length === 0) {
      setCurrentStroke(null);
      return;
    }
    setStrokes((prev) => [...prev, currentStroke]);
    setCurrentStroke(null);
  }, [currentStroke]);

  const buildMaskBlob = useCallback(async (): Promise<Blob> => {
    if (!imgEl) throw new Error('No hay imagen');
    const width = imgEl.naturalWidth;
    const height = imgEl.naturalHeight;
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('No se pudo crear contexto 2D');

    ctx.fillStyle = 'rgb(0,0,0)';
    ctx.fillRect(0, 0, width, height);

    const scaleX = width / stageWidth;
    const scaleY = height / stageHeight;

    ctx.strokeStyle = 'rgb(255,0,0)';
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';

    const allStrokes = [...strokes, currentStroke || []].filter((s) => s.length > 1);
    for (const stroke of allStrokes) {
      ctx.beginPath();
      ctx.lineWidth = brushSize * scaleX;
      for (let i = 0; i < stroke.length; i++) {
        const x = stroke[i].x * scaleX;
        const y = stroke[i].y * scaleY;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }

    return new Promise((resolve, reject) => {
      canvas.toBlob((blob) => {
        if (!blob) reject(new Error('No se pudo exportar la máscara'));
        else resolve(blob);
      }, 'image/png');
    });
  }, [imgEl, strokes, currentStroke, brushSize, stageWidth, stageHeight]);

  const handleSubmit = useCallback(async () => {
    if (!file || !prompt.trim()) return;
    setBusy(true);
    setError(null);
    // Componemos prompt + (negative_prompt opcional) + campos avanzados
    // opcionales. Los strings vacios y arrays vacios quedan fuera para
    // no pisar defaults del backend.
    const baseParams = {
      prompt: prompt.trim(),
      ...(negative.trim() ? { negative_prompt: negative.trim() } : {}),
      denoise,
      ...buildAdvancedParams(sampler, scheduler, clipSkip, cfg, steps, selectedVae, selectedLoras),
      ...(selectedCharacterId ? { character: selectedCharacterId } : {}),
    };
    try {
      if (strokes.length > 0) {
        const mask = await buildMaskBlob();
        const resp = await submitInpaint(file, mask, baseParams as InpaintParams);
        onToast?.('Inpaint encolado', 'ok');
        onQueued?.(resp.prompt_id);
      } else {
        const resp = await submitImg2Img(file, baseParams as Img2ImgParams);
        onToast?.('Trabajo encolado', 'ok');
        onQueued?.(resp.prompt_id);
      }
    } catch (err: any) {
      const msg = err?.message ?? 'Error al enviar trabajo';
      setError(msg);
      onToast?.(msg, 'error');
    } finally {
      setBusy(false);
    }
  }, [file, prompt, negative, denoise, sampler, scheduler, clipSkip, cfg, steps, selectedVae, selectedLoras, selectedCharacterId, strokes, buildMaskBlob, onToast, onQueued]);

  // Cleanup al desmontar: si quedó una object URL sin revocar, la soltamos
  // para que el GC pueda liberar el blob subyacente.
  useEffect(() => {
    return () => {
      if (objectUrlRef.current) {
        URL.revokeObjectURL(objectUrlRef.current);
        objectUrlRef.current = null;
      }
    };
  }, []);

  return (
    <div className="canvas-panel">
      <div
        className="dropzone"
        onDrop={handleDrop}
        onDragOver={handleDragOver}
        onClick={handleClick}
        role="button"
        tabIndex={0}
        aria-label="Suelta o haz clic para cargar una imagen"
      >
        {imgEl ? (
          <Stage
            ref={stageRef}
            width={stageWidth}
            height={stageHeight}
            onMouseDown={startStroke}
            onMouseMove={moveStroke}
            onMouseUp={endStroke}
            onMouseLeave={endStroke}
            onTouchStart={startStroke}
            onTouchMove={moveStroke}
            onTouchEnd={endStroke}
            style={{ cursor: maskMode ? 'crosshair' : 'default' }}
          >
            <Layer>
              <KonvaImage image={imgEl} width={stageWidth} height={stageHeight} />
            </Layer>
            <Layer listening={false}>
              {strokes.map((s, i) => (
                <Line
                  key={`s-${i}`}
                  points={s.flatMap((p) => [p.x, p.y])}
                  stroke="rgba(255,0,0,0.5)"
                  strokeWidth={brushSize}
                  lineCap="round"
                  lineJoin="round"
                  listening={false}
                />
              ))}
              {currentStroke && currentStroke.length > 0 && (
                <Line
                  points={currentStroke.flatMap((p) => [p.x, p.y])}
                  stroke="rgba(255,0,0,0.5)"
                  strokeWidth={brushSize}
                  lineCap="round"
                  lineJoin="round"
                  listening={false}
                />
              )}
            </Layer>
          </Stage>
        ) : (
          <div className="canvas-dropzone-inner">
            <span className="canvas-dropzone-icon" aria-hidden="true">
              🌳
            </span>
            <p className="dropzone-hint">Arrastra una imagen o haz clic para seleccionar</p>
          </div>
        )}
        <input
          ref={inputRef}
          type="file"
          accept="image/*"
          style={{ display: 'none' }}
          onChange={handleChange}
        />
      </div>

      <div className="canvas-fields">
        <label>
          Prompt
          <textarea
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="Describe qué quieres generar a partir de la imagen..."
            rows={3}
          />
        </label>

        <label>
          Prompt negativo
          <input
            type="text"
            value={negative}
            onChange={(e) => setNegative(e.target.value)}
            placeholder="Opcional: elementos a evitar"
          />
        </label>

        <label>
          Personaje
          <CharacterPicker
            characters={characters}
            selectedId={selectedCharacterId}
            onSelect={handleSelectCharacter}
            disabled={busy}
          />
        </label>

        <label>
          Checkpoint
          <input
            type="text"
            value={model}
            onChange={(e) => setModel(e.target.value)}
            placeholder="ej: sdxl-base (vacío = sin LoRAs/VAE específicos)"
            aria-label="Checkpoint para LoRAs y VAE compatibles"
          />
          {compatArch && (
            <span className="hint">Arquitectura detectada: <strong>{compatArch}</strong></span>
          )}
        </label>

        <label className="denoise-control">
          Denoise: {denoise.toFixed(2)}
          <input
            type="range"
            min={0.05}
            max={1}
            step={0.05}
            value={denoise}
            onChange={(e) => setDenoise(parseFloat(e.target.value))}
          />
        </label>

        <div className="row two-col">
          <label>
            Pasos: {steps}
            <input
              type="range"
              min={1}
              max={100}
              step={1}
              value={steps}
              onChange={(e) => setSteps(Number(e.target.value))}
            />
          </label>
          <label>
            CFG: {cfg}
            <input
              type="range"
              min={1}
              max={20}
              step={0.5}
              value={cfg}
              onChange={(e) => setCfg(Number(e.target.value))}
            />
          </label>
        </div>

        <details
          className="collapsible"
          open={showAdvanced}
          onToggle={(e) => setShowAdvanced((e.target as HTMLDetailsElement).open)}
        >
          <summary>Avanzado</summary>
          <AdvancedSettings
            sampler={sampler}
            onSamplerChange={setSampler}
            scheduler={scheduler}
            onSchedulerChange={setScheduler}
            clipSkip={clipSkip}
            onClipSkipChange={setClipSkip}
            cfg={cfg}
            onCfgPreset={setCfg}
            steps={steps}
            onStepsPreset={setSteps}
          />

          <label>
            VAE
            <select
              value={selectedVae}
              onChange={(e) => setSelectedVae(e.target.value)}
              disabled={!model || !compat}
            >
              <option value="">VAE del checkpoint</option>
              {compat?.vaes.compatible.map((v) => (
                <option key={v.name} value={v.name}>
                  {v.name}
                </option>
              ))}
              {compat?.vaes.sin_clasificar.map((v) => (
                <option key={`u-${v.name}`} value={v.name}>
                  ⚠ {v.name} (sin clasificar)
                </option>
              ))}
            </select>
            {!model && <span className="hint">Elegí un checkpoint para ver VAEs compatibles</span>}
          </label>

          <details className="collapsible" open={selectedLoras.length > 0}>
            <summary>
              LoRAs {selectedLoras.length > 0 && <span className="chip chip-run">{selectedLoras.length}</span>}
            </summary>
            <LoraPicker
              bucket={compat?.loras ?? null}
              selected={selectedLoras}
              onChange={setSelectedLoras}
            />
          </details>
        </details>

        {maskMode && (
          <label className="brush-control">
            Tamaño de pincel: {brushSize}px
            <input
              type="range"
              min={10}
              max={80}
              step={1}
              value={brushSize}
              onChange={(e) => setBrushSize(parseInt(e.target.value, 10))}
            />
          </label>
        )}

        {/* Sin clases, estos botones caían al default gris del navegador y
            desentonaban con el tema — mismo modo de fallo que el botón de
            Ajustes con su className="primary" inexistente. Detectado mirando
            la captura del smoke. */}
        <div className="canvas-actions">
          <button
            type="button"
            className="primary-button"
            onClick={handleSubmit}
            disabled={!file || !prompt.trim() || busy}
          >
            {busy ? 'Enviando...' : strokes.length > 0 ? 'Generar inpaint (zona pintada)' : 'Generar desde imagen'}
          </button>
          <button type="button" className="secondary-button" onClick={clearImage} disabled={!file}>
            Quitar
          </button>
          <button type="button" className="secondary-button" onClick={toggleMaskMode} disabled={!file}>
            {maskMode ? '✓ Máscara' : '🖌 Máscara'}
          </button>
          {maskMode && (
            <button
              type="button"
              className="secondary-button"
              onClick={clearMask}
              disabled={strokes.length === 0}
            >
              Limpiar máscara
            </button>
          )}
        </div>

        {error && <div className="error">{error}</div>}
      </div>
    </div>
  );
}