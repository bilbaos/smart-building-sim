/**
 * Testy formatowania wielkosci prezentowanych w interfejsie.
 *
 * Formatowanie polskie uzywa spacji nierozdzielajacej jako separatora tysiecy i
 * przecinka jako separatora dziesietnego, dlatego porownania sa robione na cyfrach i
 * jednostkach, a nie na dokladnym ciagu znakow - inaczej test bylby zalezny od wersji
 * danych lokalizacyjnych srodowiska.
 */

import { describe, expect, it } from 'vitest';

import {
  formatDuration,
  formatKw,
  formatKwh,
  formatPercent,
  formatPrice,
  formatShare,
  signed,
  toDateInput,
} from '@/lib/format';

/** Zostawia same cyfry i separatory, sprowadzajac znak minus do postaci ASCII. */
const digits = (value: string): string =>
  value.replace(/\u2212/g, '-').replace(/[^\d,.-]/g, '');

describe('formatowanie jednostek', () => {
  it('dodaje jednostke mocy i dwa miejsca po przecinku', () => {
    expect(formatKw(1.5)).toMatch(/kW$/);
    expect(digits(formatKw(1.5))).toBe('1,50');
  });

  it('zachowuje znak przy mocy oddawanej do instalacji', () => {
    expect(digits(formatKw(-2.25))).toBe('-2,25');
  });

  it('podaje energie z jednym miejscem po przecinku', () => {
    expect(formatKwh(12.34)).toMatch(/kWh$/);
    expect(digits(formatKwh(12.34))).toBe('12,3');
  });

  it('podaje cene z czterema miejscami po przecinku', () => {
    expect(formatPrice(0.6543)).toMatch(/zl\/kWh$/);
    expect(digits(formatPrice(0.6543))).toBe('0,6543');
  });
});

describe('udzialy i procenty', () => {
  it('zamienia ulamek na procenty', () => {
    expect(digits(formatShare(0.4567))).toBe('45,7');
    expect(formatShare(0.4567)).toContain('%');
  });

  it('formatuje procenty bez ponownego skalowania', () => {
    expect(digits(formatPercent(12.5))).toBe('12,5');
  });

  it('oznacza wartosci dodatnie znakiem plus', () => {
    expect(signed(3.5)).toBe('+3,50');
    expect(digits(signed(-3.5))).toBe('-3,50');
  });
});

describe('czas trwania', () => {
  it('do godziny podaje minuty', () => {
    expect(formatDuration(45)).toBe('45 min');
  });

  it('powyzej godziny rozbija na godziny i minuty', () => {
    expect(formatDuration(125)).toBe('2 h 5 min');
  });

  it('pomija zerowe minuty', () => {
    expect(formatDuration(180)).toBe('3 h');
  });
});

describe('data dla pola formularza', () => {
  it('zwraca date lokalna, a nie przesunieta o strefe', () => {
    const value = new Date(2025, 0, 12, 23, 30);
    expect(toDateInput(value)).toBe('2025-01-12');
  });
});
