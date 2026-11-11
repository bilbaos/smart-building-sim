/**
 * Ekran wejscia: logowanie, rejestracja albo kontynuacja jako gosc.
 *
 * Wymagania co do loginu i hasla sa tu tylko podpowiedzia - sprawdza je backend
 * (``app/auth/passwords.py``) i odsyla liste niespelnionych warunkow.
 */

import { useState } from 'react';

import { Card, ErrorBanner } from '@/components/ui';
import { errorMessage } from '@/hooks/useAsync';
import { useAuthStore } from '@/store/useAuthStore';

type Mode = 'login' | 'register';

const MODES: Array<{ id: Mode; label: string }> = [
  { id: 'login', label: 'Logowanie' },
  { id: 'register', label: 'Rejestracja' },
];

export function Login() {
  const login = useAuthStore((state) => state.login);
  const register = useAuthStore((state) => state.register);
  const continueAsGuest = useAuthStore((state) => state.continueAsGuest);

  const [mode, setMode] = useState<Mode>('login');
  const [userLogin, setUserLogin] = useState('');
  const [password, setPassword] = useState('');
  const [repeat, setRepeat] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const perform = async (action: () => Promise<void>) => {
    setPending(true);
    setError(null);
    try {
      await action();
    } catch (cause) {
      setError(errorMessage(cause));
    } finally {
      setPending(false);
    }
  };

  const submit = () => {
    if (mode === 'register' && password !== repeat) {
      setError('Hasla nie sa identyczne');
      return;
    }
    const credentials = { login: userLogin.trim(), password };
    void perform(() => (mode === 'login' ? login(credentials) : register(credentials)));
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-950 px-4">
      <div className="w-full max-w-md space-y-4">
        <div className="text-center">
          <h1 className="text-lg font-semibold text-slate-100">Symulator inteligentnego budynku</h1>
          <p className="mt-1 text-sm text-slate-500">
            Zaloguj sie, aby zapisywac budynki, urzadzenia i historie przebiegow.
          </p>
        </div>

        <Card>
          <div className="mb-4 flex gap-1.5" role="tablist">
            {MODES.map((item) => (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={mode === item.id}
                onClick={() => {
                  setMode(item.id);
                  setError(null);
                }}
                className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${
                  mode === item.id
                    ? 'bg-sky-500/20 text-sky-200'
                    : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>

          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              submit();
            }}
          >
            <label className="block">
              <span className="field-label">Login</span>
              <input
                className="field-input"
                autoComplete="username"
                value={userLogin}
                onChange={(event) => setUserLogin(event.target.value)}
              />
            </label>
            <label className="block">
              <span className="field-label">Haslo</span>
              <input
                type="password"
                className="field-input"
                autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </label>
            {mode === 'register' && (
              <>
                <label className="block">
                  <span className="field-label">Powtorz haslo</span>
                  <input
                    type="password"
                    className="field-input"
                    autoComplete="new-password"
                    value={repeat}
                    onChange={(event) => setRepeat(event.target.value)}
                  />
                </label>
                <p className="text-xs text-slate-500">
                  Login: 3-32 znaki (male litery, cyfry, . _ -). Haslo: co najmniej 10 znakow
                  z 3 grup (male i wielkie litery, cyfry, znaki specjalne), bez loginu.
                </p>
              </>
            )}

            <button
              type="submit"
              className="btn-primary w-full"
              disabled={pending || !userLogin || !password}
            >
              {mode === 'login' ? 'Zaloguj' : 'Zaloz konto'}
            </button>
            {error && <ErrorBanner message={error} />}
          </form>
        </Card>

        <Card>
          <button
            type="button"
            className="btn-secondary w-full"
            disabled={pending}
            onClick={() => void perform(continueAsGuest)}
          >
            Kontynuuj jako gosc
          </button>
          <p className="mt-2 text-xs text-slate-500">
            Gosc ma pelny dostep do symulacji, ale nic nie jest zapisywane w bazie - urzadzenia,
            budynki i przebiegi znikaja po zakonczeniu sesji. Wyniki mozna pobrac jako CSV/JSON.
          </p>
        </Card>
      </div>
    </div>
  );
}
