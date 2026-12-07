// Pure, DOM-free logic for the farm planning screens (docs/farm_planning/SPEC.md §5):
// weather card, crop record form and season estimate panel.
// Imported by the UI modules and by tests/frontend/farm_logic.test.mjs.
// Functions return i18n keys (see ./strings.js), never translated text. The only numbers this module
// derives are unit conversions (kg <-> quintal) and display formatting; every other number comes from the API.

// ------------------------------------------------------------------ weather codes (WMO 4677 subset used by Open-Meteo)
const WMO = [
  [[0], '☀️', 'wmo_clear'],
  [[1], '🌤️', 'wmo_mainly_clear'],
  [[2], '⛅', 'wmo_partly_cloudy'],
  [[3], '☁️', 'wmo_overcast'],
  [[45, 48], '🌫️', 'wmo_fog'],
  [[51, 53, 55], '🌦️', 'wmo_drizzle'],
  [[56, 57], '🌧️', 'wmo_freezing_drizzle'],
  [[61], '🌦️', 'wmo_rain_light'],
  [[63], '🌧️', 'wmo_rain'],
  [[65], '🌧️', 'wmo_rain_heavy'],
  [[66, 67], '🌧️', 'wmo_freezing_rain'],
  [[71, 73, 75, 77], '❄️', 'wmo_snow'],
  [[80, 81], '🌦️', 'wmo_showers'],
  [[82], '🌧️', 'wmo_showers_violent'],
  [[85, 86], '🌨️', 'wmo_snow_showers'],
  [[95], '⛈️', 'wmo_thunderstorm'],
  [[96, 99], '⛈️', 'wmo_thunderstorm_hail'],
];
const WMO_MAP = new Map(WMO.flatMap(([codes, icon, key]) => codes.map(code => [code, { icon, key }])));
export const WMO_KEYS = [...new Set(WMO.map(item => item[2])), 'wmo_unknown'];

/** Icon and i18n label key for a WMO weather code; unknown or missing codes are never guessed. */
export function weatherCodeInfo(code) {
  const number = typeof code === 'string' && code.trim() !== '' ? Number(code) : code;
  if (typeof number !== 'number' || !Number.isInteger(number)) return { icon: '❔', key: 'wmo_unknown' };
  return WMO_MAP.get(number) || { icon: '❔', key: 'wmo_unknown' };
}

// ------------------------------------------------------------------ alerts
export const ALERT_CODES = ['heavy_rain', 'very_heavy_rain', 'extremely_heavy_rain', 'high_wind', 'thunderstorm_hail', 'heat', 'cold_frost'];
export const SEVERITIES = ['extreme', 'severe', 'warning'];
const SEVERITY_RANK = { extreme: 3, severe: 2, warning: 1 };

/** Higher is more serious; unknown severities rank lowest (0) but are still shown. */
export function severityRank(severity) {
  return SEVERITY_RANK[String(severity || '').toLowerCase()] || 0;
}

/** i18n key for a severity, or null for a value this client does not know. */
export function severityKey(severity) {
  const value = String(severity || '').toLowerCase();
  return SEVERITY_RANK[value] ? `severity_${value}` : null;
}

/** i18n key for an alert rule code, or null for an unknown code (the UI then shows the code itself). */
export function alertCodeKey(code) {
  return ALERT_CODES.includes(code) ? `alert_${code}` : null;
}

/** Most serious first; same severity -> earliest forecast day first. Does not mutate the input. */
export function sortAlerts(alerts) {
  if (!Array.isArray(alerts)) return [];
  return alerts.filter(item => item && typeof item === 'object').map((item, index) => ({ item, index })).sort((a, b) => {
    const bySeverity = severityRank(b.item.severity) - severityRank(a.item.severity);
    if (bySeverity) return bySeverity;
    const dayA = String(a.item.forecast_date || ''); const dayB = String(b.item.forecast_date || '');
    if (dayA !== dayB) return dayA < dayB ? -1 : 1;
    return a.index - b.index;
  }).map(entry => entry.item);
}

/** The highest severity among alerts, or null. */
export function topSeverity(alerts) {
  const sorted = sortAlerts(alerts);
  return sorted.length && severityRank(sorted[0].severity) ? String(sorted[0].severity).toLowerCase() : null;
}

/** Alerts that are still active (not dismissed). */
export function activeAlerts(alerts) {
  return sortAlerts((alerts || []).filter(item => item && !item.dismissed_at && item.active !== false));
}

