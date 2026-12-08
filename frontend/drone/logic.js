// Pure, DOM-free logic for the drone spraying screens (docs/drone/PRODUCT_SPEC.md).
// Imported by the UI modules and by tests/frontend/drone_logic.test.mjs.
// Functions here return i18n keys (see ./strings.js), never translated text.

export const KVK_MESSAGE = 'No verified recommendation — contact your local KVK/agriculture officer.';
export const OPERATOR_DOSE_SENTENCE = 'Final dose is set by the licensed operator according to the label and SOP.';

// ---------------------------------------------------------------- orders (§C.2)
export const ORDER_FLOW = ['AWAITING_STORE', 'AWAITING_OPERATOR', 'OPERATOR_ASSIGNED', 'SPRAY_PLAN_APPROVED', 'CHEMICAL_LOADED', 'IN_FLIGHT', 'FLIGHT_COMPLETED', 'CLOSED'];
export const ORDER_STATUSES = [...ORDER_FLOW, 'NO_STORE_AVAILABLE', 'NO_OPERATOR_AVAILABLE', 'CANCELLED'];
export const TERMINAL_STATUSES = new Set(['CLOSED', 'CANCELLED']);
export const CANCELLABLE_STATUSES = new Set(['AWAITING_STORE', 'AWAITING_OPERATOR', 'NO_STORE_AVAILABLE', 'NO_OPERATOR_AVAILABLE', 'OPERATOR_ASSIGNED', 'SPRAY_PLAN_APPROVED', 'CHEMICAL_LOADED']);
const BLOCKED_AT = { NO_STORE_AVAILABLE: 'AWAITING_STORE', NO_OPERATOR_AVAILABLE: 'AWAITING_OPERATOR' };

/** i18n key for an order status, or null for a status this client does not know. */
export function orderStatusKey(status) {
  return ORDER_STATUSES.includes(status) ? `order_status_${status}` : null;
}

/** Visual tone for a status badge. */
export function orderStatusTone(status) {
  if (status === 'CANCELLED' || status === 'NO_STORE_AVAILABLE' || status === 'NO_OPERATOR_AVAILABLE') return 'bad';
  if (status === 'FLIGHT_COMPLETED' || status === 'CLOSED') return 'ok';
  if (status === 'IN_FLIGHT') return 'live';
  if (ORDER_FLOW.includes(status)) return 'info';
  return 'muted';
}

/** The status the order was in when it was cancelled, taken from the timeline (newest or oldest first). */
export function cancelledFrom(timeline) {
  if (!Array.isArray(timeline)) return null;
  const entry = timeline.find(item => item && item.to_status === 'CANCELLED');
  return entry ? entry.from_status || null : null;
}

/**
 * Progress steps for the status timeline. Each step is done, current, todo, blocked (no store/operator found)
 * or cancelled (where the order stopped).
 */
export function orderSteps(status, previousStatus = null) {
  let reference = status;
  let mode = 'current';
  if (BLOCKED_AT[status]) { reference = BLOCKED_AT[status]; mode = 'blocked'; }
  if (status === 'CANCELLED') { reference = BLOCKED_AT[previousStatus] || previousStatus; mode = 'cancelled'; }
  const index = ORDER_FLOW.indexOf(reference);
  return ORDER_FLOW.map((step, i) => {
    let state = 'todo';
    if (index >= 0 && i < index) state = 'done';
    else if (index >= 0 && i === index) state = mode === 'current' && step === 'CLOSED' ? 'done' : mode;
    return { status: step, state };
  });
}

/**
 * Which order actions to offer in a viewing context ('farmer' | 'store' | 'operator' | 'admin').
 * When the server sends allowed_actions (cancel, retry_matching, feedback, load, generate_survey, generate_spray)
 * that list decides; the §C.2 status rules are only a fallback for a response without it. The server stays authoritative.
 */
