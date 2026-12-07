const config = window.AGRIGUARDIAN_CONFIG || {};
const baseUrl = (config.apiBaseUrl || new URLSearchParams(location.search).get('api') || 'http://127.0.0.1:8000').replace(/\/$/, '');
const supabaseUrl = (config.supabaseUrl || '').replace(/\/$/, '');
const supabaseAnonKey = config.supabaseAnonKey || '';
const SESSION_KEY = 'agriguardian.auth.session';

function authConfigurationError() {
  if (!supabaseUrl || !supabaseAnonKey) {
    throw new Error('Authentication is not configured. Set SUPABASE_URL and SUPABASE_ANON_KEY in the backend and frontend/config.js.');
  }
}

function saveSession(session) {
  if (session?.access_token) {
    session.expires_at ||= Math.floor(Date.now() / 1000) + Number(session.expires_in || 3600);
    localStorage.setItem(SESSION_KEY, JSON.stringify(session));
  }
  return session;
}

function storedSession() {
  try { return JSON.parse(localStorage.getItem(SESSION_KEY) || 'null'); }
  catch { localStorage.removeItem(SESSION_KEY); return null; }
}

export const SIGNED_OUT_EVENT = 'agriguardian:signed-out';

const readinessLabel = value => (value === 'ok' || value === 'ready' ? 'ready' : value || 'unknown');

/** Turn a readiness payload (200 body or 503 detail) into one readable line. */
export function summarizeReadiness(detail) {
  if (!detail || typeof detail !== 'object') return 'Readiness unknown';
  const parts = [detail.status === 'ready' ? 'Ready' : 'Not ready'];
  parts.push(`API ${readinessLabel(detail.api)}`);
  parts.push(`DB ${readinessLabel(detail.database)}`);
  parts.push(`Health Gate ${readinessLabel(detail.models?.health_gate)}`);
  parts.push(`Condition model ${readinessLabel(detail.models?.condition_classifier)}`);
  if (detail.device) parts.push(String(detail.device));
  return parts.join(' · ');
}

function isReadinessDetail(detail) {
  return detail && typeof detail === 'object' && 'models' in detail && 'status' in detail;
}

/** Convert a FastAPI `detail` value into a short user-facing message; never raw JSON. */
function describeDetail(detail) {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const messages = detail.map(item => {
      if (typeof item === 'string') return item;
      if (!item || typeof item !== 'object' || !item.msg) return '';
      const location = Array.isArray(item.loc) ? item.loc.filter(part => part !== 'body').join('.') : '';
      return location ? `${location}: ${item.msg}` : String(item.msg);
    }).filter(Boolean);
    return messages.length ? messages.join('; ') : null;
  }
  if (detail && typeof detail === 'object') {
    if (typeof detail.message === 'string') return detail.message;
    if (isReadinessDetail(detail)) return summarizeReadiness(detail);
    if (typeof detail.error === 'string') return detail.error;
    return 'The server reported an error.';
  }
  return null;
}

export class ApiClient {
  constructor(base = baseUrl) { this.base = base; this.signingOut = false; }