function finiteOrNull(value) {
  if (value === null || value === undefined || value === '') return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

/**
 * Normalise GET /weather/fields/{id} (BACKEND_NOTES §1) into a view model.
 * state: 'ok' | 'no_location' | 'unavailable'
 */
/** Today's date in India (YYYY-MM-DD). Forecast days are IST calendar days, whatever the device clock zone. */
export function istToday(now = new Date()) {
  const ist = new Date(now.getTime() + (330 + now.getTimezoneOffset()) * 60000);
  return `${ist.getFullYear()}-${String(ist.getMonth() + 1).padStart(2, '0')}-${String(ist.getDate()).padStart(2, '0')}`;
}

export function forecastView(payload, today = istToday()) {
  if (!payload || typeof payload !== 'object') return { state: 'unavailable', days: [], alerts: [], message: null, alertsEnabled: null };
  const status = String(payload.status || '').toLowerCase();
  const alerts = activeAlerts(payload.alerts);
  const alertsEnabled = typeof payload.alerts_enabled === 'boolean' ? payload.alerts_enabled : null;
  const base = { alerts, alertsEnabled, message: typeof payload.message === 'string' ? payload.message : null, source: payload.source || null, sourceName: typeof payload.source_name === 'string' ? payload.source_name : null, sourceUrl: safeHttpsUrl(payload.source_url), attribution: typeof payload.attribution === 'string' ? payload.attribution : null, licenseUrl: safeHttpsUrl(payload.license_url), fetchedAt: payload.fetched_at || null, locationBasis: payload.location_basis || null };
  if (payload.reason === 'no_location') return { ...base, state: 'no_location', days: [] };
  const days = (Array.isArray(payload.days) ? payload.days : []).filter(day => day && typeof day === 'object' && typeof day.date === 'string' && day.date.slice(0, 10) >= today).slice(0, 7).map(day => ({
    date: day.date,
    code: finiteOrNull(day.weather_code),
    rain: finiteOrNull(day.precipitation_mm),
    rainChance: finiteOrNull(day.precipitation_probability_pct),
    tmax: finiteOrNull(day.temp_max_c),
    tmin: finiteOrNull(day.temp_min_c),
    gust: finiteOrNull(day.wind_gust_max_kmh),
    coverageHours: finiteOrNull(day.coverage_hours),
    flags: sortAlerts(Array.isArray(day.flags) ? day.flags : []),
  }));
  if (status !== 'ok' || !days.length) return { ...base, state: 'unavailable', days: [] };
  return { ...base, state: 'ok', days };
}

/** Forecast value with its unit as given by the API, e.g. "70.1 mm", "52 km/h", "41.5 °C", "WMO 96". */
export function alertValueText(alert) {
  if (!alert) return '–';
  const value = formatMeasure(alert.value);
  if (value === '–') return '–';
  if (alert.unit === 'wmo_code') return `WMO ${value}`;
  return alert.unit ? `${value} ${alert.unit}` : value;
}

/** "12.5" style value or the em dash for missing data. */
export function formatMeasure(value, decimals = 1) {
  const number = finiteOrNull(value);
  if (number === null) return '–';
  return number.toFixed(decimals).replace(/\.0+$/, '').replace(/(\.\d*?)0+$/, '$1');
}

/** Validate a field point for the "no location" weather state. Returns { errors, payload }. */
export function validateFieldPoint(values) {
  const errors = {};
  const lat = parseNumberInput(values?.latitude);
  const lon = parseNumberInput(values?.longitude);
  if (lat === null) errors.latitude = 'err_required';
  else if (!Number.isFinite(lat) || lat < -90 || lat > 90) errors.latitude = 'err_latitude';
  if (lon === null) errors.longitude = 'err_required';
  else if (!Number.isFinite(lon) || lon < -180 || lon > 180) errors.longitude = 'err_longitude';
  return { errors, payload: Object.keys(errors).length ? null : { latitude: lat, longitude: lon } };
}

// ------------------------------------------------------------------ numbers and units
/** Indian digit grouping (12,34,56,789). Integers unless decimals > 0. Returns '–' for non-numbers. */
export function formatIndianNumber(value, decimals = 0) {
  const number = finiteOrNull(value);
  if (number === null) return '–';
  const negative = number < 0;
  const fixed = Math.abs(number).toFixed(decimals);
  const [whole, fraction] = fixed.split('.');
  let grouped = whole;
  if (whole.length > 3) {
    const last3 = whole.slice(-3);
    const rest = whole.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ',');
    grouped = `${rest},${last3}`;
  }
  const text = fraction ? `${grouped}.${fraction}` : grouped;
  return negative && Number(fixed) !== 0 ? `-${text}` : text;
}

