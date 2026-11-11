/**
 * Testy dopasowania interfejsu do roli: menu, akcje wlasciciela urzadzenia
 * i decyzje administratora w kazdym stanie urzadzenia.
 */

import { describe, expect, it } from 'vitest';

import type { CatalogDevice } from '@/api/types';
import {
  canUseHistory,
  deviceActions,
  navItems,
  reviewActions,
  sessionLabel,
} from '@/lib/access';

function device(overrides: Partial<CatalogDevice>): CatalogDevice {
  return {
    id: 'lodowka-testowa',
    category: 'refrigerator',
    name: 'Lodowka testowa',
    eprel: null,
    source: '',
    built_in: false,
    values: {},
    status: 'private',
    editable: true,
    ...overrides,
  };
}

describe('navItems', () => {
  const paths = (role: Parameters<typeof navItems>[0]) => navItems(role).map((item) => item.to);

  it('hides history and the admin panel from guests', () => {
    expect(paths('guest')).not.toContain('/history');
    expect(paths('guest')).not.toContain('/admin');
    expect(canUseHistory('guest')).toBe(false);
  });

  it('shows history to users and the admin panel only to admins', () => {
    expect(paths('user')).toContain('/history');
    expect(paths('user')).not.toContain('/admin');
    expect(paths('admin')).toEqual(expect.arrayContaining(['/history', '/admin']));
  });
});

describe('sessionLabel', () => {
  it('names the account and role, or warns a guest about the session scope', () => {
    expect(sessionLabel({ role: 'user', login: 'jan', user_id: 2, csrf_token: 't' })).toBe(
      'jan (uzytkownik)',
    );
    expect(sessionLabel({ role: 'guest', login: null, user_id: null, csrf_token: 't' })).toContain(
      'tylko w tej sesji',
    );
  });
});

describe('deviceActions', () => {
  it('lets the owner submit a private device and withdraw a pending one', () => {
    expect(deviceActions(device({ status: 'private' }), 'user')).toEqual({
      edit: true,
      remove: true,
      submit: true,
      withdraw: false,
    });
    expect(deviceActions(device({ status: 'pending' }), 'user')).toMatchObject({
      submit: false,
      withdraw: true,
    });
    expect(deviceActions(device({ status: 'rejected' }), 'user').submit).toBe(true);
  });

  it('offers nothing on a read-only global device', () => {
    const global = device({ built_in: true, status: 'approved', editable: false });
    expect(deviceActions(global, 'user')).toEqual({
      edit: false,
      remove: false,
      submit: false,
      withdraw: false,
    });
  });

  it('never offers submission to a guest', () => {
    expect(deviceActions(device({ status: 'private' }), 'guest')).toMatchObject({
      edit: true,
      submit: false,
    });
  });
});

describe('reviewActions', () => {
  it('follows the status workflow', () => {
    expect(reviewActions(device({ status: 'pending' }))).toEqual(['approve', 'reject']);
    expect(reviewActions(device({ status: 'approved', author_login: 'jan' }))).toEqual([
      'revoke',
    ]);
    expect(reviewActions(device({ status: 'private' }))).toEqual([]);
    expect(reviewActions(device({ status: 'rejected' }))).toEqual([]);
  });

  it('cannot revoke a system device without an author', () => {
    expect(reviewActions(device({ status: 'approved', author_login: null }))).toEqual([]);
  });
});
