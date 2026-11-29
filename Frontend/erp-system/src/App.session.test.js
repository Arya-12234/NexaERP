import { act, fireEvent, render, screen } from '@testing-library/react';
import axios from 'axios';
import { auth } from './firebase';
import App from './App';
import { handleAuthError } from './erpAuth';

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
});
