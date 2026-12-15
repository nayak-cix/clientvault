/**
 * Typed ClientVault /api/v1 client matching backend Pydantic v2 contracts.
 * Never fabricates responses; callers handle BackendUnavailableError honestly.
 */

export const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || '/api/v1';

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

export class BackendUnavailableError extends Error {
  constructor(message = 'ClientVault API service is not reachable from this preview.') {
    super(message);
    this.name = 'BackendUnavailableError';
  }
}

let memoryCsrfToken: string | null = null;

function readCsrfCookie(): string | null {
  if (typeof document === 'undefined') return null;
  const match = document.cookie
    .split('; ')
    .find((row) => row.startsWith('cv_csrf='));
  return match ? decodeURIComponent(match.split('=')[1] ?? '') : null;
}

export function getCsrfToken(): string | null {
  return readCsrfCookie() || memoryCsrfToken;
}

export function setCsrfToken(token: string | null) {
  memoryCsrfToken = token;
}

async function requestJson<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const method = (options.method || 'GET').toUpperCase();
  const headers = new Headers(options.headers || {});

  if (options.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
    const csrf = getCsrfToken();
    if (csrf) {
      headers.set('X-CSRF-Token', csrf);
    }
  }

  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...options,
      method,
      headers,
      credentials: 'include',
    });
  } catch {
    throw new BackendUnavailableError();
  }

  const contentType = res.headers.get('content-type') || '';
  if (!contentType.includes('application/json')) {
    if (res.status === 404 || res.status >= 502) {
      throw new BackendUnavailableError();
    }
    throw new ApiError(res.status, 'unexpected_response', `Unexpected server response (${res.status}).`);
  }

  const payload = await res.json();

  if (!res.ok) {
    const errBody = payload?.error;
    if (errBody && typeof errBody.message === 'string') {
      throw new ApiError(res.status, errBody.code || 'api_error', errBody.message);
    }
    throw new ApiError(res.status, 'api_error', `Request failed (${res.status}).`);
  }

  return payload as T;
}

export interface ApiEnvelope<T> {
  data: T;
  meta?: Record<string, unknown>;
}

export interface PageMeta {
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
}

export interface PaginatedResponse<T> {
  data: T[];
  pagination: PageMeta;
}

export interface AuthSessionResponse {
  authenticated: boolean;
  mfa_required: boolean;
  user_id: string;
  email: string;
  full_name: string;
  active_firm_id: string | null;
  active_firm_code: string | null;
  active_role_code: string | null;
  csrf_token: string;
  expires_at: string;
}

export interface CurrentUserResponse {
  user_id: string;
  email: string;
  full_name: string;
  email_verified: boolean;
  mfa_enabled: boolean;
  mfa_verified: boolean;
  active_firm_id: string | null;
  active_role_code: string | null;
}

export interface MembershipItemResponse {
  membership_id: string;
  firm_id: string;
  firm_code: string;
  firm_legal_name: string;
  firm_status: string;
  membership_status: string;
  role_id: string;
  role_code: string;
  role_name: string;
}

export interface ApiClientRecord {
  id: string;
  firm_id: string;
  client_code: string;
  legal_name: string;
  sector: string | null;
  registration_ref: string | null;
  functional_currency: string;
  status: 'active' | 'onboarding' | 'inactive' | 'archived';
  created_at: string;
  updated_at: string;
}

