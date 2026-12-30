import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  fetchFamilies,
  fetchCompatible,
  fetchStyles,
  createStyle,
  deleteStyle,
  submitGeneration,
  cleanGenerationRequest,
  type ModelFamilyGroup,
  type ModelCompatibility,
  type Style,
  type GenerationRequest,
  type LoraSelection,
  fetchGenerationPresets,
  saveGenerationPreset,
  deleteGenerationPreset,
  type GenerationPreset,
  type GenerationPresetParams,
  generateCloud,
  type CloudSize,
} from '../api';
import type { ArchCapabilities, ControlSpec } from '../api/types';
import GenerationFormView from './generation/GenerationFormView';
import {
  CLOUD_MODEL_VALUE,
  PROMPT_MAX_HEIGHT,
  PROMPT_MIN_HEIGHT,
  PROJECT_GATE_LABELS,
  loadStoredParams,
  saveParams,
} from './generation/constants';
import { useCharacters } from './generation/useCharacters';
import { useProjectContext } from './generation/useProjectContext';

interface Props {
  activePromptId: string | null;
  onStart: (id: string) => void;
  initialParams?: Partial<GenerationRequest>;
  onToast: (msg: string, kind: 'ok' | 'error') => void;
  onBatchQueued?: (count: number) => void;
  /** Se dispara cuando una generación cloud termina OK (para refrescar la galería). */
  onCloudDone?: () => void;
}

