import React, { useEffect, useRef, useState } from 'react';
import { uploadControlImage, fetchControlNets } from '../api';
import type { ControlSpec, ControlNetInfo, ControlNetType } from '../api/types';

/** Máximo de señales ControlNet encadenadas (debe coincidir con el backend, F12a). */
export const MAX_CONTROLS = 4;

/** Etiquetas legibles por tipo de señal (F18). */
const TYPE_LABELS: Record<ControlNetType, string> = {
  canny: 'Bordes (canny)',
  depth: 'Profundidad (depth)',
  openpose: 'Pose (openpose)',
  scribble: 'Boceto (scribble)',
  lineart: 'Line art',
  softedge: 'Bordes suaves (softedge)',
  normal: 'Normal map',
  seg: 'Segmentación',
  tile: 'Tile',
  mlsd: 'Líneas rectas (mlsd)',
};

interface SlotState {
  /** Spec aplicado (upload confirmado); null mientras sube o slot sin imagen válida. */
  spec: ControlSpec | null;
  /** URL local del preview (object URL) — existe desde que el usuario elige el archivo. */
  thumbnailUrl: string | null;
  fileName: string | null;
  uploading: boolean;
  strength: number;
  canny: boolean;
  /** Tipo de ControlNet a cargar; null = "auto" (el backend elige el primero). */
  type: ControlNetType | null;
}

const emptySlot = (): SlotState => ({
  spec: null,
  thumbnailUrl: null,
  fileName: null,
  uploading: false,
  strength: 0.7,
  canny: true,
  type: null,
});

/** Construye el spec de un slot omitiendo `type` cuando está en auto. */
const specDe = (
  image_name: string,
  slot: Pick<SlotState, 'strength' | 'canny' | 'type'>,
): ControlSpec => ({
  image_name,
  strength: slot.strength,
  preprocess: slot.canny ? 'canny' : null,
  ...(slot.type ? { type: slot.type } : {}),
});

interface Props {
  /** Slots actuales (null = vacío). La lista nunca excede MAX_CONTROLS. */
  value: (ControlSpec | null)[];
  /** Notifica la lista completa de slots al padre (compactada o no, decide él). */
  onChange: (next: (ControlSpec | null)[]) => void;
  /** Canal de toasts del padre (mismo shape que en GenerationForm). */
  onToast: (msg: string, kind: 'ok' | 'error') => void;
}

/**
 * Sub-sección Control (ControlNet) del formulario de generación: multi-señal (F12b).
 *
 * Maneja una lista de hasta MAX_CONTROLS señales. Cada slot ocupado tiene:
 *  - imagen subida vía `uploadControlImage` (guardamos el `image_name`),
 *  - strength (0.1-1.5) y preprocess ("canny" | null) propios.
 *
 * El padre recibe la lista completa de slots (`null` = slot vacío) y decide
 * cómo serializarla en el payload (1 señal → `control`; 2-4 → `controls`).
 *
 * Retrocompat de tests (F10): el slot 0 expone los data-testid originales
 * sin sufijo (`control-file-input`, `control-thumb`, `control-uploaded`,
 * `control-remove`, `control-strength`, `control-canny`); los slots 1-3 usan
 * el mismo nombre con sufijo `-N`.
 */
