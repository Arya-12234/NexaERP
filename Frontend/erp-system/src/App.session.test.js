import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import axios from 'axios';
import { auth } from './firebase';
import App from './App';
import { clearAuth, handleAuthError } from './erpAuth';

const authCallbacks = [];

jest.mock('./firebase', () => ({
  auth: { currentUser: null },
}));

jest.mock('firebase/auth', () => ({
  onAuthStateChanged: (_auth, next) => {
    authCallbacks.push(next);
    return jest.fn();
  },
}));

jest.mock('./components/Dashboard', () => () => <h1>ERP dashboard</h1>);
jest.mock('./components/Home', () => () => <h1>Run your business</h1>);
jest.mock('./components/Login', () => () => <div>Login</div>);
jest.mock('./components/Register', () => () => <div>Register</div>);

jest.mock('axios', () => ({
  post: jest.fn(),
}));

function expiredAccessToken() {
  const payload = btoa(JSON.stringify({ exp: 1 }))
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/g, '');
  return `header.${payload}.signature`;
}

function firebaseUser(uid) {
  return {
    uid,
    email: 'owner@example.com',
    getIdToken: jest.fn().mockResolvedValue('firebase-id-token'),
  };
}

describe('session recovery', () => {
  beforeEach(() => {
    cleanup();
    clearAuth();
    authCallbacks.length = 0;
    auth.currentUser = null;
    axios.post.mockReset();
  });

  test('a later failed exchange shows the retry screen and a successful retry restores the dashboard', async () => {
    const access = expiredAccessToken();
    const current = firebaseUser('uid-a');
    auth.currentUser = current;
    axios.post.mockResolvedValueOnce({ status: 200, data: { access, refresh: 'do-not-store' } });

    render(<App />);
    await act(async () => {
      authCallbacks[0](current);
    });
    expect(await screen.findByRole('heading', { name: 'ERP dashboard' })).toBeInTheDocument();

    axios.post.mockRejectedValueOnce(new Error('verification failed'));
    const client = { request: jest.fn() };
    await act(async () => {
      await handleAuthError({
        config: { method: 'get', headers: { Authorization: `Bearer ${access}` } },
        response: {
          status: 401,
          headers: { 'x-nexa-auth-phase': 'before-handler' },
          data: {},
        },
      }, client).catch(() => {});
    });

    expect(await screen.findByText('Sign-in did not finish')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'ERP dashboard' })).not.toBeInTheDocument();
    expect(axios.post).toHaveBeenCalledTimes(2);
    expect(client.request).not.toHaveBeenCalled();

    axios.post.mockResolvedValueOnce({ status: 200, data: { access: 'restored-access', refresh: 'do-not-store' } });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('heading', { name: 'ERP dashboard' })).toBeInTheDocument();
    expect(screen.queryByText('Sign-in did not finish')).not.toBeInTheDocument();
    expect(axios.post).toHaveBeenCalledTimes(3);
  });

  test('an unexpired 401 that needs approval shows the approval screen', async () => {
    const payload = btoa(JSON.stringify({ exp: Math.floor(Date.now() / 1000) + 3600 }))
      .replace(/\+/g, '-')
      .replace(/\//g, '_')
      .replace(/=+$/g, '');
    const access = `header.${payload}.signature`;
    const current = firebaseUser('uid-approval');
    auth.currentUser = current;
    axios.post.mockResolvedValueOnce({ status: 200, data: { access } });
    render(<App />);
    await act(async () => {
      authCallbacks[0](current);
    });
    expect(await screen.findByRole('heading', { name: 'ERP dashboard' })).toBeInTheDocument();

    const rejected = new Error('exchange rejected');
    rejected.response = {
      status: 403,
      data: { status: 'pending_approval', detail: 'planted-secret-value' },
    };
    axios.post.mockRejectedValueOnce(rejected);
    const client = { request: jest.fn() };
    await act(async () => {
      await handleAuthError({
        config: { method: 'get', headers: { Authorization: `Bearer ${access}` } },
        response: {
          status: 401,
          headers: { 'x-nexa-auth-phase': 'before-handler' },
          data: {},
        },
      }, client).catch(() => {});
    });

    expect(await screen.findByText('Administrator approval is required')).toBeInTheDocument();
    expect(screen.getByText('Administrator approval is required before this account can be used.')).toBeInTheDocument();
    expect(screen.queryByText('planted-secret-value')).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'ERP dashboard' })).not.toBeInTheDocument();
    expect(client.request).not.toHaveBeenCalled();
  });
});