  async authRequest(path, body, method = 'POST') {
    authConfigurationError();
    let response;
    try {
      response = await fetch(`${supabaseUrl}/auth/v1/${path}`, {
        method,
        headers: { 'Content-Type': 'application/json', apikey: supabaseAnonKey },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });
    } catch {
      throw new Error('Could not reach the authentication provider. Check its URL and network settings.');
    }
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.msg || result.message || result.error_description || result.error || `Authentication failed (${response.status}).`);
    return result;
  }

  async signIn(email, password) {
    const result = await this.authRequest('token?grant_type=password', { email, password });
    return saveSession(result);
  }

  async signUp(email, password, name) {
    const result = await this.authRequest('signup', { email, password, data: { full_name: name } });
    return result.access_token ? saveSession(result) : result;
  }

  async signInWithGoogle() {
    authConfigurationError();
    const randomBytes = crypto.getRandomValues(new Uint8Array(48));
    const verifier = btoa(String.fromCharCode(...randomBytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
    const challenge = btoa(String.fromCharCode(...new Uint8Array(digest))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
    sessionStorage.setItem('agriguardian.auth.pkce', verifier);
    const redirectTo = `${location.origin}${location.pathname}${location.search}#overview`;
    const query = new URLSearchParams({ provider: 'google', redirect_to: redirectTo, code_challenge: challenge, code_challenge_method: 's256' });
    location.assign(`${supabaseUrl}/auth/v1/authorize?${query}`);
  }

  async sendPhoneCode(phone) {
    return this.authRequest('otp', { phone, create_user: true });
  }

  async verifyPhoneCode(phone, token) {
    const result = await this.authRequest('verify', { phone, token, type: 'sms' });
    return saveSession(result);
  }

  async signOut() {
    const session = storedSession();
    this.signingOut = true;
    try {
      if (session?.access_token) {
        try { await this.request('/api/v1/auth/logout', { method: 'POST' }); } catch { /* Local Supabase logout must still proceed if the API is unavailable. */ }
        authConfigurationError();
        await fetch(`${supabaseUrl}/auth/v1/logout`, { method: 'POST', headers: { apikey: supabaseAnonKey, Authorization: `Bearer ${session.access_token}` } });
      }
    } catch { /* Provider logout failures must not keep the local session alive. */ }
    finally { localStorage.removeItem(SESSION_KEY); this.signingOut = false; }
  }

  clearSession() { localStorage.removeItem(SESSION_KEY); }

  async consumeOAuthCallback() {
    const query = new URLSearchParams(location.search);
    if (query.has('error_description')) throw new Error(query.get('error_description'));
    const code = query.get('code');
    if (code) {
      const verifier = sessionStorage.getItem('agriguardian.auth.pkce');
      if (!verifier) throw new Error('Google sign-in expired. Please try again.');
      const result = await this.authRequest('token?grant_type=pkce', { auth_code: code, code_verifier: verifier });
      saveSession(result);
      sessionStorage.removeItem('agriguardian.auth.pkce');
      query.delete('code');
      history.replaceState(null, '', `${location.pathname}${query.size ? `?${query}` : ''}#overview`);
      return true;
    }
    const fragment = new URLSearchParams(location.hash.slice(1));
    const accessToken = fragment.get('access_token');
    if (!accessToken) return false;
    saveSession({
      access_token: accessToken,
      refresh_token: fragment.get('refresh_token'),
      token_type: fragment.get('token_type') || 'bearer',
      expires_in: Number(fragment.get('expires_in') || 3600),
    });
    history.replaceState(null, '', `${location.pathname}${location.search}#overview`);
    return true;
  }

  async refreshSession() {
    const session = storedSession();
    if (!session?.refresh_token) return null;
    try {
      const result = await this.authRequest('token?grant_type=refresh_token', { refresh_token: session.refresh_token });
      return saveSession(result);
    } catch {
      localStorage.removeItem(SESSION_KEY);
      return null;
    }
  }

  async request(path, options = {}, refreshed = false) {
    const session = storedSession();
    const headers = { Accept: 'application/json', ...options.headers };
    if (session?.access_token) headers.Authorization = `Bearer ${session.access_token}`;
    let response;
    try {
      response = await fetch(`${this.base}${path}`, { ...options, headers });
    } catch {
      throw new Error(`Could not reach ${this.base}. Check the API service and address.`);
    }
    if (response.status === 401 && !refreshed && session?.refresh_token) {
      const updated = await this.refreshSession();
      if (updated) return this.request(path, options, true);
    }
    if (response.status === 401) {
      localStorage.removeItem(SESSION_KEY);
      // The stored session is no longer accepted: tell the UI so it can reset to the login view.
      if (session?.access_token && !this.signingOut) {
        window.dispatchEvent(new CustomEvent(SIGNED_OUT_EVENT, { detail: { reason: 'expired' } }));
      }
    }
    if (!response.ok) {
      let reason = `${response.status} ${response.statusText}`.trim();
      let requestId = response.headers.get('x-request-id');
      let detail = null;
      try {
        const body = await response.json();
        detail = body.detail ?? null;
        reason = describeDetail(detail) || reason;
        requestId = body.request_id || requestId;
      } catch { /* response had no JSON body */ }
      if (requestId) reason += ` (Request ID: ${requestId})`;
      const error = new Error(reason);
      error.status = response.status;
      error.detail = detail;
      throw error;
    }
    // Drone file downloads (plan, CSV) and the plan hash header need the Response itself.
    if (options.raw) return response;
    if (response.status === 204) return null;
    return response.json();
  }

  getSession() { return storedSession(); }
  health() { return this.request('/health'); }
  readiness() { return this.request('/api/v1/health/ready'); }
  getProfile() { return this.request('/api/v1/users/me'); }
  recordSessionStart() { return this.request('/api/v1/auth/session', { method: 'POST' }); }
  updateProfile(profile) { return this.request('/api/v1/users/me', { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(profile) }); }
  getFarms({ includeArchived = false } = {}) { return this.request(`/api/v1/farms?include_archived=${includeArchived ? 'true' : 'false'}`); }
  updateFarm(id, payload) { return this.request(`/api/v1/farms/${encodeURIComponent(id)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }); }
  updateField(id, payload) { return this.request(`/api/v1/fields/${encodeURIComponent(id)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }); }
  getCrops() { return this.request('/api/v1/crops'); }
  getAnalyses() { return this.request('/api/v1/analyses'); }
  getJob(id) { return this.request(`/api/v1/jobs/${encodeURIComponent(id)}`); }
  getFarmMemory() { return this.request('/api/v1/farm-memory'); }
  getFeedback() { return this.request('/api/v1/feedback'); }
  getNotifications() { return this.request('/api/v1/notifications'); }
  markNotificationRead(id) { return this.request(`/api/v1/notifications/${encodeURIComponent(id)}/read`, { method: 'PATCH' }); }
  getActions() { return this.request('/api/v1/actions'); }
  getOutcomes() { return this.request('/api/v1/outcomes'); }
  getRecommendations() { return this.request('/api/v1/recommendations'); }
  getFieldWeather(fieldId) { return this.request(`/api/v1/weather/fields/${encodeURIComponent(fieldId)}`); }
  getFieldSatellite(fieldId) { return this.request(`/api/v1/satellite/fields/${encodeURIComponent(fieldId)}`); }
  getFieldRisk(fieldId) { return this.request(`/api/v1/risk/fields/${encodeURIComponent(fieldId)}`); }
  getAdminModels() { return this.request('/api/v1/admin/models'); }
  getAdminMonitoring() { return this.request('/api/v1/admin/monitoring'); }
  getAdminTraining() { return this.request('/api/v1/admin/training'); }
  getAdminReviews() { return this.request('/api/v1/admin/reviews'); }
  getAdminAudit() { return this.request('/api/v1/admin/audit'); }
  async feedbackImageUrl(id) {
    const response = await this.request(`/api/v1/admin/reviews/${encodeURIComponent(id)}/image`, { raw: true });
    return URL.createObjectURL(await response.blob());
  }
  reviewFeedback(id, payload) { return this.request(`/api/v1/admin/reviews/${encodeURIComponent(id)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }); }
  createAction(payload) { return this.request('/api/v1/actions', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }); }
  updateAction(id, payload) { return this.request(`/api/v1/actions/${encodeURIComponent(id)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }); }
  createOutcome(payload) { return this.request('/api/v1/outcomes', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }); }
  submitFeedback(payload) { return this.request('/api/v1/feedback', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }); }
  getFarm(id) { return this.request(`/api/v1/farms/${encodeURIComponent(id)}`); }
  getFields(farmId, { includeArchived = false } = {}) { return this.request(`/api/v1/farms/${encodeURIComponent(farmId)}/fields?include_archived=${includeArchived ? 'true' : 'false'}`); }
  getCropCycles(fieldId) { return this.request(`/api/v1/fields/${encodeURIComponent(fieldId)}/crop-cycles`); }
  createFarm(farm) { return this.request('/api/v1/farms', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(farm) }); }
  createField(field) { return this.request('/api/v1/fields', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(field) }); }
  createCropCycle(fieldId, cropCycle) { return this.request(`/api/v1/fields/${encodeURIComponent(fieldId)}/crop-cycles`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cropCycle) }); }

  async analyze({ file, fieldId, cropCycleId, previousAnalysisId, notes }) {
    if (!(file instanceof File)) throw new TypeError('Analysis upload must be the original File object.');
    const body = new FormData();
    body.append('image', file, file.name);
    if (fieldId) body.append('field_id', fieldId);
    if (cropCycleId) body.append('crop_cycle_id', cropCycleId);
    if (previousAnalysisId) body.append('previous_analysis_id', previousAnalysisId);
    if (notes) body.append('notes', notes);
    return this.request('/api/v1/analyses', { method: 'POST', body });
  }
}
