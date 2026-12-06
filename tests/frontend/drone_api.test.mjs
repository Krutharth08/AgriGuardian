// Run with: node --test tests/frontend/
// DroneApi request shapes against the §E contract, with a recording fetch (no network).
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

class MemoryStorage {
  constructor() { this.map = new Map(); }
  getItem(key) { return this.map.has(key) ? this.map.get(key) : null; }
  setItem(key, value) { this.map.set(key, String(value)); }
  removeItem(key) { this.map.delete(key); }
}

if (!globalThis.window) {
  globalThis.window = Object.assign(new EventTarget(), { AGRIGUARDIAN_CONFIG: { apiBaseUrl: 'http://api.test', supabaseUrl: 'https://auth.test', supabaseAnonKey: 'public-test-key' } });
  globalThis.location = new URL('http://app.test/index.html');
  globalThis.localStorage = new MemoryStorage();
  globalThis.sessionStorage = new MemoryStorage();
  globalThis.history = { replaceState() {} };
}

const { ApiClient } = await import('../../frontend/api.js');
const { DroneApi, attachmentName } = await import('../../frontend/drone/api-drone.js');
const { buildApproveRequest } = await import('../../frontend/drone/logic.js');
const SESSION_KEY = 'agriguardian.auth.session';
const SHA = 'c'.repeat(64);
let calls;

const respond = (status, body, headers = {}) => new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { 'content-type': 'application/json', ...headers } });

beforeEach(() => {
  calls = [];
  localStorage.setItem(SESSION_KEY, JSON.stringify({ access_token: 'user-token', expires_at: Math.floor(Date.now() / 1000) + 3600 }));
  globalThis.nextResponse = null;
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    return globalThis.nextResponse ? globalThis.nextResponse(String(url), options) : respond(200, {});
  };
});

const drone = () => new DroneApi(new ApiClient('http://api.test'));
const line = call => `${call.options.method || 'GET'} ${call.url.replace('http://api.test', '')}`;
const body = call => JSON.parse(call.options.body);

test('order endpoints match §E.3', async () => {
  const api = drone();
  await api.createOrder({ analysis_id: 'a1', product_key: 'rice.x', ack_ai_observation: true, ack_label_dose: true, search_radius_km: 25 });
  await api.listOrders();
  await api.getOrder('o/1');
  await api.cancelOrder('o1', 'changed my mind');
  await api.retryMatching('o1', 60);
  await api.orderTimeline('o1');
  await api.orderFeedback('o1', { rating: 5, efficacy: 'improved' });
  await api.confirmLoad('o1', { drone_id: 'd1', batch_number: 'B', quantity_value: 1, quantity_unit: 'L', expiry_date: '2027-01-01' });
  assert.deepEqual(calls.map(line), [
    'POST /api/v1/orders', 'GET /api/v1/orders', 'GET /api/v1/orders/o%2F1', 'POST /api/v1/orders/o1/cancel', 'POST /api/v1/orders/o1/retry-matching',
    'GET /api/v1/orders/o1/timeline', 'POST /api/v1/orders/o1/feedback', 'POST /api/v1/orders/o1/load',
  ]);
  assert.deepEqual(body(calls[0]), { analysis_id: 'a1', product_key: 'rice.x', ack_ai_observation: true, ack_label_dose: true, search_radius_km: 25 });
  assert.deepEqual(body(calls[3]), { reason: 'changed my mind' });
  assert.deepEqual(body(calls[4]), { search_radius_km: 60 });
  assert.equal(calls[0].options.headers.Authorization, 'Bearer user-token');
});

test('treatment, store, operator and admin endpoints match §E.2–E.6', async () => {
  const api = drone();
  await api.treatmentLookup('an 1');
  await api.treatmentProducts();
  await api.storeOffers('OFFERED');
  await api.storeAccept('of1');
  await api.storeDecline('of1', 'out of stock');
  await api.storeStockSave([{ product_key: 'k', in_stock: true }]);
  await api.operatorAccept('of2', 'd9');
  await api.operatorAddDrone({ uin: 'U' });
  await api.adminVerifications('drone', 'PENDING');
  await api.adminDecide('operator', 'p1', { decision: 'APPROVE', note: 'RPC copy seen', document_checked: true });
  await api.adminOrders('IN_FLIGHT');
  await api.adminAbortMission('m 1', 'operator suspended');
  assert.deepEqual(calls.map(line), [
    'GET /api/v1/treatments/lookup?analysis_id=an+1', 'GET /api/v1/treatments/products?approved_for_drone=true', 'GET /api/v1/stores/me/offers?status=OFFERED',
    'POST /api/v1/stores/me/offers/of1/accept', 'POST /api/v1/stores/me/offers/of1/decline', 'PUT /api/v1/stores/me/stock', 'POST /api/v1/operators/me/offers/of2/accept',
    'POST /api/v1/operators/me/drones', 'GET /api/v1/admin/drone/verifications?kind=drone&status=PENDING', 'POST /api/v1/admin/drone/operators/p1/verification', 'GET /api/v1/admin/drone/orders?status=IN_FLIGHT',
    'POST /api/v1/admin/drone/missions/m%201/abort',
  ]);
  assert.deepEqual(body(calls[11]), { reason: 'operator suspended' });
  assert.deepEqual(body(calls[4]), { reason: 'out of stock' });
  assert.deepEqual(body(calls[5]), { items: [{ product_key: 'k', in_stock: true }] });
  assert.deepEqual(body(calls[6]), { drone_id: 'd9' });
});

