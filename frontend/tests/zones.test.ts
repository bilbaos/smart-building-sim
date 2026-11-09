/**
 * Testy nazw stref: kazda taryfa nadaje wspolnym identyfikatorom stref wlasne nazwy.
 */

import { describe, expect, it } from 'vitest';

import { tariffZoneNames, zoneLabel, zoneLabelsFromPoints } from '@/lib/zones';

describe('zoneLabel', () => {
  it('uses the tariff name of the zone', () => {
    expect(zoneLabel('night', { night: 'zalecany pobor' })).toBe('Zalecany pobor');
  });

  it('falls back to the G13s name', () => {
    expect(zoneLabel('day_peak')).toBe('Dzienna szczytowa');
    expect(zoneLabel('day_peak', { night: 'nocna' })).toBe('Dzienna szczytowa');
  });
});

describe('zoneLabelsFromPoints', () => {
  it('collects one name per zone', () => {
    const points = [
      { zone: 'day_offpeak' as const, zone_label: 'pozaszczytowa' },
      { zone: 'day_peak' as const, zone_label: 'szczytowa' },
      { zone: 'day_offpeak' as const, zone_label: 'pozaszczytowa' },
    ];
    expect(zoneLabelsFromPoints(points)).toEqual({
      day_offpeak: 'pozaszczytowa',
      day_peak: 'szczytowa',
    });
  });
});

describe('tariffZoneNames', () => {
  it('lists zones in a fixed order', () => {
    expect(tariffZoneNames({ day_peak: 'dzienna', night: 'nocna' })).toBe('nocna, dzienna');
  });
});
