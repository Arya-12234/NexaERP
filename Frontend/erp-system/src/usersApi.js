import axios from 'axios';
import { API_ROOT } from './apiBase';
import { attachAuth } from './erpAuth';

const client = axios.create({ baseURL: API_ROOT, timeout: 15000 });
attachAuth(client);

export const VIEW_ACCOUNTS = 'auth.view_user';
export const CHANGE_ONBOARDING = 'Users.change_useronboarding';
export const MANAGE_ROLES = 'Users.manage_user_roles';
export const REVOKE_SESSIONS = 'Users.revoke_user_sessions';

export const ONBOARDING_STATUSES = [
  'pending_email_verification',
  'pending_approval',
  'active',
  'suspended',
];

const STATUS_LABELS = {
  pending_email_verification: 'Pending email verification',
  pending_approval: 'Pending administrator approval',
  active: 'Active',
  suspended: 'Deactivated',
};

export const COPY = {
  directoryRestricted: 'You do not have access to the account directory.',
  restricted: 'You do not have access to this account action.',
  notFound: 'That account could not be found.',
  rejected: 'This account action was rejected.',
  unavailable: 'The server could not be reached.',
  signInRequired: 'Sign in is required before this request.',
  loading: 'Loading accounts.',
  empty: 'No accounts match this filter.',
  invalidEmail: 'Enter a complete email address before filtering.',
  suspendConfirm: 'This account will not be able to sign in. Its roles remain in place.',
  reactivateConfirm: 'This account will become active and will receive no new roles.',
  returnConfirm: 'This account becomes inactive and returns to pending approval.',
  revokeConfirm: 'This will invalidate the account\'s API sessions. This includes your own API session when you revoke your own account. It does not deactivate the account or remove its roles. Authentication recovery may sign the same Firebase account back into the application.',
  revokeSuccess: 'API sessions for this account were invalidated. The account stays as it is, and its roles stay in place.',
  rolesNote: 'Assigning a role does not activate the account or change staff status.',
};

export function normalizeAccountEmail(value) {
  if (typeof value !== 'string') return '';
  const cleaned = value.trim().toLowerCase();
  if (!cleaned || cleaned.length > 254 || /\s/.test(cleaned) || cleaned.split('@').length !== 2) return '';
  const [local, domain] = cleaned.split('@');
  if (!local || !domain || !domain.includes('.') || domain.startsWith('.') || domain.endsWith('.')) return '';
  return cleaned;
}

export function hasPermission(permissions, name) {
  return Array.isArray(permissions) && permissions.includes(name);
}

export function canViewDirectory(permissions) {
  return hasPermission(permissions, VIEW_ACCOUNTS);
}

export function canManageLifecycle(permissions) {
  return hasPermission(permissions, CHANGE_ONBOARDING);
}

export function canManageRoles(permissions) {
  return hasPermission(permissions, MANAGE_ROLES);
}

export function canRevokeSessions(permissions) {
  return hasPermission(permissions, REVOKE_SESSIONS);
}

export function isSameAccount(account, signedIn) {
  if (!account || !signedIn) return false;
  if (account.id != null && signedIn.id != null && Number(account.id) === Number(signedIn.id)) return true;
  const left = normalizeAccountEmail(account.email);
  const right = normalizeAccountEmail(signedIn.email);
  return Boolean(left && left === right);
}

export function showLifecycleActions(permissions, account, signedIn) {
  return Boolean(
    canManageLifecycle(permissions)
    && signedIn
    && account
    && !isSameAccount(account, signedIn),
  );
}

export function showRoleControls(permissions, account, signedIn) {
  return Boolean(
    canManageRoles(permissions)
    && signedIn
    && account
    && !isSameAccount(account, signedIn),
  );
}

export function showRevokeAction(permissions) {
  return canRevokeSessions(permissions);
}

export function statusLabel(value) {
  if (value == null || value === '') return 'No onboarding record';
  return STATUS_LABELS[value] || 'Unknown account status';
}

