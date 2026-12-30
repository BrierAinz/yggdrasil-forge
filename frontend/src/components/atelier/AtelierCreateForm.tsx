import { useMemo, useState } from 'react';

import {
  type ApparelDesignSpec,
  type AtelierDesignSummary,
  type AtelierUpload,
  type PipelineRun,
  createApparelRun,
  registerAtelierCollection,
  registerAtelierDesign,
  registerAtelierProject,
  uploadAtelierAsset,
} from '../../api';

interface AtelierCreateFormProps {
  onCancel: () => void;
  onCreated: (design: AtelierDesignSummary, run: PipelineRun) => void;
}

interface FilesState {
  approved_source: File | null;
  restored_source: File | null;
  semantic_guide: File | null;
  collaboration_logo: File | null;
}

const splitList = (value: string) => value.split(',').map((item) => item.trim()).filter(Boolean);

const AtelierCreateForm: React.FC<AtelierCreateFormProps> = ({ onCancel, onCreated }) => {
  const [projectId, setProjectId] = useState('');
  const [projectName, setProjectName] = useState('');
  const [collectionId, setCollectionId] = useState('');
  const [collectionName, setCollectionName] = useState('');
  const [designId, setDesignId] = useState('');
  const [designName, setDesignName] = useState('');
  const [widthPx, setWidthPx] = useState(5316);
  const [heightPx, setHeightPx] = useState(5906);
  const [dpi, setDpi] = useState(300);
  const [artworkMaximumCm, setArtworkMaximumCm] = useState(45);
  const [colorways, setColorways] = useState('light_garment, dark_garment');
  const [printMethods, setPrintMethods] = useState('DTG, DTF');
  const [files, setFiles] = useState<FilesState>({
    approved_source: null,
    restored_source: null,
    semantic_guide: null,
    collaboration_logo: null,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const maximumDimensionCm = useMemo(
    () => Number(((Math.max(widthPx, heightPx) / Math.max(dpi, 1)) * 2.54).toFixed(4)),
    [dpi, heightPx, widthPx],
  );

  const setFile = (role: keyof FilesState, file: File | null) => {
    setFiles((current) => ({ ...current, [role]: file }));
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const requiredFiles = [files.approved_source, files.restored_source, files.semantic_guide];
    if (requiredFiles.some((file) => file === null)) {
      setError('Faltan la fuente aprobada, la restauración o la guía semántica.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await registerAtelierProject({ project_id: projectId, name: projectName });
      await registerAtelierCollection({
        project_id: projectId,
        collection_id: collectionId,
        name: collectionName,
      });
      const roles = Object.entries(files).filter(
        (entry): entry is [keyof FilesState, File] => entry[1] instanceof File,
      );
      const uploads = await Promise.all(
        roles.map(([role, file]) => uploadAtelierAsset(projectId, designId, role, file)),
      );
      const byRole = Object.fromEntries(
        uploads.map((upload) => [upload.role, upload]),
      ) as Partial<Record<AtelierUpload['role'], AtelierUpload>>;
      const approved = byRole.approved_source;
      if (!approved) throw new Error('La fuente aprobada no produjo un registro verificable.');
      const spec: ApparelDesignSpec = {
        project_id: projectId,
        collection_id: collectionId,
        design_id: designId,
        version: 1,
        name: designName,
        approved_source_sha256: approved.sha256,
        canvas: {
          width_px: widthPx,
          height_px: heightPx,
          dpi,
          maximum_dimension_cm: maximumDimensionCm,
          artwork_maximum_cm: artworkMaximumCm,
        },
        colorways: splitList(colorways),
        print_methods: splitList(printMethods),
        gate_status: {},
      };
      const registered = await registerAtelierDesign(spec);
      const run = await createApparelRun({
        workspace: approved.workspace,
        apparelSpec: spec as unknown as Record<string, unknown>,
        paths: Object.fromEntries(uploads.map((upload) => [upload.role, upload.path])),
      });
      onCreated(
        {
          project_id: projectId,
          collection_id: collectionId,
          design_id: designId,
          version: registered.version,
          name: designName,
          fingerprint: registered.fingerprint,
          created_iso: new Date().toISOString(),
        },
        run.run,
      );
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No se pudo iniciar el diseño.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="atelier-create" onSubmit={handleSubmit}>
      <div className="atelier-section-heading">
        <div>
          <span className="atelier-eyebrow">NUEVA ORDEN DE TRABAJO</span>
          <h3>Registrar e iniciar diseño</h3>
          <p>Los identificadores son permanentes; el arte y sus decisiones quedan auditados.</p>
        </div>
        <button type="button" className="secondary-button" onClick={onCancel}>Cancelar</button>
      </div>

      {error && (
        <div className="atelier-notice atelier-notice--error" role="alert">
          <strong>No se pudo preparar la orden.</strong>
          <span>{error}</span>
          <small>Revisa identificadores, archivos y dimensiones; ningún gate se aprueba automáticamente.</small>
        </div>
      )}

      <fieldset className="atelier-form-grid">
        <legend>01 / Registro</legend>
        <label>Proyecto ID<input required pattern="[A-Za-z0-9][A-Za-z0-9_-]{0,63}" value={projectId} onChange={(e) => setProjectId(e.target.value)} placeholder="studio" /></label>
        <label>Nombre del proyecto<input required value={projectName} onChange={(e) => setProjectName(e.target.value)} placeholder="Studio × Brier Goods" /></label>
        <label>Colección ID<input required pattern="[A-Za-z0-9][A-Za-z0-9_-]{0,63}" value={collectionId} onChange={(e) => setCollectionId(e.target.value)} placeholder="ANI-SKY-01" /></label>
        <label>Nombre de colección<input required value={collectionName} onChange={(e) => setCollectionName(e.target.value)} placeholder="Sky Atlas" /></label>
        <label>Diseño ID<input required pattern="[A-Za-z0-9][A-Za-z0-9_-]{0,63}" value={designId} onChange={(e) => setDesignId(e.target.value)} placeholder="SKY-004" /></label>
        <label>Nombre del diseño<input required value={designName} onChange={(e) => setDesignName(e.target.value)} placeholder="ASHEN HEIR" /></label>
      </fieldset>

      <fieldset className="atelier-form-grid atelier-form-grid--files">
        <legend>02 / Insumos verificados</legend>
        <label>Fuente aprobada<input required type="file" accept="image/png,image/webp,image/jpeg" onChange={(e) => setFile('approved_source', e.target.files?.[0] ?? null)} /><small>La firma SHA-256 de este archivo fija la versión.</small></label>
        <label>Restauración maestra<input required type="file" accept="image/png,image/webp,image/jpeg" onChange={(e) => setFile('restored_source', e.target.files?.[0] ?? null)} /><small>Resolución alta con alfa preservada.</small></label>
        <label>Guía semántica<input required type="file" accept="image/png,image/webp,image/jpeg" onChange={(e) => setFile('semantic_guide', e.target.files?.[0] ?? null)} /><small>Referencia para personaje, efectos y máscaras.</small></label>
        <label>Logo colaboración<input type="file" accept="image/png,image/webp,image/jpeg" onChange={(e) => setFile('collaboration_logo', e.target.files?.[0] ?? null)} /><small>Opcional; se integra como capa no imprimible.</small></label>
      </fieldset>

      <fieldset className="atelier-form-grid atelier-form-grid--technical">
        <legend>03 / Especificación técnica · plantilla inicial de 50 cm, confirmar con proveedor</legend>
        <label>Ancho px<input required type="number" min="1" max="20000" value={widthPx} onChange={(e) => setWidthPx(Number(e.target.value))} /></label>
        <label>Alto px<input required type="number" min="1" max="20000" value={heightPx} onChange={(e) => setHeightPx(Number(e.target.value))} /></label>
        <label>DPI<input required type="number" min="1" max="2400" value={dpi} onChange={(e) => setDpi(Number(e.target.value))} /></label>
        <label>Dimensión máxima<input readOnly value={`${maximumDimensionCm} cm`} /><small>Calculada desde píxeles y DPI.</small></label>
        <label>Arte máximo cm<input required type="number" min="0.1" max={maximumDimensionCm} step="0.0001" value={artworkMaximumCm} onChange={(e) => setArtworkMaximumCm(Number(e.target.value))} /></label>
        <label>Colorways<input required value={colorways} onChange={(e) => setColorways(e.target.value)} /><small>Separados por coma.</small></label>
        <label>Métodos de impresión<input required value={printMethods} onChange={(e) => setPrintMethods(e.target.value)} /><small>Separados por coma.</small></label>
      </fieldset>

      <div className="atelier-create-footer">
        <div><strong>Resultado</strong><span>Diseño inmutable + run apparel-v1@2, bloqueado hasta decisión humana.</span></div>
        <button type="submit" className="primary-button" disabled={busy}>{busy ? 'Preparando orden…' : 'Registrar e iniciar'}</button>
      </div>
    </form>
  );
};

export default AtelierCreateForm;
