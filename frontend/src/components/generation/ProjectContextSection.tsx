import type { ProjectContextController, ProjectStage } from './useProjectContext';
import {
  PROJECT_GATE_LABELS,
  PROJECT_RELATIONSHIP_LABELS,
  PROJECT_RIGHTS_LABELS,
} from './constants';

interface Props {
  project: ProjectContextController;
  cloudBlocked: boolean;
}

export default function ProjectContextSection({ project, cloudBlocked }: Props) {
  const {
    projects,
    loadingProjects,
    projectError,
    selectedProjectId,
    selectedProject,
    loadingProject,
    selectedCollectionId,
    selectedDesignId,
    projectStage,
    projectReadiness,
    loadingReadiness,
    readinessError,
    projectCollections,
    projectDesigns,
    projectDesignCount,
    selectedRightsStatus,
    setSelectedDesignId,
    setProjectStage,
    handleSelectProject,
    handleSelectCollection,
  } = project;

  return (
    <fieldset className="project-context">
      <legend>Proyecto creativo</legend>
      <label>
        Proyecto
        <select
          aria-label="Proyecto"
          value={selectedProjectId}
          onChange={(event) => handleSelectProject(event.target.value)}
          disabled={loadingProjects}
        >
          <option value="">Sin proyecto</option>
          {projects.map((entry) => (
            <option key={entry.id} value={entry.id}>{entry.name}</option>
          ))}
        </select>
      </label>

      {selectedProjectId && (
        <div className="project-context-grid">
          <label>
            Colección
            <select
              aria-label="Colección"
              value={selectedCollectionId}
              onChange={(event) => handleSelectCollection(event.target.value)}
              disabled={loadingProject}
            >
              <option value="">Todo el proyecto</option>
              {projectCollections.map((collection) => (
                <option
                  key={collection.id}
                  value={collection.id}
                  disabled={collection.generation_enabled === false}
                >
                  {collection.name}
                  {collection.generation_enabled === false
                    ? ` — bloqueada${collection.rights_status
                      ? ` (derechos ${PROJECT_RIGHTS_LABELS[collection.rights_status] ?? collection.rights_status})`
                      : ''}`
                    : ''}
                </option>
              ))}
            </select>
          </label>

          <label>
            Diseño
            <select
              aria-label="Diseño"
              value={selectedDesignId}
              onChange={(event) => setSelectedDesignId(event.target.value)}
              disabled={!selectedCollectionId || loadingProject}
            >
              <option value="">Sin diseño específico</option>
              {projectDesigns.map((design) => (
                <option
                  key={design.id}
                  value={design.id}
                  disabled={design.generation_enabled === false}
                >
                  {design.name}
                  {design.generation_enabled === false
                    ? ` — bloqueado${design.rights_status
                      ? ` (derechos ${PROJECT_RIGHTS_LABELS[design.rights_status] ?? design.rights_status})`
                      : ''}`
                    : ''}
                </option>
              ))}
            </select>
          </label>

          <label>
            Etapa
            <select
              aria-label="Etapa del proyecto"
              value={projectStage}
              onChange={(event) => setProjectStage(event.target.value as ProjectStage)}
              disabled={loadingProject}
            >
              <option value="concept">Concepto</option>
              <option value="production">Producción — validar compuertas</option>
            </select>
          </label>
        </div>
      )}

      {loadingProjects && <span className="hint">Cargando proyectos…</span>}
      {loadingProject && <span className="hint">Cargando brief del proyecto…</span>}
      {selectedProject && (
        <>
          <div className="project-context-summary" aria-label="Resumen del proyecto">
            <span>
              {PROJECT_RELATIONSHIP_LABELS[selectedProject.relationship ?? '']
                ?? selectedProject.relationship
                ?? 'Proyecto creativo'}
            </span>
            <span>
              {projectCollections.length} {projectCollections.length === 1 ? 'colección' : 'colecciones'}
              {' · '}
              {projectDesignCount} {projectDesignCount === 1 ? 'diseño' : 'diseños'}
            </span>
            {selectedRightsStatus && (
              <span>Derechos: {PROJECT_RIGHTS_LABELS[selectedRightsStatus] ?? selectedRightsStatus}</span>
            )}
          </div>
          <span className="hint">
            Forja aplicará el brief y registrará proyecto, colección, diseño y etapa en el historial.
          </span>
        </>
      )}
      {selectedProjectId && loadingReadiness && (
        <span className="hint">Comprobando compuertas…</span>
      )}
      {projectReadiness?.ready && !loadingReadiness && (
        <span className="hint project-readiness-ready">
          Compuertas listas para {projectStage === 'concept' ? 'concepto' : 'producción'}.
        </span>
      )}
      {projectReadiness && !projectReadiness.ready && !loadingReadiness && (
        <span className="error project-context-warning">
          Bloqueado para {projectStage === 'concept' ? 'concepto' : 'producción'}; faltan:{' '}
          {projectReadiness.missing_gates
            .map((gate) => PROJECT_GATE_LABELS[gate] ?? gate)
            .join(', ')}.
        </span>
      )}
      {readinessError && (
        <span className="error project-context-warning">
          No se pudieron comprobar las compuertas: {readinessError}
        </span>
      )}
      {cloudBlocked && (
        <span className="error project-context-warning">
          El flujo cloud no conserva las compuertas del proyecto. Usa un modelo local o selecciona “Sin proyecto”.
        </span>
      )}
      {projectError && <span className="error project-context-warning">{projectError}</span>}
    </fieldset>
  );
}
