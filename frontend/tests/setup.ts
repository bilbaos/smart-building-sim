/**
 * Wspolne przygotowanie srodowiska testow jednostkowych.
 *
 * Testy dzialaja w jsdom, ktore nie implementuje ``ResizeObserver`` - bez atrapy
 * wykresy Recharts nie daja sie zamontowac. Poza tym po kazdym tescie czyszczone jest
 * drzewo DOM, zeby stan jednego przypadku nie przeciekal do nastepnego.
 */

import '@testing-library/jest-dom/vitest';

import { cleanup } from '@testing-library/react';
import { afterEach, vi } from 'vitest';

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver;

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
