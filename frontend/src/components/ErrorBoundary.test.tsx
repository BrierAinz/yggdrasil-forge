/**
 * Lo que importa del boundary no es que muestre un cartel: es que un throw en
 * un subárbol NO desmonte el resto de la app.
 *
 * React 18 sin boundary deja el `#root` vacío ante cualquier error de render.
 * Acá pasó de verdad: `modelBasename.split` sobre un `model` undefined tumbaba
 * la aplicación entera al abrir en el lightbox una imagen sin metadata, y desde
 * afuera se veía como "la Forja dejó de andar".
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import ErrorBoundary from './ErrorBoundary';

function Explota({ activo }: { activo: boolean }): React.ReactElement {
  if (activo) throw new Error('boom de render');
  return <p>contenido sano</p>;
}

describe('ErrorBoundary', () => {
  beforeEach(() => {
    // React escupe el error por consola aunque el boundary lo capture; sin
    // esto el output de la suite queda ilegible.
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('sin error, renderiza a sus hijos tal cual', () => {
    render(
      <ErrorBoundary>
        <Explota activo={false} />
      </ErrorBoundary>,
    );

    expect(screen.getByText('contenido sano')).toBeInTheDocument();
  });

  it('captura el throw y muestra el mensaje real del error', () => {
    render(
      <ErrorBoundary contexto="la galería">
        <Explota activo />
      </ErrorBoundary>,
    );

    expect(screen.getByRole('alert')).toBeInTheDocument();
    // El mensaje del error tiene que verse: "algo salió mal" a secas obliga a
    // abrir la consola para saber qué pasó.
    expect(screen.getByText('boom de render')).toBeInTheDocument();
    expect(screen.getByText(/la galería/)).toBeInTheDocument();
  });

  it('lo de al lado sobrevive: el resto de la app sigue en pie', () => {
    render(
      <div>
        <p>formulario de generación</p>
        <ErrorBoundary>
          <Explota activo />
        </ErrorBoundary>
      </div>,
    );

    // Esto es el punto de toda la feature.
    expect(screen.getByText('formulario de generación')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  it('reintentar vuelve a montar el subárbol', () => {
    function Caso() {
      const [roto, setRoto] = React.useState(true);
      return (
        <>
          <button type="button" onClick={() => setRoto(false)}>
            arreglar
          </button>
          <ErrorBoundary>
            <Explota activo={roto} />
          </ErrorBoundary>
        </>
      );
    }

    render(<Caso />);
    expect(screen.getByRole('alert')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'arreglar' }));
    fireEvent.click(screen.getByRole('button', { name: /reintentar/i }));

    expect(screen.getByText('contenido sano')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('cambiar resetKey reintenta solo (cambiar de pestaña)', () => {
    const { rerender } = render(
      <ErrorBoundary resetKey="gallery">
        <Explota activo />
      </ErrorBoundary>,
    );
    expect(screen.getByRole('alert')).toBeInTheDocument();

    rerender(
      <ErrorBoundary resetKey="queue">
        <Explota activo={false} />
      </ErrorBoundary>,
    );

    expect(screen.getByText('contenido sano')).toBeInTheDocument();
  });
});
