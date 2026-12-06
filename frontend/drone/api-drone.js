// API methods for the drone spraying feature (docs/drone/PRODUCT_SPEC.md §E).
// Wraps the existing ApiClient so auth, token refresh and error text stay in one place.

const enc = encodeURIComponent;
const json = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

function query(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params || {})) if (value !== undefined && value !== null && value !== '') search.set(key, String(value));
  const text = search.toString();
  return text ? `?${text}` : '';
}

function describe(detail) {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return detail.map(item => (item && item.msg ? `${Array.isArray(item.loc) ? item.loc.filter(part => part !== 'body').join('.') + ': ' : ''}${item.msg}` : '')).filter(Boolean).join('; ') || null;
  if (detail && typeof detail === 'object' && typeof detail.message === 'string') return detail.message;
  return null;
}

/** Filename from a Content-Disposition header, restricted to safe characters. */
export function attachmentName(header, fallback) {
  const match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(header || '');
  const name = match ? decodeURIComponent(match[1]).replace(/[^A-Za-z0-9._-]/g, '_') : '';
  return name || fallback;
}

export class DroneApi {
  constructor(client, { signedOutEvent = 'agriguardian:signed-out' } = {}) {
    this.client = client;
    this.signedOutEvent = signedOutEvent;
  }

  req(path, options) { return this.client.request(`/api/v1${path}`, options); }

  async raw(path) {
    const response = await this.client.request(`/api/v1${path}`, { raw: true, headers: { Accept: '*/*' } });
    return response;
  }

