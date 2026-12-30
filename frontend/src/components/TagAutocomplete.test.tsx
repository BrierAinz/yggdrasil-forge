import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import * as React from 'react';
import TagAutocomplete from './TagAutocomplete';
import type { TagSuggestion } from '../api';

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return {
    ...actual,
    fetchTagSuggestions: vi.fn(),
  };
});

import { fetchTagSuggestions } from '../api';
const fetchMock = vi.mocked(fetchTagSuggestions);

const SUGGESTIONS: TagSuggestion[] = [
  { tag: 'catgirl', count: 12 },
  { tag: 'cyberpunk cat', count: 7 },
  { tag: 'cat cafe', count: 3 },
];

interface HarnessProps {
  initial?: string;
  onChange?: (v: string) => void;
  multiline?: boolean;
  onKeyDown?: (e: React.KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => void;
}

function Harness(props: HarnessProps) {
  const [value, setValue] = React.useState(props.initial ?? '');
  return (
    <TagAutocomplete
      value={value}
      onChange={(v) => {
        setValue(v);
        props.onChange?.(v);
      }}
      onKeyDown={props.onKeyDown}
      limit={8}
      renderInput={(p) =>
        props.multiline ? (
          <textarea data-testid="prompt" {...p} />
        ) : (
          <input data-testid="prompt" {...p} />
        )
      }
    />
  );
}

/** Espera a que el dropdown se abra tras el debounce. */
async function flushDebounceAndOpen() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(300);
  });
}

describe('TagAutocomplete', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockResolvedValue(SUGGESTIONS);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('tipear dispara fetchTagSuggestions con el segmento correcto tras el debounce', async () => {
    vi.useFakeTimers();
    render(<Harness />);

    const input = screen.getByTestId('prompt') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'cat' } });

    expect(fetchMock).not.toHaveBeenCalled();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(249);
    });
    expect(fetchMock).not.toHaveBeenCalled();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith('cat', 8);
  });

  it('segmento de menos de 2 caracteres NO dispara fetch', async () => {
    vi.useFakeTimers();
    render(<Harness />);

    const input = screen.getByTestId('prompt') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'c' } });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
    });
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.change(input, { target: { value: '' } });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('toma el segmento despues de la ultima coma (ignora lo previo)', async () => {
    vi.useFakeTimers();
    render(<Harness initial="a cat, big eyes, " />);

    const input = screen.getByTestId('prompt') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'a cat, big eyes, do' } });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith('do', 8);
  });

  it('muestra las sugerencias recibidas con formato "tag (count)"', async () => {
    vi.useFakeTimers();
    const many: TagSuggestion[] = Array.from({ length: 8 }, (_, i) => ({ tag: `tag${i}`, count: 10 - i }));
    fetchMock.mockResolvedValue(many);

    render(<Harness />);
    const input = screen.getByTestId('prompt') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'ta' } });

    await flushDebounceAndOpen();

    const list = screen.getByRole('listbox');
    const items = Array.from(list.querySelectorAll<HTMLElement>('[role="option"]'));
    expect(items.length).toBe(8);

    for (let i = 0; i < 8; i++) {
      expect(items[i].textContent).toContain(`tag${i}`);
      expect(items[i].textContent).toContain(String(10 - i));
    }
  });

  it('Enter con el dropdown abierto reemplaza solo el ultimo segmento y agrega ", "', async () => {
    vi.useFakeTimers();
    const onChange = vi.fn();
    render(<Harness initial="a cat, big eyes, " onChange={onChange} />);

    const input = screen.getByTestId('prompt') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'a cat, big eyes, do' } });

    await flushDebounceAndOpen();
    expect(screen.queryByRole('listbox')).not.toBeNull();

    fireEvent.keyDown(input, { key: 'Enter' });

    const lastCallArg = onChange.mock.calls.at(-1)?.[0] as string;
    expect(lastCallArg).toBe('a cat, big eyes, catgirl, ');
  });

  it('Escape cierra el dropdown', async () => {
    vi.useFakeTimers();
    render(<Harness />);

    const input = screen.getByTestId('prompt') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'cat' } });

    await flushDebounceAndOpen();
    expect(screen.queryByRole('listbox')).not.toBeNull();

    fireEvent.keyDown(input, { key: 'Escape' });

    expect(screen.queryByRole('listbox')).toBeNull();
  });

  it('click afuera cierra el dropdown', async () => {
    vi.useFakeTimers();
    render(
      <div>
        <Harness />
        <button data-testid="outside">outside</button>
      </div>
    );

    const input = screen.getByTestId('prompt') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'cat' } });

    await flushDebounceAndOpen();
    expect(screen.queryByRole('listbox')).not.toBeNull();

    fireEvent.mouseDown(screen.getByTestId('outside'));

    expect(screen.queryByRole('listbox')).toBeNull();
  });

  it('Ctrl+Enter con dropdown cerrado NO inserta tag (deja pasar al consumidor)', async () => {
    vi.useFakeTimers();
    const external = vi.fn();
    render(
      <Harness
        initial="cat, "
        onKeyDown={external}
      />
    );

    const input = screen.getByTestId('prompt') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'cat, do' } });

    await flushDebounceAndOpen();
    expect(screen.queryByRole('listbox')).not.toBeNull();

    fireEvent.keyDown(input, { key: 'Escape' });
    expect(screen.queryByRole('listbox')).toBeNull();

    external.mockClear();
    fireEvent.keyDown(input, { key: 'Enter', ctrlKey: true });
    expect(external).toHaveBeenCalledTimes(1);
  });
});