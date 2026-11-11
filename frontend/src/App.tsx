/** Mapa tras aplikacji z bramka sesji i trasami zaleznymi od roli. */

import { useEffect, useState, type ReactNode } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';

import { onUnauthorized } from '@/api/client';
import type { Role } from '@/api/types';
import { Layout } from '@/components/Layout';
import { ErrorBanner, Loader } from '@/components/ui';
import { errorMessage } from '@/hooks/useAsync';
import { Admin } from '@/pages/Admin';
import { Buildings } from '@/pages/Buildings';
import { Comparison } from '@/pages/Comparison';
import { Config } from '@/pages/Config';
import { Dashboard } from '@/pages/Dashboard';
import { Devices } from '@/pages/Devices';
import { History } from '@/pages/History';
import { Login } from '@/pages/Login';
import { useAuthStore } from '@/store/useAuthStore';

/** Ukrywa trase przed rola bez uprawnien; dostepu i tak pilnuje backend. */
function RequireRole({ roles, children }: { roles: Role[]; children: ReactNode }) {
  const role = useAuthStore((state) => state.me?.role);
  if (!role || !roles.includes(role)) {
    return <Navigate to="/" replace />;
  }
  return <>{children}</>;
}

function SessionGate({ children }: { children: ReactNode }) {
  const status = useAuthStore((state) => state.status);
  const load = useAuthStore((state) => state.load);
  const expire = useAuthStore((state) => state.expire);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    onUnauthorized(expire);
    load().catch((cause: unknown) => setError(errorMessage(cause)));
    return () => onUnauthorized(null);
  }, [load, expire]);

  if (error) {
    return (
      <div className="mx-auto max-w-xl px-6 py-10">
        <ErrorBanner message={error} onRetry={() => window.location.reload()} />
      </div>
    );
  }
  if (status === 'loading') {
    return (
      <div className="mx-auto max-w-xl px-6 py-10">
        <Loader label="Sprawdzanie sesji..." />
      </div>
    );
  }
  if (status === 'anonymous') {
    return <Login />;
  }
  return <>{children}</>;
}

export function App() {
  return (
    <BrowserRouter>
      <SessionGate>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Config />} />
            <Route path="dashboard" element={<Dashboard />} />
            <Route path="dashboard/:runId" element={<Dashboard />} />
            <Route path="comparison" element={<Comparison />} />
            <Route path="comparison/:comparisonId" element={<Comparison />} />
            <Route
              path="history"
              element={
                <RequireRole roles={['user', 'admin']}>
                  <History />
                </RequireRole>
              }
            />
            <Route path="buildings" element={<Buildings />} />
            <Route path="devices" element={<Devices />} />
            <Route
              path="admin"
              element={
                <RequireRole roles={['admin']}>
                  <Admin />
                </RequireRole>
              }
            />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </SessionGate>
    </BrowserRouter>
  );
}