export interface ApiPeriodRecord {
  id: string;
  firm_id: string;
  client_id: string;
  period_code: string;
  period_name: string;
  start_date: string;
  end_date: string;
  close_status: 'open' | 'in_progress' | 'in_review' | 'closed' | 'reopened';
  close_progress_pct: string | number;
  closed_by_membership_id: string | null;
  closed_at: string | null;
  reopened_reason: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export type ApiExceptionClassification = 'system_anomaly' | 'confirmed_error' | 'false_positive';
export type ApiExceptionSeverity = 'low' | 'medium' | 'high' | 'critical';
export type ApiExceptionMateriality = 'standard' | 'material';
export type ApiExceptionStatus =
  | 'open'
  | 'evidence_requested'
  | 'reviewed'
  | 'approved'
  | 'escalated'
  | 'resolved'
  | 'dismissed';

export interface ApiExceptionRecord {
  id: string;
  firm_id: string;
  client_id: string;
  period_id: string;
  financial_account_id: string | null;
  reconciliation_match_id: string | null;
  transaction_id: string | null;
  exception_ref: string;
  title: string;
  flagged_reason: string;
  required_action: string;
  classification: ApiExceptionClassification;
  severity: ApiExceptionSeverity;
  materiality: ApiExceptionMateriality;
  impact_amount: string | number;
  currency: string;
  status: ApiExceptionStatus;
  assignee_membership_id: string | null;
  ageing_started_at: string;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface ApiExceptionActivityItem {
  activity_type: 'assignment' | 'note' | 'evidence' | 'audit';
  occurred_at: string;
  actor_membership_id: string | null;
  summary: string;
  metadata: Record<string, unknown>;
}

export interface ApiExceptionActivityResponse {
  exception_id: string;
  items: ApiExceptionActivityItem[];
}

export interface ApiReconciliationRunRecord {
  id: string;
  firm_id: string;
  client_id: string;
  period_id: string;
  financial_account_id: string;
  idempotency_key: string;
  run_status: 'queued' | 'running' | 'completed' | 'failed';
  initiated_by_membership_id: string | null;
  total_source_amount: string | number;
  total_ledger_amount: string | number;
  net_variance_amount: string | number;
  currency: string;
  started_at: string | null;
  completed_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export async function loginWithPassword(payload: {
  email: string;
  password: string;
  firm_identifier?: string;
  remember_me: boolean;
}): Promise<AuthSessionResponse> {
  const res = await requestJson<ApiEnvelope<AuthSessionResponse>>('/auth/login', {
    method: 'POST',
    body: JSON.stringify({
      email: payload.email,
      password: payload.password,
      firm_identifier: payload.firm_identifier || null,
      remember_me: payload.remember_me,
    }),
  });
  setCsrfToken(res.data.csrf_token);
  return res.data;
}

export async function verifyMfaTotp(code: string): Promise<AuthSessionResponse> {
  const res = await requestJson<ApiEnvelope<AuthSessionResponse>>('/auth/mfa/verify', {
    method: 'POST',
    body: JSON.stringify({ code }),
  });
  setCsrfToken(res.data.csrf_token);
  return res.data;
}

export async function recoverMfaWithCode(recoveryCode: string): Promise<AuthSessionResponse> {
  const res = await requestJson<ApiEnvelope<AuthSessionResponse>>('/auth/mfa/recover', {
    method: 'POST',
    body: JSON.stringify({ recovery_code: recoveryCode }),
  });
  setCsrfToken(res.data.csrf_token);
  return res.data;
}

export async function requestPasswordReset(email: string): Promise<string> {
  const res = await requestJson<ApiEnvelope<{ status: string; message: string }>>(
    '/auth/password/reset-request',
    {
      method: 'POST',
      body: JSON.stringify({ email }),
    }
  );
  return res.data.message;
}

export async function fetchCurrentUser(): Promise<CurrentUserResponse> {
  const res = await requestJson<ApiEnvelope<CurrentUserResponse>>('/auth/me');
  return res.data;
}

export async function fetchMemberships(): Promise<MembershipItemResponse[]> {
  const res = await requestJson<ApiEnvelope<MembershipItemResponse[]>>('/auth/memberships');
  return res.data;
}

export async function selectFirmContext(firmId: string): Promise<AuthSessionResponse> {
  const res = await requestJson<ApiEnvelope<AuthSessionResponse>>('/auth/firm-context', {
    method: 'POST',
    body: JSON.stringify({ firm_id: firmId }),
  });
  setCsrfToken(res.data.csrf_token);
  return res.data;
}

export async function logoutSession(): Promise<void> {
  await requestJson('/auth/logout', { method: 'POST' });
  setCsrfToken(null);
}

export async function fetchClients(): Promise<ApiClientRecord[]> {
  const res = await requestJson<PaginatedResponse<ApiClientRecord>>('/clients?page=1&page_size=50');
  return res.data;
}

export async function fetchPeriods(): Promise<ApiPeriodRecord[]> {
  const res = await requestJson<PaginatedResponse<ApiPeriodRecord>>('/periods?page=1&page_size=50');
  return res.data;
}

export async function fetchExceptions(): Promise<ApiExceptionRecord[]> {
  const res = await requestJson<PaginatedResponse<ApiExceptionRecord>>('/exceptions?page=1&page_size=50');
  return res.data;
}

export async function fetchReconciliationRuns(): Promise<ApiReconciliationRunRecord[]> {
  const res = await requestJson<PaginatedResponse<ApiReconciliationRunRecord>>(
    '/reconciliations/runs?page=1&page_size=50'
  );
  return res.data;
}

export async function fetchExceptionActivity(
  exceptionId: string
): Promise<ApiExceptionActivityResponse> {
  const res = await requestJson<ApiEnvelope<ApiExceptionActivityResponse>>(
    `/exceptions/${exceptionId}/activity`
  );
  return res.data;
}

export async function transitionExceptionStatus(
  exceptionId: string,
  payload: { target_status: ApiExceptionStatus; resolution_notes?: string; version: number }
): Promise<ApiExceptionRecord> {
  const res = await requestJson<ApiEnvelope<ApiExceptionRecord>>(
    `/exceptions/${exceptionId}/transition`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    }
  );
  return res.data;
}

export async function updateExceptionMetadata(
  exceptionId: string,
  payload: { classification?: ApiExceptionClassification; version: number }
): Promise<ApiExceptionRecord> {
  const res = await requestJson<ApiEnvelope<ApiExceptionRecord>>(
    `/exceptions/${exceptionId}`,
    {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }
  );
  return res.data;
}

export async function addExceptionNote(
  exceptionId: string,
  body: string
): Promise<ApiExceptionActivityResponse> {
  const res = await requestJson<ApiEnvelope<ApiExceptionActivityResponse>>(
    `/exceptions/${exceptionId}/notes`,
    {
      method: 'POST',
      body: JSON.stringify({ body }),
    }
  );
  return res.data;
}
