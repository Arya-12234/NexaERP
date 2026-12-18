import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import axios from 'axios';
import Settings from './components/Settings';
import * as auth from './erpAuth';
import {
  COPY,
  applyAccountToPage,
  directoryQuery,
  shouldApplyLoad,
} from './usersApi';

jest.mock('./erpAuth', () => {
  const listeners = new Set();
  const state = { permissions: null };
  return {
    attachAuth: (instance) => instance,
    getAuthState: () => ({ permissions: state.permissions }),
    subscribeAuth: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    __setAuthState: (next) => {
      state.permissions = next.permissions;
      listeners.forEach((listener) => listener());
    },
  };
});

jest.mock('axios', () => {
  const client = {
    get: jest.fn(),
    post: jest.fn(),
    put: jest.fn(),
    delete: jest.fn(),
    interceptors: {
      request: { use: jest.fn() },
      response: { use: jest.fn() },
    },
  };
  const create = jest.fn(() => client);
  return { __esModule: true, default: { create }, create };
});

const client = axios.create();
const VIEW = 'auth.view_user';
const LIFECYCLE = 'Users.change_useronboarding';
const ROLES = 'Users.manage_user_roles';
const REVOKE = 'Users.revoke_user_sessions';
const ALL = [VIEW, LIFECYCLE, ROLES, REVOKE];
const CATALOG = ['recorder', 'approver', 'ledger', 'payroll_hr', 'payroll_finance', 'payer']
  .map((name) => ({ name, permissions: [`${name}.example`] }));
const PLANTED = 'planted-secret-detail';

function row(id, email, extras = {}) {
  return {
    id,
    email,
    is_active: true,
    onboarding_status: 'active',
    email_verified: true,
    ...extras,
  };
}

function directory(results, extra = {}) {
  return {
    count: results.length,
    next: Object.prototype.hasOwnProperty.call(extra, 'next') ? extra.next : null,
    previous: Object.prototype.hasOwnProperty.call(extra, 'previous') ? extra.previous : null,
    results,
  };
}

function accountCalls() {
  return client.get.mock.calls.filter((call) => call[0] === '/users/accounts/');
}

function installGets(results = [row(4, 'other@company.com'), row(7, 'Admin@Example.com')]) {
  client.get.mockImplementation((url) => {
    if (url === '/users/me/') {
      return Promise.resolve({ data: { id: 7, email: 'Admin@Example.com' } });
    }
    if (url === '/users/accounts/') {
      return Promise.resolve({ data: directory(results, { next: 'next-page' }) });
    }
    if (url === '/users/roles/') {
      return Promise.resolve({ data: { groups: CATALOG } });
    }
    if (String(url).endsWith('/roles/')) {
      const id = Number(String(url).split('/')[3]);
      return Promise.resolve({
        data: { id, email: 'other@company.com', is_active: true, groups: ['recorder'] },
      });
    }
    return Promise.reject({ message: 'unexpected' });
  });
}

function openUsers(permissions, results) {
  auth.__setAuthState({ permissions });
  installGets(results);
  render(<Settings />);
  fireEvent.click(screen.getByRole('button', { name: 'User Management' }));
}

async function selectAccount(email) {
  const emailNode = await screen.findByText(email);
  fireEvent.click(within(emailNode.closest('tr')).getByRole('button', { name: 'View account' }));
}

beforeEach(() => {
  client.get.mockReset();
  client.post.mockReset();
  client.put.mockReset();
  client.delete.mockReset();
  auth.__setAuthState({ permissions: null });
});

describe('account directory helpers', () => {
  test('builds page and supported filters and drops invalid values', () => {
    expect(directoryQuery({
      email: ' Person@Example.com ',
      isActive: 'true',
      onboardingStatus: 'pending_approval',
    }, 2).params).toEqual({
      email: 'person@example.com',
      is_active: 'true',
      onboarding_status: 'pending_approval',
      page: 2,
    });
    expect(directoryQuery({ email: '', isActive: 'yes', onboardingStatus: 'nope' }, 1).params).toEqual({ page: 1 });
    expect(directoryQuery({ email: 'not-an-email', isActive: '', onboardingStatus: '' }, 1).ok).toBe(false);
  });

  test('a stale directory response is not current for a newer query', () => {
    expect(shouldApplyLoad(1, 2, '{"page":1}', '{"page":2}')).toBe(false);
    expect(shouldApplyLoad(2, 2, '{"page":2}', '{"page":2}')).toBe(true);
  });

  test('an updated row that leaves the active filter is removed', () => {
    const page = directory([row(4, 'other@company.com')]);
    const next = applyAccountToPage(
      page,
      { ...row(4, 'other@company.com'), is_active: false, onboarding_status: 'suspended', action: 'suspend' },
      { email: '', isActive: 'true', onboardingStatus: '' },
    );
    expect(next.results).toEqual([]);
    expect(next.count).toBe(0);
  });
});