export function directoryQuery(filters, page) {
  const source = filters || {};
  const rawEmail = typeof source.email === 'string' ? source.email.trim() : '';
  if (rawEmail && !normalizeAccountEmail(rawEmail)) return { ok: false, reason: 'email' };
  const params = {};
  const email = normalizeAccountEmail(rawEmail);
  if (email) params.email = email;
  if (source.isActive === 'true' || source.isActive === 'false') params.is_active = source.isActive;
  if (ONBOARDING_STATUSES.includes(source.onboardingStatus)) {
    params.onboarding_status = source.onboardingStatus;
  }
  const pageNumber = Number(page);
  params.page = Number.isInteger(pageNumber) && pageNumber >= 1 ? pageNumber : 1;
  return { ok: true, params };
}

export function directoryKey(filters, page) {
  const built = directoryQuery(filters, page);
  if (!built.ok) return '';
  return JSON.stringify(built.params);
}

export function shouldApplyLoad(requestSeq, currentSeq, requestKey, currentKey) {
  return requestSeq === currentSeq && requestKey === currentKey && requestKey !== '';
}

export function rowMatchesFilters(row, filters) {
  const built = directoryQuery(filters, 1);
  if (!built.ok || !row) return false;
  const params = built.params;
  if (params.email && normalizeAccountEmail(row.email) !== params.email) return false;
  if (params.is_active === 'true' && row.is_active !== true) return false;
  if (params.is_active === 'false' && row.is_active !== false) return false;
  if (params.onboarding_status && row.onboarding_status !== params.onboarding_status) return false;
  return true;
}

export function applyAccountToPage(pageData, updated, filters) {
  if (!pageData || !Array.isArray(pageData.results) || !updated || updated.id == null) return pageData;
  const present = pageData.results.some((row) => row.id === updated.id);
  if (!present) return pageData;
  const nextRow = {
    id: updated.id,
    email: updated.email,
    is_active: updated.is_active,
    onboarding_status: updated.onboarding_status,
    email_verified: updated.email_verified,
  };
  if (!rowMatchesFilters(nextRow, filters)) {
    return {
      ...pageData,
      count: Math.max(0, Number(pageData.count || 0) - 1),
      results: pageData.results.filter((row) => row.id !== updated.id),
    };
  }
  return {
    ...pageData,
    results: pageData.results.map((row) => (row.id === updated.id ? { ...row, ...nextRow } : row)),
  };
}

export function applyRolePayload(payload) {
  if (!payload || typeof payload !== 'object') return null;
  return {
    id: payload.id,
    email: payload.email,
    is_active: payload.is_active,
    groups: Array.isArray(payload.groups) ? payload.groups.filter((name) => typeof name === 'string') : [],
  };
}

export function actionMessage(error) {
  const response = error && error.response;
  if (!response) return COPY.unavailable;
  if (response.status === 403) return COPY.restricted;
  if (response.status === 404) return COPY.notFound;
  if (response.status === 400) return COPY.rejected;
  if (response.status === 401) return COPY.signInRequired;
  return COPY.unavailable;
}

function accountPath(id) {
  return `/users/accounts/${encodeURIComponent(id)}/`;
}

export function listAccounts(params) {
  return client.get('/users/accounts/', { params }).then((response) => response.data);
}

export function suspendAccount(id) {
  return client.post(`${accountPath(id)}suspend/`, {}).then((response) => response.data);
}

export function reactivateAccount(id) {
  return client.post(`${accountPath(id)}reactivate/`, {}).then((response) => response.data);
}

export function returnAccountToApproval(id) {
  return client.post(`${accountPath(id)}return-to-approval/`, {}).then((response) => response.data);
}

export function fetchRoleCatalog() {
  return client.get('/users/roles/').then((response) => response.data);
}

export function fetchAccountRoles(id) {
  return client.get(`${accountPath(id)}roles/`).then((response) => response.data);
}

export function assignRole(id, group) {
  return client.put(`${accountPath(id)}roles/${encodeURIComponent(group)}/`, {}).then((response) => response.data);
}

export function removeRole(id, group) {
  return client.delete(`${accountPath(id)}roles/${encodeURIComponent(group)}/`, { data: {} }).then((response) => response.data);
}

export function revokeSessions(id) {
  return client.post(`${accountPath(id)}sessions/revoke/`, {});
}

export function readSignedInAccount() {
  return client.get('/users/me/').then((response) => ({
    id: response.data && response.data.id,
    email: response.data && response.data.email,
  }));
}
