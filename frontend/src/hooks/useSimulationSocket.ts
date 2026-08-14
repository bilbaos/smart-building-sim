/**
 * Subskrypcja telemetrii przebiegu na zywo.
 *
 * Polaczenie jest odtwarzane automatycznie z rosnacym opoznieniem - chwilowa
 * utrata lacznosci nie przerywa symulacji po stronie serwera, wiec panel po prostu
 * dolacza z powrotem do trwajacego przebiegu.
 */

import { useCallback, useEffect, useRef } from 'react';

import { telemetryUrl } from '@/api/client';
import type { TelemetryFrame } from '@/api/types';
import { useSimulationStore } from '@/store/useSimulationStore';

const RECONNECT_DELAYS_MS = [500, 1000, 2000, 4000, 8000];
/** Kod zamkniecia wysylany przez serwer, gdy przebieg nie istnieje. */
const RUN_NOT_FOUND = 4404;

export interface SocketApi {
  send: (message: Record<string, unknown>) => void;
}

export function useSimulationSocket(runId: string | null): SocketApi {
  const socketRef = useRef<WebSocket | null>(null);
  const attemptRef = useRef(0);
  const timerRef = useRef<number | null>(null);
  const closedByUs = useRef(false);

  const applyFrame = useSimulationStore((state) => state.applyFrame);
  const setConnected = useSimulationStore((state) => state.setConnected);
  const setError = useSimulationStore((state) => state.setError);

  useEffect(() => {
    if (!runId) {
      return undefined;
    }

    closedByUs.current = false;

    const clearTimer = () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };

    const connect = () => {
      const socket = new WebSocket(telemetryUrl(runId));
      socketRef.current = socket;

      socket.onopen = () => {
        attemptRef.current = 0;
        setConnected(true);
        setError(null);
      };

      socket.onmessage = (event) => {
        try {
          applyFrame(JSON.parse(event.data as string) as TelemetryFrame);
        } catch {
          setError('Otrzymano ramke telemetrii w nieznanym formacie');
        }
      };

      socket.onclose = (event) => {
        setConnected(false);
        if (closedByUs.current || event.code === RUN_NOT_FOUND) {
          if (event.code === RUN_NOT_FOUND) {
            setError('Przebieg nie istnieje lub zostal juz zakonczony');
          }
          return;
        }
        const delay =
          RECONNECT_DELAYS_MS[Math.min(attemptRef.current, RECONNECT_DELAYS_MS.length - 1)];
        attemptRef.current += 1;
        timerRef.current = window.setTimeout(connect, delay);
      };

      socket.onerror = () => {
        // Szczegoly bledu i tak trafia do ``onclose`` - tu wystarczy oznaczyc rozlaczenie.
        setConnected(false);
      };
    };

    connect();

    return () => {
      closedByUs.current = true;
      clearTimer();
      socketRef.current?.close();
      socketRef.current = null;
      setConnected(false);
    };
  }, [runId, applyFrame, setConnected, setError]);

  const send = useCallback((message: Record<string, unknown>) => {
    const socket = socketRef.current;
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify(message));
    }
  }, []);

  return { send };
}
