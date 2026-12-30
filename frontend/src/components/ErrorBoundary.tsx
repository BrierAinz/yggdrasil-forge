import React from 'react';

/**
 * Convierte una pantalla en blanco en un error legible.
 *
 * React 18 sin error boundary desmonta **todo** el árbol ante un throw en
 * render: el `#root` queda vacío y la app desaparece sin decir nada. Ya pasó
 * acá — `modelBasename.split` sobre un `model` undefined tumbaba la aplicación
 * entera al abrir en el lightbox una imagen sin metadata. Desde afuera se veía
 * como "la Forja dejó de andar", y hubo que instalar playwright y escuchar
 * `pageerror` para descubrir qué era.
 *
 * Con esto, ese mismo fallo muestra qué se rompió y deja el resto de la app en
 * pie. `resetKey` permite recuperarse sin recargar: al cambiar de pestaña el
 * boundary se resetea y vuelve a intentar renderizar.
 */

interface Props {
  children: React.ReactNode;
  /** Al cambiar este valor, el boundary se resetea y reintenta el render. */
  resetKey?: string | number;
  /** Qué se rompió, para el mensaje ("la galería", "el editor"...). */
  contexto?: string;
}

interface State {
  error: Error | null;
}

export default class ErrorBoundary extends React.Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    // Se deja en consola además del panel: es lo que lee el smoke visual
    // (`npm run smoke:ui`) y lo que queda si el usuario reporta el problema.
    console.error('[ErrorBoundary]', this.props.contexto ?? '', error, info.componentStack);
  }

  componentDidUpdate(prev: Props): void {
    if (prev.resetKey !== this.props.resetKey && this.state.error) {
      this.setState({ error: null });
    }
  }

  private reintentar = () => this.setState({ error: null });

  render(): React.ReactNode {
    const { error } = this.state;
    if (!error) return this.props.children;

    const donde = this.props.contexto ? ` en ${this.props.contexto}` : '';
    return (
      <div className="panel error-boundary" role="alert">
        <h3>Algo se rompió{donde}</h3>
        <p className="error">{error.message || 'Error desconocido'}</p>
        <p className="hint">
          El resto de la aplicación sigue funcionando. Si cambiás de pestaña y volvés,
          se reintenta solo.
        </p>
        <div className="workflow-actions">
          <button type="button" className="secondary-button" onClick={this.reintentar}>
            Reintentar
          </button>
          <button
            type="button"
            className="secondary-button"
            onClick={() => window.location.reload()}
          >
            Recargar la app
          </button>
        </div>
        {error.stack && (
          <details>
            <summary>Detalle técnico</summary>
            <pre className="params-prompt">{error.stack}</pre>
          </details>
        )}
      </div>
    );
  }
}
