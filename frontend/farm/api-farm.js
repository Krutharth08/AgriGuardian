// API methods for the farm planning screens (docs/farm_planning/BACKEND_NOTES.md).
// Wraps the existing ApiClient so auth, token refresh and error text stay in one place.

const enc = encodeURIComponent;
const json = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export class FarmApi {
  constructor(client) { this.client = client; }

  req(path, options) { return this.client.request(`/api/v1${path}`, options); }

  // ---- weather (§1)
  fieldWeather(fieldId) { return this.req(`/weather/fields/${enc(fieldId)}`); }
  alerts({ active = true } = {}) { return this.req(`/weather/alerts?active=${active ? 'true' : 'false'}`); }
  dismissAlert(alertId) { return this.req(`/weather/alerts/${enc(alertId)}/dismiss`, { method: 'POST' }); }
  preferences() { return this.req('/users/me/preferences'); }
  updatePreferences(body) { return this.req('/users/me/preferences', json('PATCH', body)); }

  // ---- crop records (§2)
  farm(farmId) { return this.req(`/farms/${enc(farmId)}`); }
  field(fieldId) { return this.req(`/fields/${enc(fieldId)}`); }
  updateField(fieldId, body) { return this.req(`/fields/${enc(fieldId)}`, json('PATCH', body)); }
  crops() { return this.req('/crops'); }
  cropCycle(fieldId, cycleId) { return this.req(`/fields/${enc(fieldId)}/crop-cycles/${enc(cycleId)}`); }
  createCropCycle(fieldId, body) { return this.req(`/fields/${enc(fieldId)}/crop-cycles`, json('POST', body)); }
  updateCropCycle(fieldId, cycleId, body) { return this.req(`/fields/${enc(fieldId)}/crop-cycles/${enc(cycleId)}`, json('PATCH', body)); }

  // ---- season estimate (§3, §4)
  estimate(cycleId) { return this.req(`/crop-cycles/${enc(cycleId)}/estimate`); }
}
