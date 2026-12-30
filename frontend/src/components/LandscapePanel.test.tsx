import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { request } from '../api/client';
import { LandscapePanel } from './LandscapePanel';

vi.mock('../api/client', () => ({ request: vi.fn(), API_BASE: '/api/v1', apiFetch: vi.fn() }));

it('sends the credit limit and resumes a cancelled landscape by its original ID', async () => {
  vi.mocked(request).mockResolvedValue({
    engines: ['twilight'], steps: 20,
    jobs: [{ id: 'sample', seed: 42, spent: 3, budget: 20, state: 'cancelled', engine: 'twilight' }],
  });
  render(<LandscapePanel />);
  fireEvent.click(await screen.findByRole('button', { name: 'Reanudar' }));
  await waitFor(() => expect(request).toHaveBeenCalledWith('/landscapes/sample/resume',
    expect.objectContaining({ method: 'POST' }), expect.any(String)));
  const create = screen.getByRole('button', { name: 'Crear paisaje' });
  await waitFor(() => expect(create).toBeEnabled());
  fireEvent.click(create);
  await waitFor(() => expect(request).toHaveBeenCalledWith('/landscapes',
    expect.objectContaining({ body: JSON.stringify({ engine: 'twilight', seed: 42, budget: 20 }) }),
    expect.any(String)));
});
