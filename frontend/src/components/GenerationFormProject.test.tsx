import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';

import GenerationForm from './GenerationForm';
import type {
  CreativeProject,
  CreativeProjectSummary,
  ModelCompatibility,
  ModelFamilyGroup,
  Style,
} from '../api';


const FAMILIES: ModelFamilyGroup[] = [
  {
    family: 'sdxl',
    label: 'Stable Diffusion XL',
    models: [
      { name: 'sdxl-base', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 },
    ],
  },
];

const COMPAT: ModelCompatibility = {
  model: { name: 'sdxl-base', kind: 'checkpoint', quantization: 'fp16', vram_min_gb: 8 },
  arch: 'sdxl',
  loras: { compatible: [], sin_clasificar: [] },
  vaes: { compatible: [], sin_clasificar: [] },
};

const SUMMARY: CreativeProjectSummary = {
  id: 'studio',
  name: 'PROMETEO × Brier Goods',
  client: 'Studio',
  status: 'active',
  collections: 2,
  designs: 5,
};

const PROJECT: CreativeProject = {
  id: 'studio',
  name: 'PROMETEO × Brier Goods',
  relationship: 'creative_collaboration',
  collections: [
    {
      id: 'originales-tanda-01',
      name: 'Tanda 01 — Diseños originales',
      rights_status: 'original',
      generation_enabled: true,
      designs: [
        { id: 'hf-new-001', name: 'La Portadora de la Chispa', rights_status: 'original' },
        { id: 'hf-new-002', name: 'Corazón Encadenado' },
      ],
    },
    {
      id: 'franquicias',
      name: 'Franquicias — seguimiento',
      generation_enabled: false,
      designs: [{ id: 'makima', name: 'Makima' }],
    },
  ],
};

const projectMocks = vi.hoisted(() => ({
  fetchProjectReadiness: vi.fn(),
}));

vi.mock('../api', () => ({
  fetchFamilies: vi.fn(async () => FAMILIES),
  fetchCompatible: vi.fn(async () => COMPAT),
  fetchModels: vi.fn(async () => []),
  fetchStyles: vi.fn(async () => [] as Style[]),
  submitGeneration: vi.fn(async () => ({ prompt_id: 'job-project-1' })),
  cleanGenerationRequest: vi.fn((request: unknown) => request),
  listImages: vi.fn(async () => []),
  createStyle: vi.fn(),
  deleteStyle: vi.fn(),
  fetchGenerationPresets: vi.fn(async () => []),
  saveGenerationPreset: vi.fn(),
  deleteGenerationPreset: vi.fn(),
  generateCloud: vi.fn(),
  fetchTagSuggestions: vi.fn(async () => []),
  fetchProjects: vi.fn(async () => [SUMMARY]),
  fetchProject: vi.fn(async () => PROJECT),
  fetchProjectReadiness: projectMocks.fetchProjectReadiness,
}));

vi.mock('../api/characters', () => ({
  fetchCharacters: vi.fn(async () => []),
  createCharacter: vi.fn(),
  updateCharacter: vi.fn(),
  deleteCharacter: vi.fn(),
  importCharacters: vi.fn(),
  fetchCharacterThumbnail: vi.fn(async () => null),
}));

