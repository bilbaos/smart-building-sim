/**
 * Co interfejs pokazuje danej roli.
 *
 * To wylacznie dopasowanie widoku - o dostepie decyduje backend (polityka w
 * ``app/auth/policy.py``), ktory odrzuci kazde zadanie spoza uprawnien niezaleznie
 * od tego, czy przycisk byl widoczny.
 */

import type { AdminDeviceAction, CatalogDevice, DeviceStatus, Me, Role } from '@/api/types';

export const ROLE_LABELS: Record<Role, string> = {
  guest: 'gosc',
  user: 'uzytkownik',
  admin: 'administrator',
};

export interface NavItem {
  to: string;
  label: string;
  end: boolean;
}

const BASE_NAV: NavItem[] = [
  { to: '/', label: 'Konfiguracja', end: true },
  { to: '/dashboard', label: 'Podglad na zywo', end: false },
  { to: '/comparison', label: 'Porownanie', end: false },
];

const TAIL_NAV: NavItem[] = [
  { to: '/buildings', label: 'Moje budynki', end: false },
  { to: '/devices', label: 'Katalog urzadzen', end: false },
];

/** Historia przebiegow wymaga konta; gosc nie ma niczego zapisanego w bazie. */
export function canUseHistory(role: Role): boolean {
  return role !== 'guest';
}

export function isAdmin(role: Role): boolean {
  return role === 'admin';
}

export function navItems(role: Role): NavItem[] {
  const items = [...BASE_NAV];
  if (canUseHistory(role)) {
    items.push({ to: '/history', label: 'Historia', end: false });
  }
  items.push(...TAIL_NAV);
  if (isAdmin(role)) {
    items.push({ to: '/admin', label: 'Panel administratora', end: false });
  }
  return items;
}

/** Podpis sesji w naglowku, np. "jan (uzytkownik)". */
export function sessionLabel(me: Me): string {
  if (me.role === 'guest') {
    return 'Gosc - dane tylko w tej sesji';
  }
  return `${me.login ?? ''} (${ROLE_LABELS[me.role]})`;
}

// ---------------------------------------------------------------------------
// Statusy urzadzen
// ---------------------------------------------------------------------------

export const DEVICE_STATUS_LABELS: Record<DeviceStatus, string> = {
  private: 'prywatne',
  pending: 'oczekuje na zatwierdzenie',
  approved: 'globalne',
  rejected: 'odrzucone',
};

export const DEVICE_STATUS_CLASSES: Record<DeviceStatus, string> = {
  private: 'bg-sky-500/15 text-sky-300',
  pending: 'bg-amber-500/15 text-amber-300',
  approved: 'bg-slate-800 text-slate-300',
  rejected: 'bg-rose-500/15 text-rose-300',
};

export function deviceStatus(device: CatalogDevice): DeviceStatus {
  return device.status ?? (device.built_in ? 'approved' : 'private');
}

export interface DeviceActions {
  edit: boolean;
  remove: boolean;
  /** Zgloszenie do zatwierdzenia jako globalne (prywatne/odrzucone -> oczekujace). */
  submit: boolean;
  /** Wycofanie zgloszenia (oczekujace -> prywatne). */
  withdraw: boolean;
}

/** Akcje wlasciciela w katalogu; ``editable`` wylicza serwer z polityki dostepu. */
export function deviceActions(device: CatalogDevice, role: Role): DeviceActions {
  const editable = Boolean(device.editable);
  const status = deviceStatus(device);
  const ownPrivate = editable && !device.built_in && role !== 'guest';
  return {
    edit: editable,
    remove: editable,
    submit: ownPrivate && (status === 'private' || status === 'rejected'),
    withdraw: ownPrivate && status === 'pending',
  };
}

/** Decyzje administratora mozliwe w danym stanie urzadzenia. */
export function reviewActions(device: CatalogDevice): AdminDeviceAction[] {
  const status = deviceStatus(device);
  if (status === 'pending') {
    return ['approve', 'reject'];
  }
  // Cofnac mozna tylko urzadzenie z autorem - wraca wtedy do jego prywatnych.
  if (status === 'approved' && device.author_login) {
    return ['revoke'];
  }
  return [];
}

export const REVIEW_LABELS: Record<AdminDeviceAction, string> = {
  approve: 'Zatwierdz jako globalne',
  reject: 'Odrzuc',
  revoke: 'Cofnij zatwierdzenie',
};
