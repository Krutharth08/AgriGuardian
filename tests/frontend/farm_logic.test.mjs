// Run with: node --test tests/frontend/
// Pure logic for the farm planning screens (frontend/farm/logic.js). No DOM and no network.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as logic from '../../frontend/farm/logic.js';
import { farmEnglish, farmHindi } from '../../frontend/farm/strings.js';
import { droneEnglish } from '../../frontend/drone/strings.js';

const english = { ...droneEnglish, ...farmEnglish };

// Shapes copied from docs/farm_planning/BACKEND_NOTES.md.
const alert = (overrides = {}) => ({
  id: 'a1', field_id: 'f1', field_name: 'North plot', farm_id: 'fa1', farm_name: 'Home farm', code: 'heavy_rain', severity: 'warning',
  forecast_date: '2026-12-05', value: 70.1, threshold: 64.5, unit: 'mm', rule: '24-h precipitation >= 64.5 mm (IMD heavy rain)',
  title: 'Heavy rain forecast', message: 'North plot: 70.1 mm', advice: 'Clear drainage channels.', source: 'open-meteo', dismissed_at: null, ...overrides,
});

const fullEstimate = () => ({
  crop_cycle_id: 'c1', field_id: 'f1', crop_name: 'Rice', season: 'Kharif 2026', status: 'ACTIVE',
  area: { value_ha: 1.2, basis: 'sown_area' }, location: { state: 'Punjab', district: 'Ludhiana' },
  yield: { available: true, low: 4200, typical: 4800, high: 5100, unit: 'kg', per_ha: { low: 3500, typical: 4000, high: 4250, unit: 'kg/ha' },
    basis: 'official_reference', level: 'state', statistic: 'min/median/max of yearly yields', years: '2019-20 to 2023-24', reference_season: 'Kharif',
    source: 'Agricultural Statistics at a Glance 2024', source_url: 'https://desagri.gov.in/x', message: null },
  past_yield: { seasons: 0, median_kg_per_ha: null, used_as_typical: false, records: [] },
  price: { available: true, basis: 'mandi', rs_per_quintal: 2300, min_rs_per_quintal: 2200, max_rs_per_quintal: 2400,
    markets: [{ market: 'Khanna', district: 'Ludhiana', state: 'Punjab', arrival_date: '2026-12-02', min_price: 2200, max_price: 2400, modal_price: 2300, variety: 'Common', commodity: 'Paddy(Common)' }],
    scope: 'district', date_from: '2026-11-30', date_to: '2026-12-02', source: 'Agmarknet via data.gov.in', source_url: 'https://www.data.gov.in/r', fetched_at: '2026-12-03T10:00:00+05:30', mandi_status: 'ok',
    msp: { rs_per_quintal: 2369, marketing_season: 'KMS 2026-27', variety: 'Common', source: 'PIB', source_url: 'https://pib.gov.in/x', note: 'MSP applies only to notified crops.' }, message: null },
  income: { available: true, currency: 'INR', basis: 'mandi_modal', gross: { low: 96600, typical: 110400, high: 117300 }, at_msp: { low: 99498, typical: 113712, high: 120819 },
    costs: { seed_cost_inr: 3000, input_costs_inr: 20000, total: 23000 }, net: { low: 73600, typical: 87400, high: 94300 }, message: null },
  risks: [{ type: 'weather_alert', code: 'heavy_rain', severity: 'warning', date: '2026-12-05', text: 'Heavy rain forecast may reduce yield.' }, { type: 'x', text: '' }, 'not an object'],
  disclaimers: ['This is an estimate, not a guarantee.', 7],
});

// Fixtures use fixed dates; days before `today` (India) are dropped, so pin today for them.
const forecastAt = (payload, today = '2026-12-01') => logic.forecastView(payload, today);

test('WMO weather codes map to an icon and a label; unknown codes are not guessed', () => {
  assert.deepEqual(logic.weatherCodeInfo(0), { icon: '☀️', key: 'wmo_clear' });
  assert.equal(logic.weatherCodeInfo(3).key, 'wmo_overcast');
  assert.equal(logic.weatherCodeInfo('61').key, 'wmo_rain_light');
  assert.equal(logic.weatherCodeInfo(65).key, 'wmo_rain_heavy');
  assert.equal(logic.weatherCodeInfo(95).key, 'wmo_thunderstorm');
  assert.equal(logic.weatherCodeInfo(96).key, 'wmo_thunderstorm_hail');
  assert.equal(logic.weatherCodeInfo(99).key, 'wmo_thunderstorm_hail');
  assert.equal(logic.weatherCodeInfo(45).icon, '🌫️');
  for (const value of [null, undefined, '', 'rain', 2.5, 4, 1000, NaN]) assert.deepEqual(logic.weatherCodeInfo(value), { icon: '❔', key: 'wmo_unknown' }, String(value));
  for (const key of logic.WMO_KEYS) assert.ok(english[key], `missing label ${key}`);
});