const ControlSection: React.FC<Props> = ({ value, onChange, onToast }) => {
  // Estado local espejo de `value`: el spec que llega del padre (p.ej. al
  // restaurar desde historial) se fusiona con el preview local. Mientras el
  // upload no terminó, el slot tiene thumbnail pero spec=null.
  const [slots, setSlots] = useState<SlotState[]>([emptySlot()]);
  const [dragOverIdx, setDragOverIdx] = useState<number | null>(null);
  const inputRefs = useRef<(HTMLInputElement | null)[]>([]);
  // Tipos de ControlNet instalados (F18). Vacío = backend caído, sin
  // ControlNets o cliente viejo: el selector no se muestra y el
  // comportamiento es el de antes (el backend elige el primero del registry).
  const [availableTypes, setAvailableTypes] = useState<ControlNetType[]>([]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const installed: ControlNetInfo[] = await fetchControlNets();
        if (cancelled) return;
        const tipos = Array.from(
          new Set((installed ?? []).map((c) => c.type).filter((t): t is ControlNetType => !!t)),
        );
        setAvailableTypes(tipos);
      } catch {
        // Sin catálogo de ControlNets seguimos en modo "auto".
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // Sincronización padre → hijo: si el padre cambia los specs (restaurar
  // historial, quitar señal, reset), alineamos los slots preservando los
  // previews locales de uploads en curso.
  useEffect(() => {
    setSlots((prev) => {
      const nextLen = Math.max(value.length, 1);
      const next: SlotState[] = [];
      for (let i = 0; i < nextLen; i++) {
        const spec = value[i] ?? null;
        const old = prev[i];
        if (spec === null) {
          // Slot vacío: si había un preview local y NO hay upload en curso,
          // lo limpiamos (el padre quitó la señal).
          if (old && old.uploading) {
            next.push(old); // upload en curso: no tocar
          } else {
            if (old?.thumbnailUrl) URL.revokeObjectURL(old.thumbnailUrl);
            // Conservamos el slot solo si está dentro del rango visible;
            // los slots extra vacíos se descartan salvo el primero.
            next.push(emptySlot());
          }
        } else {
          // Slot ocupado: conservar preview local si ya existía para ese spec.
          next.push({
            spec,
            thumbnailUrl: old?.thumbnailUrl ?? null,
            fileName: old?.fileName ?? spec.image_name,
            uploading: false,
            strength: spec.strength,
            canny: spec.preprocess === 'canny',
            type: spec.type ?? null,
          });
        }
      }
      // Garantizar al menos un slot visible.
      return next.length > 0 ? next : [emptySlot()];
    });
  }, [value]);

  // Emision diferida al padre. Todas las mutaciones de slots ocurren dentro
  // del updater de setSlots, que React ejecuta en fase de RENDER (y dos veces
  // en StrictMode): llamar ahi a onChange actualiza el padre mientras se
  // renderiza el hijo ("Cannot update a component while rendering a different
  // component") y puede duplicar la notificacion. Guardamos los specs en un
  // ref y los emitimos en el efecto posterior al commit.
  const pendingEmit = useRef<(ControlSpec | null)[] | null>(null);

  const emitSpecs = (next: SlotState[]) => {
    pendingEmit.current = next.map((s) => s.spec);
  };

  useEffect(() => {
    if (pendingEmit.current === null) return;
    const specs = pendingEmit.current;
    pendingEmit.current = null;
    onChange(specs);
  });

  const updateSlot = (idx: number, patch: Partial<SlotState>) => {
    setSlots((prev) => {
      const next = prev.slice();
      next[idx] = { ...next[idx], ...patch };
      return next;
    });
  };

  const handleFile = async (idx: number, file: File) => {
    if (!file.type.startsWith('image/')) {
      onToast('Solo se admiten imágenes para ControlNet', 'error');
      return;
    }
    // Preview inmediato (reemplaza el anterior si lo había).
    const newUrl = URL.createObjectURL(file);
    setSlots((prev) => {
      const next = prev.slice();
      if (next[idx].thumbnailUrl) URL.revokeObjectURL(next[idx].thumbnailUrl!);
      next[idx] = { ...next[idx], thumbnailUrl: newUrl, fileName: file.name, uploading: true };
      return next;
    });
    try {
      const { image_name } = await uploadControlImage(file);
      setSlots((prev) => {
        const next = prev.slice();
        const s = next[idx];
        next[idx] = { ...s, spec: specDe(image_name, s), uploading: false };
        emitSpecs(next);
        return next;
      });
    } catch (err: any) {
      const msg = err?.message ?? 'Error al subir imagen de control';
      onToast(msg, 'error');
      // Rollback SOLO de este slot: limpiar preview y spec.
      setSlots((prev) => {
        const next = prev.slice();
        if (next[idx].thumbnailUrl) URL.revokeObjectURL(next[idx].thumbnailUrl!);
        next[idx] = {
          ...emptySlot(),
          strength: next[idx].strength,
          canny: next[idx].canny,
          type: next[idx].type,
        };
        emitSpecs(next);
        return next;
      });
    }
  };

  const onPickFile = (idx: number, e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) void handleFile(idx, file);
    // Reset para permitir re-seleccionar el mismo archivo.
    e.target.value = '';
  };

  const onDrop = (idx: number, e: React.DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    setDragOverIdx(null);
    const file = e.dataTransfer.files?.[0];
    if (file) void handleFile(idx, file);
  };

  const onDragOver = (idx: number, e: React.DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    setDragOverIdx(idx);
  };

  const onDragLeave = () => setDragOverIdx(null);

  const updateStrength = (idx: number, v: number) => {
    setSlots((prev) => {
      const next = prev.slice();
      const s = next[idx];
      const spec = s.spec ? { ...s.spec, strength: v } : null;
      next[idx] = { ...s, strength: v, spec };
      if (spec) emitSpecs(next);
      return next;
    });
  };

  const toggleCanny = (idx: number, nextChecked: boolean) => {
    setSlots((prev) => {
      const next = prev.slice();
      const s = next[idx];
      const spec: ControlSpec | null = s.spec
        ? { ...s.spec, preprocess: nextChecked ? 'canny' : null }
        : null;
      next[idx] = { ...s, canny: nextChecked, spec };
      if (spec) emitSpecs(next);
      return next;
    });
  };

  /**
   * Cambia el tipo de ControlNet del slot. Elegir un tipo distinto de canny
   * apaga el preprocesado de bordes: la imagen tiene que llegar ya
   * preprocesada (mapa de profundidad, esqueleto de pose, ...) porque el
   * unico preprocesador que corre el motor es Canny.
   */
  const updateType = (idx: number, nextType: ControlNetType | null) => {
    setSlots((prev) => {
      const next = prev.slice();
      const s = next[idx];
      const canny = nextType !== null && nextType !== 'canny' ? false : s.canny;
      const patched = { ...s, type: nextType, canny };
      patched.spec = s.spec ? specDe(s.spec.image_name, patched) : null;
      next[idx] = patched;
      if (patched.spec) emitSpecs(next);
      return next;
    });
  };

  const removeSlot = (idx: number) => {
    setSlots((prev) => {
      const target = prev[idx];
      if (target?.thumbnailUrl) URL.revokeObjectURL(target.thumbnailUrl);
      // Si es el único slot, lo reseteamos en lugar de eliminarlo.
      let next: SlotState[];
      if (prev.length === 1) {
        next = [emptySlot()];
      } else {
        // Compactar: eliminar el slot y correr los demás.
        next = prev.filter((_, i) => i !== idx);
      }
      emitSpecs(next);
      return next;
    });
  };

  const addSlot = () => {
    setSlots((prev) => {
      if (prev.length >= MAX_CONTROLS) return prev;
      const next = [...prev, emptySlot()];
      emitSpecs(next);
      return next;
    });
  };

  const tid = (base: string, idx: number) => (idx === 0 ? base : `${base}-${idx}`);
  const canAdd = slots.length < MAX_CONTROLS;

  return (
    <div className="control-section">
      {slots.map((slot, idx) => {
        const hasPreview = slot.thumbnailUrl !== null;
        return (
          <div className="control-slot" data-testid={tid('control-slot', idx)} key={idx}>
            {slots.length > 1 && (
              <span className="hint control-slot-label">Señal {idx + 1}</span>
            )}
            {!hasPreview ? (
              <label
                className={`drop-zone${dragOverIdx === idx ? ' drop-zone-active' : ''}`}
                onDrop={(e) => onDrop(idx, e)}
                onDragOver={(e) => onDragOver(idx, e)}
                onDragLeave={onDragLeave}
              >
                <input
                  ref={(el) => {
                    inputRefs.current[idx] = el;
                  }}
                  type="file"
                  accept="image/*"
                  onChange={(e) => onPickFile(idx, e)}
                  data-testid={tid('control-file-input', idx)}
                  style={{ display: 'none' }}
                />
                <button
                  type="button"
                  className="secondary-button"
                  disabled={slot.uploading}
                  onClick={() => inputRefs.current[idx]?.click()}
                >
                  {slot.uploading ? 'Subiendo…' : 'Elegir imagen de control'}
                </button>
                <span className="hint">o arrastra y suelta aquí</span>
              </label>
            ) : (
              <div className="control-preview">
                <img
                  src={slot.thumbnailUrl!}
                  alt={slot.fileName ?? 'control'}
                  className="control-thumb"
                  data-testid={tid('control-thumb', idx)}
                />
                <div className="control-meta">
                  <span className="control-name" title={slot.fileName ?? ''}>
                    {slot.fileName ?? slot.spec?.image_name ?? ''}
                  </span>
                  {!slot.uploading && slot.spec !== null && (
                    <span
                      className="hint control-uploaded"
                      data-testid={tid('control-uploaded', idx)}
                    >
                      subida ✓
                    </span>
                  )}
                  <button
                    type="button"
                    className="icon-button"
                    aria-label="Quitar imagen de control"
                    onClick={() => removeSlot(idx)}
                    title="Quitar imagen de control"
                    data-testid={tid('control-remove', idx)}
                  >
                    ✕
                  </button>
                </div>
              </div>
            )}

            <label title="Influencia del control sobre la generacion. Mayor = mas fiel a la estructura">
              Strength
              <input
                type="range"
                min={0.1}
                max={1.5}
                step={0.05}
                value={slot.strength}
                onChange={(e) => updateStrength(idx, Number(e.target.value))}
                data-testid={tid('control-strength', idx)}
              />
              <span className="range-value">{slot.strength.toFixed(2)}</span>
            </label>

            {availableTypes.length > 1 && (
              <label title="Que ControlNet cargar para esta senal. En auto el backend usa el primero instalado">
                Tipo
                <select
                  value={slot.type ?? ''}
                  onChange={(e) =>
                    updateType(idx, (e.target.value || null) as ControlNetType | null)
                  }
                  data-testid={tid('control-type', idx)}
                >
                  <option value="">Auto</option>
                  {availableTypes.map((t) => (
                    <option key={t} value={t}>
                      {TYPE_LABELS[t] ?? t}
                    </option>
                  ))}
                </select>
              </label>
            )}

            <label
              className="canny-checkbox"
              title={
                slot.type && slot.type !== 'canny'
                  ? 'El motor solo preprocesa bordes: para esta senal subi el mapa ya preprocesado'
                  : 'Aplica deteccion de bordes (Canny) antes de pasar al ControlNet loader'
              }
            >
              <input
                type="checkbox"
                checked={slot.canny}
                disabled={!!slot.type && slot.type !== 'canny'}
                onChange={(e) => toggleCanny(idx, e.target.checked)}
                data-testid={tid('control-canny', idx)}
              />
              Detectar bordes (canny)
            </label>
          </div>
        );
      })}

      {canAdd && (
        <button
          type="button"
          className="secondary-button control-add"
          onClick={addSlot}
          data-testid="control-add"
        >
          + Añadir otra señal ({slots.length}/{MAX_CONTROLS})
        </button>
      )}
    </div>
  );
};

export default ControlSection;
