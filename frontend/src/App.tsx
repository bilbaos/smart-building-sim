/** Mapa tras aplikacji. */

import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';

import { Layout } from '@/components/Layout';
import { Buildings } from '@/pages/Buildings';
import { Comparison } from '@/pages/Comparison';
import { Config } from '@/pages/Config';
import { Dashboard } from '@/pages/Dashboard';
import { Devices } from '@/pages/Devices';
import { History } from '@/pages/History';

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<Config />} />
          <Route path="dashboard" element={<Dashboard />} />
          <Route path="dashboard/:runId" element={<Dashboard />} />
          <Route path="comparison" element={<Comparison />} />
          <Route path="comparison/:comparisonId" element={<Comparison />} />
          <Route path="history" element={<History />} />
          <Route path="buildings" element={<Buildings />} />
          <Route path="devices" element={<Devices />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
