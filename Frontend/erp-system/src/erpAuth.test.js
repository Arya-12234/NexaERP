import axios from 'axios';
import { auth } from './firebase';
import { signOut } from 'firebase/auth';
import {
  MUTATION_AMBIGUOUS_MESSAGE,
  MUTATION_REFRESHED_MESSAGE,
  attachAuth,
  clearAuth,
  endApiSession,
  getAccessToken,
  getAuthState,
  handleAuthError,
  moduleIsVisible,
  reloadAccountPermissions,
  saveAuthenticatedFile,
  retryFirebaseSession,
  subscribeAuth,
  syncFirebaseUser,
} from './erpAuth';

jest.mock('./firebase', () => ({
  auth: { currentUser: null },
}));

jest.mock('firebase/auth', () => ({
  signOut: jest.fn(() => Promise.resolve()),
}));

jest.mock('axios', () => ({
  post: jest.fn(),
}));

function user(uid, token = `id-${uid}`) {
  return { uid, getIdToken: jest.fn().mockResolvedValue(token) };
}

function httpError(method, status, phase) {
  const headers = {};
  if (phase !== undefined) headers['x-nexa-auth-phase'] = phase;
  return {
    config: { method, headers: {} },
    response: { status, headers, data: { detail: 'Authentication credentials were not provided.' } },
  };
}