test('alerts are ordered by severity, then forecast day, without mutating the input', () => {
  const input = [alert({ id: 'w2', forecast_date: '2026-12-07' }), alert({ id: 's', severity: 'severe' }), alert({ id: 'w1', forecast_date: '2026-12-04' }), alert({ id: 'x', severity: 'extreme', forecast_date: '2026-12-09' }), alert({ id: 'u', severity: 'mystery' })];
  const before = input.map(item => item.id);
  assert.deepEqual(logic.sortAlerts(input).map(item => item.id), ['x', 's', 'w1', 'w2', 'u']);
  assert.deepEqual(input.map(item => item.id), before);
  assert.ok(logic.severityRank('extreme') > logic.severityRank('severe') && logic.severityRank('severe') > logic.severityRank('warning'));
  assert.equal(logic.severityRank('EXTREME'), 3);
  assert.equal(logic.severityRank('nope'), 0);
  assert.equal(logic.severityKey('severe'), 'severity_severe');
  assert.equal(logic.severityKey('nope'), null);
  assert.equal(logic.topSeverity(input), 'extreme');
  assert.equal(logic.topSeverity([]), null);
  assert.deepEqual(logic.sortAlerts(null), []);
  assert.deepEqual(logic.activeAlerts([alert({ id: 'a' }), alert({ id: 'd', dismissed_at: '2026-12-03T10:00:00+05:30' })]).map(item => item.id), ['a']);
});

test('every alert rule and severity has English text, and Hindi names the alerts', () => {
  assert.deepEqual(logic.ALERT_CODES, ['heavy_rain', 'very_heavy_rain', 'extremely_heavy_rain', 'high_wind', 'thunderstorm_hail', 'heat', 'cold_frost']);
  for (const code of logic.ALERT_CODES) {
    assert.equal(logic.alertCodeKey(code), `alert_${code}`);
    assert.ok(english[`alert_${code}`], code);
    assert.ok(farmHindi[`alert_${code}`], `Hindi ${code}`);
  }
  for (const severity of logic.SEVERITIES) assert.ok(farmHindi[`severity_${severity}`] && english[`severity_${severity}`], severity);
  assert.equal(logic.alertCodeKey('volcano'), null);
});

test('alert values keep the API unit', () => {
  assert.equal(logic.alertValueText(alert()), '70.1 mm');
  assert.equal(logic.alertValueText(alert({ value: 52, unit: 'km/h' })), '52 km/h');
  assert.equal(logic.alertValueText(alert({ value: 41.5, unit: '°C' })), '41.5 °C');
  assert.equal(logic.alertValueText(alert({ value: 96, unit: 'wmo_code' })), 'WMO 96');
  assert.equal(logic.alertValueText(alert({ value: null })), '–');
});

test('Indian number and rupee formatting', () => {
  assert.equal(logic.formatINR(125000), '₹1,25,000');
  assert.equal(logic.formatINR(0), '₹0');
  assert.equal(logic.formatINR(999), '₹999');
  assert.equal(logic.formatINR(1000), '₹1,000');
  assert.equal(logic.formatINR(100000), '₹1,00,000');
  assert.equal(logic.formatINR(12345678), '₹1,23,45,678');
  assert.equal(logic.formatINR(1234567890), '₹1,23,45,67,890');
  assert.equal(logic.formatINR(1234.5), '₹1,235', 'whole rupees');
  assert.equal(logic.formatINR(-73600), '-₹73,600', 'net may be negative');
  assert.equal(logic.formatINR(-0.2), '₹0');
  for (const value of [null, undefined, '', 'abc', NaN, Infinity]) assert.equal(logic.formatINR(value), '–', String(value));
  assert.equal(logic.formatIndianNumber(1234567.891, 2), '12,34,567.89');
  assert.equal(logic.formatIndianNumber('2500'), '2,500');
});