export function orderActions(order, context) {
  const status = order?.status;
  const operatorWork = ['OPERATOR_ASSIGNED', 'SPRAY_PLAN_APPROVED', 'CHEMICAL_LOADED'];
  const fallback = {
    cancel: CANCELLABLE_STATUSES.has(status),
    retry_matching: Boolean(BLOCKED_AT[status]),
    feedback: status === 'FLIGHT_COMPLETED',
    load: status === 'SPRAY_PLAN_APPROVED' && !order?.chemical_load,
    generate_survey: operatorWork.includes(status) || status === 'IN_FLIGHT' || status === 'FLIGHT_COMPLETED',
    generate_spray: operatorWork.includes(status),
  };
  const allowed = Array.isArray(order?.allowed_actions) ? order.allowed_actions : null;
  const can = name => (allowed ? allowed.includes(name) : fallback[name]);
  return {
    cancel: (context === 'farmer' || context === 'admin') && status !== 'IN_FLIGHT' && can('cancel'),
    retry: context === 'farmer' && can('retry_matching'),
    feedback: context === 'farmer' && can('feedback'),
    load: context === 'store' && !order?.chemical_load && can('load'),
    survey: context === 'operator' && can('generate_survey'),
    spray: context === 'operator' && can('generate_spray'),
  };
}

/**
 * The view an order should open in. GET /orders returns the union of the caller's own orders and the orders
 * they serve; each OrderView carries viewer_roles. preferred wins when the caller has that role on the order.
 */
export function orderContext(order, preferred = null) {
  const roles = Array.isArray(order?.viewer_roles) ? order.viewer_roles : null;
  if (!roles) return preferred || 'farmer';
  if (preferred && roles.includes(preferred)) return preferred;
  for (const role of ['farmer', 'operator', 'store', 'admin']) if (roles.includes(role)) return role;
  return preferred || 'farmer';
}

export function orderHref(order, context) {
  const id = encodeURIComponent(order.id);
  return { farmer: `#orders/${id}`, store: `#store/order/${id}`, operator: `#operator/order/${id}`, admin: `#admin-drone/order/${id}` }[context] || `#orders/${id}`;
}

/** No store/operator profile yet: the API answers 404 or 403 role_required. */
export function isNoProfileError(error) {
  const code = error?.detail && typeof error.detail === 'object' ? error.detail.code : null;
  return error?.status === 404 || (error?.status === 403 && code === 'role_required');
}

// ---------------------------------------------------------------- treatment (§E.2)
export const TREATMENT_STATES = ['verified', 'sourced_unverified', 'no_verified_recommendation', 'analysis_abstained', 'analysis_not_completed', 'crop_unknown', 'healthy'];

export function safeHttpsUrl(value) {
  if (typeof value !== 'string') return null;
  try {
    const url = new URL(value);
    return url.protocol === 'https:' ? url.href : null;
  } catch { return null; }
}

function formatNumber(value) {
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(4)));
}

/** Label dose as a range exactly as the KB states it, or null when the entry has no usable numbers. */
export function doseRangeText(labelDose) {
  if (!labelDose || typeof labelDose !== 'object') return null;
  const { min, max, unit } = labelDose;
  if (typeof min !== 'number' || typeof max !== 'number' || !Number.isFinite(min) || !Number.isFinite(max) || !unit) return null;
  let text = min === max ? `${formatNumber(min)} ${unit}` : `${formatNumber(min)}–${formatNumber(max)} ${unit}`;
  if (typeof labelDose.water_volume_l_per_ha === 'number') text += ` · water ${formatNumber(labelDose.water_volume_l_per_ha)} L/ha`;
  return text;
}

// ---------------------------------------------------------------- dose helpers for farmers (QA Q5)
// Display aids only: the KB keeps the source's unit and the label range above stays the reference.
export const ACRES_PER_HECTARE = 2.471;
export const KNAPSACK_LITRES = 15;
const PER_HECTARE = { 'g/ha': ['g', 1], 'ml/ha': ['ml', 1], 'kg/ha': ['g', 1000], 'L/ha': ['ml', 1000] };
const PER_ACRE = { 'g/acre': ['g', 1], 'ml/acre': ['ml', 1], 'kg/acre': ['g', 1000] };
const PER_LITRE = { 'g/L': ['g', 1], 'ml/L': ['ml', 1], 'g/10L': ['g', 0.1], 'ml/10L': ['ml', 0.1] };

/** Rounded for a farmer measuring by hand: 2 significant digits below 10, whole units up to 100, then steps of 5. */
export function roundForField(value) {
  if (!Number.isFinite(value) || value <= 0) return null;
  if (value < 10) return Number(value.toPrecision(2));
  if (value < 100) return Math.round(value);
  return Math.round(value / 5) * 5;
}

/** "405 g", "1.2 kg", "750 ml", "2.5 L" from an amount in g or ml. */
function amountText(amount, base) {
  const big = amount >= 1000;
  const value = roundForField(big ? amount / 1000 : amount);
  return value == null ? null : { value, unit: big ? (base === 'g' ? 'kg' : 'L') : base };
}

