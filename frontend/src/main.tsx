import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import ErrorBoundary from './components/ErrorBoundary';
import './styles/base.css';
import './styles/buttons.css';
import './styles/forms.css';
import './styles/generation.css';
import './styles/gallery.css';
import './styles/queue-history.css';
import './styles/models.css';
import './styles/workflow.css';
import './styles/atelier.css';
import './styles/security.css';

const root = document.getElementById('root');
if (!root) throw new Error('No se encontró #root');

// Boundary de raíz: red de último recurso. El de App cubre las pestañas, pero
// un throw fuera de ese subárbol (header, toasts, el propio App) volvería a
// dejar el #root vacío y la pantalla en blanco.
createRoot(root).render(
  <React.StrictMode>
    <ErrorBoundary contexto="la aplicación">
      <App />
    </ErrorBoundary>
  </React.StrictMode>
);