test('kg and quintal conversions (1 q = 100 kg) are the only derived numbers', () => {
  assert.equal(logic.kgToQuintal(2450), 24.5);
  assert.equal(logic.kgToQuintal(0), 0);
  assert.equal(logic.quintalToKg(24.5), 2450);
  assert.equal(logic.kgToQuintal(null), null);
  assert.equal(logic.kgToQuintal('x'), null);
  assert.equal(logic.formatKgWithQuintal(4800), '4,800 kg (48 q)');
  assert.equal(logic.formatKgWithQuintal(2450), '2,450 kg (24.5 q)');
  assert.equal(logic.formatKgWithQuintal(1234567), '12,34,567 kg (12,345.67 q)');
  assert.equal(logic.formatKgWithQuintal(10000), '10,000 kg (100 q)');
  assert.equal(logic.formatKgWithQuintal(null), '–');
});

test('only https URLs become links', () => {
  assert.equal(logic.safeHttpsUrl('https://data.gov.in/x?a=1'), 'https://data.gov.in/x?a=1');
  for (const url of ['javascript:alert(1)', 'http://example.org', 'data:text/html,<b>x</b>', '//evil.example', '', null, 'not a url']) assert.equal(logic.safeHttpsUrl(url), null, String(url));
});

const baseForm = { crop_name: 'Rice', growth_stage: 'tillering', season: 'Kharif 2026', status: 'ACTIVE' };

test('crop record form: valid create payload converts numbers and omits empty optionals', () => {
  const { errors, payload } = logic.validateCropRecord({ ...baseForm, variety: ' PR 126 ', sowing_date: '2026-06-20', expected_harvest_date: '2026-10-20', sown_area_ha: '1.2', seed_quantity_kg: '24', seed_source: ' Cooperative ', seed_cost_inr: '1,25,000', irrigation: 'canal', previous_crop: 'Wheat', input_costs_inr: '', actual_yield_kg: '', notes: '  ' }, { fieldAreaHa: 1.5 });
  assert.deepEqual(errors, {});
  assert.deepEqual(payload, { crop_name: 'Rice', growth_stage: 'tillering', season: 'Kharif 2026', variety: 'PR 126', sowing_date: '2026-06-20', expected_harvest_date: '2026-10-20', actual_harvest_date: null, status: 'ACTIVE', sown_area_ha: 1.2, seed_quantity_kg: 24, seed_cost_inr: 125000, irrigation: 'canal', seed_source: 'Cooperative', previous_crop: 'Wheat' });
});

test('crop record form mirrors the backend rules', () => {
  const errorsFor = (values, context) => logic.validateCropRecord({ ...baseForm, ...values }, context).errors;
  assert.equal(errorsFor({ crop_name: '' }).crop_name, 'err_required');
  assert.equal(errorsFor({ growth_stage: '' }).growth_stage, 'err_required');
  assert.equal(errorsFor({ growth_stage: '' }, { mode: 'edit' }).growth_stage, undefined);
  assert.equal(errorsFor({ season: 'x'.repeat(51) }).season, 'err_too_long');
  assert.equal(errorsFor({ sown_area_ha: '0' }).sown_area_ha, 'err_positive');
  assert.equal(errorsFor({ sown_area_ha: '1.58' }, { fieldAreaHa: 1.5 }).sown_area_ha, 'err_area_exceeds_field');
  assert.equal(errorsFor({ sown_area_ha: '1.575' }, { fieldAreaHa: 1.5 }).sown_area_ha, undefined, 'field area + 5% is allowed');
  assert.equal(errorsFor({ sown_area_ha: '50' }).sown_area_ha, undefined, 'no field area -> no upper check');
  assert.equal(errorsFor({ sown_area_ha: 'two' }).sown_area_ha, 'err_number');
  for (const name of ['seed_quantity_kg', 'seed_cost_inr', 'input_costs_inr']) {
    assert.equal(errorsFor({ [name]: '-1' })[name], 'err_not_negative', name);
    assert.equal(errorsFor({ [name]: '0' })[name], undefined, name);
  }
  assert.equal(errorsFor({ seed_source: 'x'.repeat(121) }).seed_source, 'err_too_long');
  assert.equal(errorsFor({ seed_source: 'x'.repeat(120) }).seed_source, undefined);
  assert.equal(errorsFor({ previous_crop: 'x'.repeat(101) }).previous_crop, 'err_too_long');
  assert.equal(errorsFor({ notes: 'x'.repeat(2001) }).notes, 'err_too_long');
  assert.equal(errorsFor({ notes: 'x'.repeat(2000) }).notes, undefined);
  assert.equal(errorsFor({ irrigation: 'flood' }).irrigation, 'err_choice');
  for (const value of logic.IRRIGATION_VALUES) assert.equal(errorsFor({ irrigation: value }).irrigation, undefined, value);
  assert.equal(errorsFor({ sowing_date: '2026-06-20', expected_harvest_date: '2026-06-01' }).expected_harvest_date, 'err_harvest_before_sowing');
  assert.equal(errorsFor({ sowing_date: '2026-02-30' }).sowing_date, 'err_date');
  assert.equal(errorsFor({ actual_yield_kg: '4800' }).actual_yield_kg, 'err_yield_before_harvest');
  assert.equal(errorsFor({ actual_yield_kg: '4800', status: 'HARVESTED' }).actual_yield_kg, undefined);
  assert.equal(errorsFor({ actual_yield_kg: '4800', actual_harvest_date: '2026-10-25' }).actual_yield_kg, undefined);
  assert.equal(errorsFor({ actual_yield_kg: '-5', status: 'HARVESTED' }).actual_yield_kg, 'err_not_negative');
  assert.equal(errorsFor({ status: 'DONE' }).status, 'err_required');
});

