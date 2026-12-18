import axios from 'axios';
import { API_ROOT } from './apiBase';
import { auth } from './firebase';
import { signOut } from 'firebase/auth';

const LOGIN_URL = `${API_ROOT}/users/firebase-login/`;
const LOGOUT_URL = `${API_ROOT}/users/sessions/logout/`;
const ME_URL = `${API_ROOT}/users/me/`;
const PHASE_HEADER = 'before-handler';

export const MUTATION_AMBIGUOUS_MESSAGE =
  'This request was not sent again. Check the bill, invoice, journal, or payroll run before submitting again.';
export const MUTATION_REFRESHED_MESSAGE =
  'Your session was refreshed. Submit this again yourself. It was not sent again automatically.';

let accessToken = null;
let boundUid = null;
let authState = 'signed-out';
let settledUid = null;
let exchangeUid = null;
let exchangePromise = null;
let accountStatus = '';
let accountDetail = '';
let permissions = null;
let accountGeneration = 0;
const authListeners = new Set();

function emitAuth() {
  const snapshot = getAuthState();
  authListeners.forEach((listener) => listener(snapshot));
}

export function subscribeAuth(listener) {
  authListeners.add(listener);
  return () => authListeners.delete(listener);
}

export function getAccessToken() {
  return accessToken;
}

export function getAuthState() {
  return { accessToken, boundUid, authState, settledUid, accountStatus, accountDetail, permissions };
}

function bumpAccountGeneration() {
  accountGeneration += 1;
}

export function clearAuth() {
  bumpAccountGeneration();
  accessToken = null;
  boundUid = null;
  authState = 'signed-out';
  settledUid = null;
  exchangeUid = null;
  exchangePromise = null;
  accountStatus = '';
  accountDetail = '';
  permissions = null;
  emitAuth();
}

export async function endApiSession() {
  const token = accessToken;
  try {
    if (token) {
      await axios.post(
        LOGOUT_URL,
        {},
        {
          headers: { Authorization: `Bearer ${token}` },
          timeout: 15000,
        },
      );
    }
  } catch {
    // The API token is still cleared when logout cannot reach the server.
  }
  clearAuth();
  try {
    await signOut(auth);
  } catch {
    // Firebase sign-out can fail after the API token has already been dropped.
  }
}

function accessValue(response) {
  if (!response || response.status !== 200 || !response.data) return '';
  const access = response.data.access;
  if (typeof access !== 'string') return '';
  const token = access.trim();
  return token ? access : '';
}

const MODULE_PREFIXES = {
  finance: ['Finance.', 'Payroll.', 'AP.', 'AR.', 'Assets.'],
  inventory: ['Inventory.'],
  orders: ['Orders.'],
  purchase: ['Purchase.'],
  reporting: [
    'Finance.view_executive_summary',
    'AR.view_invoice',
    'AP.view_bill',
    'Inventory.view_product',
    'Inventory.view_stockmovement',
    'Orders.view_salesorder',
    'Purchase.view_supplier',
    'Assets.view_asset',
  ],
};

export function moduleIsVisible(moduleId, granted) {
  if (moduleId === 'dashboard' || moduleId === 'support' || moduleId === 'settings') return true;
  if (!Array.isArray(granted)) return false;
  const keys = MODULE_PREFIXES[moduleId];
  if (!keys) return false;
  return granted.some((permission) => {
    if (typeof permission !== 'string') return false;
    return keys.some((key) => (key.endsWith('.') ? permission.startsWith(key) : permission === key));
  });
}

function profileIsCurrent(snapshot) {
  return snapshot.generation === accountGeneration
    && snapshot.uid === boundUid
    && snapshot.access === accessToken;
}