function rangeText(min, max, base) {
  const low = amountText(min, base);
  const high = amountText(max, base);
  if (!low || !high) return null;
  if (low.unit === high.unit) return low.value === high.value ? `${low.value} ${low.unit}` : `${low.value}–${high.value} ${low.unit}`;
  return `${low.value} ${low.unit} – ${high.value} ${high.unit}`;
}

function usableDose(labelDose) {
  if (!labelDose || typeof labelDose !== 'object') return null;
  const { min, max, unit } = labelDose;
  if (typeof min !== 'number' || typeof max !== 'number' || !Number.isFinite(min) || !Number.isFinite(max) || min <= 0 || max < min || !unit) return null;
  return { min, max, unit };
}

/** Per-acre amount for a per-hectare label dose (1 ha = 2.471 acres), e.g. "≈ 80–100 ml per acre"; null otherwise. */
export function perAcreDoseText(labelDose) {
  const dose = usableDose(labelDose);
  const perHa = dose && PER_HECTARE[dose.unit];
  if (!perHa) return null;
  const [base, factor] = perHa;
  const text = rangeText((dose.min * factor) / ACRES_PER_HECTARE, (dose.max * factor) / ACRES_PER_HECTARE, base);
  return text ? `≈ ${text} per acre` : null;
}

/** Amount for one 15-litre knapsack tank. Only when the KB entry states the spray water volume per hectare
 * (label_dose.water_volume_l_per_ha); never assumes a water volume. Percent doses are not converted. */
export function perTankDoseText(labelDose) {
  const dose = usableDose(labelDose);
  const water = labelDose?.water_volume_l_per_ha;
  if (!dose || typeof water !== 'number' || !Number.isFinite(water) || water <= 0) return null;
  let base; let min; let max;
  if (PER_LITRE[dose.unit]) {
    const [unitBase, perLitre] = PER_LITRE[dose.unit];
    [base, min, max] = [unitBase, dose.min * perLitre * KNAPSACK_LITRES, dose.max * perLitre * KNAPSACK_LITRES];
  } else if (PER_HECTARE[dose.unit] || PER_ACRE[dose.unit]) {
    const [unitBase, factor] = PER_HECTARE[dose.unit] || PER_ACRE[dose.unit];
    const perHectare = PER_ACRE[dose.unit] ? ACRES_PER_HECTARE : 1;
    const toTank = (value) => (value * factor * perHectare * KNAPSACK_LITRES) / water;
    [base, min, max] = [unitBase, toTank(dose.min), toTank(dose.max)];
  } else return null;
  const text = rangeText(min, max, base);
  return text ? `≈ ${text} per ${KNAPSACK_LITRES}-litre tank` : null;
}

/** Registration rows to show: only the values the KB has. `missing` is true when both are absent. */
export function registrationRows(entry) {
  const present = value => typeof value === 'string' && value.trim() !== '';
  const tradeName = present(entry?.trade_name) ? entry.trade_name.trim() : null;
  const cibrc = present(entry?.cib_rc_registration_no) ? entry.cib_rc_registration_no.trim() : null;
  return { tradeName, cibrc, missing: !tradeName && !cibrc };
}

/** A non-chemical measure is shown only when the KB gives steps and at least one https source. */
export function hasSourcedSteps(entry) {
  const steps = Array.isArray(entry?.steps) ? entry.steps.filter(step => typeof step === 'string' && step.trim()) : [];
  const sources = Array.isArray(entry?.sources) ? entry.sources.filter(source => typeof source?.url === 'string' && source.url.startsWith('https://')) : [];
  return steps.length > 0 && sources.length > 0;
}

export const UNVERIFIED_MESSAGE = 'Sourced from ICAR / state agricultural university guidance, but not yet checked by an agronomist. Confirm the product, dose and timing with your local KVK or agriculture officer before use.';

/** An entry counts as verified only when the API says so (older responses without review_status were verified-only). */
export function isVerifiedEntry(item) {
  return !item || item.review_status === undefined || item.review_status === 'verified';
}