test('every validation error key has English text', () => {
  const keys = ['err_required', 'err_too_long', 'err_date', 'err_range', 'err_number', 'err_positive', 'err_not_negative', 'err_choice', 'err_harvest_before_sowing', 'err_area_exceeds_field', 'err_yield_before_harvest'];
  for (const key of keys) assert.ok(english[key], key);
  assert.match(farmEnglish.err_area_exceeds_field, /\{area\}/);
});

test('editing sends only changed values, and null clears a value', () => {
  const record = { crop_name: 'Rice', growth_stage: 'tillering', season: 'Kharif 2026', variety: null, sowing_date: '2026-06-20', expected_harvest_date: null, actual_harvest_date: null, status: 'ACTIVE', sown_area_ha: 1.2, seed_quantity_kg: 24, seed_source: 'Coop', seed_cost_inr: 3000, irrigation: 'canal', previous_crop: null, input_costs_inr: null, actual_yield_kg: null, notes: null };
  const { payload } = logic.validateCropRecord({ ...record, sown_area_ha: '1.2', seed_quantity_kg: '24', seed_cost_inr: '3000', seed_source: '', status: 'HARVESTED', actual_yield_kg: '4800' }, { mode: 'edit' });
  assert.deepEqual(logic.changedFields(payload, record), { seed_source: null, status: 'HARVESTED', actual_yield_kg: 4800 });
  assert.equal(logic.canRecordHarvest({ status: 'HARVESTED' }), true);
  assert.equal(logic.canRecordHarvest({ status: 'ACTIVE', actual_harvest_date: '2026-10-20' }), true);
  assert.equal(logic.canRecordHarvest({ status: 'ACTIVE' }), false);
  assert.equal(logic.canRecordHarvest(null), false);
});

test('forecast view: ok, no location, unavailable', () => {
  const day = date => ({ date, weather_code: 61, temp_max_c: 31.2, temp_min_c: 18, precipitation_mm: 12.4, precipitation_probability_pct: 80, wind_gust_max_kmh: 35, flags: [] });
  const ok = forecastAt({ status: 'ok', reason: null, source: 'open-meteo', source_url: 'https://open-meteo.com/', fetched_at: '2026-12-03T10:00:00+00:00', location_basis: 'boundary_centroid', alerts_enabled: true,
    days: ['2026-12-03', '2026-12-04', '2026-12-05', '2026-12-06', '2026-12-07', '2026-12-08', '2026-12-09', '2026-12-10'].map(day).concat([{ nodate: true }]), alerts: [alert(), alert({ id: 'b', severity: 'extreme' })], observations: [] });
  assert.equal(ok.state, 'ok');
  assert.equal(ok.days.length, 7);
  assert.deepEqual(ok.days[0], { date: '2026-12-03', code: 61, rain: 12.4, rainChance: 80, tmax: 31.2, tmin: 18, gust: 35, coverageHours: null, flags: [] });
  assert.equal(ok.alerts[0].id, 'b', 'most serious alert first');
  assert.equal(ok.sourceUrl, 'https://open-meteo.com/');
  const nullDay = forecastAt({ status: 'ok', days: [{ date: '2026-12-03', weather_code: null, temp_max_c: null, temp_min_c: null, precipitation_mm: null, wind_gust_max_kmh: null }] });
  assert.deepEqual(nullDay.days[0], { date: '2026-12-03', code: null, rain: null, rainChance: null, tmax: null, tmin: null, gust: null, coverageHours: null, flags: [] }, 'missing values stay missing');
  const noLocation = forecastAt({ status: 'not_configured', reason: 'no_location', days: [], alerts: [] });
  assert.equal(noLocation.state, 'no_location');
  const down = forecastAt({ status: 'unavailable', days: [], alerts: [alert()] });
  assert.equal(down.state, 'unavailable');
  assert.equal(down.alerts.length, 1, 'stored alerts are still shown when the provider is down');
  assert.equal(forecastAt({ status: 'provider_adapter_unavailable' }).state, 'unavailable');
  assert.equal(forecastAt(null).state, 'unavailable');
  assert.equal(forecastAt({ status: 'ok', days: [] }).state, 'unavailable', 'no days is not shown as a forecast');
});