const GenerationForm: React.FC<Props> = ({ activePromptId, onStart, initialParams, onToast, onBatchQueued, onCloudDone }) => {
  const [families, setFamilies] = useState<ModelFamilyGroup[]>([]);
  const [loadingModels, setLoadingModels] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const defaults = useMemo(() => initialParams ?? loadStoredParams() ?? {}, [initialParams]);

  const [prompt, setPrompt] = useState(defaults.prompt ?? '');
  const [negativePrompt, setNegativePrompt] = useState(defaults.negative_prompt ?? '');
  const [model, setModel] = useState(defaults.model ?? '');
  const [width, setWidth] = useState(defaults.width ?? 1024);
  const [height, setHeight] = useState(defaults.height ?? 1024);
  const [steps, setSteps] = useState(defaults.steps ?? 30);
  const [cfg, setCfg] = useState(defaults.cfg ?? 7);
  const [seed, setSeed] = useState(defaults.seed != null ? String(defaults.seed) : '');
  const [seedLocked, setSeedLocked] = useState(() => {
    try {
      return localStorage.getItem('forja.seedLocked') === 'true';
    } catch {
      return false;
    }
  });
  const [styles, setStyles] = useState<Style[]>([]);
  const [loadingStyles, setLoadingStyles] = useState(true);
  const [selectedStyleId, setSelectedStyleId] = useState<string | null>(null);
  const [showSaveForm, setShowSaveForm] = useState(false);
  const [styleName, setStyleName] = useState('');
  const [presets, setPresets] = useState<GenerationPreset[]>([]);
  const [selectedPresetId, setSelectedPresetId] = useState('');
  const [showPresetSaveForm, setShowPresetSaveForm] = useState(false);
  const [presetName, setPresetName] = useState('');
  const [confirmPresetDelete, setConfirmPresetDelete] = useState(false);
  const [batchMode, setBatchMode] = useState(false);
  const [variations, setVariations] = useState<1 | 2 | 4 | 8>(1);
  // F13b: encolar al frente de la cola de ComfyUI (priority='front').
  const [priorityFront, setPriorityFront] = useState(false);

  // Cloud (Seedream 5.0): tamaño propio del proveedor; solo aplica cuando
  // model === CLOUD_MODEL_VALUE.
  const [cloudSize, setCloudSize] = useState<CloudSize>('2k');
  const [cloudBusy, setCloudBusy] = useState(false);

  // Compatibilidad: LoRAs y VAEs del modelo seleccionado.
  const [compat, setCompat] = useState<ModelCompatibility | null>(null);
  const [loadingCompat, setLoadingCompat] = useState(false);
  const [selectedLoras, setSelectedLoras] = useState<LoraSelection[]>([]);
  const [selectedVae, setSelectedVae] = useState<string>(''); // vacío = usar VAE del checkpoint
  const [compatArch, setCompatArch] = useState<string | null>(null);
  const [compatFamily, setCompatFamily] = useState<string | null>(null);
  // Capacidades de arquitectura del modelo elegido (M3): qué controles aplican
  // y valores recomendados. Las familias diffusion-only ocultan LoRA/ControlNet/
  // VAE/CLIP-skip porque el motor las ignora.
  const [caps, setCaps] = useState<ArchCapabilities | null>(null);
  const diffusionOnly = !!(caps && !caps.all_in_one);

  // Ref del textarea del prompt principal para el auto-crecer (scrollHeight).
  const promptRef = useRef<HTMLTextAreaElement | null>(null);

  // Ajusta la altura del textarea al contenido, con tope y scroll después.
  const autoGrowPrompt = () => {
    const el = promptRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.max(PROMPT_MIN_HEIGHT, Math.min(el.scrollHeight, PROMPT_MAX_HEIGHT))}px`;
    el.style.overflowY = el.scrollHeight > PROMPT_MAX_HEIGHT ? 'auto' : 'hidden';
  };

  // Re-ajusta cuando el valor cambia por fuera del tipeo (preset, "usar prompt", ✕ limpiar).
  useEffect(() => {
    autoGrowPrompt();
  }, [prompt]);

  // Settings avanzados
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [sampler, setSampler] = useState('');
  const [scheduler, setScheduler] = useState('');
  const [clipSkip, setClipSkip] = useState('');

  // ControlNet (sub-sección dentro de Avanzado). Lista de slots (null = slot
  // vacío). Convención del payload: 1 señal activa → `control`; 2-4 → `controls`.
  const [controls, setControls] = useState<(ControlSpec | null)[]>([]);
  const [showControl, setShowControl] = useState(false);
  const activeControls = controls.filter((c): c is ControlSpec => c !== null);

  const projectContext = useProjectContext(defaults);
  const {
    selectedProjectId,
    selectedCollectionId,
    selectedDesignId,
    projectStage,
    projectReadiness,
    readinessError,
    loadingReadiness,
  } = projectContext;

  const characterController = useCharacters({
    model,
    setModel,
    negativePrompt,
    selectedLoras,
    setSelectedLoras,
    width,
    setWidth,
    height,
    setHeight,
    steps,
    setSteps,
    cfg,
    setCfg,
    sampler,
    setSampler,
    scheduler,
    setScheduler,
    clipSkip,
    setClipSkip,
    selectedVae,
    setSelectedVae,
    seed,
    setSeed,
    seedLocked,
    onToast,
  });
  const { selectedCharacter, selectedCharacterId, selectedVariantId } = characterController;

  useEffect(() => {
    fetchFamilies('checkpoint')
      .then((data) => {
        setFamilies(data);
        setModel((prev) => {
          // No pisar la selección cloud (no es un checkpoint real).
          if (prev === '' && data.length > 0 && data[0].models.length > 0) {
            return data[0].models[0].name;
          }
          if (prev === CLOUD_MODEL_VALUE) return prev;
          // Si el valor guardado ya no existe entre los modelos cargados
          // (p.ej. un preset viejo), caer al primero disponible.
          const exists = data.some((f) => f.models.some((m) => m.name === prev));
          if (!exists && data.length > 0 && data[0].models.length > 0) {
            return data[0].models[0].name;
          }
          return prev;
        });
      })
      .catch((err) => setError(String(err.message ?? err)))
      .finally(() => setLoadingModels(false));

    fetchStyles()
      .then((data) => setStyles(data))
      .catch((err) => console.error('Error cargando estilos:', err))
      .finally(() => setLoadingStyles(false));

    fetchGenerationPresets()
      .then(setPresets)
      .catch((err) => console.error('Error cargando presets:', err));

  }, []);

  useEffect(() => {
    if (!initialParams) return;
    setPrompt(initialParams.prompt ?? '');
    setNegativePrompt(initialParams.negative_prompt ?? '');
    setModel(initialParams.model ?? model);
    setWidth(initialParams.width ?? 1024);
    setHeight(initialParams.height ?? 1024);
    setSteps(initialParams.steps ?? 30);
    setCfg(initialParams.cfg ?? 7);
    setSeed(initialParams.seed != null ? String(initialParams.seed) : '');
    if (initialParams.controls !== undefined) setControls(initialParams.controls ?? []);
    else if (initialParams.control !== undefined) setControls(initialParams.control ? [initialParams.control] : []);
  }, [initialParams]);

  // Cuando cambia el checkpoint, pedir compatibilidad y limpiar LoRAs/VAE si ya no aplican.
  useEffect(() => {
    if (!model || model === CLOUD_MODEL_VALUE) {
      setCompat(null);
      setCompatArch(null);
      setCompatFamily(null);
      setCaps(null);
      setLoadingCompat(false);
      return;
    }
    let cancelled = false;
    setLoadingCompat(true);
    fetchCompatible(model)
      .then((data) => {
        if (cancelled) return;
        setCompat(data);
        const newArch = data.arch ?? null;
        const base = data.model as { family?: string } | null;
        const newFamily = base?.family ?? null;
        setCompatArch((prev) => {
          if (prev !== null && prev !== newArch) {
            setSelectedLoras([]);
            setSelectedVae('');
          }
          return newArch;
        });
        setCompatFamily((prev) => {
          if (prev !== null && prev !== newFamily) {
            setSelectedLoras([]);
            setSelectedVae('');
          }
          return newFamily;
        });
        const newCaps = data.capabilities ?? null;
        setCaps(newCaps);
        if (newCaps && !newCaps.all_in_one) {
          // Diffusion-only (M3): el motor ignora loras/control/vae/clip_skip/
          // sampler y usa los valores de la spec; la UI los aplica y limpia
          // lo que no aplica.
          setSteps(newCaps.steps);
          setCfg(newCaps.cfg);
          setSampler(newCaps.sampler);
          setScheduler(newCaps.scheduler ?? '');
          setClipSkip('');
          setSelectedLoras([]);
          setSelectedVae('');
          setControls([]);
          setShowControl(false);
        }
      })
      .catch((err) => {
        if (cancelled) return;
        setCompat(null);
        setCompatArch(null);
        setCompatFamily(null);
        setCaps(null);
        setSelectedLoras([]);
        setSelectedVae('');
        console.error('Error cargando compatibilidad:', err);
      })
      .finally(() => {
        if (!cancelled) setLoadingCompat(false);
      });
    return () => {
      cancelled = true;
    };
  }, [model]);

  const isCloud = model === CLOUD_MODEL_VALUE;
  const isBusy = activePromptId !== null || cloudBusy;
  const projectCloudBlocked = isCloud && selectedProjectId !== '';
  const projectGateBlocked = projectContext.gateBlocked;
  // QoL: en modo simple (sin batch multi-línea ni cloud) no tiene sentido
  // habilitar Generar con el prompt vacío.
  const promptEmpty = prompt.trim() === '';
  const disableEmptyPrompt = promptEmpty && !batchMode && !isCloud;

  const selectedStyle = useMemo(
    () => styles.find((s) => s.id === selectedStyleId) ?? null,
    [styles, selectedStyleId]
  );

  const handleRandomSeed = () => {
    setSeed('');
  };

  const toggleSeedLocked = () => {
    setSeedLocked((prev) => {
      const next = !prev;
      try {
        localStorage.setItem('forja.seedLocked', String(next));
      } catch {
        // ignore
      }
      return next;
    });
  };

  const reloadStyles = () => {
    setLoadingStyles(true);
    fetchStyles()
      .then((data) => setStyles(data))
      .catch((err) => console.error('Error recargando estilos:', err))
      .finally(() => setLoadingStyles(false));
  };

  const handleDeleteStyle = async () => {
    if (!selectedStyle || selectedStyle.builtin) return;
    if (!window.confirm(`¿Borrar el estilo "${selectedStyle.name}"?`)) return;
    try {
      await deleteStyle(selectedStyle.id);
      setSelectedStyleId(null);
      reloadStyles();
      if (onToast) onToast('Estilo borrado', 'ok');
      else console.log('Estilo borrado');
    } catch (err: any) {
      const msg = err.message ?? 'Error al borrar estilo';
      setError(msg);
      if (onToast) onToast(msg, 'error');
      else console.error(msg);
    }
  };

  const presetParams = (): GenerationPresetParams => {
    const body = makeBody(prompt);
    const { prompt: _prompt, negative_prompt: _negative, seed: _seed, ...params } = body;
    return params;
  };

  const applyPreset = (preset: GenerationPreset) => {
    const params = preset.params;
    setModel(params.model ?? model);
    setWidth(params.width ?? width);
    setHeight(params.height ?? height);
    setSteps(params.steps ?? steps);
    setCfg(params.cfg ?? cfg);
    setSampler(params.sampler ?? '');
    setScheduler(params.scheduler ?? '');
    setClipSkip(params.clip_skip != null ? String(params.clip_skip) : '');
    setSelectedVae(params.vae ?? '');
    setSelectedLoras(params.loras ?? []);
  };

  const handlePresetChange = (id: string) => {
    setSelectedPresetId(id);
    setConfirmPresetDelete(false);
    const preset = presets.find((item) => item.id === id);
    if (preset) applyPreset(preset);
  };

  const handleSavePreset = async () => {
    const name = presetName.trim();
    if (!name) return;
    try {
      const created = await saveGenerationPreset(name, presetParams());
      setPresets((prev) => [...prev, created]);
      setSelectedPresetId(created.id);
      setShowPresetSaveForm(false);
      setPresetName('');
      onToast('Preset guardado', 'ok');
    } catch (err: any) {
      onToast(err.message ?? 'Error al guardar preset', 'error');
    }
  };

  const handleDeletePreset = async () => {
    if (!selectedPresetId) return;
    if (!confirmPresetDelete) {
      setConfirmPresetDelete(true);
      return;
    }
    try {
      await deleteGenerationPreset(selectedPresetId);
      setPresets((prev) => prev.filter((preset) => preset.id !== selectedPresetId));
      setSelectedPresetId('');
      setConfirmPresetDelete(false);
      onToast('Preset borrado', 'ok');
    } catch (err: any) {
      onToast(err.message ?? 'Error al borrar preset', 'error');
    }
  };

  const handleSaveStyle = async () => {
    const name = styleName.trim();
    if (!name) return;
    try {
      const suffix = prompt.trim();
      const negative = negativePrompt.trim() || undefined;
      const created = await createStyle(name, suffix, negative);
      setStyles((prev) => [...prev, created]);
      setSelectedStyleId(created.id);
      setShowSaveForm(false);
      setStyleName('');
      if (onToast) onToast('Estilo guardado', 'ok');
      else console.log('Estilo guardado');
    } catch (err: any) {
      const msg = err.message ?? 'Error al guardar estilo';
      setError(msg);
      if (onToast) onToast(msg, 'error');
      else console.error(msg);
    }
  };

  const makeBody = (line: string, seedOverride?: string): GenerationRequest => {
    const finalPrompt = selectedStyle ? `${line}, ${selectedStyle.positive_suffix}` : line;
    const finalNegative = selectedStyle && negativePrompt.trim() === '' ? (selectedStyle.negative ?? '') : negativePrompt;
    const seedValue = seedOverride !== undefined ? seedOverride : seed;
    const finalSeed: number = seedValue === '' ? Math.floor(Math.random() * 2 ** 32) : Number(seedValue);
    const body: GenerationRequest = {
      prompt: finalPrompt,
      negative_prompt: finalNegative,
      model,
      width,
      height,
      steps,
      cfg,
      seed: finalSeed,
    };
    // El personaje viaja por id: el backend le aplica trigger y negativo, y
    // rellena lo que no vaya explícito en el body.
    if (selectedCharacterId) body.character = selectedCharacterId;
    // La variante solo tiene sentido con un personaje elegido.
    if (selectedCharacterId && selectedVariantId) body.variant = selectedVariantId;
    if (selectedProjectId) {
      body.project_id = selectedProjectId;
      body.project_stage = projectStage;
      if (selectedCollectionId) body.collection_id = selectedCollectionId;
      if (selectedDesignId) body.design_id = selectedDesignId;
    }
    if (!(caps && !caps.all_in_one)) {
      // All-in-one: solo enviar campos avanzados si el usuario los configuro.
      // (steps/cfg base ya viajan arriba; el pipeline SDXL los usa tal cual.)
      if (sampler !== '') body.sampler = sampler;
      if (scheduler !== '') body.scheduler = scheduler;
      const clipNum = clipSkip === '' ? NaN : Number(clipSkip);
      if (clipSkip !== '' && Number.isInteger(clipNum) && clipNum >= 1 && clipNum <= 12) {
        body.clip_skip = clipNum;
      }
      if (selectedVae !== '') body.vae = selectedVae;
      if (selectedLoras.length > 0) body.loras = selectedLoras;
      if (activeControls.length === 1) body.control = activeControls[0];
      else if (activeControls.length > 1) body.controls = activeControls;
    } else {
      // Diffusion-only: el pipeline ignora clip_skip/vae, y sampler/scheduler
      // viajan como *_override porque el motor les da prioridad sobre la spec
      // (f811b3b). Las LoRAs SÍ viajan (LoraLoaderModelOnly encadenado desde el
      // UNETLoader, 24e07b4) y las señales de ControlNet también: el motor las
      // injerta sobre el KSampler (anima/zimage) o el CFGGuider (flux2). El
      // backend solo ofrece el panel si hay un ControlNet de la arquitectura
      // correcta instalado, y si no lo hubiera responde 422 accionable.
      body.steps_override = steps;
      body.cfg_override = cfg;
      if (sampler !== '') body.sampler_override = sampler;
      if (scheduler !== '') body.scheduler_override = scheduler;
      if (selectedLoras.length > 0) body.loras = selectedLoras;
      if (activeControls.length === 1) body.control = activeControls[0];
      else if (activeControls.length > 1) body.controls = activeControls;
    }
    if (priorityFront) body.priority = 'front';
    return body;
  };

  const persist = (body: GenerationRequest) => {
    const payload: Partial<GenerationRequest> = {
      prompt,
      negative_prompt: negativePrompt,
      model,
      width,
      height,
      steps,
      cfg,
      seed: body.seed,
    };
    if (body.sampler != null) payload.sampler = body.sampler;
    if (body.scheduler != null) payload.scheduler = body.scheduler;
    if (body.clip_skip != null) payload.clip_skip = body.clip_skip;
    if (body.vae != null) payload.vae = body.vae;
    if (body.loras && body.loras.length > 0) payload.loras = body.loras;
    if (body.project_id) {
      payload.project_id = body.project_id;
      payload.project_stage = body.project_stage ?? 'concept';
      if (body.collection_id) payload.collection_id = body.collection_id;
      if (body.design_id) payload.design_id = body.design_id;
    }
    // Persistimos solo la "intención" del control (image_name + params), no el File.
    if (body.control != null) payload.control = body.control;
    if (body.controls != null) payload.controls = body.controls;
    saveParams(payload);
  };

  const handleSubmit = async () => {
    if (isBusy || !model) return;

    setError(null);

    if (projectGateBlocked) {
      const missing = projectReadiness?.missing_gates
        .map((gate) => PROJECT_GATE_LABELS[gate] ?? gate)
        .join(', ');
      const msg = readinessError
        ?? (loadingReadiness
          ? 'Forja todavía está comprobando las compuertas del proyecto.'
          : `El proyecto está bloqueado para ${projectStage}${missing ? `; faltan: ${missing}` : '.'}`);
      setError(msg);
      onToast(msg, 'error');
      return;
    }

    if (projectCloudBlocked) {
      const msg = 'Los proyectos creativos sólo se ejecutan en el motor local para conservar compuertas y trazabilidad.';
      setError(msg);
      onToast(msg, 'error');
      return;
    }

    // Flujo cloud (Seedream 5.0): una sola llamada HTTP, sin WebSocket ni seed.
    if (isCloud) {
      const trimmed = prompt.trim();
      if (!trimmed) return;
      setCloudBusy(true);
      try {
        const res = await generateCloud(trimmed, cloudSize);
        onToast(`Imagen cloud lista: ${res.filename}`, 'ok');
        // Persistimos la selección cloud para la próxima sesión.
        saveParams({ prompt, negative_prompt: negativePrompt, model });
        if (onCloudDone) onCloudDone();
      } catch (err: any) {
        const msg = err.message ?? 'Error desconocido';
        setError(msg);
        onToast(msg, 'error');
      } finally {
        setCloudBusy(false);
      }
      return;
    }

    const lines = prompt
      .split('\n')
      .map((l) => l.trim())
      .filter((l) => l.length > 0);

    // Variaciones xN: N submits idénticos sin seed (el backend randomiza).
    // Todas comparten un group_id (F12c/F12d): el historial las agrupa y la
    // grilla comparativa las recupera con GET /history?group_id=.
    // BUG 1 (auditoría 3-bugs): si batchMode está activo, las variaciones NO
    // aplican — el tooltip lo dice y el selector está oculto, pero el bug era
    // que con batchMode + 1 sola línea el batch no disparaba y variations>1
    // encolaba igual xN. Forzamos variations=1 cuando batchMode está activo
    // para que el flujo sea determinista sin importar el número de líneas.
    const effectiveVariations = batchMode ? 1 : variations;
    if (effectiveVariations > 1) {
      if (seedLocked) {
        if (onToast) onToast('Las variaciones ignoran el lock de seed (cada una es aleatoria)', 'ok');
      }
      // Id corto de lote (<=64 chars, validación del backend).
      const groupId = `grp-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
      const queued: string[] = [];
      try {
        for (let i = 0; i < effectiveVariations; i++) {
          const body = cleanGenerationRequest(makeBody(prompt));
          // Omitir seed: el backend randomiza cuando no viene.
          delete (body as Partial<GenerationRequest>).seed;
          body.group_id = groupId;
          const res = await submitGeneration(body as GenerationRequest);
          queued.push(res.prompt_id);
        }
        if (onBatchQueued) onBatchQueued(queued.length);
        if (onToast) onToast(`${queued.length} variaciones encoladas`, 'ok');
      } catch (err: any) {
        const status = err.status;
        const msg = err.message ?? 'Error desconocido';
        if (status === 422 || status === 503) {
          setError(msg);
          onToast(msg, 'error');
          return;
        }
        setError(msg);
        onToast(msg, 'error');
      }
      return;
    }

    if (batchMode && lines.length > 1) {
      const queued: string[] = [];
      try {
        for (const line of lines) {
          const body = cleanGenerationRequest(makeBody(line));
          const res = await submitGeneration(body);
          queued.push(res.prompt_id);
        }
        if (onBatchQueued) onBatchQueued(queued.length);
        if (onToast) onToast(`${queued.length} trabajos encolados`, 'ok');
      } catch (err: any) {
        const status = err.status;
        const msg = err.message ?? 'Error desconocido';
        if (status === 422 || status === 503) {
          setError(msg);
          onToast(msg, 'error');
          return;
        }
        setError(msg);
        onToast(msg, 'error');
      }
      return;
    }

    if (seedLocked && seed === '') {
      const lockedSeed = String(Math.floor(Math.random() * 2 ** 32));
      setSeed(lockedSeed);
      const body = cleanGenerationRequest(makeBody(prompt, lockedSeed));
      persist(body);

      try {
        const res = await submitGeneration(body);
        onStart(res.prompt_id);
      } catch (err: any) {
        const msg = err.message ?? 'Error desconocido';
        setError(msg);
        onToast(msg, 'error');
      }
      return;
    }

    const body = cleanGenerationRequest(makeBody(prompt));
    persist(body);

    try {
      const res = await submitGeneration(body);
      onStart(res.prompt_id);
    } catch (err: any) {
      const msg = err.message ?? 'Error desconocido';
      setError(msg);
      onToast(msg, 'error');
    }
  };

  return (
    <GenerationFormView
      onGenerate={handleSubmit}
      preset={{ presets, selectedId: selectedPresetId, setSelectedId: setSelectedPresetId,
        showSave: showPresetSaveForm, setShowSave: setShowPresetSaveForm, name: presetName,
        setName: setPresetName, confirmDelete: confirmPresetDelete, onChange: handlePresetChange,
        onSave: handleSavePreset, onDelete: handleDeletePreset }}
      project={projectContext}
      projectCloudBlocked={projectCloudBlocked}
      style={{ styles, selectedId: selectedStyleId, setSelectedId: setSelectedStyleId,
        selected: selectedStyle, loading: loadingStyles, showSave: showSaveForm,
        setShowSave: setShowSaveForm, name: styleName, setName: setStyleName,
        onSave: handleSaveStyle, onDelete: handleDeleteStyle }}
      character={characterController}
      prompt={{ prompt, setPrompt, negativePrompt, setNegativePrompt, promptRef,
        autoGrow: autoGrowPrompt, batchMode, setBatchMode, priorityFront, setPriorityFront, isCloud }}
      settings={{ families, loadingModels, model, setModel, isCloud, compatArch, compatFamily,
        compat, loadingCompat, caps, diffusionOnly, cloudSize, setCloudSize, selectedVae,
        setSelectedVae, selectedLoras, setSelectedLoras, width, setWidth, height, setHeight,
        steps, setSteps, cfg, setCfg, seed, setSeed, seedLocked, handleRandomSeed,
        toggleSeedLocked, showAdvanced, setShowAdvanced, sampler, setSampler, scheduler,
        setScheduler, clipSkip, setClipSkip, controls, setControls, showControl,
        setShowControl, activeControls, onToast }}
      submit={{ isBusy, cloudBusy, isCloud, batchMode, variations, setVariations,
        disableEmptyPrompt, projectCloudBlocked, projectGateBlocked, error }}
    />
  );
};

export default GenerationForm;

