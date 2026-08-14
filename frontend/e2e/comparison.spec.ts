/**
 * Test E2E glownego przeplywu: konfiguracja, uruchomienie porownania, odczyt wyniku.
 *
 * Backend jest podstawiony atrapa (patrz ``fixtures.ts``), wiec test sprawdza wylacznie
 * warstwe interfejsu: czy formularz opisuje scenariusz, czy porownanie prowadzi do
 * widoku wyniku i czy w wyniku widac oszczednosc oraz oba raporty obok siebie.
 */

import { expect, test } from '@playwright/test';

import { stubBackend } from './fixtures';

test.beforeEach(async ({ page }) => {
  await stubBackend(page);
});

test('konfigurator opisuje wybrany scenariusz i taryfe', async ({ page }) => {
  await page.goto('/');

  await expect(page.getByRole('heading', { name: /Symulator inteligentnego budynku/ })).toBeVisible();
  await expect(page.getByText('Budynek odniesienia z pompa ciepla i wallboxem.')).toBeVisible();
  await expect(page.getByText('11,0 kW')).toBeVisible();
  await expect(page.getByText('Krzywa cen wybranego dnia')).toBeVisible();
});

test('uruchomienie porownania prowadzi do widoku oszczednosci', async ({ page }) => {
  await page.goto('/');

  await page.getByRole('button', { name: /Porownaj z optymalizacja i bez/ }).click();

  await expect(page).toHaveURL(/\/comparison\/cmp-1$/);
  await expect(page.getByText('Redukcja ceny srednioważonej')).toBeVisible();
  await expect(page.getByText('porownywalne')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Bez optymalizacji' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Z optymalizacja' })).toBeVisible();
});

test('historia pokazuje zapisane porownanie i pozwala je otworzyc', async ({ page }) => {
  await page.goto('/history');

  await expect(page.getByText(/Porownania \(1\)/)).toBeVisible();
  await page.getByRole('link', { name: 'Otworz' }).first().click();

  await expect(page).toHaveURL(/\/comparison\/cmp-1$/);
  await expect(page.getByText('Wiarygodnosc porownania')).toBeVisible();
});
