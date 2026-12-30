// Barrel: re-exporta el modulo api/ por dominio.
// Los componentes siguen importando desde '../api' como antes; este archivo
// se mantiene para no romper imports existentes ni los mocks de vitest
// (`vi.mock('../api', ...)`).
export * from './api/client';
export * from './api/types';
export * from './api/models';
export * from './api/images';
export * from './api/generation';
export * from './api/queue';
export * from './api/styles';
export * from './api/settings';
export * from './api/workflows';
export * from './api/tags';
export * from './api/generationPresets';
export * from './api/projects';
export * from './api/atelier';
export * from './api/pipelines';
export * from './api/security';
export * from './api/diagnostics';
