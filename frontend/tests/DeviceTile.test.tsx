/**
 * Testy kafelka urzadzenia.
 *
 * Kafelek jest jedynym miejscem, w ktorym slownik ``detail`` z backendu trafia
 * bezposrednio do interfejsu, wiec test sprawdza takze to, ze nieznane pola sa
 * pomijane bez bledu - dodanie wielkosci w modelu urzadzenia nie moze psuc widoku.
 */

import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import type { DeviceSnapshot } from '@/api/types';
import { DeviceTile } from '@/components/DeviceTile';

function device(overrides: Partial<DeviceSnapshot> = {}): DeviceSnapshot {
  return {
    id: 'washing_machine',
    name: 'Pralka',
    category: 'shiftable',
    room: 'lazienka',
    icon: 'washing-machine',
    state: 'running',
    power_kw: 1.85,
    energy_kwh: 0.62,
    detail: { phase: 'grzanie wody', remaining_minutes: 75, cycle_energy_kwh: 0.9 },
    scheduled_start: '2025-01-12T23:00:00',
    deadline: '2025-01-13T07:00:00',
    progress: 0.25,
    ...overrides,
  };
}

describe('kafelek urzadzenia', () => {
  it('pokazuje nazwe, stan i moc', () => {
    render(<DeviceTile device={device()} />);

    expect(screen.getByText('Pralka')).toBeInTheDocument();
    expect(screen.getByText('Pracuje')).toBeInTheDocument();
    expect(screen.getByText(/1,85 kW/)).toBeInTheDocument();
  });

  it('pokazuje faze cyklu i czas pozostaly', () => {
    render(<DeviceTile device={device()} />);

    expect(screen.getByText('grzanie wody')).toBeInTheDocument();
    expect(screen.getByText('1 h 15 min')).toBeInTheDocument();
  });

  it('pokazuje postep zadania', () => {
    render(<DeviceTile device={device()} />);

    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '25');
  });

  it('pomija nieznane pola szczegolow', () => {
    render(<DeviceTile device={device({ detail: { nieznane_pole: 42, phase: null } })} />);

    expect(screen.queryByText('42')).not.toBeInTheDocument();
    expect(screen.getByText('Pralka')).toBeInTheDocument();
  });

  it('zglasza wybor urzadzenia', async () => {
    const onSelect = vi.fn();
    render(<DeviceTile device={device()} onSelect={onSelect} />);

    await userEvent.click(screen.getByRole('button'));

    expect(onSelect).toHaveBeenCalledWith('washing_machine');
  });

  it('bez obslugi wyboru kafelek nie jest klikalny', () => {
    render(<DeviceTile device={device()} />);

    expect(screen.getByRole('button')).toBeDisabled();
  });
});
