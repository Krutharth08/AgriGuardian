// Run with: node --test tests/frontend/
// Farm planning UI: i18n coverage, no HTML injection sinks, wiring, and rendering of the estimate panel,
// alert cards and crop record form against a minimal fake DOM (tests/frontend/farm_fake_dom.mjs).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';
import { installFakeDom, findAll, flush } from './farm_fake_dom.mjs';
import { farmEnglish, farmHindi } from '../../frontend/farm/strings.js';
import { droneEnglish } from '../../frontend/drone/strings.js';

installFakeDom('en');
const { renderEstimatePanel, unitNotesView } = await import('../../frontend/farm/estimate.js');
const { alertCard, fieldWeatherBlock } = await import('../../frontend/farm/weather.js');
const { cropRecordForm } = await import('../../frontend/farm/crop-form.js');
const { forecastView: forecastViewAt } = await import('../../frontend/farm/logic.js');
// Fixtures use fixed dates; days before today (India) are dropped, so pin today for them.
const forecastView = (payload, today = '2026-12-01') => forecastViewAt(payload, today);
const { translations } = await import('../../frontend/i18n.js');

const root = fileURLToPath(new URL('../../frontend/', import.meta.url));
const farmDir = `${root}farm/`;
const sources = Object.fromEntries(readdirSync(farmDir).filter(name => name.endsWith('.js')).map(name => [name, readFileSync(farmDir + name, 'utf8')]));
const english = { ...droneEnglish, ...farmEnglish };