/** Normalise a treatment lookup response for rendering. */
export function treatmentView(lookup) {
  if (!lookup || typeof lookup !== 'object') return { state: 'unknown', message: KVK_MESSAGE, chemical: [], nonChemical: [], orderable: [] };
  const state = TREATMENT_STATES.includes(lookup.status) ? lookup.status : 'unknown';
  if (state !== 'verified' && state !== 'sourced_unverified') return { state, message: KVK_MESSAGE, chemical: [], nonChemical: [], orderable: [] };
  const chemical = Array.isArray(lookup.chemical) ? lookup.chemical : [];
  const nonChemical = Array.isArray(lookup.non_chemical) ? lookup.non_chemical.filter(hasSourcedSteps) : [];
  // Only agronomist-verified, drone-approved products with a usable label dose can ever be ordered.
  const orderable = lookup.crop_unknown ? [] : chemical.filter(item => item && isVerifiedEntry(item) && item.approved_for_drone === true && doseRangeText(item.label_dose));
  const empty = !chemical.length && !nonChemical.length;
  if (empty) return { state: 'no_verified_recommendation', message: KVK_MESSAGE, chemical, nonChemical, orderable };
  const unverified = state === 'sourced_unverified';
  return { state, message: unverified || lookup.crop_unknown ? (lookup.message || UNVERIFIED_MESSAGE) : null, chemical, nonChemical, orderable, unverified, cropUnknown: Boolean(lookup.crop_unknown) };
}

// ---------------------------------------------------------------- video (§E.1, §I.4, §F.3)
export const VIDEO_LIMITS = Object.freeze({ maxBytes: 50 * 1024 * 1024, minSeconds: 2, maxSeconds: 30, types: ['video/mp4', 'video/quicktime', 'video/webm'], extensions: ['mp4', 'mov', 'webm'] });

/** Client-side pre-check of a chosen video file. Returns an error key or null. The server stays authoritative. */
export function validateVideoFile(file, maxBytes = VIDEO_LIMITS.maxBytes) {
  if (!file) return 'video_err_missing';
  const extension = String(file.name || '').split('.').pop().toLowerCase();
  const typeOk = file.type ? VIDEO_LIMITS.types.includes(file.type) : VIDEO_LIMITS.extensions.includes(extension);
  if (!typeOk) return 'video_err_type';
  if (!(file.size > 0)) return 'video_err_empty';
  if (file.size > maxBytes) return 'video_err_size';
  return null;
}

/** Check the duration read from <video> metadata. Unknown durations are left to the server. */
export function validateVideoDuration(seconds) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds)) return { error: null, warning: 'video_warn_duration_unknown' };
  if (seconds < VIDEO_LIMITS.minSeconds) return { error: 'video_err_short', warning: null };
  if (seconds > VIDEO_LIMITS.maxSeconds) return { error: 'video_err_long', warning: null };
  return { error: null, warning: null };
}

/** Summarise a video analysis record (GET /video-analyses/{id}). */
export function videoResultView(record) {
  const status = String(record?.status || '').toLowerCase();
  const summary = record?.frame_summary || {};
  const media = summary.media || {};
  const frames = {
    sampled: media.frames_sampled ?? summary.frames_sampled ?? null,
    usable: media.frames_usable ?? summary.frames_usable ?? null,
  };
  const reason = summary.aggregation?.reason || null;
  let state = 'pending';
  if (status === 'failed') state = 'failed';
  else if (status === 'completed') state = record.abstained ? 'abstained' : record.disease_name ? 'condition' : 'no_condition';
  return { state, frames, reason, canLookUpTreatment: state === 'condition' };
}

// ---------------------------------------------------------------- missions (§C.3, §E.7, §G.3)
export const MISSION_STATUSES = ['DRAFT', 'APPROVED', 'IN_FLIGHT', 'COMPLETED', 'ABORTED', 'SUPERSEDED'];

/** Banner describing what the spray mission will spray. Server fallback_notice text is shown verbatim when present. */
export function sprayModeBanner(mission) {
  if (!mission) return { mode: 'unknown', key: 'mode_unknown', notice: null, tone: 'bad' };
  if (mission.mission_type === 'survey') return { mode: 'survey', key: 'mode_survey', notice: null, tone: 'info' };
  const notice = typeof mission.fallback_notice === 'string' && mission.fallback_notice.trim() ? mission.fallback_notice : null;
  const keys = { aerial_model: 'mode_aerial_model', aerial_model_edited: 'mode_aerial_model_edited', operator_manual: 'mode_operator_manual', full_field: 'mode_full_field' };
  const mode = keys[mission.spray_cell_source] ? mission.spray_cell_source : 'unknown';
  return { mode, key: keys[mode] || 'mode_unknown', notice, tone: mode === 'unknown' ? 'bad' : mode === 'full_field' ? 'warn' : 'info' };
}

