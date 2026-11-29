import axios from 'axios';
import { API_ROOT } from './apiBase';
import { auth } from './firebase';

const LOGIN_URL = `${API_ROOT}/users/firebase-login/`;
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
  return { accessToken, boundUid, authState, settledUid };
}

export function clearAuth() {
  accessToken = null;
  boundUid = null;
  authState = 'signed-out';
  settledUid = null;
  exchangeUid = null;
  exchangePromise = null;
  emitAuth();
}

function failExchange(uid) {
  if (exchangeUid !== uid) return null;
  accessToken = null;
  boundUid = uid;
  authState = 'failed';
  settledUid = uid;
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
    const access = response && response.status === 200 ? response.data && response.data.access : null;
    if (!access) return failExchange(uid);
    accessToken = access;
    boundUid = uid;
    authState = 'ready';
    settledUid = uid;
    emitAuth();
    return accessToken;
  } catch {
    return failExchange(uid);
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

function presentedBearer(config) {
  const value = headerValue(config && config.headers, 'Authorization');
  if (typeof value !== 'string') return null;
  const match = /^Bearer\s+(\S+)$/i.exec(value.trim());
  return match ? match[1] : null;
}

function readExp(token) {
  if (typeof token !== 'string') return null;
  const part = token.split('.')[1];
  if (!part) return null;
  try {
    const base64 = part.replace(/-/g, '+').replace(/_/g, '/');
    const pad = base64.length % 4 === 0 ? '' : '='.repeat(4 - (base64.length % 4));
    const payload = JSON.parse(atob(base64 + pad));
    return typeof payload.exp === 'number' ? payload.exp : null;
  } catch {
    return null;
  }
}

function accessTokenExpired(token, now = Date.now()) {
  const exp = readExp(token);
  if (exp == null) return false;
  return exp * 1000 <= now + 5000;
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

export async function handleAuthError(error, client) {
  const config = error.config || {};
  if (!error.response) return Promise.reject(error);
  const status = error.response.status;
  if (status !== 401 || config._authRetry) return Promise.reject(error);

  const method = String(config.method || 'get').toLowerCase();
  const readOnly = method === 'get' || method === 'head';
  const proven = headerValue(error.response.headers, 'x-nexa-auth-phase') === PHASE_HEADER;
  const user = auth.currentUser;
  const presented = presentedBearer(config);
  const needsInitial = Boolean(user && user.uid && settledUid !== user.uid);
  const renewalInFlight = Boolean(user && user.uid && exchangePromise && exchangeUid === user.uid);
  const expiredCurrent = Boolean(
    proven &&
    user &&
    user.uid &&
    authState === 'ready' &&
    accessToken &&
    accessTokenExpired(accessToken) &&
    (presented == null || presented === accessToken)
  );

  if (proven && (needsInitial || expiredCurrent || renewalInFlight)) {
    await startExchange(user, expiredCurrent);
  }

  const sessionReady = authState === 'ready' && Boolean(accessToken);
  const refreshed = proven && sessionReady && (
    needsInitial ||
    expiredCurrent ||
    renewalInFlight ||
    (presented != null && presented !== accessToken)
  );

  if (!readOnly) {
    attachMutationMessage(error, refreshed ? MUTATION_REFRESHED_MESSAGE : MUTATION_AMBIGUOUS_MESSAGE);
    return Promise.reject(error);
  }
  if (!proven || !sessionReady) return Promise.reject(error);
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