/** Rupees in Indian style, e.g. ₹1,25,000 (whole rupees). */
export function formatINR(value) {
  const number = finiteOrNull(value);
  if (number === null) return '–';
  const text = formatIndianNumber(number, 0);
  return text.startsWith('-') ? `-₹${text.slice(1)}` : `₹${text}`;
}

/** 1 quintal = 100 kg. */
export function kgToQuintal(kg) {
  const number = finiteOrNull(kg);
  return number === null ? null : number / 100;
}

export function quintalToKg(quintal) {
  const number = finiteOrNull(quintal);
  return number === null ? null : number * 100;
}

/** "2,450 kg (24.5 q)" style text for a yield value. */
export function formatKgWithQuintal(kg) {
  const number = finiteOrNull(kg);
  if (number === null) return '–';
  return `${formatIndianNumber(number, 0)} kg (${formatIndianNumber(kgToQuintal(number), 2).replace(/\.?0+$/, '')} q)`;
}

/** Only https URLs may become links; anything else is shown as text. */
export function safeHttpsUrl(url) {
  try { const parsed = new URL(String(url)); return parsed.protocol === 'https:' ? parsed.href : null; } catch { return null; }
}

// ------------------------------------------------------------------ crop record form (§2)
export const IRRIGATION_VALUES = ['rainfed', 'canal', 'borewell', 'drip', 'sprinkler', 'other'];
export const CYCLE_STATUSES = ['PLANNED', 'ACTIVE', 'HARVESTED', 'CANCELLED'];
export const CROP_RECORD_LIMITS = {
  season: 50, variety: 150, seed_source: 120, previous_crop: 100, notes: 2000,
  area_tolerance: 1.05,
  // Same upper bounds as backend/app/schemas/crop_cycle.py (they only stop absurd input, not agronomic limits).
  max_kg: 1_000_000_000, max_inr: 999_999_999_999, max_area_ha: 100000,
};
export const NUMERIC_RECORD_FIELDS = ['sown_area_ha', 'seed_quantity_kg', 'seed_cost_inr', 'input_costs_inr', 'actual_yield_kg'];
export const TEXT_RECORD_FIELDS = ['seed_source', 'previous_crop', 'notes'];