const RAMP = [[0, [247, 244, 198]], [0.5, [242, 185, 90]], [1, [200, 67, 47]]];
const toHex = rgb => `#${rgb.map(value => Math.round(value).toString(16).padStart(2, '0')).join('')}`;

/** Colour for a cell probability: pale yellow (0) → orange (0.5) → red (1). null/NaN → grey (no data or abstained). */
export function probabilityColor(score) {
  if (typeof score !== 'number' || !Number.isFinite(score)) return '#9aa3a0';
  const value = Math.min(1, Math.max(0, score));
  for (let i = 1; i < RAMP.length; i += 1) {
    const [x1, c1] = RAMP[i];
    if (value <= x1) {
      const [x0, c0] = RAMP[i - 1];
      const f = (value - x0) / (x1 - x0);
      return toHex(c0.map((start, k) => start + (c1[k] - start) * f));
    }
  }
  return toHex(RAMP[RAMP.length - 1][1]);
}

/** Leaflet path style for one spot-map cell. */
export function cellStyle(cell, { selected = false } = {}) {
  const noData = typeof cell?.score !== 'number' || !Number.isFinite(cell.score);
  const style = {
    color: noData ? '#7b8580' : '#6b5a3a', weight: 0.6, dashArray: noData ? '3 3' : null,
    fillColor: probabilityColor(cell?.score), fillOpacity: noData ? 0.12 : 0.55,
  };
  if (cell?.flagged) { style.color = '#8f1d12'; style.weight = 2; }
  if (selected) { style.color = '#1f5fbf'; style.weight = 3; style.fillOpacity = Math.max(style.fillOpacity, 0.45); style.dashArray = null; if (noData) style.fillColor = '#7fa7e0'; }
  return style;
}

export function toggleSelection(selection, cellId) {
  const current = Array.isArray(selection) ? selection : [];
  return current.includes(cellId) ? current.filter(id => id !== cellId) : [...current, cellId];
}

export function canSelectCells(spotMap) {
  return Boolean(spotMap) && Array.isArray(spotMap.cells) && spotMap.cells.length > 0 && ['ok', 'abstained', 'model_unavailable'].includes(spotMap.status);
}

export function spotMapUsableForAerial(spotMap) {
  return spotMap?.status === 'ok';
}

// Preflight checklist (§E.9): every applicable item must be ticked. spray=true items apply to spray missions only.
export const CHECKLIST_ITEMS = Object.freeze([
  { key: 'airspace_zone_green_confirmed', spray: false },
  { key: 'drone_uin_matches', spray: false },
  { key: 'rpc_valid', spray: false },
  { key: 'vlos_maintained', spray: false },
  { key: 'onsite_wind_checked', spray: false },
  { key: 'ppe_worn', spray: true },
  { key: 'buffer_from_water_and_non_target_crops', spray: true },
  { key: 'bystanders_cleared', spray: false },
  { key: 'chemical_approved_for_drone_at_label_dose', spray: true },
  { key: 'chemical_batch_matches_load', spray: true },
  { key: 'drone_preflight_inspection_done', spray: false },
  { key: 'geofence_uploaded', spray: false },
]);

export function checklistFor(missionType) {
  return CHECKLIST_ITEMS.filter(item => missionType === 'spray' || !item.spray);
}

export function checklistPayload(missionType, values) {
  return Object.fromEntries(checklistFor(missionType).map(item => [item.key, values?.[item.key] === true]));
}

export function allChecklistTicked(missionType, values) {
  return checklistFor(missionType).every(item => values?.[item.key] === true);
}

const SHA256 = /^[0-9a-f]{64}$/;

/**
 * Build the approve request so that it is bound to the plan the operator reviewed (§E.7, §I.8).
 * review = { missionId, headerSha256 (X-Plan-SHA256 from GET /plan, or null if the header is not exposed), confirmed }.
 * Throws an Error whose message is an i18n key.
 */
export function buildApproveRequest(mission, review) {
  if (!mission || mission.status !== 'DRAFT') throw new Error('approve_err_status');
  if (!review || review.missionId !== mission.id) throw new Error('approve_err_not_reviewed');
  if (review.confirmed !== true) throw new Error('approve_err_confirm');
  const missionSha = String(mission.plan_sha256 || '').toLowerCase();
  if (!SHA256.test(missionSha)) throw new Error('approve_err_hash');
  const headerSha = review.headerSha256 ? String(review.headerSha256).toLowerCase() : null;
  if (headerSha && headerSha !== missionSha) throw new Error('approve_err_changed');
  return { plan_sha256: headerSha || missionSha, confirm_reviewed: true };
}