test('every literal i18n key used by the farm screens has English text', () => {
  const missing = [];
  for (const [name, source] of Object.entries(sources)) for (const match of source.matchAll(/\bt\('([A-Za-z0-9_]+)'/g)) if (!(match[1] in english)) missing.push(`${name}: ${match[1]}`);
  const dynamic = [
    ...['PLANNED', 'ACTIVE', 'HARVESTED', 'CANCELLED'].map(value => `status_${value}`),
    ...['rainfed', 'canal', 'borewell', 'drip', 'sprinkler', 'other'].map(value => `irrigation_${value}`),
    'estimate_area_basis_sown_area', 'estimate_area_basis_field_area', 'estimate_scope_district', 'estimate_scope_state', 'navWeatherAlerts', 'navCropCycle',
  ];
  for (const key of dynamic) if (!(key in english)) missing.push(key);
  assert.deepEqual(missing, []);
  for (const key of Object.keys(farmHindi)) assert.ok(key in farmEnglish, `Hindi key ${key} has no English source`);
});

test('farm strings are merged into i18n with Hindi headings/buttons and English fallback', () => {
  assert.equal(translations.en.estimate_title, 'Season estimate');
  assert.equal(translations.hi.estimate_title, farmHindi.estimate_title);
  assert.equal(translations.hi.alert_heavy_rain, 'भारी बारिश');
  assert.equal(translations.hi.estimate_disclaimer_costs, farmEnglish.estimate_disclaimer_costs, 'untranslated text falls back to English');
  assert.equal(translations.kn.weather_title, farmEnglish.weather_title, 'languages without a table fall back to English');
  assert.notEqual(translations.ta.weather_title, farmEnglish.weather_title, 'overview weather heading has a Tamil draft (QA Q2)');
  assert.equal(translations.ta.estimate_title, farmEnglish.estimate_title, 'other Tamil farm text still falls back to English');
  assert.equal(translations.en.navOrders, droneEnglish.navOrders, 'drone strings preserved');
  assert.equal(translations.en.signIn, 'Sign in', 'existing strings preserved');
  for (const key of ['weather_title', 'weather_alerts_title', 'alert_dismiss', 'estimate_title', 'estimate_yield', 'estimate_price', 'estimate_income', 'estimate_risks', 'estimate_record_harvest', 'crop_record_save', 'crop_record_update', 'navWeatherAlerts']) assert.ok(farmHindi[key], `Hindi ${key}`);
});

test('no HTML injection sinks in the farm modules', () => {
  for (const [name, source] of Object.entries(sources)) assert.doesNotMatch(source, /\.innerHTML\s*=|outerHTML\s*=|insertAdjacentHTML|document\.write|\beval\(|new Function\(/, name);
});

test('index.html and app.js wire the farm screens', () => {
  const html = readFileSync(`${root}index.html`, 'utf8');
  for (const view of ['weather-alerts', 'crop-cycle']) assert.match(html, new RegExp(`data-view="${view}"`), view);
  assert.match(html, /href="\.\/farm\/farm\.css"/);
  assert.match(html, /href="#weather-alerts" data-page="weather-alerts"/);
  const app = readFileSync(`${root}app.js`, 'utf8');
  assert.match(app, /from '\.\/farm\/index\.js'/);
  for (const call of ['showFarmRoute(target, routeParams)', 'setFarmRecords(records)', 'setupFarm({ api, profile, notify })', 'decorateNotification(row, item)', 'weatherSettingsSlot()', 'weatherCardSlot(records)', 'createCropCycleForm({', 'cropCycleLink(field, cycle)']) assert.ok(app.includes(call), call);
  assert.match(readFileSync(`${root}i18n.js`, 'utf8'), /Object\.assign\(english, farmEnglish\)/);
});

test('the service worker opens the weather alerts route used by Web Push', async () => {
  const listeners = {}; const shown = [];
  const self = { registration: { scope: 'https://app.test/', showNotification: (title, options) => { shown.push({ title, options }); return Promise.resolve(); } }, clients: { claim: () => Promise.resolve() }, skipWaiting() {}, addEventListener(name, handler) { listeners[name] = handler; } };
  vm.runInNewContext(readFileSync(`${root}sw.js`, 'utf8'), { self, URL });
  let pending;
  listeners.push({ data: { json: () => ({ title: 'Weather alert', body: 'Heavy rain forecast for a field.', url: '/#weather-alerts' }) }, waitUntil: promise => { pending = promise; } });
  await pending;
  assert.equal(shown.at(-1).options.data.url, 'https://app.test/#weather-alerts');
});

// ---------------------------------------------------------------- rendering
const fullEstimate = () => ({
  yield: { available: true, low: 4200, typical: 4800, high: 5100, unit: 'kg', per_ha: { low: 3500, typical: 4000, high: 4250 }, basis: 'official_reference', level: 'state', years: '2019-20 to 2023-24', source: 'DES APY', source_url: 'https://desagri.gov.in/x' },
  area: { value_ha: 1.2, basis: 'sown_area' },
  past_yield: null,
  price: { available: true, basis: 'mandi', rs_per_quintal: 2300, min_rs_per_quintal: 2200, max_rs_per_quintal: 2400, markets: [{ market: 'Khanna', district: 'Ludhiana', state: 'Punjab', arrival_date: '2026-12-02', modal_price: 2300 }], scope: 'district', date_from: '2026-11-30', date_to: '2026-12-02', source: 'Agmarknet via data.gov.in', source_url: 'https://www.data.gov.in/r', msp: null, message: null },
  income: { available: true, basis: 'mandi_modal', gross: { low: 96600, typical: 110400, high: 117300 }, at_msp: null, costs: { total: 23000 }, net: { low: 73600, typical: 87400, high: 94300 }, message: null },
  risks: [{ type: 'weather_alert', severity: 'warning', text: 'Heavy rain forecast may reduce yield.' }],
  disclaimers: ['Server disclaimer.'],
});

async function renderPanel(payload, cycle = { id: 'c1', status: 'ACTIVE' }, onRecordHarvest) {
  const target = document.createElement('div');
  const ctx = { farm: { estimate: async () => { if (payload instanceof Error) throw payload; return payload; } } };
  await renderEstimatePanel(target, ctx, cycle, { onRecordHarvest });
  return target;
}

test('estimate panel: full estimate shows ranges in kg and quintals, Indian rupees, net, risks and disclaimers', async () => {
  const target = await renderPanel(fullEstimate());
  const text = target.textContent;
  for (const expected of ['4,200 kg (42 q)', '4,800 kg (48 q)', '5,100 kg (51 q)', '₹2,300 per quintal', 'Khanna', '₹96,600', '₹1,10,400', '₹1,17,300', '₹73,600', '₹87,400', 'Costs entered: ₹23,000', 'State statistics', '2019-20 to 2023-24', 'Heavy rain forecast may reduce yield.', 'Server disclaimer.']) assert.ok(text.includes(expected), expected);
  assert.ok(!text.includes(farmEnglish.estimate_disclaimer_guarantee), 'API disclaimers replace the built-in fallback');
  const links = findAll(target, 'a').map(node => node.attributes.href);
  assert.deepEqual(links, ['https://desagri.gov.in/x', 'https://www.data.gov.in/r']);
  assert.ok(!text.includes(farmEnglish.estimate_record_harvest), 'no harvest action before harvest');
});

test('estimate panel: no price -> "No price data available", no income figures, disclaimers still shown', async () => {
  const payload = fullEstimate();
  payload.price = { available: false, basis: null, rs_per_quintal: null, markets: [], msp: null, message: null };
  payload.income = { available: false, gross: null, net: null, costs: null, message: 'No price data available, so no income estimate.' };
  const text = (await renderPanel(payload)).textContent;
  assert.ok(text.includes('No price data available'));
  assert.ok(text.includes('No price data available, so no income estimate.'));
  assert.ok(!text.includes('₹'), 'no rupee amount is shown without a price');
  assert.ok(text.includes('Server disclaimer.'));
});

test('estimate panel: no yield data and no costs states', async () => {
  const noYield = fullEstimate();
  noYield.yield = { available: false, low: null, typical: null, high: null, message: 'No official yield reference for this crop and location.' };
  noYield.income = { available: false, gross: null, net: null, costs: null, message: null };
  const text = (await renderPanel(noYield)).textContent;
  assert.ok(text.includes('No official yield reference for this crop and location.'));
  assert.ok(!text.includes(' kg ('), 'no yield numbers');
  assert.ok(!text.includes(farmEnglish.estimate_net), 'no net row');

  const noCosts = fullEstimate();
  noCosts.income.costs = null; noCosts.income.net = null;
  const costText = (await renderPanel(noCosts)).textContent;
  assert.ok(costText.includes('₹1,10,400'));
  assert.ok(!costText.includes('₹87,400'));
  assert.ok(costText.includes(farmEnglish.estimate_net_hint));
});

test('estimate panel: built-in disclaimers when the API sends none', async () => {
  const payload = fullEstimate();
  payload.disclaimers = [];
  const text = (await renderPanel(payload)).textContent;
  for (const key of ['estimate_disclaimer_guarantee', 'estimate_disclaimer_prices', 'estimate_disclaimer_costs']) assert.ok(text.includes(farmEnglish[key]), key);
});

test('estimate panel: fallback-level message, own past yields and MSP details from the service', async () => {
  const state = fullEstimate();
  state.yield.message = 'No district reference; the state reference is used.';
  const stateText = (await renderPanel(state)).textContent;
  assert.ok(stateText.includes('No district reference; the state reference is used.'), 'message is shown even when a yield is available');

  const past = fullEstimate();
  past.yield = { available: true, low: 4800, typical: 5000, high: 5400, unit: 'kg', per_ha: { low: 4000, typical: 4166.7, high: 4500 }, official_per_ha: { low: 3500, median: 4000, high: 4250, unit: 'kg/ha' },
    basis: 'your_past_yield', level: 'district', years: '2019-20 to 2023-24', source: 'DES APY', source_url: 'https://desagri.gov.in/x', message: null };
  past.past_yield = { seasons: 2, median_kg_per_ha: 4166.7, used_as_typical: true, records: [{ season: 'Kharif 2024', actual_yield_kg: 4800, area_ha: 1.2, kg_per_ha: 4000 }, { season: 'Kharif 2025', actual_yield_kg: 5400, area_ha: 1.2, kg_per_ha: 4500 }] };
  const pastText = (await renderPanel(past)).textContent;
  for (const expected of ['your own past harvests (2 seasons)', 'Official range per hectare: 3,500 / 4,000 / 4,250 kg', 'Kharif 2024: 4,800 kg (48 q) on 1.2 ha (4,000 kg/ha)', 'District statistics']) assert.ok(pastText.includes(expected), expected);

  const own = fullEstimate();
  own.yield = { available: true, low: 4800, typical: 5000, high: 5400, unit: 'kg', per_ha: { low: 4000, typical: 4166.7, high: 4500 }, official_per_ha: null, basis: 'your_past_yield', level: null,
    statistic: 'min/median/max of your recorded seasons', years: 'Kharif 2024, Kharif 2025', source: 'Your recorded harvests on this field', source_url: null, message: 'No official yield reference for this crop and location; your own past yields are used.' };
  own.past_yield = { seasons: 2, median_kg_per_ha: 4166.7, used_as_typical: true, records: [] };
  const ownTarget = await renderPanel(own);
  const ownText = ownTarget.textContent;
  for (const expected of ['No official reference: low, typical and high are the minimum, median and maximum of your own recorded seasons (2).', 'Your past seasons on this field', 'Your recorded harvests on this field']) assert.ok(ownText.includes(expected), expected);
  assert.ok(!ownText.includes('Official range per hectare'));

  const msp = fullEstimate();
  msp.price = { available: true, basis: 'msp', rs_per_quintal: 2369, markets: [], mandi_status: 'no_api_key', source: 'PIB', source_url: 'https://pib.gov.in/x',
    msp: { rs_per_quintal: 2369, marketing_season: 'KMS 2026-27', official_crop: 'Paddy (Common)', announced_on: '2026-05-28', source: 'PIB', source_url: 'https://pib.gov.in/x', note: 'MSP applies only to notified crops.' },
    message: 'Mandi prices unavailable (no data.gov.in API key configured); showing MSP (KMS 2026-27).' };
  msp.income.at_msp = null; msp.income.basis = 'msp';
  const mspText = (await renderPanel(msp)).textContent;
  for (const expected of ['showing MSP (KMS 2026-27)', 'Minimum Support Price: ₹2,369 per quintal', 'Marketing season KMS 2026-27', 'MSP notified for: Paddy (Common)', 'Announced on 2026-05-28', 'MSP applies only to notified crops.']) assert.ok(mspText.includes(expected), expected);
});

test('estimate panel: API failure shows the reason, a retry button and the disclaimers', async () => {
  const target = await renderPanel(new Error('503 Service Unavailable'));
  assert.ok(target.textContent.includes('503 Service Unavailable'));
  assert.ok(findAll(target, 'button').some(node => node.textContent === farmEnglish.estimate_retry));
  assert.ok(target.textContent.includes(farmEnglish.estimate_disclaimer_guarantee));
});

test('estimate panel: rice shows the milled-rice to paddy conversion with its source', async () => {
  const rice = fullEstimate();
  rice.yield.product = 'paddy';
  rice.yield.official_product = 'milled rice';
  rice.yield.conversion = { from: 'milled rice', to: 'paddy', factor: 0.67, formula: 'paddy = rice / 0.67', basis: 'Government of India procurement out-turn ratio (raw rice)',
    source: 'https://cag.gov.in/uploads/report.pdf', source_title: 'CAG Report No. 31 of 2015' };
  const target = await renderPanel(rice);
  const text = target.textContent;
  for (const expected of ['published as milled rice and are shown here as paddy', 'paddy = milled rice ÷ 0.67 (67% out-turn)', 'Conversion basis: Government of India procurement out-turn ratio (raw rice)', 'CAG Report No. 31 of 2015']) assert.ok(text.includes(expected), expected);
  assert.ok(findAll(target, 'a').some(node => node.attributes.href === 'https://cag.gov.in/uploads/report.pdf'));

  const hostile = fullEstimate();
  hostile.yield.conversion = { from: 'milled rice', to: 'paddy', factor: 0.67, source: 'javascript:alert(1)', source_title: 'x' };
  const hostileTarget = await renderPanel(hostile);
  assert.ok(!findAll(hostileTarget, 'a').some(node => String(node.attributes.href).startsWith('javascript:')), 'no unsafe link');
  for (const bad of [null, { from: 'milled rice', to: 'paddy', factor: 'abc' }, { from: 'milled rice', to: 'paddy', factor: 1.5 }, { factor: 0.67 }]) {
    assert.equal(unitNotesView({ yield: { conversion: bad } }).conversion, null, JSON.stringify(bad));
  }
  assert.ok(!(await renderPanel(fullEstimate())).textContent.includes('out-turn'), 'no conversion line for other crops');
});

test('estimate panel: cotton lint yield with kapas price shows the price but no income figures', async () => {
  const cotton = fullEstimate();
  cotton.yield.product = 'lint';
  cotton.yield.official_product = 'lint';
  cotton.income = { available: false, basis: null, gross: null, at_msp: null, costs: { total: 23000 }, net: null, reason: 'unit_mismatch',
    message: 'Cotton yield statistics are for lint; the price is for kapas (seed cotton); there is no verified conversion, so no income is estimated from the official yield.' };
  const target = await renderPanel(cotton);
  const text = target.textContent;
  assert.ok(text.includes('₹2,300 per quintal'), 'price is still shown');
  assert.ok(text.includes('Cotton yield statistics are for lint; the price is for kapas'));
  assert.ok(text.includes(farmEnglish.estimate_official_lint));
  for (const absent of ['₹96,600', '₹1,10,400', '₹73,600', farmEnglish.estimate_net]) assert.ok(!text.includes(absent), absent);
  assert.equal(unitNotesView(cotton).incomeUnitMismatch, true);
});

test('estimate panel: basmati variety shows that the MSP is for Common paddy', async () => {
  const basmati = fullEstimate();
  const note = 'No MSP is notified for Basmati; the MSP shown is for Common paddy. Basmati usually sells above MSP.';
  basmati.price = { available: true, basis: 'msp', rs_per_quintal: 2441, markets: [], mandi_status: 'no_api_key', source: 'PIB', source_url: 'https://pib.gov.in/x',
    msp: { rs_per_quintal: 2441, marketing_season: 'KMS 2026-27', variety: 'Common', official_crop: 'Paddy', source: 'PIB', source_url: 'https://pib.gov.in/x', note: 'MSP note.', variety_note: note },
    message: 'Mandi prices unavailable; showing MSP (KMS 2026-27).' };
  basmati.income.at_msp = null; basmati.income.basis = 'msp';
  const text = (await renderPanel(basmati)).textContent;
  assert.ok(text.includes(note));
  assert.ok(text.includes('Minimum Support Price: ₹2,441 per quintal'));
  assert.equal(unitNotesView({ price: { msp: { variety_note: '  ' } } }).varietyNote, null);
});

test('estimate panel: "record actual harvest" appears after harvest', async () => {
  let clicked = false;
  const target = await renderPanel(fullEstimate(), { id: 'c1', status: 'HARVESTED', actual_yield_kg: 5000 }, () => { clicked = true; });
  assert.ok(target.textContent.includes('Actual harvest recorded: 5,000 kg (50 q)'));
  const action = findAll(target, 'button').find(node => node.textContent === farmEnglish.estimate_record_harvest);
  assert.ok(action);
  action.dispatch('click');
  assert.equal(clicked, true);
});

test('server text is rendered as text, never as markup or unsafe links', async () => {
  const payload = fullEstimate();
  payload.yield.source = '<img src=x onerror=alert(1)>';
  payload.yield.source_url = 'javascript:alert(1)';
  payload.risks = [{ text: '<script>alert(1)</script>' }];
  const target = await renderPanel(payload);
  assert.ok(target.textContent.includes('<img src=x onerror=alert(1)>'));
  assert.ok(target.textContent.includes('<script>alert(1)</script>'));
  assert.equal(findAll(target, 'img').length, 0);
  assert.equal(findAll(target, 'script').length, 0);
  assert.ok(findAll(target, 'a').every(node => node.attributes.href.startsWith('https://')));
  const card = alertCard({ id: 'a1', code: 'heavy_rain', severity: 'severe', forecast_date: '2026-12-05', value: 120, unit: 'mm', rule: '<b>rule</b>', advice: '<img src=x>', field_name: '<i>North</i>' }, { farm: {}, notify() {} });
  assert.ok(card.textContent.includes('<b>rule</b>') && card.textContent.includes('<img src=x>') && card.textContent.includes('<i>North</i>'));
  assert.equal(findAll(card, 'img').length + findAll(card, 'b').filter(node => node.textContent === 'rule').length, 0);
});

test('alert card highlights severity, shows rule, value and advice, and dismisses', async () => {
  const dismissed = []; const notes = [];
  const ctx = { farm: { dismissAlert: async id => { dismissed.push(id); return {}; } }, notify: text => notes.push(text) };
  const parent = document.createElement('div');
  let callback = null;
  const card = alertCard({ id: 'a9', code: 'very_heavy_rain', severity: 'severe', forecast_date: '2026-12-05', value: 120.4, unit: 'mm', rule: '24-h precipitation >= 115.6 mm (IMD very heavy rain)', advice: 'Clear drainage channels.' }, ctx, { onDismissed: alert => { callback = alert.id; } });
  parent.append(card);
  assert.match(card.className, /farm-alert-severe/);
  assert.equal(card.attributes.role, 'alert');
  for (const expected of ['Severe', 'Very heavy rain', 'Forecast: 120.4 mm', 'Rule: 24-h precipitation >= 115.6 mm (IMD very heavy rain)', 'Clear drainage channels.']) assert.ok(card.textContent.includes(expected), expected);
  findAll(card, 'button').find(node => node.textContent === 'Dismiss').dispatch('click');
  await flush();
  assert.deepEqual(dismissed, ['a9']);
  assert.equal(callback, 'a9');
  assert.equal(parent.children.length, 0, 'dismissed card is removed');
  assert.deepEqual(notes, [farmEnglish.alert_dismissed]);
});

test('field weather block: forecast days with icons, and honest empty states', async () => {
  const ctx = { farm: {}, notify() {} };
  const ok = forecastView({ status: 'ok', source: 'open-meteo', fetched_at: '2026-12-03T10:00:00+00:00', days: [{ date: '2026-12-05', weather_code: 95, temp_max_c: 31.2, temp_min_c: 18, precipitation_mm: 70.1, precipitation_probability_pct: 90, wind_gust_max_kmh: 52, flags: [{ code: 'heavy_rain', severity: 'warning', value: 70.1, unit: 'mm' }] }], alerts: [] });
  const block = fieldWeatherBlock(ctx, ok, 'Home farm · North plot');
  const text = block.textContent;
  for (const expected of ['Home farm · North plot', '⛈️', 'Thunderstorm', '70.1 mm', '90% chance', '31.2° / 18°C', '52 km/h', 'Heavy rain · 70.1 mm', farmEnglish.weather_no_alerts]) assert.ok(text.includes(expected), expected);
  assert.equal(findAll(block, 'li')[0].className, 'farm-day farm-day-warning');
  const noLocation = fieldWeatherBlock(ctx, forecastView({ status: 'not_configured', reason: 'no_location', days: [], alerts: [] }), 'X');
  assert.ok(noLocation.textContent.includes("Add a field boundary or the field's location (latitude and longitude) to get weather alerts."));
  assert.equal(noLocation.querySelector('[name="latitude"]'), null, 'no location form without a field id');
  const patched = [];
  const withForm = fieldWeatherBlock({ farm: { updateField: async (id, body) => { patched.push([id, body]); } }, notify() {} }, forecastView({ status: 'not_configured', reason: 'no_location', days: [], alerts: [] }), 'X', { fieldId: 'f1' });
  const pointForm = withForm.querySelector('form');
  pointForm.querySelector('[name="latitude"]').value = '95';
  pointForm.querySelector('[name="longitude"]').value = '76.2';
  pointForm.dispatch('submit');
  assert.equal(pointForm.querySelector('[data-error-for="latitude"]').textContent, 'Latitude must be between -90 and 90.');
  assert.deepEqual(patched, []);
  pointForm.querySelector('[name="latitude"]').value = '30.7';
  pointForm.dispatch('submit');
  assert.deepEqual(patched, [['f1', { latitude: 30.7, longitude: 76.2 }]]);
  const down = fieldWeatherBlock(ctx, forecastView({ status: 'unavailable', days: [], alerts: [] }), 'X');
  assert.ok(down.textContent.includes('Weather service unavailable right now'));
});

test('field weather block: MET Norway fallback shows provider and attribution; missing rain chance stays hidden', () => {
  const ctx = { farm: {}, notify() {} };
  const view = forecastView({ status: 'ok', provider: 'met-norway', source: 'met-norway', source_name: 'MET Norway', source_url: 'https://api.met.no/',
    attribution: 'Weather data from MET Norway (CC BY 4.0); aggregated to IST days and km/h by AgriGuardian', license_url: 'https://creativecommons.org/licenses/by/4.0/',
    fetched_at: '2026-12-06T10:00:00+00:00', days: [{ date: '2026-12-07', weather_code: 95, temp_max_c: 30, temp_min_c: 20, precipitation_mm: 94, precipitation_probability_pct: null, wind_gust_max_kmh: null, wind_speed_max_kmh: 54, flags: [] }], alerts: [] });
  assert.equal(view.sourceName, 'MET Norway');
  assert.equal(view.licenseUrl, 'https://creativecommons.org/licenses/by/4.0/');
  assert.equal(view.days[0].rainChance, null);
  const block = fieldWeatherBlock(ctx, view, 'Home farm · North plot');
  const text = block.textContent;
  assert.ok(text.includes('Forecast from MET Norway'), 'provider name is shown');
  assert.ok(text.includes('Weather data from MET Norway'), 'CC BY attribution is shown');
  assert.ok(!text.includes('% chance'), 'no made-up precipitation probability');
  const links = findAll(block, 'a').map(node => node.attributes.href);
  assert.ok(links.includes('https://api.met.no/') && links.includes('https://creativecommons.org/licenses/by/4.0/'), links.join(','));
  const evil = forecastView({ status: 'ok', source_name: 'MET Norway', attribution: 'x', license_url: 'javascript:alert(1)', days: [{ date: '2026-12-07' }] });
  assert.equal(evil.licenseUrl, null, 'only https links');
});

test('crop record form has the new fields with units, helper text and mobile-friendly numeric inputs', () => {
  const crops = [{ name: 'Rice', growth_stages: ['nursery', 'tillering'] }];
  const form = cropRecordForm({ crops, field: { id: 'f1', name: 'North plot', area_hectares: 1.5 }, heading: 'Add crop cycle', onSubmit: async () => {} });
  const names = form.elements.map(node => node.name);
  for (const name of ['crop_name', 'growth_stage', 'season', 'variety', 'sowing_date', 'expected_harvest_date', 'status', 'sown_area_ha', 'seed_quantity_kg', 'seed_source', 'seed_cost_inr', 'irrigation', 'previous_crop', 'input_costs_inr', 'notes', 'actual_harvest_date', 'actual_yield_kg']) assert.ok(names.includes(name), name);
  for (const name of ['sown_area_ha', 'seed_quantity_kg', 'seed_cost_inr', 'input_costs_inr', 'actual_yield_kg']) {
    const input = form.querySelector(`[name="${name}"]`);
    assert.equal(input.attributes.type, 'number', name);
    assert.equal(input.attributes.inputmode, 'decimal', name);
  }
  const text = form.textContent;
  for (const expected of ['Sown area (ha)', 'This field is 1.5 ha', 'Seed quantity (kg)', 'Seed cost (₹)', 'Other input costs (₹)', 'Actual yield (kg)', '1 quintal = 100 kg', 'Borewell / tubewell']) assert.ok(text.includes(expected), expected);
  assert.equal(form.querySelector('[name="irrigation"]').options.length, 7);
});

test('crop record form blocks invalid input before calling the API', async () => {
  const sent = [];
  const form = cropRecordForm({ crops: [{ name: 'Rice', growth_stages: ['tillering'] }], field: { id: 'f1', name: 'North plot', area_hectares: 1 }, onSubmit: async body => { sent.push(body); } });
  const set = (name, value) => { form.querySelector(`[name="${name}"]`).value = value; };
  set('crop_name', 'Rice'); set('growth_stage', 'tillering'); set('season', 'Kharif 2026'); set('status', 'ACTIVE'); set('sown_area_ha', '2'); set('irrigation', '');
  form.dispatch('submit'); await flush();
  assert.equal(sent.length, 0);
  assert.equal(form.querySelector('[data-error-for="sown_area_ha"]').textContent, 'The sown area cannot be more than 5% above the field area (1 ha).');
  set('sown_area_ha', '1');
  form.dispatch('submit'); await flush();
  assert.deepEqual(sent, [{ crop_name: 'Rice', growth_stage: 'tillering', season: 'Kharif 2026', variety: null, sowing_date: null, expected_harvest_date: null, actual_harvest_date: null, status: 'ACTIVE', sown_area_ha: 1 }]);
});