describe('erpAuth token exchange', () => {
  beforeEach(() => {
    clearAuth();
    auth.currentUser = null;
    axios.post.mockReset();
    signOut.mockClear();
    localStorage.clear();
    sessionStorage.clear();
  });

  test('logout revokes the API session before clearing memory and Firebase', async () => {
    axios.post.mockResolvedValueOnce({ status: 200, data: { access: 'access-a' } });
    await syncFirebaseUser(user('uid-a'));
    axios.post.mockResolvedValueOnce({ status: 204 });
    await endApiSession();
    expect(axios.post).toHaveBeenLastCalledWith(
      'http://localhost:8000/api/users/sessions/logout/',
      {},
      expect.objectContaining({ headers: { Authorization: 'Bearer access-a' } }),
    );
    expect(getAccessToken()).toBeNull();
    expect(signOut).toHaveBeenCalledWith(auth);
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  test('logout still clears local credentials when the API is unavailable', async () => {
    axios.post.mockResolvedValueOnce({ status: 200, data: { access: 'access-a' } });
    await syncFirebaseUser(user('uid-a'));
    axios.post.mockRejectedValueOnce(new Error('offline'));
    await endApiSession();
    expect(getAccessToken()).toBeNull();
    expect(signOut).toHaveBeenCalledWith(auth);
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  test('stores only the access token in memory and shares one exchange', async () => {
    const setItem = jest.spyOn(Storage.prototype, 'setItem');
    let resolveLogin;
    axios.post.mockReturnValue(new Promise((resolve) => {
      resolveLogin = resolve;
    }));
    const current = user('uid-a');
    const first = syncFirebaseUser(current);
    const second = syncFirebaseUser(current);
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(current.getIdToken).toHaveBeenCalledTimes(1);
    expect(current.getIdToken.mock.calls[0]).toEqual([]);
    expect(axios.post).toHaveBeenCalledWith(
      'http://localhost:8000/api/users/firebase-login/',
      { firebase_token: 'id-uid-a' },
      { timeout: 15000 },
    );
    resolveLogin({ status: 200, data: { access: 'access-a', refresh: 'do-not-store' } });
    await expect(Promise.all([first, second])).resolves.toEqual(['access-a', 'access-a']);
    expect(getAccessToken()).toBe('access-a');
    expect(getAuthState().authState).toBe('ready');
    expect(setItem).not.toHaveBeenCalled();
    setItem.mockRestore();
  });

  test('clears the previous token on sign-out and account change', async () => {
    axios.post.mockResolvedValueOnce({ status: 200, data: { access: 'access-a' } });
    await syncFirebaseUser(user('uid-a'));
    await syncFirebaseUser(null);
    expect(getAccessToken()).toBeNull();
    expect(getAuthState().authState).toBe('signed-out');

    axios.post
      .mockResolvedValueOnce({ status: 200, data: { access: 'access-b' } })
      .mockRejectedValueOnce(new Error('exchange failed'));
    await syncFirebaseUser(user('uid-b'));
    await syncFirebaseUser(user('uid-c'));
    expect(getAccessToken()).toBeNull();
    expect(getAuthState()).toMatchObject({ boundUid: 'uid-c', authState: 'failed' });
  });

  test('a failed exchange notifies listeners and a retry restores the token', async () => {
    const seen = [];
    const unsubscribe = subscribeAuth((state) => seen.push(state.authState));
    axios.post.mockRejectedValueOnce(new Error('down'));
    const current = user('uid-a');
    auth.currentUser = current;
    await syncFirebaseUser(current);
    expect(getAccessToken()).toBeNull();
    expect(getAuthState().authState).toBe('failed');
    expect(seen).toContain('failed');

    axios.post.mockResolvedValueOnce({ status: 200, data: { access: 'access-a', refresh: 'do-not-store' } });
    await expect(retryFirebaseSession()).resolves.toBe('access-a');
    expect(getAuthState().authState).toBe('ready');
    expect(seen).toContain('ready');
    expect(axios.post).toHaveBeenCalledTimes(2);
    unsubscribe();
  });

  test('an explicit retry starts one new exchange after a failure', async () => {
    axios.post.mockRejectedValueOnce(new Error('down'));
    const current = user('uid-a');
    auth.currentUser = current;
    await syncFirebaseUser(current);
    axios.post.mockResolvedValueOnce({ status: 200, data: { access: 'access-a', refresh: 'do-not-store' } });
    await expect(retryFirebaseSession()).resolves.toBe('access-a');
    expect(getAccessToken()).toBe('access-a');
    expect(getAuthState().authState).toBe('ready');
  });

  test('a failed exchange is not repeated for the same user', async () => {
    axios.post.mockRejectedValue(new Error('down'));
    const current = user('uid-a');
    auth.currentUser = current;
    await syncFirebaseUser(current);
    axios.post.mockClear();
    const client = { request: jest.fn() };
    await expect(handleAuthError(httpError('get', 401, 'before-handler'), client)).rejects.toBeDefined();
    expect(axios.post).not.toHaveBeenCalled();
    expect(client.request).not.toHaveBeenCalled();
  });

  test.each([
    [
      403,
      {
        status: 'pending_email_verification',
        detail: 'Email verification is required before this account can be activated.',
        access: 'must-not-be-stored',
      },
      'pending_email_verification',
      'Email verification is required before this account can be activated.',
    ],
    [
      403,
      {
        status: 'pending_approval',
        detail: 'Administrator approval is required before this account can be used.',
      },
      'pending_approval',
      'Administrator approval is required before this account can be used.',
    ],
    [
      403,
      { status: 'inactive', detail: 'This account is deactivated.' },
      'inactive',
      'This account is deactivated.',
    ],
    [
      409,
      {
        status: 'identity_conflict',
        detail: 'This sign-in does not match an existing account.',
      },
      'identity_conflict',
      'This sign-in does not match an existing account.',
    ],
    [
      503,
      { error: 'Authentication service unavailable', status: 'pending_approval' },
      'verification_unavailable',
      'Authentication service unavailable',
    ],
  ])('preserves a %s exchange without issuing an access token', async (status, data, accountStatus, accountDetail) => {
    const error = new Error('exchange rejected');
    error.response = { status, data };
    axios.post.mockRejectedValueOnce(error);
    await syncFirebaseUser(user('uid-held'));
    expect(getAccessToken()).toBeNull();
    expect(getAuthState()).toMatchObject({
      authState: 'failed',
      accountStatus,
      accountDetail,
    });
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  test('a 409 response is not stored as pending approval', async () => {
    const error = new Error('conflict');
    error.response = {
      status: 409,
      data: { status: 'pending_approval', detail: 'Administrator approval is required before this account can be used.' },
    };
    axios.post.mockRejectedValueOnce(error);
    await syncFirebaseUser(user('uid-conflict'));
    expect(getAuthState().accountStatus).toBe('identity_conflict');
    expect(getAuthState().accountDetail).toBe('');
    expect(getAccessToken()).toBeNull();
  });

  test('an unrecognized exchange failure stays a generic sign-in failure', async () => {
    const error = new Error('invalid');
    error.response = { status: 401, data: { status: 'invalid_token', error: 'Invalid Firebase token' } };
    axios.post.mockRejectedValueOnce(error);
    await syncFirebaseUser(user('uid-invalid'));
    expect(getAuthState()).toMatchObject({
      authState: 'failed',
      accountStatus: 'sign_in_failed',
      accountDetail: '',
    });
    expect(getAccessToken()).toBeNull();
  });

  test('only a non-empty access string opens a session', async () => {
    axios.post.mockResolvedValueOnce({ status: 200, data: { access: '   ' } });
    await syncFirebaseUser(user('uid-blank'));
    expect(getAccessToken()).toBeNull();
    expect(getAuthState().authState).toBe('failed');

    axios.post.mockResolvedValueOnce({ status: 200, data: { access: { token: 'nested' } } });
    await syncFirebaseUser(user('uid-object'));
    expect(getAccessToken()).toBeNull();
    expect(getAuthState().authState).toBe('failed');

    axios.post.mockResolvedValueOnce({ status: 200, data: { access: 1 } });
    await syncFirebaseUser(user('uid-number'));
    expect(getAccessToken()).toBeNull();
    expect(getAuthState().authState).toBe('failed');
    expect(getAuthState().permissions).toBeNull();
  });

  test('loads effective permissions from the account profile after a session is issued', async () => {
    axios.get = jest.fn().mockResolvedValue({
      data: {
        permissions: ['AR.view_invoice', 'recorder', '  '],
        groups: ['recorder'],
      },
    });
    axios.post.mockResolvedValueOnce({ status: 200, data: { access: 'access-me' } });
    await syncFirebaseUser(user('uid-me'));
    expect(axios.get).toHaveBeenCalledWith(
      'http://localhost:8000/api/users/me/',
      expect.objectContaining({ headers: { Authorization: 'Bearer access-me' } }),
    );
    expect(getAuthState().permissions).toEqual(['AR.view_invoice', 'recorder']);
    expect(moduleIsVisible('finance', getAuthState().permissions)).toBe(true);
    expect(moduleIsVisible('reporting', getAuthState().permissions)).toBe(true);
    expect(moduleIsVisible('inventory', getAuthState().permissions)).toBe(false);
    expect(moduleIsVisible('orders', ['recorder'])).toBe(false);
    delete axios.get;
  });

  test('a profile failure keeps the session and does not invent permissions', async () => {
    axios.get = jest.fn().mockRejectedValue(new Error('profile down'));
    axios.post.mockResolvedValueOnce({ status: 200, data: { access: 'access-me' } });
    await syncFirebaseUser(user('uid-profile'));
    expect(getAccessToken()).toBe('access-me');
    expect(getAuthState().permissions).toBeNull();
    axios.get.mockResolvedValueOnce({ data: { permissions: ['Inventory.view_product'] } });
    await reloadAccountPermissions();
    expect(getAuthState().permissions).toEqual(['Inventory.view_product']);
    expect(moduleIsVisible('finance', null)).toBe(false);
    expect(moduleIsVisible('dashboard', null)).toBe(true);
    delete axios.get;
  });

  test('a failed exchange clears permissions', async () => {
    axios.get = jest.fn().mockResolvedValue({ data: { permissions: ['AR.view_invoice'] } });
    axios.post.mockResolvedValueOnce({ status: 200, data: { access: 'access-me' } });
    const current = user('uid-clear-permissions');
    auth.currentUser = current;
    await syncFirebaseUser(current);
    expect(getAuthState().permissions).toEqual(['AR.view_invoice']);

    axios.post.mockRejectedValueOnce(new Error('down'));
    await retryFirebaseSession();
    expect(getAccessToken()).toBeNull();
    expect(getAuthState().authState).toBe('failed');
    expect(getAuthState().permissions).toBeNull();
    delete axios.get;
  });

  test('a profile response after logout does not restore permissions', async () => {
    let releaseMe;
    axios.get = jest.fn(() => new Promise((resolve) => {
      releaseMe = resolve;
    }));
    axios.post.mockResolvedValueOnce({ status: 200, data: { access: 'access-out' } });
    const pending = syncFirebaseUser(user('uid-out'));
    for (let step = 0; step < 10; step += 1) await Promise.resolve();
    expect(axios.get).toHaveBeenCalled();

    axios.post.mockResolvedValueOnce({ status: 204 });
    await endApiSession();
    expect(getAccessToken()).toBeNull();
    expect(getAuthState().permissions).toBeNull();
    expect(getAuthState().authState).toBe('signed-out');

    const seen = [];
    const stop = subscribeAuth((state) => seen.push(state.permissions));
    releaseMe({ data: { permissions: ['Finance.view_journalentry'] } });
    await pending;
    expect(getAccessToken()).toBeNull();
    expect(getAuthState().permissions).toBeNull();
    expect(getAuthState().authState).toBe('signed-out');
    expect(seen).toEqual([]);
    stop();
    delete axios.get;
  });

  test('a profile response after a Firebase account change keeps the new account', async () => {
    let releaseFirst;
    let releaseSecond;
    axios.get = jest.fn()
      .mockImplementationOnce(() => new Promise((resolve) => {
        releaseFirst = resolve;
      }))
      .mockImplementationOnce(() => new Promise((resolve) => {
        releaseSecond = resolve;
      }));
    axios.post
      .mockResolvedValueOnce({ status: 200, data: { access: 'access-a' } })
      .mockResolvedValueOnce({ status: 200, data: { access: 'access-b' } });

    const first = syncFirebaseUser(user('uid-a-profile'));
    for (let step = 0; step < 10; step += 1) await Promise.resolve();
    const second = syncFirebaseUser(user('uid-b-profile'));
    for (let step = 0; step < 10; step += 1) await Promise.resolve();

    releaseSecond({ data: { permissions: ['Inventory.view_product'] } });
    await second;
    expect(getAccessToken()).toBe('access-b');
    expect(getAuthState().permissions).toEqual(['Inventory.view_product']);

    const seen = [];
    const stop = subscribeAuth((state) => seen.push(state.permissions));
    releaseFirst({ data: { permissions: ['Finance.view_journalentry'] } });
    await first;
    expect(getAccessToken()).toBe('access-b');
    expect(getAuthState().boundUid).toBe('uid-b-profile');
    expect(getAuthState().permissions).toEqual(['Inventory.view_product']);
    expect(seen).toEqual([]);
    stop();
    delete axios.get;
  });
});

describe('erpAuth retry policy', () => {
  let client;

  beforeEach(() => {
    clearAuth();
    client = { request: jest.fn().mockResolvedValue({ status: 200 }) };
    axios.post.mockReset();
    axios.post.mockResolvedValue({ status: 200, data: { access: 'fresh-access' } });
  });

  test.each(['post', 'put', 'patch', 'delete'])(
    'does not replay a %s request when the 401 has the before-handler header',
    async (method) => {
      const current = user('uid-a');
      auth.currentUser = current;
      const error = httpError(method, 401, 'before-handler');
      await expect(handleAuthError(error, client)).rejects.toBe(error);
      expect(client.request).not.toHaveBeenCalled();
      expect(error.response.data.detail).toBe(MUTATION_REFRESHED_MESSAGE);
      expect(axios.post).toHaveBeenCalledTimes(1);
    },
  );

  test('an ambiguous mutation 401 is not replayed and tells the user to check the record', async () => {
    auth.currentUser = user('uid-a');
    const error = httpError('post', 401);
    await expect(handleAuthError(error, client)).rejects.toBe(error);
    expect(client.request).not.toHaveBeenCalled();
    expect(error.response.data.detail).toBe(MUTATION_AMBIGUOUS_MESSAGE);
  });

  test.each([
    ['missing response', { config: { method: 'post' }, code: 'ECONNABORTED' }],
    ['400', httpError('post', 400)],
    ['403', httpError('post', 403, 'before-handler')],
    ['500', httpError('post', 500, 'before-handler')],
  ])('does not exchange or replay after %s', async (_label, error) => {
    auth.currentUser = user('uid-a');
    await expect(handleAuthError(error, client)).rejects.toBe(error);
    expect(axios.post).not.toHaveBeenCalled();
    expect(client.request).not.toHaveBeenCalled();
  });

  test.each(['get', 'head'])(
    'retries %s once only for the exact before-handler header',
    async (method) => {
      auth.currentUser = user('uid-a');
      const error = httpError(method, 401, 'before-handler');
      await handleAuthError(error, client);
      expect(client.request).toHaveBeenCalledTimes(1);
      expect(client.request.mock.calls[0][0]._authRetry).toBe(true);
      expect(client.request.mock.calls[0][0].headers.Authorization).toBe('Bearer fresh-access');

      client.request.mockClear();
      axios.post.mockClear();
      await expect(handleAuthError(error, client)).rejects.toBe(error);
      expect(client.request).not.toHaveBeenCalled();
      expect(axios.post).not.toHaveBeenCalled();
    },
  );

  test('does not retry a GET 401 without the exact header', async () => {
    auth.currentUser = user('uid-a');
    const wrong = httpError('get', 401, 'handler');
    const missing = httpError('get', 401);
    await expect(handleAuthError(wrong, client)).rejects.toBe(wrong);
    await expect(handleAuthError(missing, client)).rejects.toBe(missing);
    expect(client.request).not.toHaveBeenCalled();
  });

  test('concurrent 401s share one token exchange', async () => {
    let resolveLogin;
    axios.post.mockReturnValue(new Promise((resolve) => {
      resolveLogin = resolve;
    }));
    auth.currentUser = user('uid-a');
    const first = handleAuthError(httpError('get', 401, 'before-handler'), client);
    const second = handleAuthError(httpError('post', 401, 'before-handler'), client);
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    expect(axios.post).toHaveBeenCalledTimes(1);
    resolveLogin({ status: 200, data: { access: 'fresh-access' } });
    await first;
    await expect(second).rejects.toMatchObject({
      response: { data: { detail: MUTATION_REFRESHED_MESSAGE } },
    });
    expect(client.request).toHaveBeenCalledTimes(1);
  });
});

function jwt(exp) {
  const payload = btoa(JSON.stringify({ exp }))
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/g, '');
  return `eyJhbGciOiJub25lIn0.${payload}.sig`;
}

async function readySession(token) {
  axios.post.mockResolvedValueOnce({ status: 200, data: { access: token } });
  const current = user('uid-a');
  auth.currentUser = current;
  await syncFirebaseUser(current);
  axios.post.mockClear();
  current.getIdToken.mockClear();
  return current;
}

describe('erpAuth access-token renewal', () => {
  let client;

  beforeEach(() => {
    clearAuth();
    client = { request: jest.fn().mockResolvedValue({ status: 200 }) };
    axios.post.mockReset();
  });

  test('renews an expired token once and retries GET but not the same 401 again', async () => {
    const expired = jwt(1);
    const current = await readySession(expired);
    axios.post.mockResolvedValue({ status: 200, data: { access: 'renewed-access' } });
    const error = httpError('get', 401, 'before-handler');
    error.config.headers.Authorization = `Bearer ${expired}`;
    await handleAuthError(error, client);
    expect(current.getIdToken).toHaveBeenCalledTimes(1);
    expect(current.getIdToken).toHaveBeenCalledWith(true);
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(client.request).toHaveBeenCalledTimes(1);
    expect(client.request.mock.calls[0][0]._authRetry).toBe(true);
    expect(client.request.mock.calls[0][0].headers.Authorization).toBe('Bearer renewed-access');

    client.request.mockClear();
    axios.post.mockClear();
    await expect(handleAuthError(error, client)).rejects.toBe(error);
    expect(axios.post).not.toHaveBeenCalled();
    expect(client.request).not.toHaveBeenCalled();
  });

  test('an unexpired proven 401 forces one exchange and replays GET once', async () => {
    const token = jwt(Math.floor(Date.now() / 1000) + 3600);
    const current = await readySession(token);
    axios.post.mockResolvedValue({ status: 200, data: { access: 'renewed-access' } });
    const error = httpError('get', 401, 'before-handler');
    error.config.headers.Authorization = `Bearer ${token}`;
    await handleAuthError(error, client);
    expect(current.getIdToken).toHaveBeenCalledTimes(1);
    expect(current.getIdToken).toHaveBeenCalledWith(true);
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(client.request).toHaveBeenCalledTimes(1);
    expect(client.request.mock.calls[0][0]._authRetry).toBe(true);
    expect(client.request.mock.calls[0][0].headers.Authorization).toBe('Bearer renewed-access');

    client.request.mockClear();
    axios.post.mockClear();
    current.getIdToken.mockClear();
    await expect(handleAuthError(error, client)).rejects.toBe(error);
    expect(axios.post).not.toHaveBeenCalled();
    expect(current.getIdToken).not.toHaveBeenCalled();
    expect(client.request).not.toHaveBeenCalled();
    expect(getAccessToken()).toBe('renewed-access');
  });

  test('renews after an expired token but never replays a mutation', async () => {
    const expired = jwt(1);
    await readySession(expired);
    axios.post.mockResolvedValue({ status: 200, data: { access: 'renewed-access' } });
    const error = httpError('post', 401, 'before-handler');
    error.config.headers.Authorization = `Bearer ${expired}`;
    await expect(handleAuthError(error, client)).rejects.toBe(error);
    expect(client.request).not.toHaveBeenCalled();
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(error.response.data.detail).toBe(MUTATION_REFRESHED_MESSAGE);
    expect(getAccessToken()).toBe('renewed-access');
  });

  test('an ambiguous 401 does not renew an expired token or replay the mutation', async () => {
    const expired = jwt(1);
    await readySession(expired);
    const error = httpError('post', 401);
    error.config.headers.Authorization = `Bearer ${expired}`;
    await expect(handleAuthError(error, client)).rejects.toBe(error);
    expect(axios.post).not.toHaveBeenCalled();
    expect(client.request).not.toHaveBeenCalled();
    expect(error.response.data.detail).toBe(MUTATION_AMBIGUOUS_MESSAGE);
    expect(getAccessToken()).toBe(expired);
  });

  test('concurrent expired 401s share one renewal', async () => {
    const expired = jwt(1);
    await readySession(expired);
    let resolveLogin;
    axios.post.mockReturnValue(new Promise((resolve) => {
      resolveLogin = resolve;
    }));
    const getError = httpError('get', 401, 'before-handler');
    const postError = httpError('post', 401, 'before-handler');
    getError.config.headers.Authorization = `Bearer ${expired}`;
    postError.config.headers.Authorization = `Bearer ${expired}`;
    const first = handleAuthError(getError, client);
    const second = handleAuthError(postError, client);
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    expect(axios.post).toHaveBeenCalledTimes(1);
    resolveLogin({ status: 200, data: { access: 'renewed-access' } });
    await first;
    await expect(second).rejects.toMatchObject({
      response: { data: { detail: MUTATION_REFRESHED_MESSAGE } },
    });
    expect(client.request).toHaveBeenCalledTimes(1);
  });

  test('a failed renewal is not repeated and does not replay the request', async () => {
    const expired = jwt(1);
    await readySession(expired);
    axios.post.mockRejectedValue(new Error('down'));
    const error = httpError('post', 401, 'before-handler');
    error.config.headers.Authorization = `Bearer ${expired}`;
    await expect(handleAuthError(error, client)).rejects.toBe(error);
    expect(client.request).not.toHaveBeenCalled();
    expect(getAccessToken()).toBeNull();
    axios.post.mockClear();
    const again = httpError('get', 401, 'before-handler');
    again.config.headers.Authorization = `Bearer ${expired}`;
    await expect(handleAuthError(again, client)).rejects.toBe(again);
    expect(axios.post).not.toHaveBeenCalled();
    expect(client.request).not.toHaveBeenCalled();
  });

  test('concurrent unexpired 401s share one exchange and a POST is not replayed', async () => {
    const token = jwt(Math.floor(Date.now() / 1000) + 3600);
    const current = await readySession(token);
    let releaseLogin;
    axios.post.mockReturnValue(new Promise((resolve) => {
      releaseLogin = resolve;
    }));
    const getError = httpError('get', 401, 'before-handler');
    const postError = httpError('post', 401, 'before-handler');
    getError.config.headers.Authorization = `Bearer ${token}`;
    postError.config.headers.Authorization = `Bearer ${token}`;
    const first = handleAuthError(getError, client);
    const second = handleAuthError(postError, client);
    for (let step = 0; step < 8; step += 1) await Promise.resolve();
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(current.getIdToken).toHaveBeenCalledWith(true);
    releaseLogin({ status: 200, data: { access: 'renewed-access' } });
    await first;
    await expect(second).rejects.toMatchObject({
      response: { data: { detail: MUTATION_REFRESHED_MESSAGE } },
    });
    expect(client.request).toHaveBeenCalledTimes(1);
    expect(client.request.mock.calls[0][0].method).toBe('get');
    expect(client.request.mock.calls[0][0].headers.Authorization).toBe('Bearer renewed-access');
  });

  test.each([
    ['pending_approval', 403, { status: 'pending_approval', detail: 'planted-secret-value' }],
    ['pending_email_verification', 403, { status: 'pending_email_verification', detail: 'planted-secret-value' }],
    ['inactive', 403, { status: 'inactive', detail: 'planted-secret-value' }],
  ])('a %s exchange does not replay and clears the token', async (accountStatus, status, data) => {
    const token = jwt(Math.floor(Date.now() / 1000) + 3600);
    await readySession(token);
    const rejected = new Error('exchange rejected');
    rejected.response = { status, data };
    axios.post.mockRejectedValueOnce(rejected);
    const error = httpError('get', 401, 'before-handler');
    error.config.headers.Authorization = `Bearer ${token}`;
    await expect(handleAuthError(error, client)).rejects.toBe(error);
    expect(client.request).not.toHaveBeenCalled();
    expect(getAccessToken()).toBeNull();
    expect(getAuthState().authState).toBe('failed');
    expect(getAuthState().accountStatus).toBe(accountStatus);
    expect(getAuthState().permissions).toBeNull();
  });

  test('a 503 exchange does not replay', async () => {
    const token = jwt(Math.floor(Date.now() / 1000) + 3600);
    await readySession(token);
    const rejected = new Error('unavailable');
    rejected.response = {
      status: 503,
      data: { error: 'Authentication service unavailable', status: 'pending_approval' },
    };
    axios.post.mockRejectedValueOnce(rejected);
    const error = httpError('get', 401, 'before-handler');
    error.config.headers.Authorization = `Bearer ${token}`;
    await expect(handleAuthError(error, client)).rejects.toBe(error);
    expect(client.request).not.toHaveBeenCalled();
    expect(getAccessToken()).toBeNull();
    expect(getAuthState().accountStatus).toBe('verification_unavailable');
    expect(getAuthState().permissions).toBeNull();
  });

  test('a network failure during exchange does not replay', async () => {
    const token = jwt(Math.floor(Date.now() / 1000) + 3600);
    await readySession(token);
    axios.post.mockRejectedValueOnce(new Error('offline'));
    const error = httpError('get', 401, 'before-handler');
    error.config.headers.Authorization = `Bearer ${token}`;
    await expect(handleAuthError(error, client)).rejects.toBe(error);
    expect(client.request).not.toHaveBeenCalled();
    expect(getAccessToken()).toBeNull();
    expect(getAuthState().accountStatus).toBe('sign_in_failed');
    expect(getAuthState().permissions).toBeNull();
  });

  test('a signed-out Firebase user does not exchange or replay', async () => {
    const token = jwt(Math.floor(Date.now() / 1000) + 3600);
    await readySession(token);
    auth.currentUser = null;
    const error = httpError('get', 401, 'before-handler');
    error.config.headers.Authorization = `Bearer ${token}`;
    await expect(handleAuthError(error, client)).rejects.toBe(error);
    expect(axios.post).not.toHaveBeenCalled();
    expect(client.request).not.toHaveBeenCalled();
    expect(getAccessToken()).toBe(token);
  });

  test('sign-out during recovery does not replay or restore the old token', async () => {
    const token = jwt(Math.floor(Date.now() / 1000) + 3600);
    await readySession(token);
    let releaseLogin;
    axios.post.mockReturnValue(new Promise((resolve) => {
      releaseLogin = resolve;
    }));
    const error = httpError('get', 401, 'before-handler');
    error.config.headers.Authorization = `Bearer ${token}`;
    const pending = handleAuthError(error, client);
    for (let step = 0; step < 8; step += 1) await Promise.resolve();
    expect(axios.post).toHaveBeenCalledTimes(1);
    auth.currentUser = null;
    await syncFirebaseUser(null);
    releaseLogin({ status: 200, data: { access: 'late-access' } });
    await expect(pending).rejects.toBe(error);
    expect(client.request).not.toHaveBeenCalled();
    expect(getAccessToken()).toBeNull();
    expect(getAuthState().permissions).toBeNull();
    expect(getAuthState().authState).toBe('signed-out');
  });

  test('a UID change during recovery does not replay or restore the previous account', async () => {
    const token = jwt(Math.floor(Date.now() / 1000) + 3600);
    await readySession(token);
    let releaseFirst;
    let releaseSecond;
    axios.post.mockImplementation(() => {
      if (!releaseFirst) {
        return new Promise((resolve) => {
          releaseFirst = resolve;
        });
      }
      return new Promise((resolve) => {
        releaseSecond = resolve;
      });
    });
    axios.get = jest.fn().mockResolvedValue({
      data: { permissions: ['Inventory.view_product'] },
    });
    const error = httpError('get', 401, 'before-handler');
    error.config.headers.Authorization = `Bearer ${token}`;
    const pending = handleAuthError(error, client);
    for (let step = 0; step < 8; step += 1) await Promise.resolve();
    const nextUser = user('uid-b');
    auth.currentUser = nextUser;
    const switched = syncFirebaseUser(nextUser);
    for (let step = 0; step < 8; step += 1) await Promise.resolve();
    releaseSecond({ status: 200, data: { access: 'access-b' } });
    await switched;
    expect(getAccessToken()).toBe('access-b');
    expect(getAuthState().permissions).toEqual(['Inventory.view_product']);
    releaseFirst({ status: 200, data: { access: 'access-a' } });
    await expect(pending).rejects.toBe(error);
    expect(client.request).not.toHaveBeenCalled();
    expect(getAccessToken()).toBe('access-b');
    expect(getAuthState().boundUid).toBe('uid-b');
    expect(getAuthState().permissions).toEqual(['Inventory.view_product']);
    expect(axios.get).toHaveBeenCalledTimes(1);
    delete axios.get;
  });

  test('a 403 raised inside a view does not start recovery', async () => {
    const token = jwt(Math.floor(Date.now() / 1000) + 3600);
    await readySession(token);
    const error = httpError('get', 403, 'handler');
    error.config.headers.Authorization = `Bearer ${token}`;
    await expect(handleAuthError(error, client)).rejects.toBe(error);
    expect(axios.post).not.toHaveBeenCalled();
    expect(client.request).not.toHaveBeenCalled();
    expect(getAccessToken()).toBe(token);
  });
});

describe('authenticated file download', () => {
  test('requests the file through the API client and keeps the token out of the URL', async () => {
    const client = {
      get: jest.fn().mockResolvedValue({
        data: new Blob(['a,b'], { type: 'text/csv' }),
        headers: { 'content-disposition': 'attachment; filename="ar_aging.csv"' },
      }),
    };
    const createObjectURL = jest.fn(() => 'blob:report');
    const revokeObjectURL = jest.fn();
    URL.createObjectURL = createObjectURL;
    URL.revokeObjectURL = revokeObjectURL;
    const click = jest.fn();
    const realCreate = document.createElement.bind(document);
    const create = jest.spyOn(document, 'createElement').mockImplementation((tag) => {
      const element = realCreate(tag);
      if (tag === 'a') element.click = click;
      return element;
    });

    await saveAuthenticatedFile(client, '/reporting/ar-aging/', {
      params: { format: 'csv', category: 'raw' },
      fallbackName: 'ar-aging.csv',
    });

    expect(client.get).toHaveBeenCalledWith('/reporting/ar-aging/', {
      params: { format: 'csv', category: 'raw' },
      responseType: 'blob',
    });
    expect(client.get.mock.calls[0][0]).not.toMatch(/access|token|Bearer/i);
    expect(JSON.stringify(client.get.mock.calls[0][1])).not.toMatch(/Bearer|access-token/);
    const link = create.mock.results.map((result) => result.value).find((element) => element.tagName === 'A');
    expect(link.download).toBe('ar_aging.csv');
    expect(link.href).toContain('blob:report');
    expect(click).toHaveBeenCalledTimes(1);
    create.mockRestore();
  });
});

describe('attachAuth request header', () => {
  function client() {
    let onRequest;
    return {
      interceptors: {
        request: { use: (handler) => { onRequest = handler; } },
        response: { use: () => {} },
      },
      send(config) {
        return onRequest(config);
      },
    };
  }

  beforeEach(() => {
    clearAuth();
    auth.currentUser = null;
    axios.post.mockReset();
  });

  test('does not send a protected request before an access token exists', async () => {
    const api = client();
    attachAuth(api);
    await expect(api.send({ url: '/inventory/dashboard/', headers: {} })).rejects.toMatchObject({
      code: 'ERR_NO_ACCESS_TOKEN',
    });

    axios.post.mockResolvedValue({ status: 200, data: { access: 'access-a', refresh: 'do-not-store' } });
    await syncFirebaseUser(user('uid-a'));
    const sent = api.send({ url: '/inventory/dashboard/', headers: { Accept: 'application/json' } });
    expect(sent.headers.Authorization).toBe('Bearer access-a');
    expect(sent.headers.Accept).toBe('application/json');
    expect(sent.url).toBe('/inventory/dashboard/');
  });
});
