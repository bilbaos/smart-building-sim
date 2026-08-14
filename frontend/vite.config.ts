// Konfiguracja pochodzi z ``vitest/config``, bo obok ustawien Vite zawiera takze sekcje
// ``test`` - wersja z ``vite`` nie zna tego pola i sprawdzanie typow by je odrzucilo.
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import path from 'node:path';

// Backend dziala domyslnie na porcie 8000. Proxy pozwala uzywac wzglednych
// adresow (/api, /ws) zarowno w trybie deweloperskim, jak i w kontenerze.
const BACKEND_URL = process.env.VITE_BACKEND_URL ?? 'http://localhost:8000';

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, 'src'),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: BACKEND_URL,
        changeOrigin: true,
      },
      '/ws': {
        target: BACKEND_URL.replace(/^http/, 'ws'),
        ws: true,
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./tests/setup.ts'],
    include: ['tests/**/*.test.{ts,tsx}'],
  },
});