/** .plan download is offered only when the server would allow it (§E.7). */
export function planDownloadAllowed(mission, orderStatus) {
  if (!mission || !['APPROVED', 'IN_FLIGHT'].includes(mission.status)) return false;
  if (mission.mission_type === 'survey') return true;
  return orderStatus === 'CHEMICAL_LOADED' || orderStatus === 'IN_FLIGHT';
}

export function preflightIsValid(preflight, missionId, now = Date.now()) {
  if (!preflight || preflight.result !== 'PASS' || preflight.mission_id !== missionId) return false;
  const until = Date.parse(preflight.valid_until);
  return Number.isFinite(until) && now < until;
}

/** Whether "mark flight started" can be offered, and why not. */
export function startGate(mission, orderStatus, preflight, now = Date.now()) {
  if (!mission || mission.status !== 'APPROVED') return { ok: false, reason: 'start_err_not_approved' };
  if (mission.mission_type === 'spray' && orderStatus !== 'CHEMICAL_LOADED') return { ok: false, reason: 'start_err_not_loaded' };
  if (!preflightIsValid(preflight, mission.id, now)) return { ok: false, reason: 'start_err_preflight' };
  return { ok: true, reason: null };
}

// ---------------------------------------------------------------- navigation (§B)
/** Which drone navigation entries a signed-in user sees. Capability checks stay on the server. */
export function droneNavVisibility({ role, hasStoreProfile = false, hasOperatorProfile = false } = {}) {
  const signedIn = Boolean(role);
  const isAdmin = role === 'admin';
  // Administrators cannot hold a store or operator profile (the API refuses it), so those screens are dead ends.
  const store = signedIn && !isAdmin && (hasStoreProfile || role === 'store');
  const operator = signedIn && !isAdmin && (hasOperatorProfile || role === 'operator');
  return {
    video: signedIn,
    orders: signedIn,
    store,
    operator,
    partner: signedIn && !isAdmin && !store && !operator,
    adminDrone: isAdmin,
  };
}

export const ADMIN_HIDDEN_VIEWS = new Set(['store', 'operator', 'partner']);

/** Route to show instead of `view` for this role, or null to show it. Admins go to drone verification. */
export function droneRouteRedirect(view, role) {
  return role === 'admin' && ADMIN_HIDDEN_VIEWS.has(view) ? 'admin-drone' : null;
}

// ---------------------------------------------------------------- form validation
// Same rule as the API (schemas/drone.py Phone): digits, spaces and hyphens, 6–32 characters.
const PHONE = /^\+?[0-9][0-9 -]{4,30}$/;
const text = value => (typeof value === 'string' ? value.trim() : '');
const num = value => (value === '' || value == null ? NaN : Number(value));
const isoDay = date => date.toISOString().slice(0, 10);

function requireText(errors, values, name, max, required = true) {
  const value = text(values[name]);
  if (required && !value) errors[name] = 'err_required';
  else if (value.length > max) errors[name] = 'err_too_long';
}

function requireLocation(errors, location, name) {
  const lat = num(location?.lat);
  const lon = num(location?.lon);
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) errors[name] = 'err_location_required';
  else if (lat < -90 || lat > 90 || lon < -180 || lon > 180) errors[name] = 'err_location_range';
}

function requireFutureDate(errors, values, name, today) {
  const value = text(values[name]);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) errors[name] = 'err_date';
  else if (value < today) errors[name] = 'err_expired';
}

function requireRange(errors, values, name, min, max, { required = true, exclusiveMin = false } = {}) {
  const raw = values[name];
  if (raw === '' || raw == null) { if (required) errors[name] = 'err_required'; return; }
  const value = Number(raw);
  if (!Number.isFinite(value) || (exclusiveMin ? value <= min : value < min) || value > max) errors[name] = 'err_range';
}

const result = errors => ({ ok: Object.keys(errors).length === 0, errors });