test('estimate view: full estimate passes API numbers through, plus kg -> quintal', () => {
  const view = logic.estimateView(fullEstimate());
  assert.equal(view.state, 'ok');
  assert.deepEqual([view.yield.low, view.yield.typical, view.yield.high], [4200, 4800, 5100]);
  assert.deepEqual(view.yield.quintals, { low: 42, typical: 48, high: 51 });
  assert.equal(view.yield.levelKey, 'level_state');
  assert.equal(view.yield.years, '2019-20 to 2023-24');
  assert.equal(view.yield.sourceUrl, 'https://desagri.gov.in/x');
  assert.deepEqual(view.area, { ha: 1.2, basis: 'sown_area' });
  assert.equal(view.price.basis, 'mandi');
  assert.equal(view.price.price, 2300);
  assert.equal(view.price.markets[0].market, 'Khanna');
  assert.equal(view.price.msp.price, 2369);
  assert.deepEqual(view.income.gross, { low: 96600, typical: 110400, high: 117300 });
  assert.deepEqual(view.income.net, { low: 73600, typical: 87400, high: 94300 });
  assert.equal(view.income.costsTotal, 23000);
  assert.deepEqual(view.risks.map(item => item.text), ['Heavy rain forecast may reduce yield.']);
  assert.deepEqual(view.disclaimers, ['This is an estimate, not a guarantee.']);
  for (const key of logic.BASE_DISCLAIMER_KEYS) assert.ok(english[key], key);
});

test('estimate view: net only when costs were entered', () => {
  const estimate = fullEstimate();
  estimate.income.costs = null; estimate.income.net = null;
  const view = logic.estimateView(estimate);
  assert.ok(view.income.gross);
  assert.equal(view.income.net, null);
  const inconsistent = fullEstimate();
  inconsistent.income.costs = null;
  assert.equal(logic.estimateView(inconsistent).income.net, null, 'a net range without costs is not shown');
});

test('estimate view: no price data means no income, even if income numbers are sent', () => {
  const estimate = fullEstimate();
  estimate.price = { available: false, basis: null, rs_per_quintal: null, markets: [], msp: null, mandi_status: 'no_records', message: 'No price data available.' };
  estimate.income = { available: false, gross: { low: 1, typical: 2, high: 3 }, net: null, costs: null, message: 'No price data available, so no income estimate.' };
  const view = logic.estimateView(estimate);
  assert.equal(view.state, 'ok');
  assert.equal(view.price, null);
  assert.equal(view.priceMessage, 'No price data available.');
  assert.equal(view.income, null);
  assert.equal(view.incomeMessage, 'No price data available, so no income estimate.');
  const lying = fullEstimate();
  lying.price.available = false;
  assert.equal(logic.estimateView(lying).income, null, 'income is hidden whenever price is unavailable');
});

