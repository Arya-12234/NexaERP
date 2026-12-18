import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import axios from 'axios';
import { clearAuth, getAccessToken, syncFirebaseUser } from './erpAuth';
import Support from './components/Support';

jest.mock('./firebase', () => ({
  auth: { currentUser: null },
}));

jest.mock('axios', () => {
  const post = jest.fn();
  const create = jest.fn(() => ({
    interceptors: {
      request: { use: jest.fn() },
      response: { use: jest.fn() },
    },
  }));
  const http = { post, create };
  return { __esModule: true, default: http, post, create };
});

function axiosModule() {
  const loaded = require('axios');
  return loaded.create ? loaded : loaded.default;
}

function user(uid) {
  return { uid, getIdToken: jest.fn().mockResolvedValue(`id-${uid}`) };
}

describe('module API clients', () => {
  let http;
  let clients;
  let authApi;

  beforeEach(() => {
    jest.resetModules();
    jest.isolateModules(() => {
      const loaded = require('axios');
      http = loaded.create ? loaded : loaded.default;
      clients = [];
      jest.spyOn(http, 'create').mockImplementation(() => {
        const client = {
          interceptors: {
            request: { use: jest.fn() },
            response: { use: jest.fn() },
          },
        };
        clients.push(client);
        return client;
      });
      jest.spyOn(http, 'post');
      require('./components/Inventory');
      require('./components/Orders');
      require('./components/Purchase');
      authApi = require('./erpAuth');
    });
    authApi.clearAuth();
  });

  test('Inventory, Orders, and Purchase attach the shared Bearer token', async () => {
    http.post.mockResolvedValue({ status: 200, data: { access: 'module-access' } });
    await authApi.syncFirebaseUser(user('uid-modules'));

    expect(clients).toHaveLength(3);
    clients.forEach((client) => {
      const send = client.interceptors.request.use.mock.calls[0][0];
      const sent = send({ url: '/dashboard/', headers: { Accept: 'application/json' } });
      expect(sent.headers.Authorization).toBe('Bearer module-access');
      expect(sent.headers.Accept).toBe('application/json');
      expect(sent.url).toBe('/dashboard/');
    });
  });
});

describe('Support status checks', () => {
  beforeAll(() => {
    if (typeof AbortSignal.timeout !== 'function') {
      AbortSignal.timeout = () => new AbortController().signal;
    }
  });

  beforeEach(() => {
    clearAuth();
    const posts = [axios, axios.default]
      .filter(Boolean)
      .map((target) => target.post)
      .filter((post) => post && typeof post.mockResolvedValue === 'function');
    posts.forEach((post) => post.mockReset());
    posts.forEach((post) => post.mockResolvedValue({
      status: 200,
      data: { access: 'support-access' },
    }));
    global.fetch = jest.fn().mockResolvedValue({ ok: false, status: 403 });
  });

  afterEach(() => {
    jest.restoreAllMocks();
  });

  test('sends the shared Bearer token and keeps the existing URLs', async () => {
    await syncFirebaseUser(user('uid-support'));
    expect(getAccessToken()).toBe('support-access');
    render(<Support />);

    await waitFor(() => {
      const seen = global.fetch.mock.calls.map((call) => call[0]);
      expect(seen.filter((url) => url === 'http://localhost:8000/api/inventory/dashboard/').length).toBeGreaterThanOrEqual(2);
      expect(seen).toEqual(expect.arrayContaining([
        'http://localhost:8000/api/users/',
        'http://localhost:8000/api/finance/accounts/',
        'http://localhost:8000/api/orders/dashboard/',
        'http://localhost:8000/api/purchase/dashboard/',
        'http://localhost:8000/api/reporting/executive-summary/',
      ]));
    });
    global.fetch.mock.calls.forEach((call) => {
      expect(call[1].headers.Authorization).toBe('Bearer support-access');
      expect(call[1].method).toBeUndefined();
      expect(call[1].signal).toBeDefined();
    });
    expect(await screen.findByRole('button', { name: 'Re-check' })).toBeEnabled();
    [
      'API Server',
      'Database',
      'Authentication',
      'Finance Module',
      'Inventory Module',
      'Orders Module',
      'Purchase Module',
      'Reporting Module',
    ].forEach((name) => expect(screen.getByText(name)).toBeInTheDocument());
    expectNoTechnicalDetails();
  });

  test('re-check runs the same health checks again', async () => {
    await syncFirebaseUser(user('uid-support'));
    render(<Support />);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Re-check' })).toBeEnabled());
    const before = global.fetch.mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: 'Re-check' }));
    await waitFor(() => expect(global.fetch.mock.calls.length).toBeGreaterThan(before));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Re-check' })).toBeEnabled());
    expect(screen.getByText('Partial Degradation')).toBeInTheDocument();
  });

  test('does not call the API when no access token is stored', async () => {
    render(<Support />);
    expect(await screen.findAllByText('Unknown')).toHaveLength(8);
    expect(global.fetch).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Re-check' })).toBeEnabled();
    expectNoTechnicalDetails();
  });
});

function expectNoTechnicalDetails() {
  expect(screen.queryByText('System Information')).not.toBeInTheDocument();
  expect(screen.queryByText('Technical Diagnostics')).not.toBeInTheDocument();
  expect(screen.queryByText(/Django/)).not.toBeInTheDocument();
  expect(screen.queryByText(/erp_db/)).not.toBeInTheDocument();
  expect(screen.queryByText(/PostgreSQL/)).not.toBeInTheDocument();
  expect(screen.queryByText(/React 19/)).not.toBeInTheDocument();
  expect(screen.queryByText(/Firebase/)).not.toBeInTheDocument();
  expect(screen.queryByText('http://localhost:8000')).not.toBeInTheDocument();
  expect(screen.queryByText('Development')).not.toBeInTheDocument();
}