export function validateStoreProfile(values, today = isoDay(new Date())) {
  const errors = {};
  requireText(errors, values, 'business_name', 150);
  requireText(errors, values, 'licence_number', 80);
  requireText(errors, values, 'licence_issuing_authority', 150);
  requireFutureDate(errors, values, 'licence_valid_until', today);
  if (!PHONE.test(text(values.contact_phone))) errors.contact_phone = 'err_phone';
  requireText(errors, values, 'address', 1000);
  requireText(errors, values, 'district', 100);
  requireText(errors, values, 'state', 100);
  requireLocation(errors, values.location, 'location');
  requireRange(errors, values, 'service_radius_km', 1, 100);
  return result(errors);
}

export function validateOperatorProfile(values, today = isoDay(new Date())) {
  const errors = {};
  requireText(errors, values, 'full_name', 150);
  requireText(errors, values, 'rpc_number', 80);
  requireText(errors, values, 'rpc_category', 40, false);
  requireFutureDate(errors, values, 'rpc_valid_until', today);
  requireText(errors, values, 'rpto_name', 150, false);
  if (!PHONE.test(text(values.contact_phone))) errors.contact_phone = 'err_phone';
  requireLocation(errors, values.base_location, 'base_location');
  requireRange(errors, values, 'service_radius_km', 1, 200);
  return result(errors);
}

export function validateDrone(values) {
  const errors = {};
  requireText(errors, values, 'uin', 40);
  requireText(errors, values, 'make_model', 150);
  requireText(errors, values, 'type_certificate_number', 80, false);
  if (!['px4', 'ardupilot'].includes(values.autopilot)) errors.autopilot = 'err_required';
  requireRange(errors, values, 'tank_capacity_l', 0, 1000, { exclusiveMin: true });
  requireRange(errors, values, 'spray_swath_m', 1, 15);
  requireRange(errors, values, 'max_flow_l_per_min', 0, 100, { required: false, exclusiveMin: true });
  const actuator = values.spray_actuator || {};
  const int = (value, min, max) => Number.isInteger(num(value)) && num(value) >= min && num(value) <= max;
  // PX4 uses MAV_CMD_DO_SET_ACTUATOR outputs 1–4; ArduPilot uses a servo channel or relay 0–15 (as the API enforces).
  if (actuator.kind === 'servo') {
    if (!int(actuator.channel, 1, 16) || !int(actuator.pwm_on, 800, 2200) || !int(actuator.pwm_off, 800, 2200)) errors.spray_actuator = 'err_actuator';
  } else if (actuator.kind === 'relay') {
    if (!int(actuator.index, 0, 15)) errors.spray_actuator = 'err_actuator';
  } else if (actuator.kind === 'actuator') {
    if (!int(actuator.index, 1, 4)) errors.spray_actuator = 'err_actuator';
  } else errors.spray_actuator = 'err_actuator';
  if (!errors.spray_actuator && values.autopilot === 'px4' && actuator.kind !== 'actuator') errors.spray_actuator = 'err_actuator_autopilot';
  if (!errors.spray_actuator && values.autopilot === 'ardupilot' && actuator.kind === 'actuator') errors.spray_actuator = 'err_actuator_autopilot';
  const camera = values.camera;
  if (camera) {
    const parts = ['hfov_deg', 'image_width_px', 'image_height_px'];
    const filled = parts.filter(part => camera[part] !== '' && camera[part] != null);
    if (filled.length && filled.length !== parts.length) errors.camera = 'err_camera_partial';
    else if (filled.length && (!(num(camera.hfov_deg) > 0 && num(camera.hfov_deg) < 180) || !int(camera.image_width_px, 64, 20000) || !int(camera.image_height_px, 64, 20000))) errors.camera = 'err_range';
  }
  return result(errors);
}

export const QUANTITY_UNITS = ['L', 'mL', 'kg', 'g'];

export function validateChemicalLoad(values, today = isoDay(new Date())) {
  const errors = {};
  requireText(errors, values, 'batch_number', 80);
  requireRange(errors, values, 'quantity_value', 0, 100000, { exclusiveMin: true });
  if (!QUANTITY_UNITS.includes(values.quantity_unit)) errors.quantity_unit = 'err_required';
  requireFutureDate(errors, values, 'expiry_date', today);
  const made = text(values.manufacture_date);
  if (made) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(made)) errors.manufacture_date = 'err_date';
    else if (made > today || (text(values.expiry_date) && made > text(values.expiry_date))) errors.manufacture_date = 'err_manufacture_date';
  }
  if (!text(values.drone_id)) errors.drone_id = 'err_drone_unknown';
  if (values.confirm !== true) errors.confirm = 'err_confirm';
  return result(errors);
}

