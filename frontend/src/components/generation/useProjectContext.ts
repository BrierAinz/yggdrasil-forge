import { useEffect, useMemo, useState } from 'react';
import {
  fetchProject,
  fetchProjectReadiness,
  fetchProjects,
  type CreativeProject,
  type CreativeProjectSummary,
  type GenerationRequest,
  type ProjectReadiness,
} from '../../api';

export type ProjectStage = 'concept' | 'production';

export function useProjectContext(defaults: Partial<GenerationRequest>) {
  const [projects, setProjects] = useState<CreativeProjectSummary[]>([]);
  const [loadingProjects, setLoadingProjects] = useState(true);
  const [projectError, setProjectError] = useState<string | null>(null);
  const [selectedProjectId, setSelectedProjectId] = useState(defaults.project_id ?? '');
  const [selectedProject, setSelectedProject] = useState<CreativeProject | null>(null);
  const [loadingProject, setLoadingProject] = useState(false);
  const [selectedCollectionId, setSelectedCollectionId] = useState(defaults.collection_id ?? '');
  const [selectedDesignId, setSelectedDesignId] = useState(defaults.design_id ?? '');
  const [projectStage, setProjectStage] = useState<ProjectStage>(defaults.project_stage ?? 'concept');
  const [projectReadiness, setProjectReadiness] = useState<ProjectReadiness | null>(null);
  const [loadingReadiness, setLoadingReadiness] = useState(false);
  const [readinessError, setReadinessError] = useState<string | null>(null);

  useEffect(() => {
    fetchProjects()
      .then(setProjects)
      .catch((error) => setProjectError(String(error.message ?? error)))
      .finally(() => setLoadingProjects(false));
  }, []);

  useEffect(() => {
    setSelectedProjectId(defaults.project_id ?? '');
    setSelectedCollectionId(defaults.collection_id ?? '');
    setSelectedDesignId(defaults.design_id ?? '');
    setProjectStage(defaults.project_stage ?? 'concept');
  }, [defaults]);

  useEffect(() => {
    if (!selectedProjectId) {
      setSelectedProject(null);
      setLoadingProject(false);
      return;
    }
    let cancelled = false;
    setLoadingProject(true);
    setProjectError(null);
    fetchProject(selectedProjectId)
      .then((data) => {
        if (!cancelled) setSelectedProject(data);
      })
      .catch((error) => {
        if (!cancelled) {
          setSelectedProject(null);
          setProjectError(String(error.message ?? error));
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingProject(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedProjectId]);

  useEffect(() => {
    if (!selectedProjectId) {
      setProjectReadiness(null);
      setReadinessError(null);
      setLoadingReadiness(false);
      return;
    }
    let cancelled = false;
    setProjectReadiness(null);
    setReadinessError(null);
    setLoadingReadiness(true);
    fetchProjectReadiness(
      selectedProjectId,
      projectStage,
      selectedCollectionId || undefined,
      selectedDesignId || undefined,
    )
      .then((state) => {
        if (!cancelled) setProjectReadiness(state);
      })
      .catch((error) => {
        if (!cancelled) setReadinessError(String(error.message ?? error));
      })
      .finally(() => {
        if (!cancelled) setLoadingReadiness(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedProjectId, selectedCollectionId, selectedDesignId, projectStage]);

  const projectCollections = selectedProject?.collections ?? [];
  const selectedCollection = projectCollections.find(
    (collection) => collection.id === selectedCollectionId,
  );
  const projectDesigns = selectedCollection?.designs ?? [];
  const selectedDesign = projectDesigns.find((design) => design.id === selectedDesignId);
  const projectDesignCount = useMemo(
    () => projectCollections.reduce(
      (total, collection) => total + (collection.designs?.length ?? 0),
      0,
    ),
    [projectCollections],
  );
  const selectedRightsStatus = selectedDesign?.rights_status ?? selectedCollection?.rights_status;

  const handleSelectProject = (id: string) => {
    setSelectedProjectId(id);
    setSelectedProject(null);
    setSelectedCollectionId('');
    setSelectedDesignId('');
  };

  const handleSelectCollection = (id: string) => {
    setSelectedCollectionId(id);
    setSelectedDesignId('');
  };

  const gateBlocked = selectedProjectId !== '' && (
    loadingReadiness
    || projectReadiness === null
    || projectReadiness.ready === false
    || readinessError !== null
  );

  return {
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
    gateBlocked,
    setSelectedDesignId,
    setProjectStage,
    handleSelectProject,
    handleSelectCollection,
  };
}

export type ProjectContextController = ReturnType<typeof useProjectContext>;