test('approval sends the reviewed plan hash read from X-Plan-SHA256', async () => {
  const api = drone();
  globalThis.nextResponse = url => (url.endsWith('/plan') ? respond(200, { fileType: 'Plan', mission: { items: [] } }, { 'X-Plan-SHA256': SHA.toUpperCase() }) : respond(200, { id: 'm1', status: 'APPROVED' }));
  const reviewed = await api.getPlan('m1');
  assert.equal(reviewed.headerSha256, SHA);
  assert.equal(reviewed.plan.fileType, 'Plan');
  const payload = buildApproveRequest({ id: 'm1', status: 'DRAFT', plan_sha256: SHA }, { missionId: 'm1', headerSha256: reviewed.headerSha256, confirmed: true });
  await api.approveMission('m1', payload);
  assert.equal(line(calls[1]), 'POST /api/v1/missions/m1/approve');
  assert.deepEqual(body(calls[1]), { plan_sha256: SHA, confirm_reviewed: true });
});

test('mission endpoints match §E.7', async () => {
  const api = drone();
  await api.createSurveyMission('o1', { altitude_m: 30 });
  await api.createSprayMission('o1', { source: 'full_field' });
  await api.preflight('m1', { ppe_worn: true });
  await api.startMission('m1', 'p1');
  await api.missionWeather('m1');
  await api.saveSelection('s1', ['r1c1']);
  await api.requestSpotMap('m1');
  await api.submitLog('m1', { outcome: 'completed', is_simulation: true });
  await api.abortMission('m1', { is_simulation: true });
  await api.markReported('l1', { reported_on: '2026-12-02' });
  assert.deepEqual(calls.map(line), [
    'POST /api/v1/orders/o1/missions/survey', 'POST /api/v1/orders/o1/missions/spray', 'POST /api/v1/missions/m1/preflight', 'POST /api/v1/missions/m1/start', 'GET /api/v1/missions/m1/weather',
    'PUT /api/v1/spot-maps/s1/selection', 'POST /api/v1/missions/m1/spot-map', 'POST /api/v1/missions/m1/log', 'POST /api/v1/missions/m1/abort', 'POST /api/v1/mission-logs/l1/mark-reported',
  ]);
  assert.deepEqual(body(calls[2]), { checklist: { ppe_worn: true } });
  assert.deepEqual(body(calls[3]), { preflight_id: 'p1' });
  assert.deepEqual(body(calls[5]), { cell_ids: ['r1c1'] });
});

test('survey images and telemetry are sent as multipart form data', async () => {
  const api = drone();
  const image = new File([new Uint8Array([0xff, 0xd8, 0xff])], 'img1.jpg', { type: 'image/jpeg' });
  await api.uploadSurveyImages('m1', [image]);
  assert.ok(calls[0].options.body instanceof FormData);
  assert.equal(calls[0].options.body.getAll('images[]').length, 1);
  assert.equal(calls[0].options.headers['Content-Type'], undefined);
  const telemetry = new File([new Uint8Array([1])], 'log.ulg');
  await api.submitLog('m1', { outcome: 'completed', is_simulation: false, notes: null }, telemetry);
  const form = calls[1].options.body;
  assert.ok(form instanceof FormData);
  assert.equal(form.get('outcome'), 'completed');
  assert.equal(form.get('is_simulation'), 'false');
  assert.equal(form.get('notes'), null, 'null fields are not sent');
  assert.equal(form.get('telemetry').name, 'log.ulg');
});

test('errors from new endpoints keep their machine code for the UI', async () => {
  globalThis.nextResponse = () => respond(409, { detail: { code: 'offer_expired', message: 'This offer has expired.' }, request_id: 'r9' });
  await assert.rejects(() => drone().storeAccept('of1'), error => {
    assert.equal(error.status, 409);
    assert.equal(error.detail.code, 'offer_expired');
    assert.match(error.message, /This offer has expired\. \(Request ID: r9\)/);
    return true;
  });
});

test('raw requests return the Response so files and headers can be read', async () => {
  globalThis.nextResponse = () => new Response('a,b\n', { status: 200, headers: { 'content-type': 'text/csv', 'content-disposition': 'attachment; filename="mission-logs.csv"' } });
  const response = await new ApiClient('http://api.test').request('/api/v1/mission-logs/export.csv', { raw: true });
  assert.ok(response instanceof Response);
  assert.equal(await response.text(), 'a,b\n');
  assert.equal(attachmentName(response.headers.get('content-disposition'), 'x.csv'), 'mission-logs.csv');
  assert.equal(attachmentName('attachment; filename="../../etc/passwd"', 'x.csv'), '.._.._etc_passwd');
  assert.equal(attachmentName(null, 'agriguardian-1234abcd.plan'), 'agriguardian-1234abcd.plan');
});