export const TELEMETRY_EXTENSIONS = ['ulg', 'bin', 'tlog'];

export function validateMissionLog(values, mission) {
  const errors = {};
  const started = Date.parse(values.started_at);
  const ended = Date.parse(values.ended_at);
  if (!Number.isFinite(started)) errors.started_at = 'err_required';
  if (!Number.isFinite(ended)) errors.ended_at = 'err_required';
  else if (Number.isFinite(started) && ended <= started) errors.ended_at = 'err_end_before_start';
  if (typeof values.is_simulation !== 'boolean') errors.is_simulation = 'err_required';
  if (!['completed', 'aborted'].includes(values.outcome)) errors.outcome = 'err_required';
  if (mission?.mission_type === 'spray') {
    const area = num(values.area_sprayed_ha);
    const planned = Number(mission.spray_area_ha);
    if (values.outcome === 'completed' && !(area > 0)) errors.area_sprayed_ha = 'err_area_required';
    else if (Number.isFinite(area) && Number.isFinite(planned) && area > planned * 1.05) errors.area_sprayed_ha = 'err_area_too_large';
    else if (Number.isFinite(area) && area < 0) errors.area_sprayed_ha = 'err_range';
  }
  requireRange(errors, values, 'spray_volume_l', 0, 100000, { required: false });
  requireRange(errors, values, 'product_quantity_used', 0, 100000, { required: false });
  if (values.product_quantity_used !== '' && values.product_quantity_used != null && !QUANTITY_UNITS.includes(values.product_quantity_unit)) errors.product_quantity_unit = 'err_required';
  if (text(values.notes).length > 4000) errors.notes = 'err_too_long';
  const telemetry = values.telemetry;
  if (telemetry) {
    const extension = String(telemetry.name || '').split('.').pop().toLowerCase();
    if (!TELEMETRY_EXTENSIONS.includes(extension)) errors.telemetry = 'err_telemetry_type';
    else if (telemetry.size > 200 * 1024 * 1024) errors.telemetry = 'err_telemetry_size';
  }
  return result(errors);
}

export const EFFICACY_VALUES = ['improved', 'no_change', 'worse', 'too_early'];

export function validateFeedback(values) {
  const errors = {};
  const rating = num(values.rating);
  if (!Number.isInteger(rating) || rating < 1 || rating > 5) errors.rating = 'err_rating';
  if (!EFFICACY_VALUES.includes(values.efficacy)) errors.efficacy = 'err_required';
  if (text(values.comment).length > 2000) errors.comment = 'err_too_long';
  return result(errors);
}

export function validateOrderApproval(values) {
  const errors = {};
  if (values.ack_ai_observation !== true) errors.ack_ai_observation = 'err_ack';
  if (values.ack_label_dose !== true) errors.ack_label_dose = 'err_ack';
  requireRange(errors, values, 'search_radius_km', 1, 100);
  return result(errors);
}

export function validateReason(values, max = 1000) {
  const errors = {};
  requireText(errors, values, 'reason', max);
  return result(errors);
}

/** The order's mission that is in flight (QA-02 admin abort), or null. */
export function inFlightMission(order) {
  return (Array.isArray(order?.missions) ? order.missions : []).find(mission => mission?.status === 'IN_FLIGHT') || null;
}

export function validateRetryRadius(values) {
  const errors = {};
  requireRange(errors, values, 'search_radius_km', 1, 100);
  return result(errors);
}

export const ADMIN_DECISIONS = ['APPROVE', 'REJECT', 'SUSPEND', 'REINSTATE'];

export function validateAdminDecision(values) {
  const errors = {};
  if (!ADMIN_DECISIONS.includes(values.decision)) errors.decision = 'err_required';
  const note = text(values.note);
  if (!note) errors.note = 'err_note_required';
  else if (note.length > 2000) errors.note = 'err_too_long';
  else if (values.decision === 'APPROVE' && note.length < 10) errors.note = 'err_note_short';
  if (values.decision === 'APPROVE' && values.document_checked !== true) errors.document_checked = 'err_document_checked';
  return result(errors);
}

/** Minutes left before an ISO time, floored at 0; null when unparsable. */
export function minutesLeft(iso, now = Date.now()) {
  const at = Date.parse(iso);
  if (!Number.isFinite(at)) return null;
  return Math.max(0, Math.floor((at - now) / 60000));
}
