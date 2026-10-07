const configuredUrl = new URLSearchParams(location.search).get('api');
const baseUrl = (configuredUrl || localStorage.getItem('agriguardian.apiBase') || 'http://127.0.0.1:8000').replace(/\/$/, '');
export const demoMode = new URLSearchParams(location.search).get('mode') !== 'live';

export class ApiClient {
  constructor(base = baseUrl) { this.base = base; }

  async request(path, options = {}) {
    let response;
    try {
      response = await fetch(`${this.base}${path}`, { ...options, headers: { Accept: 'application/json', ...options.headers } });
    } catch {
      throw new Error(`Could not reach ${this.base}. Start the FastAPI service or use Demo Mode.`);
    }
    if (!response.ok) {
      let reason = `${response.status} ${response.statusText}`;
      try {
        const body = await response.json();
        reason = typeof body.detail === 'string' ? body.detail : body.detail ? JSON.stringify(body.detail) : reason;
      } catch { /* no JSON body */ }
      throw new Error(reason);
    }
    if (response.status === 204) return null;
    return response.json();
  }

  health() { return this.request('/health'); }
  readiness() { return this.request('/api/v1/health/ready'); }
  getFarms() { return this.request('/api/v1/farms'); }
  getFarm(id) { return this.request(`/api/v1/farms/${encodeURIComponent(id)}`); }
  getFields(farmId) { return this.request(`/api/v1/farms/${encodeURIComponent(farmId)}/fields`); }
  getCropCycles(fieldId) { return this.request(`/api/v1/fields/${encodeURIComponent(fieldId)}/crop-cycles`); }
  createFarm(farm) { return this.request('/api/v1/farms', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(farm) }); }
  createField(field) { return this.request('/api/v1/fields', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(field) }); }

  async analyze({ file, fieldId, cropCycleId, notes }) {
    if (!(file instanceof File)) throw new TypeError('Analysis upload must be the original File object.');
    const body = new FormData();
    body.append('image', file, file.name);
    if (fieldId) body.append('field_id', fieldId);
    if (cropCycleId) body.append('crop_cycle_id', cropCycleId);
    if (notes) body.append('notes', notes);
    return this.request('/api/v1/analyses', { method: 'POST', body });
  }
}