async function readAccountPermissions(access) {
  const snapshot = {
    generation: accountGeneration,
    uid: boundUid,
    access,
  };
  if (!profileIsCurrent(snapshot)) return false;
  if (typeof axios.get !== 'function') {
    if (!profileIsCurrent(snapshot)) return false;
    permissions = null;
    return true;
  }
  try {
    const response = await axios.get(ME_URL, {
      headers: { Authorization: `Bearer ${access}` },
      timeout: 15000,
    });
    if (!profileIsCurrent(snapshot)) return false;
    const list = response && response.data && response.data.permissions;
    permissions = Array.isArray(list)
      ? list.filter((item) => typeof item === 'string' && item.trim())
      : [];
    return true;
  } catch {
    if (!profileIsCurrent(snapshot)) return false;
    permissions = null;
    return true;
  }
}

export async function reloadAccountPermissions() {
  if (typeof accessToken !== 'string' || !accessToken.trim()) return null;
  const published = await readAccountPermissions(accessToken);
  if (!published) return null;
  emitAuth();
  return permissions;
}

function safeDetail(value) {
  if (typeof value !== 'string') return '';
  const text = value.trim();
  if (!text || text.length > 300 || text.includes('eyJ')) return '';
  return text;
}

function classifyExchange(status, data) {
  const body = data && typeof data === 'object' ? data : {};
  const code = typeof body.status === 'string' ? body.status : '';
  if (status === 503) {
    return {
      accountStatus: 'verification_unavailable',
      accountDetail: safeDetail(body.error),
    };
  }
  if (status === 409) {
    return {
      accountStatus: 'identity_conflict',
      accountDetail: code === 'identity_conflict' ? safeDetail(body.detail) : '',
    };
  }
  if (status === 403 && code === 'pending_email_verification') {
    return { accountStatus: code, accountDetail: safeDetail(body.detail) };
  }
  if (status === 403 && code === 'pending_approval') {
    return { accountStatus: code, accountDetail: safeDetail(body.detail) };
  }
  if (status === 403 && code === 'inactive') {
    return { accountStatus: code, accountDetail: safeDetail(body.detail) };
  }
  return { accountStatus: 'sign_in_failed', accountDetail: '' };
}

function failExchange(uid, failure) {
  if (exchangeUid !== uid) return null;
  const outcome = failure || { accountStatus: 'sign_in_failed', accountDetail: '' };
  bumpAccountGeneration();
  accessToken = null;
  boundUid = uid;
  authState = 'failed';
  settledUid = uid;
  accountStatus = outcome.accountStatus;
  accountDetail = outcome.accountDetail;
  permissions = null;
  emitAuth();
  return null;
}

async function runExchange(user, forceRefresh) {
  const uid = user.uid;
  let idToken;
  try {
    idToken = forceRefresh ? await user.getIdToken(true) : await user.getIdToken();
  } catch {
    return failExchange(uid);
  }
  if (exchangeUid !== uid) return null;
  try {
    const response = await axios.post(
      LOGIN_URL,
      { firebase_token: idToken },
      { timeout: 15000 },
    );
    if (exchangeUid !== uid) return null;
    const access = accessValue(response);
    if (!access) {
      return failExchange(uid, classifyExchange(response && response.status, response && response.data));
    }
    accessToken = access;
    boundUid = uid;
    authState = 'ready';
    settledUid = uid;
    accountStatus = '';
    accountDetail = '';
    bumpAccountGeneration();
    const published = await readAccountPermissions(access);
    if (!published || exchangeUid !== uid) return null;
    emitAuth();
    return accessToken;
  } catch (error) {
    const response = error && error.response;
    return failExchange(
      uid,
      classifyExchange(response && response.status, response && response.data),
    );
  }
}

function startExchange(user, force = false) {
  if (exchangePromise && exchangeUid === user.uid) {
    return exchangePromise;
  }
  if (!force && settledUid === user.uid) {
    return Promise.resolve(authState === 'ready' ? accessToken : null);
  }
  exchangeUid = user.uid;
  boundUid = user.uid;
  authState = 'exchanging';
  exchangePromise = runExchange(user, force).finally(() => {
    if (exchangeUid === user.uid) exchangePromise = null;
  });
  return exchangePromise;
}