const text = value => (typeof value === 'string' ? value.trim() : value === null || value === undefined ? '' : String(value));
const DATE = /^\d{4}-\d{2}-\d{2}$/;
function validDate(value) {
  if (!DATE.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

/** Parse a numeric input: '' -> null, invalid -> NaN. Accepts "1,25,000" style grouping. */
export function parseNumberInput(value) {
  const raw = text(value).replace(/,/g, '');
  if (raw === '') return null;
  if (!/^-?\d*\.?\d+$/.test(raw)) return NaN;
  return Number(raw);
}

/**
 * Validate the crop cycle create/edit form and build the request body.
 * context: { fieldAreaHa, mode: 'create'|'edit' }.
 * Returns { errors: {name: i18nKey}, payload }. Mirrors backend rules in SPEC §2; the server stays authoritative.
 */
export function validateCropRecord(values, { fieldAreaHa = null, mode = 'create' } = {}) {
  const errors = {};
  const payload = {};
  const crop = text(values.crop_name);
  if (!crop) errors.crop_name = 'err_required'; else payload.crop_name = crop;
  const stage = text(values.growth_stage);
  if (mode === 'create' && !stage) errors.growth_stage = 'err_required';
  if (stage) payload.growth_stage = stage;
  const season = text(values.season);
  if (!season) errors.season = 'err_required';
  else if (season.length > CROP_RECORD_LIMITS.season) errors.season = 'err_too_long';
  else payload.season = season;
  const variety = text(values.variety);
  if (variety.length > CROP_RECORD_LIMITS.variety) errors.variety = 'err_too_long';
  payload.variety = variety || null;
  for (const name of ['sowing_date', 'expected_harvest_date', 'actual_harvest_date']) {
    const value = text(values[name]);
    if (value && !validDate(value)) errors[name] = 'err_date';
    payload[name] = value || null;
  }
  if (payload.sowing_date && !errors.sowing_date) {
    for (const name of ['expected_harvest_date', 'actual_harvest_date']) if (payload[name] && !errors[name] && payload[name] < payload.sowing_date) errors[name] = 'err_harvest_before_sowing';
  }
  const status = text(values.status) || 'ACTIVE';
  if (!CYCLE_STATUSES.includes(status)) errors.status = 'err_required'; else payload.status = status;

  for (const name of NUMERIC_RECORD_FIELDS) {
    const number = parseNumberInput(values[name]);
    payload[name] = number;
    if (number === null) continue;
    if (!Number.isFinite(number)) { errors[name] = 'err_number'; continue; }
    if (name === 'sown_area_ha') {
      if (number <= 0) errors[name] = 'err_positive';
      else if (number > CROP_RECORD_LIMITS.max_area_ha) errors[name] = 'err_range';
      else if (finiteOrNull(fieldAreaHa) !== null && fieldAreaHa > 0 && number > Number(fieldAreaHa) * CROP_RECORD_LIMITS.area_tolerance + 1e-9) errors[name] = 'err_area_exceeds_field';
    } else if (number < 0) errors[name] = 'err_not_negative';
    else if (name.endsWith('_inr') && number > CROP_RECORD_LIMITS.max_inr) errors[name] = 'err_range';
    else if (name.endsWith('_kg') && number > CROP_RECORD_LIMITS.max_kg) errors[name] = 'err_range';
  }
  if (payload.actual_yield_kg !== null && !errors.actual_yield_kg && payload.status !== 'HARVESTED' && !payload.actual_harvest_date) errors.actual_yield_kg = 'err_yield_before_harvest';

  const irrigation = text(values.irrigation);
  if (irrigation && !IRRIGATION_VALUES.includes(irrigation)) errors.irrigation = 'err_choice';
  payload.irrigation = irrigation || null;
  for (const name of TEXT_RECORD_FIELDS) {
    const value = text(values[name]);
    if (value.length > CROP_RECORD_LIMITS[name]) errors[name] = 'err_too_long';
    payload[name] = value || null;
  }
  if (mode === 'create') {
    // Optional values left empty are simply omitted on create.
    for (const name of [...NUMERIC_RECORD_FIELDS, ...TEXT_RECORD_FIELDS, 'irrigation']) if (payload[name] === null) delete payload[name];
  }
  return { errors, payload };
}

/** For PATCH: only send values that changed compared with the stored record (null clears a value). */
export function changedFields(payload, record) {
  const changes = {};
  for (const [name, value] of Object.entries(payload)) {
    const current = record ? record[name] : undefined;
    const same = (value === null && (current === null || current === undefined)) || (typeof value === 'number' && current !== null && current !== undefined && Number(current) === value) || value === current;
    if (!same) changes[name] = value;
  }
  return changes;
}

/** Whether to offer "record actual harvest" on the estimate panel. */
export function canRecordHarvest(cycle) {
  if (!cycle) return false;
  return String(cycle.status || '').toUpperCase() === 'HARVESTED' || Boolean(cycle.actual_harvest_date);
}

// ------------------------------------------------------------------ season estimate (§3, §4)
export const YIELD_LEVELS = ['district', 'state', 'all_india'];

/** i18n key for the yield reference level, or null when unknown. */
export function yieldLevelKey(level) {
  return YIELD_LEVELS.includes(level) ? `level_${level}` : null;
}

function rangeTriple(source) {
  if (!source || typeof source !== 'object') return null;
  const low = finiteOrNull(source.low); const typical = finiteOrNull(source.typical); const high = finiteOrNull(source.high);
  if (low === null && typical === null && high === null) return null;
  return { low, typical, high };
}

const list = value => (Array.isArray(value) ? value : []);
const obj = value => (value && typeof value === 'object' && !Array.isArray(value) ? value : null);

/**
 * Normalise GET /crop-cycles/{id}/estimate (BACKEND_NOTES §3) into what the panel shows.
 * No arithmetic beyond kg -> quintal. Income and net are shown only when the API provides them.
 * state: 'ok' (yield range available) | 'no_yield' | 'error' (payload missing or malformed).
 */
export function estimateView(estimate) {
  const empty = { state: 'error', yield: null, yieldMessage: null, pastYield: null, area: null, price: null, priceMessage: null, income: null, risks: [], disclaimers: [] };
  if (!obj(estimate)) return empty;
  const y = obj(estimate.yield);
  const range = y && y.available === true ? rangeTriple(y) : null;
  const yieldView = range ? {
    ...range,
    quintals: { low: kgToQuintal(range.low), typical: kgToQuintal(range.typical), high: kgToQuintal(range.high) },
    perHa: rangeTriple(y.per_ha),
    officialPerHa: obj(y.official_per_ha) ? rangeTriple({ low: y.official_per_ha.low, typical: y.official_per_ha.median, high: y.official_per_ha.high }) : null,
    basis: y.basis === 'your_past_yield' ? 'your_past_yield' : 'official_reference',
    levelKey: yieldLevelKey(y.level),
    level: y.level || null,
    statistic: y.statistic || null,
    years: y.years === null || y.years === undefined ? '' : Array.isArray(y.years) ? y.years.join(', ') : String(y.years),
    referenceSeason: y.reference_season || null,
    source: y.source || null,
    sourceUrl: safeHttpsUrl(y.source_url),
  } : null;

  const past = obj(estimate.past_yield);
  const pastYield = past && finiteOrNull(past.seasons) ? {
    seasons: finiteOrNull(past.seasons),
    medianKgPerHa: finiteOrNull(past.median_kg_per_ha),
    usedAsTypical: past.used_as_typical === true,
    records: list(past.records).filter(obj).map(item => ({ season: item.season || null, actualKg: finiteOrNull(item.actual_yield_kg), areaHa: finiteOrNull(item.area_ha), kgPerHa: finiteOrNull(item.kg_per_ha) })),
  } : null;

  const area = obj(estimate.area) && finiteOrNull(estimate.area.value_ha) !== null ? { ha: finiteOrNull(estimate.area.value_ha), basis: estimate.area.basis === 'sown_area' ? 'sown_area' : 'field_area' } : null;

  const p = obj(estimate.price);
  const mspRaw = p ? obj(p.msp) : null;
  const msp = mspRaw && finiteOrNull(mspRaw.rs_per_quintal) !== null ? {
    price: finiteOrNull(mspRaw.rs_per_quintal), season: mspRaw.marketing_season || null, variety: mspRaw.variety || null,
    officialCrop: mspRaw.official_crop || null, announcedOn: mspRaw.announced_on || null,
    source: mspRaw.source || null, sourceUrl: safeHttpsUrl(mspRaw.source_url), note: mspRaw.note || null,
  } : null;
  let priceView = null;
  if (p && p.available === true && finiteOrNull(p.rs_per_quintal) !== null && (p.basis === 'mandi' || p.basis === 'msp')) {
    priceView = {
      basis: p.basis,
      price: finiteOrNull(p.rs_per_quintal),
      min: finiteOrNull(p.min_rs_per_quintal), max: finiteOrNull(p.max_rs_per_quintal),
      markets: list(p.markets).filter(obj).map(item => ({
        market: item.market || null, district: item.district || null, state: item.state || null, date: item.arrival_date || null,
        modal: finiteOrNull(item.modal_price), min: finiteOrNull(item.min_price), max: finiteOrNull(item.max_price), variety: item.variety || null, commodity: item.commodity || null,
      })),
      scope: p.scope || null, dateFrom: p.date_from || null, dateTo: p.date_to || null,
      source: p.source || null, sourceUrl: safeHttpsUrl(p.source_url), fetchedAt: p.fetched_at || null, mandiStatus: p.mandi_status || null,
      msp,
    };
  }
  const priceMessage = p && typeof p.message === 'string' ? p.message : null;

  const inc = obj(estimate.income);
  let income = null;
  if (priceView && yieldView && inc && inc.available === true && rangeTriple(inc.gross)) {
    const costs = obj(inc.costs);
    income = {
      basis: inc.basis || null,
      gross: rangeTriple(inc.gross),
      atMsp: rangeTriple(inc.at_msp),
      costsTotal: costs ? finiteOrNull(costs.total) : null,
      net: costs ? rangeTriple(inc.net) : null,
      message: typeof inc.message === 'string' ? inc.message : null,
    };
  }

  return {
    state: yieldView ? 'ok' : 'no_yield',
    yield: yieldView,
    yieldMessage: y && typeof y.message === 'string' ? y.message : null,
    pastYield,
    area,
    price: priceView,
    priceMessage,
    incomeMessage: inc && typeof inc.message === 'string' ? inc.message : null,
    income,
    risks: list(estimate.risks).filter(item => obj(item) && typeof item.text === 'string' && item.text.trim()).map(item => ({ text: item.text, type: item.type || null, severity: item.severity || null, code: item.code || null, date: item.date || null })),
    disclaimers: list(estimate.disclaimers).filter(item => typeof item === 'string' && item.trim()),
  };
}

/** Disclaimers shown when the API sends none (or the request failed), so the panel always carries them (SPEC §4). */
export const BASE_DISCLAIMER_KEYS = ['estimate_disclaimer_guarantee', 'estimate_disclaimer_prices', 'estimate_disclaimer_costs'];