describe('GenerationForm · proyectos creativos', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    projectMocks.fetchProjectReadiness.mockImplementation(
      async (
        projectId: string,
        stage: 'concept' | 'production',
        collectionId?: string,
        designId?: string,
      ) => ({
        project_id: projectId,
        stage,
        collection_id: collectionId ?? null,
        design_id: designId ?? null,
        required_gates: ['brief_approved'],
        gate_status: { brief_approved: true },
        missing_gates: [],
        ready: true,
      }),
    );
  });

  it('carga el proyecto y deshabilita colecciones bloqueadas', async () => {
    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={vi.fn()} />);

    const projectSelect = await screen.findByRole('combobox', { name: 'Proyecto' });
    fireEvent.change(projectSelect, { target: { value: 'studio' } });

    const collectionSelect = await screen.findByRole('combobox', { name: 'Colección' });
    await waitFor(() => {
      expect(within(collectionSelect).getByRole('option', { name: /Franquicias.*bloqueada/i }))
        .toBeDisabled();
    });
    expect(screen.getByText('Colaboración creativa')).toBeInTheDocument();
    expect(screen.getByText('2 colecciones · 3 diseños')).toBeInTheDocument();

    fireEvent.change(collectionSelect, { target: { value: 'originales-tanda-01' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Diseño' }), {
      target: { value: 'hf-new-001' },
    });
    expect(screen.getByText('Derechos: originales')).toBeInTheDocument();
    expect(await screen.findByText(/Compuertas listas para concepto/i)).toBeInTheDocument();
  });

  it('envía proyecto, colección, diseño y etapa en el payload', async () => {
    const { submitGeneration } = await import('../api');
    const onStart = vi.fn();
    render(<GenerationForm activePromptId={null} onStart={onStart} onToast={vi.fn()} />);

    fireEvent.change(await screen.findByRole('combobox', { name: 'Proyecto' }), {
      target: { value: 'studio' },
    });
    const collectionSelect = await screen.findByRole('combobox', { name: 'Colección' });
    await waitFor(() => expect(within(collectionSelect).getByText(/Tanda 01/i)).toBeInTheDocument());
    fireEvent.change(collectionSelect, { target: { value: 'originales-tanda-01' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Diseño' }), {
      target: { value: 'hf-new-001' },
    });
    fireEvent.change(screen.getByRole('combobox', { name: 'Etapa del proyecto' }), {
      target: { value: 'production' },
    });
    fireEvent.change(screen.getByPlaceholderText(/describe lo que quieres/i), {
      target: { value: 'a forge raven' },
    });
    expect(await screen.findByText(/Compuertas listas para producción/i))
      .toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Generar' }));

    await waitFor(() => expect(submitGeneration).toHaveBeenCalledTimes(1));
    expect((submitGeneration as any).mock.calls[0][0]).toMatchObject({
      project_id: 'studio',
      collection_id: 'originales-tanda-01',
      design_id: 'hf-new-001',
      project_stage: 'production',
    });
    expect(onStart).toHaveBeenCalledWith('job-project-1');
  });

  it('bloquea el proveedor cloud cuando hay un proyecto seleccionado', async () => {
    const onToast = vi.fn();
    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={onToast} />);

    fireEvent.change(await screen.findByRole('combobox', { name: 'Proyecto' }), {
      target: { value: 'studio' },
    });
    const modelSelect = await screen.findByRole('combobox', { name: /Modelo/i });
    fireEvent.change(modelSelect, { target: { value: 'cloud:seedream' } });

    expect(await screen.findByText(/flujo cloud no conserva las compuertas/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Generar' })).toBeDisabled();
  });

  it('muestra las compuertas faltantes y bloquea producción antes de enviar', async () => {
    projectMocks.fetchProjectReadiness.mockImplementation(
      async (
        projectId: string,
        stage: 'concept' | 'production',
        collectionId?: string,
        designId?: string,
      ) => ({
        project_id: projectId,
        stage,
        collection_id: collectionId ?? null,
        design_id: designId ?? null,
        required_gates: stage === 'production'
          ? ['brief_approved', 'client_approval', 'physical_sample']
          : ['brief_approved'],
        gate_status: {
          brief_approved: true,
          client_approval: false,
          physical_sample: false,
        },
        missing_gates: stage === 'production'
          ? ['client_approval', 'physical_sample']
          : [],
        ready: stage === 'concept',
      }),
    );
    const { submitGeneration } = await import('../api');
    render(<GenerationForm activePromptId={null} onStart={vi.fn()} onToast={vi.fn()} />);

    fireEvent.change(await screen.findByRole('combobox', { name: 'Proyecto' }), {
      target: { value: 'studio' },
    });
    const collectionSelect = await screen.findByRole('combobox', { name: 'Colección' });
    await waitFor(() => expect(within(collectionSelect).getByText(/Tanda 01/i)).toBeInTheDocument());
    fireEvent.change(collectionSelect, { target: { value: 'originales-tanda-01' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Diseño' }), {
      target: { value: 'hf-new-001' },
    });
    fireEvent.change(screen.getByRole('combobox', { name: 'Etapa del proyecto' }), {
      target: { value: 'production' },
    });

    expect(await screen.findByText(/faltan: aprobación conjunta, muestra física/i))
      .toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Generar' })).toBeDisabled();
    expect(submitGeneration).not.toHaveBeenCalled();
    expect(projectMocks.fetchProjectReadiness).toHaveBeenLastCalledWith(
      'studio',
      'production',
      'originales-tanda-01',
      'hf-new-001',
    );
  });
});