export function syncFirebaseUser(user) {
  if (!user || !user.uid) {
    clearAuth();
    return Promise.resolve(null);
  }
  if (boundUid && boundUid !== user.uid) {
    clearAuth();
  }
  return startExchange(user);
}

export function retryFirebaseSession() {
  const current = auth.currentUser;
  if (!current || !current.uid) {
    clearAuth();
    return Promise.resolve(null);
  }
  return startExchange(current, true);
}

function headerValue(headers, name) {
  if (!headers) return undefined;
  if (typeof headers.get === 'function') {
    return headers.get(name) ?? headers.get(name.toLowerCase());
  }
  return headers[name] ?? headers[name.toLowerCase()];
}

function fileNameFromDisposition(disposition, fallback) {
  const match = /filename\*?=(?:UTF-8''|")?([^";]+)/i.exec(disposition || '');
  const raw = match ? decodeURIComponent(match[1].trim()) : fallback;
  const base = raw.split(/[/\\]/).pop() || fallback;
  return base.replace(/[^A-Za-z0-9._-]+/g, '_') || fallback;
}

export async function saveAuthenticatedFile(client, url, options = {}) {
  const response = await client.get(url, {
    params: options.params,
    responseType: 'blob',
  });
  const blob = response.data instanceof Blob
    ? response.data
    : new Blob([response.data], { type: 'text/csv' });
  const disposition = headerValue(response.headers, 'content-disposition');
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = objectUrl;
  link.download = fileNameFromDisposition(disposition, options.fallbackName || 'download.csv');
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}

function attachMutationMessage(error, message) {
  error.message = message;
  if (!error.response) return;
  const data = error.response.data;
  if (data && typeof data === 'object' && !Array.isArray(data)) {
    error.response.data = { ...data, detail: message };
  } else {
    error.response.data = { detail: message };
  }
}

function sessionBelongsTo(uid) {
  return Boolean(
    uid &&
    auth.currentUser &&
    auth.currentUser.uid === uid &&
    authState === 'ready' &&
    boundUid === uid &&
    typeof accessToken === 'string' &&
    accessToken.trim()
  );
}

export async function handleAuthError(error, client) {
  const config = error.config || {};
  if (!error.response) return Promise.reject(error);
  const status = error.response.status;
  if (status !== 401 || config._authRetry) return Promise.reject(error);

  const method = String(config.method || 'get').toLowerCase();
  const readOnly = method === 'get' || method === 'head';
  const proven = headerValue(error.response.headers, 'x-nexa-auth-phase') === PHASE_HEADER;
  const user = auth.currentUser;
  const uid = user && user.uid ? user.uid : '';

  if (proven && uid && !(authState === 'failed' && settledUid === uid)) {
    await startExchange(user, true);
  }

  const sessionReady = proven && sessionBelongsTo(uid);

  if (!readOnly) {
    attachMutationMessage(error, sessionReady ? MUTATION_REFRESHED_MESSAGE : MUTATION_AMBIGUOUS_MESSAGE);
    return Promise.reject(error);
  }
  if (!sessionReady) return Promise.reject(error);
  config._authRetry = true;
  config.headers = { ...(config.headers || {}), Authorization: `Bearer ${accessToken}` };
  return client.request(config);
}

export function attachAuth(client) {
  client.interceptors.request.use((config) => {
    if (!accessToken) {
      const error = new Error('Sign in is required before this request.');
      error.code = 'ERR_NO_ACCESS_TOKEN';
      error.config = config;
      return Promise.reject(error);
    }
    config.headers = config.headers || {};
    config.headers.Authorization = `Bearer ${accessToken}`;
    return config;
  });
  client.interceptors.response.use(
    (response) => response,
    (error) => handleAuthError(error, client),
  );
  return client;
}
