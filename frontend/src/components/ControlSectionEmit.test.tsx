/**
 * Regresion: ControlSection notificaba al padre DENTRO del updater de
 * setSlots, que React ejecuta en fase de render. Ademas del warning
 * "Cannot update a component while rendering a different component", en
 * StrictMode el updater corre dos veces, asi que el padre recibia la misma
 * notificacion duplicada. La emision va diferida a un efecto post-commit.
 *
 * Se monta ControlSection directo (sin GenerationForm) para que el conteo de
 * onChange sea inequivoco.
 */

import { StrictMode, useState } from 'react';
import { describe, it, expect, vi, beforeAll } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import ControlSection from './ControlSection';
import type { ControlSpec } from '../api/types';

vi.mock('../api', () => ({
  uploadControlImage: vi.fn(async () => ({ image_name: 'cn_emit.png' })),
  fetchControlNets: vi.fn(async () => []),
}));

beforeAll(() => {
  if (typeof URL.createObjectURL !== 'function') {
    (URL as unknown as { createObjectURL: (obj: Blob | File) => string }).createObjectURL = () =>
      'blob:mock-object-url';
  }
  if (typeof URL.revokeObjectURL !== 'function') {
    (URL as unknown as { revokeObjectURL: (url: string) => void }).revokeObjectURL = () => {
      /* no-op */
    };
  }
});

const SPEC_INICIAL: ControlSpec = {
  image_name: 'ya_subida.png',
  strength: 0.7,
  preprocess: 'canny',
};

/** Padre controlado: guarda lo que llega y lo devuelve como `value`. */
function Harness({ spy }: { spy: (next: (ControlSpec | null)[]) => void }) {
  const [value, setValue] = useState<(ControlSpec | null)[]>([SPEC_INICIAL]);
  return (
    <ControlSection
      value={value}
      onChange={(next) => {
        spy(next);
        setValue(next);
      }}
      onToast={() => {}}
    />
  );
}

describe('ControlSection - emision al padre', () => {
  it('en StrictMode un cambio de strength notifica al padre una sola vez', async () => {
    const spy = vi.fn();
    render(
      <StrictMode>
        <Harness spy={spy} />
      </StrictMode>,
    );

    const slider = screen.getByTestId('control-strength') as HTMLInputElement;
    fireEvent.change(slider, { target: { value: '1.20' } });

    await waitFor(() => {
      expect(spy).toHaveBeenCalled();
    });
    expect(spy).toHaveBeenCalledTimes(1);
    expect(spy.mock.calls[0][0][0]).toMatchObject({ strength: 1.2 });
  });

  it('en StrictMode apagar canny notifica al padre una sola vez', async () => {
    const spy = vi.fn();
    render(
      <StrictMode>
        <Harness spy={spy} />
      </StrictMode>,
    );

    fireEvent.click(screen.getByTestId('control-canny'));

    await waitFor(() => {
      expect(spy).toHaveBeenCalled();
    });
    expect(spy).toHaveBeenCalledTimes(1);
    expect(spy.mock.calls[0][0][0]).toMatchObject({ preprocess: null });
  });
});
