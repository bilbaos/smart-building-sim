/**
 * Konfiguracja testow E2E.
 *
 * Testy uruchamiaja pelny stos: serwer deweloperski Vite z proxy do backendu, ktory
 * musi dzialac pod adresem z ``VITE_BACKEND_URL``. Katalog ``e2e`` jest rozdzielony od
 * ``tests``, zeby Playwright i Vitest nie zbieraly tych samych plikow.
 */

import { defineConfig, devices } from '@playwright/test';

const PORT = 5173;
const BASE_URL = `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: BASE_URL,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: 'npm run dev',
    url: BASE_URL,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