describe('account directory', () => {
  test('stays restricted and makes no directory request without auth.view_user', () => {
    openUsers([LIFECYCLE, ROLES, REVOKE]);
    expect(screen.getByText(COPY.directoryRestricted)).toBeInTheDocument();
    expect(accountCalls()).toHaveLength(0);
    expect(screen.queryByText('Invite User')).not.toBeInTheDocument();
    expect(screen.queryByText('Administrator')).not.toBeInTheDocument();
  });

  test('requests the selected page and filters and ignores an invalid email', async () => {
    openUsers(ALL);
    await screen.findByText('other@company.com');
    fireEvent.change(screen.getByPlaceholderText('name@company.com'), { target: { value: 'Other@Company.com' } });
    const [activity, onboarding] = screen.getAllByRole('combobox');
    fireEvent.change(activity, { target: { value: 'true' } });
    fireEvent.change(onboarding, { target: { value: 'active' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() => expect(accountCalls().length).toBeGreaterThan(1));
    expect(accountCalls().at(-1)[1].params).toEqual({
      email: 'other@company.com',
      is_active: 'true',
      onboarding_status: 'active',
      page: 1,
    });

    fireEvent.change(screen.getByPlaceholderText('name@company.com'), { target: { value: 'not-an-email' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    expect(screen.getByText(COPY.invalidEmail)).toBeInTheDocument();
    expect(accountCalls().some((call) => call[1].params.email === 'not-an-email')).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await waitFor(() => expect(accountCalls().at(-1)[1].params.page).toBe(2));
  });

  test('shows loading and an empty directory', async () => {
    let resolveAccounts;
    auth.__setAuthState({ permissions: [VIEW] });
    client.get.mockImplementation((url) => {
      if (url === '/users/me/') return Promise.resolve({ data: { id: 7, email: 'Admin@Example.com' } });
      if (url === '/users/accounts/') {
        return new Promise((resolve) => {
          resolveAccounts = resolve;
        });
      }
      return Promise.resolve({ data: {} });
    });
    render(<Settings />);
    fireEvent.click(screen.getByRole('button', { name: 'User Management' }));
    expect(await screen.findByText(COPY.loading)).toBeInTheDocument();
    resolveAccounts({ data: directory([]) });
    expect(await screen.findByText(COPY.empty)).toBeInTheDocument();
    expect(screen.queryByText(COPY.loading)).not.toBeInTheDocument();
  });

  test('a slower earlier page cannot replace a newer page', async () => {
    const pending = [];
    auth.__setAuthState({ permissions: [VIEW] });
    client.get.mockImplementation((url) => {
      if (url === '/users/me/') return Promise.resolve({ data: { id: 7, email: 'Admin@Example.com' } });
      if (url === '/users/accounts/') {
        return new Promise((resolve) => pending.push(resolve));
      }
      return Promise.resolve({ data: {} });
    });
    render(<Settings />);
    fireEvent.click(screen.getByRole('button', { name: 'User Management' }));
    await waitFor(() => expect(pending.length).toBe(1));
    fireEvent.change(screen.getByPlaceholderText('name@company.com'), { target: { value: 'kept@company.com' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() => expect(pending.length).toBe(2));
    pending[1]({ data: directory([row(4, 'kept@company.com')]) });
    expect(await screen.findByText('kept@company.com')).toBeInTheDocument();
    pending[0]({ data: directory([row(8, 'stale@company.com')]) });
    await waitFor(() => expect(screen.queryByText('stale@company.com')).not.toBeInTheDocument());
    expect(screen.getByText('kept@company.com')).toBeInTheDocument();
  });
});

describe('lifecycle, roles, and revocation', () => {
  test('hides lifecycle, roles, and revoke when those permissions are absent', async () => {
    openUsers([VIEW]);
    await selectAccount('other@company.com');
    expect(screen.queryByRole('button', { name: 'Suspend account' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Assign recorder' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Revoke API sessions' })).not.toBeInTheDocument();
  });

  test('hides lifecycle and roles for the signed-in account by id and email, and keeps revoke', async () => {
    openUsers(ALL, [row(7, 'Admin@Example.com'), row(9, 'admin@example.com'), row(4, 'other@company.com')]);
    await selectAccount('Admin@Example.com');
    expect(screen.queryByRole('button', { name: 'Suspend account' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Assign recorder' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Revoke API sessions' })).toBeInTheDocument();

    await selectAccount('admin@example.com');
    expect(screen.queryByRole('button', { name: 'Reactivate account' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Revoke API sessions' })).toBeInTheDocument();
  });

  test('suspend, reactivate, and return-to-approval update the selected row', async () => {
    openUsers(ALL);
    await selectAccount('other@company.com');
    client.post.mockResolvedValueOnce({
      data: { ...row(4, 'other@company.com'), is_active: false, onboarding_status: 'suspended', action: 'suspend' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Suspend account' }));
    expect(screen.getByText(COPY.suspendConfirm)).toBeInTheDocument();
    expect(client.post).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm action' }));
    await waitFor(() => expect(client.post).toHaveBeenCalledWith('/users/accounts/4/suspend/', {}));
    expect(await screen.findAllByText('Deactivated')).not.toHaveLength(0);
    expect(screen.getAllByText('Inactive').length).toBeGreaterThan(0);

    client.post.mockResolvedValueOnce({
      data: { ...row(4, 'other@company.com'), action: 'reactivate' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Reactivate account' }));
    expect(screen.getByText(COPY.reactivateConfirm)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm action' }));
    await waitFor(() => expect(client.post).toHaveBeenCalledWith('/users/accounts/4/reactivate/', {}));

    client.post.mockResolvedValueOnce({
      data: { ...row(4, 'other@company.com'), is_active: false, onboarding_status: 'pending_approval', action: 'return_to_approval' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Return to approval' }));
    expect(screen.getByText(COPY.returnConfirm)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm action' }));
    await waitFor(() => expect(client.post).toHaveBeenCalledWith('/users/accounts/4/return-to-approval/', {}));
    expect((await screen.findAllByText('Pending administrator approval')).length).toBeGreaterThan(1);
  });

  test('drops a row that no longer matches the active filter', async () => {
    openUsers(ALL, [row(4, 'other@company.com')]);
    await screen.findByText('other@company.com');
    fireEvent.change(screen.getAllByRole('combobox')[0], { target: { value: 'true' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() => expect(accountCalls().at(-1)[1].params.is_active).toBe('true'));
    await selectAccount('other@company.com');
    client.post.mockResolvedValueOnce({
      data: { ...row(4, 'other@company.com'), is_active: false, onboarding_status: 'suspended', action: 'suspend' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Suspend account' }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm action' }));
    await waitFor(() => expect(screen.queryByText('other@company.com')).not.toBeInTheDocument());
  });

  test('loads catalog assignments and assigns or removes a role with an empty body', async () => {
    openUsers(ALL);
    await selectAccount('other@company.com');
    expect(await screen.findByRole('button', { name: 'Remove recorder' })).toBeInTheDocument();
    CATALOG.forEach((group) => {
      const label = group.name === 'recorder' ? `Remove ${group.name}` : `Assign ${group.name}`;
      expect(screen.getByRole('button', { name: label })).toBeInTheDocument();
    });
    expect(screen.getByText(COPY.rolesNote)).toBeInTheDocument();
    expect(screen.queryByText('Finance Manager')).not.toBeInTheDocument();

    client.put.mockResolvedValueOnce({
      data: { id: 4, email: 'other@company.com', is_active: true, groups: ['recorder', 'approver'], action: 'assign' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Assign approver' }));
    await waitFor(() => expect(client.put).toHaveBeenCalledWith('/users/accounts/4/roles/approver/', {}));
    expect(await screen.findByRole('button', { name: 'Remove approver' })).toBeInTheDocument();

    client.delete.mockResolvedValueOnce({
      data: { id: 4, email: 'other@company.com', is_active: true, groups: ['approver'], action: 'remove' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Remove recorder' }));
    await waitFor(() => expect(client.delete).toHaveBeenCalledWith('/users/accounts/4/roles/recorder/', { data: {} }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Remove recorder' })).not.toBeInTheDocument());
    expect(screen.getAllByText('Active').length).toBeGreaterThan(0);
  });

  test('revoke sends one empty body, keeps the account, and explains self-revocation', async () => {
    openUsers(ALL);
    await selectAccount('Admin@Example.com');
    fireEvent.click(screen.getByRole('button', { name: 'Revoke API sessions' }));
    expect(screen.getByText(COPY.revokeConfirm)).toBeInTheDocument();
    expect(screen.getByText(/own API session/)).toBeInTheDocument();
    expect(screen.getByText(/does not deactivate the account or remove its roles/)).toBeInTheDocument();
    expect(screen.getByText(/Authentication recovery may sign the same Firebase account/)).toBeInTheDocument();
    expect(client.post).not.toHaveBeenCalled();
    client.post.mockResolvedValueOnce({ status: 204, data: '' });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm action' }));
    await waitFor(() => expect(client.post).toHaveBeenCalledTimes(1));
    expect(client.post).toHaveBeenCalledWith('/users/accounts/7/sessions/revoke/', {});
    expect(await screen.findByText(COPY.revokeSuccess)).toBeInTheDocument();
    expect(screen.getAllByText('Admin@Example.com').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Active').length).toBeGreaterThan(0);
    expect(screen.queryByText(PLANTED)).not.toBeInTheDocument();
  });

  test.each([
    [403, COPY.restricted],
    [404, COPY.notFound],
    [400, COPY.rejected],
  ])('status %s shows the fixed client message and hides planted detail', async (status, message) => {
    openUsers(ALL);
    await selectAccount('other@company.com');
    client.post.mockRejectedValueOnce({ response: { status, data: { detail: PLANTED, status: 'identity_conflict' } } });
    fireEvent.click(screen.getByRole('button', { name: 'Suspend account' }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm action' }));
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.queryByText(PLANTED)).not.toBeInTheDocument();
    expect(screen.queryByText(/identity conflict/i)).not.toBeInTheDocument();
    expect(screen.queryByText('409')).not.toBeInTheDocument();
  });

  test('a network failure shows the fixed unavailable message', async () => {
    openUsers(ALL);
    await selectAccount('other@company.com');
    client.post.mockRejectedValueOnce({ message: PLANTED });
    fireEvent.click(screen.getByRole('button', { name: 'Suspend account' }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm action' }));
    expect(await screen.findByText(COPY.unavailable)).toBeInTheDocument();
    expect(screen.queryByText(PLANTED)).not.toBeInTheDocument();
  });
});

describe('settings tabs', () => {
  test('company, preferences, modules, notifications, and audit stay in place', () => {
    const stored = JSON.stringify({
      company: { name: 'Kept Co', legal_name: '', kra_pin: '', vat_number: '', address: '', city: 'Nairobi', country: 'Kenya', phone: '', email: '', website: '', logo_url: '', industry: 'General', fiscal_year_start: '01', registration_number: '' },
      preferences: { currency: 'KES', date_format: 'YYYY-MM-DD', timezone: 'Africa/Nairobi', language: 'en', number_format: '1,000.00', vat_rate: '16', payment_terms: '30', fiscal_year_end: 'December' },
      notifications: { low_stock: true },
      modules: { finance: true, inventory: true, orders: true, purchase: true, reporting: true, support: true },
      users: [{ id: 1, name: 'Administrator', email: 'admin@company.com', role: 'Finance Manager', status: 'Active' }],
      audit: [{ id: 1, user: 'Administrator', action: 'Login', module: 'System', time: '2026-03-23 09:00', ip: '127.0.0.1' }],
    });
    localStorage.setItem('erp_settings', stored);
    render(<Settings />);
    expect(screen.getByText('Company Identity')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Preferences' }));
    expect(screen.getByText('System Preferences')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Modules' }));
    expect(screen.getByText('Module Settings')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Notifications' }));
    expect(screen.getByText('Notification Preferences')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Audit Log' }));
    expect(screen.getByText('System activity history')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'User Management' }));
    expect(screen.getByText(COPY.directoryRestricted)).toBeInTheDocument();
    expect(screen.queryByText('Finance Manager')).not.toBeInTheDocument();
    expect(localStorage.getItem('erp_settings')).toBe(stored);
    fireEvent.click(screen.getByRole('button', { name: 'Company' }));
    expect(screen.getByText('Company Identity')).toBeInTheDocument();
    localStorage.removeItem('erp_settings');
  });
});
