import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import { App } from './App';
import './index.css';

const container = document.getElementById('root');
if (!container) {
  throw new Error('Brak elementu #root w dokumencie');
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