test('estimate view: MSP fallback and no-yield states', () => {
  const msp = fullEstimate();
  msp.price = { available: true, basis: 'msp', rs_per_quintal: 2369, min_rs_per_quintal: null, max_rs_per_quintal: null, markets: [], scope: null, mandi_status: 'no_api_key',
    msp: { rs_per_quintal: 2369, marketing_season: 'KMS 2026-27', source: 'PIB', source_url: 'https://pib.gov.in/x', note: 'MSP applies only to notified crops.' }, message: 'Mandi prices unavailable; showing MSP.' };
  msp.income.basis = 'msp'; msp.income.at_msp = null;
  const mspView = logic.estimateView(msp);
  assert.equal(mspView.price.basis, 'msp');
  assert.equal(mspView.price.msp.season, 'KMS 2026-27');
  assert.equal(mspView.income.atMsp, null);

  const noYield = fullEstimate();
  noYield.yield = { available: false, low: null, typical: null, high: null, unit: 'kg', message: 'No official yield reference for this crop and location.' };
  noYield.income = { available: false, gross: null, net: null, costs: null, message: null };
  const noYieldView = logic.estimateView(noYield);
  assert.equal(noYieldView.state, 'no_yield');
  assert.equal(noYieldView.yield, null);
  assert.equal(noYieldView.yieldMessage, 'No official yield reference for this crop and location.');
  assert.equal(noYieldView.income, null);
  assert.ok(noYieldView.price, 'price can still be shown without a yield');

  const past = fullEstimate();
  past.yield.basis = 'your_past_yield';
  past.past_yield = { seasons: 2, median_kg_per_ha: 4100, used_as_typical: true, records: [{ season: 'Kharif 2025', actual_yield_kg: 5000, area_ha: 1.2, kg_per_ha: 4166.7 }] };
  const pastView = logic.estimateView(past);
  assert.equal(pastView.yield.basis, 'your_past_yield');
  assert.equal(pastView.pastYield.records[0].kgPerHa, 4166.7);
});

test('estimate view: malformed payloads and unsafe links', () => {
  assert.equal(logic.estimateView(null).state, 'error');
  assert.equal(logic.estimateView('x').state, 'error');
  assert.equal(logic.estimateView({}).state, 'no_yield');
  const unsafe = fullEstimate();
  unsafe.yield.source_url = 'javascript:alert(1)';
  unsafe.price.source_url = 'http://insecure.example';
  unsafe.yield.source = '<img src=x onerror=alert(1)>';
  const view = logic.estimateView(unsafe);
  assert.equal(view.yield.sourceUrl, null);
  assert.equal(view.price.sourceUrl, null);
  assert.equal(view.yield.source, '<img src=x onerror=alert(1)>', 'text is passed through unchanged; the UI renders it as text');
  const levels = logic.YIELD_LEVELS.map(logic.yieldLevelKey);
  assert.deepEqual(levels, ['level_district', 'level_state', 'level_all_india']);
  for (const key of levels) assert.ok(english[key], key);
  assert.equal(logic.yieldLevelKey('galaxy'), null);
});

test('client upper bounds match the backend schema (absurd input only)', () => {
  const errorsFor = values => logic.validateCropRecord({ ...baseForm, status: 'HARVESTED', ...values }).errors;
  assert.equal(errorsFor({ sown_area_ha: '100000' }).sown_area_ha, undefined);
  assert.equal(errorsFor({ sown_area_ha: '100001' }).sown_area_ha, 'err_range');
  assert.equal(errorsFor({ actual_yield_kg: '1000000000' }).actual_yield_kg, undefined);
  assert.equal(errorsFor({ actual_yield_kg: '1000000001' }).actual_yield_kg, 'err_range');
  // REVIEW Q-04: NUMERIC(14,2) holds values below 10^12, so the server limit is 999,999,999,999.
  assert.equal(errorsFor({ seed_cost_inr: '999999999999' }).seed_cost_inr, undefined);
  assert.equal(errorsFor({ seed_cost_inr: '1000000000000' }).seed_cost_inr, 'err_range');
});

test('field point validation for the no-location weather state', () => {
  assert.deepEqual(logic.validateFieldPoint({ latitude: '30.7046', longitude: '76.2179' }), { errors: {}, payload: { latitude: 30.7046, longitude: 76.2179 } });
  assert.deepEqual(logic.validateFieldPoint({ latitude: '', longitude: '' }).errors, { latitude: 'err_required', longitude: 'err_required' });
  assert.deepEqual(logic.validateFieldPoint({ latitude: '91', longitude: '-181' }).errors, { latitude: 'err_latitude', longitude: 'err_longitude' });
  assert.equal(logic.validateFieldPoint({ latitude: 'north', longitude: '0' }).errors.latitude, 'err_latitude');
  assert.equal(logic.validateFieldPoint({ latitude: '30', longitude: '76' }).payload.latitude, 30);
  for (const key of ['err_latitude', 'err_longitude']) assert.ok(english[key], key);
});
