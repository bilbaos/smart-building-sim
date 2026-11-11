/**
 * Test E2E wejscia do aplikacji i interfejsu zaleznego od roli.
 *
 * Backend jest podstawiony atrapa, wiec test sprawdza tylko warstwe interfejsu:
 * ekran logowania bez sesji, sesje goscia (bez historii i panelu administratora)
 * oraz menu administratora. Uprawnienia egzekwuje backend - to pokrywaja testy
 * ``backend/tests/test_access.py``.
 */

import { expect, test } from '@playwright/test';

import { ADMIN_SESSION, stubBackend } from './fixtures';

test('bez sesji widac ekran logowania, a gosc wchodzi bez konta', async ({ page }) => {
  await stubBackend(page, null);
  await page.goto('/');

  await expect(page.getByRole('tab', { name: 'Logowanie' })).toBeVisible();
  await page.getByRole('button', { name: 'Kontynuuj jako gosc' }).click();

  await expect(page.getByText('Gosc - dane tylko w tej sesji')).toBeVisible();
  const nav = page.getByRole('navigation', { name: 'Nawigacja glowna' });
  await expect(nav.getByRole('link', { name: 'Konfiguracja' })).toBeVisible();
  await expect(nav.getByRole('link', { name: 'Historia' })).toHaveCount(0);
  await expect(nav.getByRole('link', { name: 'Panel administratora' })).toHaveCount(0);
});

test('gosc nie otworzy historii z adresu', async ({ page }) => {
  await stubBackend(page, null);
  await page.goto('/');
  await page.getByRole('button', { name: 'Kontynuuj jako gosc' }).click();

  await page.goto('/history');

  // Po przeladowaniu atrapa nadal zwraca sesje goscia, a trasa wraca do konfiguratora.
  await expect(page).toHaveURL(/\/$/);
});

test('administrator widzi panel administratora', async ({ page }) => {
  await stubBackend(page, ADMIN_SESSION);
  await page.goto('/');

  await expect(page.getByText('admin (administrator)')).toBeVisible();
  await expect(page.getByRole('link', { name: 'Panel administratora' })).toBeVisible();
});
