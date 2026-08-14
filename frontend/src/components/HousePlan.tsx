/**
 * Rzut mieszkania: urzadzenia pogrupowane w pomieszczenia.
 *
 * Uklad pomieszczen wynika z danych scenariusza (pole ``room`` kazdego urzadzenia),
 * a nie z zaszytej na sztywno listy - dodanie pokoju w pliku YAML od razu widac w
 * interfejsie. Kolejnosc grup jest ustalona po sumie mocy, zeby pomieszczenia
 * aktywne trafialy na gore.
 */

import { useMemo } from 'react';

import type { DeviceSnapshot } from '@/api/types';
import { formatKw } from '@/lib/format';

import { DeviceTile } from './DeviceTile';
import { Card, EmptyState } from './ui';

interface HousePlanProps {
  devices: DeviceSnapshot[];
  selectedId?: string | null;
  onSelect?: (deviceId: string) => void;
}

interface RoomGroup {
  room: string;
  devices: DeviceSnapshot[];
  loadKw: number;
}

function groupByRoom(devices: DeviceSnapshot[]): RoomGroup[] {
  const groups = new Map<string, DeviceSnapshot[]>();
  for (const device of devices) {
    const room = device.room || 'dom';
    const current = groups.get(room);
    if (current) {
      current.push(device);
    } else {
      groups.set(room, [device]);
    }
  }

  return Array.from(groups.entries())
    .map(([room, items]) => ({
      room,
      devices: [...items].sort((left, right) => right.power_kw - left.power_kw),
      loadKw: items.reduce((total, item) => total + item.power_kw, 0),
    }))
    .sort((left, right) => right.loadKw - left.loadKw || left.room.localeCompare(right.room, 'pl'));
}

export function HousePlan({ devices, selectedId, onSelect }: HousePlanProps) {
  const rooms = useMemo(() => groupByRoom(devices), [devices]);

  if (rooms.length === 0) {
    return (
      <EmptyState
        title="Brak urzadzen do pokazania"
        description="Uruchom przebieg na zywo, zeby zobaczyc stan instalacji w czasie symulacji."
      />
    );
  }

  return (
    <div className="grid gap-4 lg:grid-cols-2 xl:grid-cols-3">
      {rooms.map((group) => (
        <Card
          key={group.room}
          title={group.room}
          action={<span className="font-mono text-xs text-slate-400">{formatKw(group.loadKw)}</span>}
        >
          <div className="grid gap-2">
            {group.devices.map((device) => (
              <DeviceTile
                key={device.id}
                device={device}
                selected={device.id === selectedId}
                onSelect={onSelect}
              />
            ))}
          </div>
        </Card>
      ))}
    </div>
  );
}
