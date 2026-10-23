/**
 * Pobieranie danych z backendu bez zewnetrznej biblioteki.
 *
 * ``useResource`` obsluguje jedno zapytanie GET odswiezane przy zmianie kluczy, a
 * ``useAction`` polecenie wywolywane przez uzytkownika. Oba warianty pilnuja, zeby
 * odpowiedz zapytania porzuconego (np. po zmianie scenariusza) nie nadpisala stanu
 * juz nieaktualnym wynikiem.
 *
 * ``loading`` oznacza ladowanie dla nowych kluczy. Odswiezenie przez ``reload`` przy
 * tych samych kluczach odbywa sie w tle - widok zachowuje dotychczasowe dane, zamiast
 * na chwile zastepowac je wskaznikiem ladowania (co przewijaloby strone na gore).
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError } from '@/api/client';

export interface Resource<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  reload: () => void;
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message;
  }
  if (error instanceof Error) {
    return error.message;
  }
  return 'Nieznany blad komunikacji z serwerem';
}

export function useResource<T>(
  loader: () => Promise<T>,
  keys: ReadonlyArray<string | number | boolean | null | undefined>,
): Resource<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);

  const loaderRef = useRef(loader);
  loaderRef.current = loader;
  const loadedKeyRef = useRef<string | null>(null);
  const keySignature = JSON.stringify(keys);

  useEffect(() => {
    let active = true;
    if (loadedKeyRef.current !== keySignature) {
      setLoading(true);
      setError(null);
    }

    loaderRef
      .current()
      .then((value) => {
        if (active) {
          setData(value);
          setError(null);
        }
      })
      .catch((cause: unknown) => {
        if (active) {
          setError(errorMessage(cause));
        }
      })
      .finally(() => {
        if (active) {
          loadedKeyRef.current = keySignature;
          setLoading(false);
        }
      });

    return () => {
      active = false;
    };
    // Zaleznosci sa przekazywane przez wywolujacego - funkcja ``loader`` jest
    // tworzona na nowo przy kazdym renderze, wiec nie moze byc kluczem efektu.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keySignature, nonce]);

  const reload = useCallback(() => setNonce((value) => value + 1), []);

  return { data, loading, error, reload };
}

export interface Action<TArgs extends unknown[], TResult> {
  run: (...args: TArgs) => Promise<TResult | null>;
  pending: boolean;
  error: string | null;
  reset: () => void;
}

export function useAction<TArgs extends unknown[], TResult>(
  perform: (...args: TArgs) => Promise<TResult>,
): Action<TArgs, TResult> {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const performRef = useRef(perform);
  performRef.current = perform;

  const run = useCallback(async (...args: TArgs): Promise<TResult | null> => {
    setPending(true);
    setError(null);
    try {
      return await performRef.current(...args);
    } catch (cause: unknown) {
      setError(errorMessage(cause));
      return null;
    } finally {
      setPending(false);
    }
  }, []);

  const reset = useCallback(() => setError(null), []);

  return { run, pending, error, reset };
}

/** Odpytywanie stanu przebiegu w rownych odstepach - uzywane, gdy nie ma telemetrii. */
export function useInterval(callback: () => void, delayMs: number | null): void {
  const callbackRef = useRef(callback);
  callbackRef.current = callback;

  useEffect(() => {
    if (delayMs === null) {
      return undefined;
    }
    const timer = window.setInterval(() => callbackRef.current(), delayMs);
    return () => window.clearInterval(timer);
  }, [delayMs]);
}