  /** Download an authenticated file and hand it to the browser as a download. */
  async download(path, fallbackName) {
    const response = await this.raw(path);
    const blob = await response.blob();
    const name = attachmentName(response.headers.get('content-disposition'), fallbackName);
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url; anchor.download = name; anchor.rel = 'noopener';
    document.body.append(anchor); anchor.click(); anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 0);
    return name;
  }

  // ---- video (§E.1)
  /** Multipart upload with progress (XMLHttpRequest, because fetch has no upload progress). */
  uploadVideo({ file, fieldId, cropCycleId, notes, onProgress }, retried = false) {
    if (!(file instanceof File)) return Promise.reject(new TypeError('Video upload must be the original File object.'));
    const body = new FormData();
    body.append('video', file, file.name);
    if (fieldId) body.append('field_id', fieldId);
    if (cropCycleId) body.append('crop_cycle_id', cropCycleId);
    if (notes) body.append('notes', notes);
    const token = this.client.getSession()?.access_token;
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', `${this.client.base}/api/v1/video-analyses`);
      xhr.setRequestHeader('Accept', 'application/json');
      if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
      xhr.upload.addEventListener('progress', event => { if (event.lengthComputable && onProgress) onProgress(event.loaded / event.total); });
      xhr.addEventListener('error', () => reject(new Error(`Could not reach ${this.client.base}. Check the API service and address.`)));
      xhr.addEventListener('abort', () => reject(new Error('Upload cancelled.')));
      xhr.addEventListener('load', async () => {
        let payload = null;
        try { payload = JSON.parse(xhr.responseText || 'null'); } catch { /* not JSON */ }
        if (xhr.status >= 200 && xhr.status < 300) { resolve(payload); return; }
        if (xhr.status === 401 && !retried && this.client.getSession()?.refresh_token) {
          const refreshed = await this.client.refreshSession();
          if (refreshed) { this.uploadVideo({ file, fieldId, cropCycleId, notes, onProgress }, true).then(resolve, reject); return; }
        }
        if (xhr.status === 401 && token) window.dispatchEvent(new CustomEvent(this.signedOutEvent, { detail: { reason: 'expired' } }));
        let message = describe(payload?.detail) || `${xhr.status} ${xhr.statusText}`.trim();
        if (payload?.request_id) message += ` (Request ID: ${payload.request_id})`;
        const error = new Error(message);
        error.status = xhr.status; error.detail = payload?.detail ?? null;
        reject(error);
      });
      xhr.send(body);
    });
  }
  getVideoAnalysis(id) { return this.req(`/video-analyses/${enc(id)}`); }

  // ---- treatments (§E.2)
  treatmentLookup(analysisId) { return this.req(`/treatments/lookup${query({ analysis_id: analysisId })}`); }
  treatmentProducts() { return this.req('/treatments/products?approved_for_drone=true'); }

  // ---- orders (§E.3)
  createOrder(payload) { return this.req('/orders', json('POST', payload)); }
  listOrders(params = {}) { return this.req(`/orders${query(params)}`); }
  getOrder(id) { return this.req(`/orders/${enc(id)}`); }
  cancelOrder(id, reason) { return this.req(`/orders/${enc(id)}/cancel`, json('POST', { reason })); }
  retryMatching(id, searchRadiusKm) { return this.req(`/orders/${enc(id)}/retry-matching`, json('POST', { search_radius_km: searchRadiusKm })); }
  orderTimeline(id) { return this.req(`/orders/${enc(id)}/timeline`); }
  orderFeedback(id, payload) { return this.req(`/orders/${enc(id)}/feedback`, json('POST', payload)); }
  confirmLoad(id, payload) { return this.req(`/orders/${enc(id)}/load`, json('POST', payload)); }

  // ---- store (§E.4)
  storeRegister(payload) { return this.req('/stores/register', json('POST', payload)); }
  storeMe() { return this.req('/stores/me'); }
  storeUpdate(payload) { return this.req('/stores/me', json('PATCH', payload)); }
  storeStock() { return this.req('/stores/me/stock'); }
  storeStockSave(items) { return this.req('/stores/me/stock', json('PUT', { items })); }
  storeOffers(status = 'OFFERED') { return this.req(`/stores/me/offers${query({ status })}`); }
  storeAccept(offerId) { return this.req(`/stores/me/offers/${enc(offerId)}/accept`, { method: 'POST' }); }
  storeDecline(offerId, reason) { return this.req(`/stores/me/offers/${enc(offerId)}/decline`, json('POST', reason ? { reason } : {})); }

  // ---- operator and drones (§E.5)
  operatorRegister(payload) { return this.req('/operators/register', json('POST', payload)); }
  operatorMe() { return this.req('/operators/me'); }
  operatorUpdate(payload) { return this.req('/operators/me', json('PATCH', payload)); }
  operatorDrones() { return this.req('/operators/me/drones'); }
  operatorAddDrone(payload) { return this.req('/operators/me/drones', json('POST', payload)); }
  operatorUpdateDrone(id, payload) { return this.req(`/operators/me/drones/${enc(id)}`, json('PATCH', payload)); }
  operatorOffers() { return this.req('/operators/me/offers'); }
  operatorAccept(offerId, droneId) { return this.req(`/operators/me/offers/${enc(offerId)}/accept`, json('POST', { drone_id: droneId })); }
  operatorDecline(offerId, reason) { return this.req(`/operators/me/offers/${enc(offerId)}/decline`, json('POST', reason ? { reason } : {})); }

  // ---- admin (§E.6)
  adminVerifications(kind, status) { return this.req(`/admin/drone/verifications${query({ kind, status })}`); }
  adminDecide(kind, id, payload) { return this.req(`/admin/drone/${kind}s/${enc(id)}/verification`, json('POST', payload)); }
  adminOrders(status) { return this.req(`/admin/drone/orders${query({ status })}`); }
  adminAbortMission(id, reason) { return this.req(`/admin/drone/missions/${enc(id)}/abort`, json('POST', { reason })); }
  adminExportCsv(params) { return this.download(`/admin/drone/mission-logs/export.csv${query(params)}`, 'mission-logs.csv'); }

  // ---- missions (§E.7)
  createSurveyMission(orderId, payload) { return this.req(`/orders/${enc(orderId)}/missions/survey`, json('POST', payload)); }
  createSprayMission(orderId, payload) { return this.req(`/orders/${enc(orderId)}/missions/spray`, json('POST', payload)); }
  getMission(id) { return this.req(`/missions/${enc(id)}`); }
  /** The plan as served for review plus its X-Plan-SHA256 header (null if the browser cannot read it). */
  async getPlan(id) {
    const response = await this.raw(`/missions/${enc(id)}/plan`);
    const sha = response.headers.get('x-plan-sha256');
    const plan = await response.json();
    return { plan, headerSha256: sha ? sha.trim().toLowerCase() : null };
  }
  approveMission(id, payload) { return this.req(`/missions/${enc(id)}/approve`, json('POST', payload)); }
  downloadPlan(id) { return this.download(`/missions/${enc(id)}/plan.download`, `agriguardian-${String(id).slice(0, 8)}.plan`); }
  downloadPlanMeta(id) { return this.download(`/missions/${enc(id)}/plan.meta`, `agriguardian-${String(id).slice(0, 8)}.plan.meta.json`); }
  uploadSurveyImages(id, files) {
    const body = new FormData();
    for (const file of files) body.append('images[]', file, file.name);
    return this.req(`/missions/${enc(id)}/survey-images`, { method: 'POST', body });
  }
  requestSpotMap(id) { return this.req(`/missions/${enc(id)}/spot-map`, { method: 'POST' }); }
  getSpotMap(id) { return this.req(`/spot-maps/${enc(id)}`); }
  saveSelection(id, cellIds) { return this.req(`/spot-maps/${enc(id)}/selection`, json('PUT', { cell_ids: cellIds })); }
  preflight(id, checklist) { return this.req(`/missions/${enc(id)}/preflight`, json('POST', { checklist })); }
  missionWeather(id) { return this.req(`/missions/${enc(id)}/weather`); }
  startMission(id, preflightId) { return this.req(`/missions/${enc(id)}/start`, json('POST', { preflight_id: preflightId })); }
  submitLog(id, payload, telemetry) {
    if (!telemetry) return this.req(`/missions/${enc(id)}/log`, json('POST', payload));
    const body = new FormData();
    for (const [key, value] of Object.entries(payload)) if (value !== undefined && value !== null) body.append(key, String(value));
    body.append('telemetry', telemetry, telemetry.name);
    return this.req(`/missions/${enc(id)}/log`, { method: 'POST', body });
  }
  abortMission(id, payload) { return this.req(`/missions/${enc(id)}/abort`, json('POST', payload)); }
  markReported(logId, payload) { return this.req(`/mission-logs/${enc(logId)}/mark-reported`, json('POST', payload)); }
  exportCsv(params) { return this.download(`/mission-logs/export.csv${query(params)}`, 'mission-logs.csv'); }

  // ---- push (§E.8)
  pushKey() { return this.req('/push/vapid-public-key'); }
  pushSubscribe(payload) { return this.req('/push/subscriptions', json('POST', payload)); }
  pushUnsubscribe(id) { return this.req(`/push/subscriptions/${enc(id)}`, { method: 'DELETE' }); }
}
