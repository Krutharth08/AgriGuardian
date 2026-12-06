// Run with: node --test tests/frontend/
// Static checks on the drone UI: i18n coverage, no HTML injection sinks, wiring in index.html,
// vendored Leaflet (no CDN), the push service worker and push helpers.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';
import { droneEnglish, droneHindi } from '../../frontend/drone/strings.js';
import * as logic from '../../frontend/drone/logic.js';
import { urlBase64ToUint8Array, pushSupport, subscriptionPayload } from '../../frontend/drone/push.js';
import { tileSettings, DEFAULT_TILE_URL } from '../../frontend/drone/missions-map.js';

const root = fileURLToPath(new URL('../../frontend/', import.meta.url));
const droneDir = `${root}drone/`;
const sources = Object.fromEntries(readdirSync(droneDir).filter(name => name.endsWith('.js')).map(name => [name, readFileSync(droneDir + name, 'utf8')]));

test('every literal i18n key used by the drone screens has English text', () => {
  const missing = [];
  for (const [name, source] of Object.entries(sources)) {
    for (const match of source.matchAll(/\bt\('([A-Za-z0-9_]+)'/g)) if (!(match[1] in droneEnglish)) missing.push(`${name}: ${match[1]}`);
  }
  const logicKeys = [...sources['logic.js'].matchAll(/'((?:err|video_err|video_warn|approve_err|start_err|mode)_[a-z_]+)'/g)].map(match => match[1]);
  for (const key of logicKeys) if (!(key in droneEnglish)) missing.push(`logic.js: ${key}`);
  for (const key of ['order_no_store_help', 'order_no_operator_help', 'order_err_boundary', 'order_err_open', 'order_err_not_drone', 'log_submit_aborted', 'err_spot_map_required']) if (!(key in droneEnglish)) missing.push(key);
  assert.deepEqual(missing, []);
});

test('dynamic i18n key families are complete', () => {
  const families = {
    order_status_: logic.ORDER_STATUSES, mission_status_: logic.MISSION_STATUSES, mission_type_: ['survey', 'spray'], efficacy_: logic.EFFICACY_VALUES,
    feedback_rating_: ['1', '2', '3', '4', '5'], admin_decision_: logic.ADMIN_DECISIONS, admin_kind_: ['store', 'operator', 'drone'], admin_document_checked_: ['store', 'operator', 'drone'],
    verification_: ['PENDING', 'VERIFIED', 'REJECTED', 'SUSPENDED'], spot_status_: ['queued', 'running', 'ok', 'abstained', 'model_unavailable', 'failed'],
    source_help_: ['full_field', 'operator_manual', 'aerial_model'], treatment_state_: ['analysis_abstained', 'analysis_not_completed', 'crop_unknown', 'healthy'],
    role_: ['farmer', 'store', 'operator', 'admin', 'system'], check_: logic.CHECKLIST_ITEMS.map(item => item.key),
    verification_help_: ['pending_store', 'verified_store', 'rejected_store', 'pending_operator', 'verified_operator', 'rejected_operator', 'suspended'],
  };
  const missing = [];
  for (const [prefix, values] of Object.entries(families)) for (const value of values) if (!(`${prefix}${value}` in droneEnglish)) missing.push(`${prefix}${value}`);
  assert.deepEqual(missing, []);
  for (const key of Object.keys(droneHindi)) assert.ok(key in droneEnglish, `Hindi key ${key} has no English source`);
});

test('drone strings are merged into the existing i18n translations with English fallback', async () => {
  const { translations } = await import('../../frontend/i18n.js');
  assert.equal(translations.en.navOrders, droneEnglish.navOrders);
  assert.equal(translations.hi.navOrders, droneHindi.navOrders);
  assert.equal(translations.ta.navOrders, droneEnglish.navOrders, 'other languages fall back to English');
  assert.equal(translations.hi.mode_full_field, 'Full-field spray (no spot map used)', 'spec texts stay verbatim');
  assert.equal(translations.en.signIn, 'Sign in', 'existing strings are preserved');
});

test('no HTML injection sinks in the drone modules', () => {
  for (const [name, source] of Object.entries(sources)) {
    assert.doesNotMatch(source, /\.innerHTML\s*=|outerHTML\s*=|insertAdjacentHTML|document\.write|\beval\(|new Function\(/, name);
  }
  // Leaflet tooltips are given DOM nodes, never server strings.
  assert.match(sources['missions-map.js'], /bindTooltip\(textTooltip\(/);
});

test('index.html wires the drone views, nav entries, local Leaflet and styles', () => {
  const html = readFileSync(`${root}index.html`, 'utf8');
  for (const view of ['video', 'orders', 'treatment', 'store', 'operator', 'partner', 'admin-drone']) assert.match(html, new RegExp(`data-view="${view}"`), view);
  for (const nav of ['video', 'orders', 'store', 'operator', 'partner', 'admin-drone']) assert.match(html, new RegExp(`data-drone-nav="${nav}"[^>]*hidden`), nav);
  assert.match(html, /<script src="\.\/vendor\/leaflet\/leaflet\.js[^"]*" defer><\/script>/);
  assert.match(html, /href="\.\/vendor\/leaflet\/leaflet\.css"/);
  assert.match(html, /href="\.\/drone\/drone\.css"/);
  assert.doesNotMatch(html, /unpkg|jsdelivr|cdnjs|leafletjs\.com/i, 'Leaflet is not loaded from a CDN');
  assert.ok(html.indexOf('leaflet.js') < html.indexOf('app.js'), 'Leaflet loads before the app module');
});

test('Leaflet 1.9.x is vendored with its BSD-2 licence', () => {
  const dir = `${root}vendor/leaflet/`;
  for (const file of ['leaflet.js', 'leaflet.css', 'LICENSE', 'images/marker-icon.png', 'images/marker-shadow.png', 'images/layers.png']) assert.ok(existsSync(dir + file), file);
  assert.match(readFileSync(`${dir}LICENSE`, 'utf8'), /BSD 2-Clause License/);
  assert.match(readFileSync(`${dir}leaflet.js`, 'utf8').slice(0, 200), /Leaflet 1\.9\.\d/);
});

test('map tiles default to OSM with attribution and are configurable', () => {
  const defaults = tileSettings({});
  assert.equal(defaults.url, 'https://tile.openstreetmap.org/{z}/{x}/{y}.png');
  assert.equal(DEFAULT_TILE_URL, defaults.url);
  assert.match(defaults.attribution, /© <a href="https:\/\/www\.openstreetmap\.org\/copyright"[^>]*>OpenStreetMap contributors<\/a>/);
  assert.equal(defaults.maxZoom, 19);
  assert.equal(tileSettings({ tileUrl: 'https://tiles.example.org/{z}/{x}/{y}.png' }).url, 'https://tiles.example.org/{z}/{x}/{y}.png');
  const config = readFileSync(`${root}config.js`, 'utf8');
  assert.match(config, /tileUrl: 'https:\/\/tile\.openstreetmap\.org\/\{z\}\/\{x\}\/\{y\}\.png'/);
  assert.match(config, /OpenStreetMap contributors/);
});

test('push helpers decode VAPID keys and build the subscription body', () => {
  const bytes = urlBase64ToUint8Array('BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFgDzkrxZJjSgSnfckjBJuBkr3qBUYIHBQFLXYp5Nksh8U');
  assert.equal(bytes.length, 65);
  assert.equal(bytes[0], 4);
  assert.throws(() => urlBase64ToUint8Array('not a key!'), TypeError);
  assert.deepEqual(subscriptionPayload({ endpoint: 'https://fcm.googleapis.com/x', keys: { p256dh: 'p', auth: 'a' }, expirationTime: null }), { endpoint: 'https://fcm.googleapis.com/x', keys: { p256dh: 'p', auth: 'a' } });
  assert.throws(() => subscriptionPayload({ endpoint: 'x', keys: {} }), TypeError);
  assert.equal(pushSupport({}), 'unsupported');
  const browser = { navigator: { serviceWorker: {} }, PushManager: function PushManager() {}, Notification: { permission: 'default' }, isSecureContext: true };
  assert.equal(pushSupport(browser), 'supported');
  assert.equal(pushSupport({ ...browser, Notification: { permission: 'denied' } }), 'denied');
  assert.equal(pushSupport({ ...browser, isSecureContext: false }), 'unsupported');
});

test('service worker shows push notifications, opens only in-app routes and caches nothing', async () => {
  const source = readFileSync(`${root}sw.js`, 'utf8');
  assert.doesNotMatch(source, /addEventListener\('fetch'|caches\./, 'no fetch handler and no Cache API');
  const listeners = {};
  const shown = [];
  const self = {
    registration: { scope: 'https://app.test/', showNotification: (title, options) => { shown.push({ title, options }); return Promise.resolve(); } },
    clients: { claim: () => Promise.resolve(), matchAll: () => Promise.resolve([]), openWindow: url => { shown.push({ opened: url }); return Promise.resolve(); } },
    skipWaiting() {},
    addEventListener(name, handler) { listeners[name] = handler; },
  };
  vm.runInNewContext(source, { self, URL });
  const push = async data => {
    let pending;
    listeners.push({ data: { json: () => data }, waitUntil: promise => { pending = promise; } });
    await pending;
    return shown.at(-1);
  };
  const ok = await push({ title: 'Order update', body: 'A store accepted your order.', url: '/#orders/1b2c' });
  assert.equal(ok.title, 'Order update');
  assert.equal(ok.options.data.url, 'https://app.test/#orders/1b2c');
  const evil = await push({ title: 'x', body: 'y', url: 'https://evil.example/' });
  assert.equal(evil.options.data.url, 'https://app.test/');
  const script = await push({ url: 'javascript:alert(1)' });
  assert.equal(script.options.data.url, 'https://app.test/');
  assert.equal(script.title, 'AgriGuardian');
  let pending;
  listeners.notificationclick({ notification: { close() {}, data: { url: 'https://app.test/#orders/1b2c' } }, waitUntil: promise => { pending = promise; } });
  await pending;
  assert.deepEqual(shown.at(-1), { opened: 'https://app.test/#orders/1b2c' });
});

test('the admin order page offers the in-flight abort with a required reason (QA-02)', () => {
  const source = sources['admin-drone.js'];
  assert.match(source, /extras: abortPanel/);
  assert.match(source, /ctx\.drone\.adminAbortMission\(mission\.id, values\.reason\.trim\(\)\)/);
  assert.match(source, /validateReason\(values\)/);
  assert.match(source, /window\.confirm\(t\('admin_abort_confirm'\)\)/);
});
