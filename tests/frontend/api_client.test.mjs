// Run with: node --test tests/frontend/api_client.test.mjs
// Exercises frontend/api.js in Node with minimal browser globals and a
// recording fetch. No network and no real Supabase project are used.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

class MemoryStorage {
  constructor() { this.map = new Map(); }
  getItem(key) { return this.map.has(key) ? this.map.get(key) : null; }
  setItem(key, value) { this.map.set(key, String(value)); }
  removeItem(key) { this.map.delete(key); }
}

const windowTarget = new EventTarget();
globalThis.window = Object.assign(windowTarget, {
  AGRIGUARDIAN_CONFIG: { apiBaseUrl: 'http://api.test', supabaseUrl: 'https://auth.test', supabaseAnonKey: 'public-test-key' },
});
globalThis.location = new URL('http://app.test/index.html');
globalThis.localStorage = new MemoryStorage();
globalThis.sessionStorage = new MemoryStorage();
globalThis.history = { replaceState() {} };

const { ApiClient, SIGNED_OUT_EVENT, summarizeReadiness } = await import('../../frontend/api.js');
const SESSION_KEY = 'agriguardian.auth.session';
let calls;

function respond(status, body, headers = {}) {
  return new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { 'content-type': 'application/json', ...headers } });
}

beforeEach(() => {
  calls = [];
  localStorage.removeItem(SESSION_KEY);
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    return globalThis.nextResponse ? globalThis.nextResponse(String(url), options) : respond(200, {});
  };
  globalThis.nextResponse = null;
});

function signIn() {
  localStorage.setItem(SESSION_KEY, JSON.stringify({ access_token: 'user-token', expires_at: Math.floor(Date.now() / 1000) + 3600 }));
}

test('analyze sends the original File object in multipart form data', async () => {
  signIn();
  globalThis.nextResponse = () => respond(202, { analysis_id: 'a', job_id: 'j', status: 'QUEUED' });
  const file = new File([new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 1, 2, 3])], 'leaf.jpg', { type: 'image/jpeg' });
  const result = await new ApiClient().analyze({ file, fieldId: 'field-1', cropCycleId: 'cycle-1', previousAnalysisId: 'prev-1', notes: 'yellowing' });

  assert.equal(result.job_id, 'j');
  const { url, options } = calls[0];
  assert.equal(url, 'http://api.test/api/v1/analyses');
  assert.equal(options.method, 'POST');
  assert.ok(options.body instanceof FormData);
  const sent = options.body.get('image');
  assert.ok(sent instanceof File);
  assert.equal(sent.name, 'leaf.jpg');
  assert.equal(sent.type, 'image/jpeg');
  assert.deepEqual(new Uint8Array(await sent.arrayBuffer()), new Uint8Array(await file.arrayBuffer()));
  assert.equal(options.body.get('field_id'), 'field-1');
  assert.equal(options.body.get('crop_cycle_id'), 'cycle-1');
  assert.equal(options.body.get('previous_analysis_id'), 'prev-1');
  assert.equal(options.body.get('notes'), 'yellowing');
  assert.equal(options.headers.Authorization, 'Bearer user-token');
  assert.equal(options.headers['Content-Type'], undefined, 'the browser must set the multipart boundary');
});

test('analyze refuses anything that is not a File (no canvas re-encode or blobs)', async () => {
  await assert.rejects(() => new ApiClient().analyze({ file: new Blob(['x'], { type: 'image/png' }) }), TypeError);
  await assert.rejects(() => new ApiClient().analyze({ file: 'data:image/png;base64,AAAA' }), TypeError);
  assert.equal(calls.length, 0);
});

test('validation errors become readable text, never raw JSON', async () => {
  signIn();
  globalThis.nextResponse = () => respond(422, { detail: [{ loc: ['body', 'name'], msg: 'String should have at most 150 characters' }], request_id: 'r1' });
  await assert.rejects(() => new ApiClient().createFarm({ name: 'x' }), error => {
    assert.match(error.message, /name: String should have at most 150 characters/);
    assert.match(error.message, /Request ID: r1/);
    assert.doesNotMatch(error.message, /[{}[\]]/);
    assert.equal(error.status, 422);
    return true;
  });
});

test('readiness 503 is summarised instead of dumped', async () => {
  const detail = { api: 'ok', database: 'unavailable', database_error: 'Database connection failed.', models: { health_gate: 'ready', condition_classifier: 'unavailable' }, device: 'cpu', status: 'not_ready' };
  globalThis.nextResponse = () => respond(503, { detail });
  await assert.rejects(() => new ApiClient().readiness(), error => {
    assert.equal(error.message.split(' (Request ID')[0], summarizeReadiness(detail));
    assert.match(error.message, /^Not ready · API ready · DB unavailable · Health Gate ready · Condition model unavailable/);
    return true;
  });
});

test('a rejected session is cleared and the UI is told to sign out', async () => {
  signIn();
  let events = 0;
  window.addEventListener(SIGNED_OUT_EVENT, () => { events += 1; }, { once: true });
  globalThis.nextResponse = () => respond(401, { detail: 'Your session is invalid or expired. Sign in again.' });
  await assert.rejects(() => new ApiClient().getFarms(), /invalid or expired/);
  assert.equal(localStorage.getItem(SESSION_KEY), null);
  assert.equal(events, 1);
});

test('archive-aware list requests and archive updates use the real routes', async () => {
  signIn();
  globalThis.nextResponse = () => respond(200, []);
  const client = new ApiClient();
  await client.getFarms();
  await client.getFarms({ includeArchived: true });
  await client.getFields('farm/1', { includeArchived: true });
  await client.updateField('field-1', { archived: true });
  assert.deepEqual(calls.map(call => `${call.options.method || 'GET'} ${call.url}`), [
    'GET http://api.test/api/v1/farms?include_archived=false',
    'GET http://api.test/api/v1/farms?include_archived=true',
    'GET http://api.test/api/v1/farms/farm%2F1/fields?include_archived=true',
    'PATCH http://api.test/api/v1/fields/field-1',
  ]);
  assert.deepEqual(JSON.parse(calls[3].options.body), { archived: true });
});