describe('account-state exchange screens', () => {
  beforeEach(() => {
    cleanup();
    clearAuth();
    authCallbacks.length = 0;
    auth.currentUser = null;
    axios.post.mockReset();
  });

  async function showExchange(status, data) {
    const error = new Error('exchange rejected');
    error.response = { status, data };
    axios.post.mockRejectedValueOnce(error);
    const current = firebaseUser('uid-state');
    render(<App />);
    await act(async () => {
      authCallbacks[0](current);
    });
  }

  test.each([
    [403, { status: 'pending_email_verification', detail: 'Email verification is required before this account can be activated.' }, 'Email verification is required', 'Email verification is required before this account can be activated.'],
    [403, { status: 'pending_approval', detail: 'Administrator approval is required before this account can be used.' }, 'Administrator approval is required', 'Administrator approval is required before this account can be used.'],
    [403, { status: 'inactive', detail: 'This account is deactivated.' }, 'This account is deactivated', 'This account is deactivated.'],
    [409, { status: 'identity_conflict', detail: 'This sign-in does not match an existing account.' }, 'This sign-in does not match an existing account', 'This sign-in does not match an existing account.'],
    [503, { error: 'Authentication service unavailable' }, 'Authentication service is unavailable', 'Firebase could not be reached to verify this sign-in. The dashboard stays closed.'],
  ])('a %s exchange stays outside the dashboard', async (status, data, title, detail) => {
    await showExchange(status, data);
    expect(await screen.findByText(title)).toBeInTheDocument();
    expect(screen.getByText(detail)).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'ERP dashboard' })).not.toBeInTheDocument();
  });

  test('a conflict or outage is not described as waiting for approval', async () => {
    await showExchange(409, {
      status: 'pending_approval',
      detail: 'Administrator approval is required before this account can be used.',
    });
    expect(await screen.findByText('This sign-in does not match an existing account')).toBeInTheDocument();
    expect(screen.queryByText(/administrator approval/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'ERP dashboard' })).not.toBeInTheDocument();
  });

  test('a verification outage is not described as waiting for approval', async () => {
    await showExchange(503, {
      status: 'pending_approval',
      error: 'Administrator approval is required before this account can be used.',
    });
    expect(await screen.findByText('Authentication service is unavailable')).toBeInTheDocument();
    expect(screen.queryByText(/administrator approval/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/email verification/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'ERP dashboard' })).not.toBeInTheDocument();
  });

  test('a backend message is not rendered on the account screen', async () => {
    await showExchange(403, {
      status: 'pending_approval',
      detail: 'planted-secret-value',
    });
    expect(await screen.findByText('Administrator approval is required')).toBeInTheDocument();
    expect(screen.getByText('Administrator approval is required before this account can be used.')).toBeInTheDocument();
    expect(screen.queryByText('planted-secret-value')).not.toBeInTheDocument();
  });

  test('confirming email verification forces a fresh Firebase token', async () => {
    const current = firebaseUser('uid-verified');
    auth.currentUser = current;
    const error = new Error('exchange rejected');
    error.response = {
      status: 403,
      data: {
        status: 'pending_email_verification',
        detail: 'Email verification is required before this account can be activated.',
      },
    };
    axios.post.mockRejectedValueOnce(error);
    render(<App />);
    await act(async () => {
      authCallbacks[0](current);
    });
    expect(await screen.findByRole('button', { name: 'I have verified my email' })).toBeInTheDocument();

    axios.post.mockResolvedValueOnce({ status: 200, data: { access: 'verified-access' } });
    fireEvent.click(screen.getByRole('button', { name: 'I have verified my email' }));
    expect(await screen.findByRole('heading', { name: 'ERP dashboard' })).toBeInTheDocument();
    expect(current.getIdToken).toHaveBeenCalledWith(true);
  });

  test('a verified retry that finishes after sign-out stays signed out', async () => {
    const current = firebaseUser('uid-late-retry');
    auth.currentUser = current;
    const error = new Error('exchange rejected');
    error.response = {
      status: 403,
      data: {
        status: 'pending_email_verification',
        detail: 'Email verification is required before this account can be activated.',
      },
    };
    axios.post.mockRejectedValueOnce(error);
    render(<App />);
    await act(async () => {
      authCallbacks[0](current);
    });
    expect(await screen.findByRole('button', { name: 'I have verified my email' })).toBeInTheDocument();

    let releaseExchange;
    axios.post.mockImplementation(() => new Promise((resolve) => {
      releaseExchange = resolve;
    }));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'I have verified my email' }));
    });
    expect(screen.getByText('Signing in...')).toBeInTheDocument();

    auth.currentUser = null;
    await act(async () => {
      authCallbacks[0](null);
    });
    await act(async () => {
      releaseExchange({ status: 200, data: { access: 'late-access' } });
    });

    expect(screen.queryByRole('heading', { name: 'ERP dashboard' })).not.toBeInTheDocument();
    expect(screen.queryByText('Email verification is required')).not.toBeInTheDocument();
    expect(screen.queryByText('Signing in...')).not.toBeInTheDocument();
  });
});
