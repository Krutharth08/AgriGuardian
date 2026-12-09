// Pure, DOM-free logic for the workflow screens (treatment review, follow-ups, outbreak alerts).
// Imported by ./index.js and tests/frontend/workflows_logic.test.mjs.

export const REVIEWER_ROLES = ['admin', 'agronomist'];
export const OUTCOMES = ['improved', 'no_change', 'worse', 'not_treated'];
export const OUTCOME_LABELS = { improved: 'Improved', no_change: 'No change', worse: 'Worse', not_treated: 'Not treated yet' };
export const DECISION_LABELS = { verified: 'Verify', retired: 'Retire', pending_review: 'Back to pending' };
export const STATUS_LABELS = { pending_review: 'Pending review', verified: 'Verified', retired: 'Retired' };
export const DRONE_PUBLISHERS = ['CIB&RC', 'MoA&FW', 'DPPQS'];

export function canReview(role) {
  return REVIEWER_ROLES.includes(role);
}

/** Validate the review form. Mirrors the API rules; the server stays authoritative. */
export function validateReview(values, entryType) {
  const errors = {};
  const decision = values?.decision;
  if (!Object.keys(DECISION_LABELS).includes(decision)) errors.decision = 'Choose a decision.';
  const credentials = String(values?.credentials || '').trim();
  if (credentials.length < 3 || credentials.length > 120) errors.credentials = 'State your qualification and organisation (3–120 characters).';
  const notes = String(values?.notes || '').trim();
  if (decision && decision !== 'pending_review' && notes.length < 10) errors.notes = 'Explain what you checked (at least 10 characters).';
  if (notes.length > 4000) errors.notes = 'Notes are limited to 4000 characters.';
  if (values?.approved_for_drone === true) {
    if (decision !== 'verified') errors.approved_for_drone = 'Only a verified entry can be approved for drone spraying.';
    else if (entryType !== 'chemical') errors.approved_for_drone = 'Only chemical products can be approved for drone spraying.';
    else {
      if (!String(values.drone_evidence || '').trim()) errors.drone_evidence = 'Describe the official drone-use approval.';
      const url = String(values.drone_source_url || '').trim();
      if (!/^https:\/\/\S+$/.test(url)) errors.drone_source_url = 'Link the official page (https://).';
      if (!DRONE_PUBLISHERS.includes(values.drone_publisher)) errors.drone_publisher = 'Choose CIB&RC, MoA&FW or DPPQS.';
    }
  }
  return { ok: Object.keys(errors).length === 0, errors };
}

/** Request body for POST /treatment-reviews from validated form values. */
export function reviewPayload(entryId, values) {
  const body = {
    entry_id: entryId,
    decision: values.decision,
    credentials: String(values.credentials || '').trim(),
    notes: String(values.notes || '').trim(),
    approved_for_drone: values.approved_for_drone === true && values.decision === 'verified',
  };
  if (body.approved_for_drone) {
    body.drone_approval = { evidence: String(values.drone_evidence).trim(), source_url: String(values.drone_source_url).trim(), publisher_type: values.drone_publisher };
  }
  return body;
}

/** "Mancozeb 75% WP" or the first step of a non-chemical entry. */
export function entryTitle(item) {
  if (item?.type === 'chemical' && item.product) return [item.product.active_ingredient, item.product.formulation].filter(Boolean).join(' ');
  return 'Non-chemical practice';
}

export function doseLine(item) {
  const dose = item?.label_dose;
  if (!dose || typeof dose.min !== 'number' || typeof dose.max !== 'number' || !dose.unit) return null;
  const range = dose.min === dose.max ? `${dose.min}` : `${dose.min}–${dose.max}`;
  return `${range} ${dose.unit}${typeof dose.water_volume_l_per_ha === 'number' ? ` · water ${dose.water_volume_l_per_ha} L/ha` : ''}`;
}

/** Group the queue by crop, keeping the API order inside each crop. */
export function groupByCrop(items) {
  const groups = new Map();
  for (const item of items || []) {
    if (!groups.has(item.crop)) groups.set(item.crop, []);
    groups.get(item.crop).push(item);
  }
  return [...groups.entries()].map(([crop, entries]) => ({ crop, entries }));
}

/** One-line description of an outbreak alert. Other farms are only ever a count and a distance band. */
export function outbreakText(alert, translate = null, name = value => value) {
  if (!alert) return '';
  const others = alert.includes_your_field ? alert.fields_affected - 1 : alert.fields_affected;
  if (translate) {
    return translate(alert.includes_your_field ? 'wf_outbreak_yours' : 'wf_outbreak_other',
      { condition: name(alert.condition), field: alert.field_name, others, km: alert.within_km });
  }
  const where = `within ${alert.within_km} km of ${alert.field_name}`;
  const fields = `${others} other ${others === 1 ? 'field' : 'fields'}`;
  return alert.includes_your_field
    ? `${alert.condition} was observed on ${alert.field_name} and on ${fields} ${where.replace(` of ${alert.field_name}`, '')}.`
    : `${alert.condition} was observed on ${fields} ${where}.`;
}

/** Days until (positive) or since (negative) an ISO time, rounded towards today. */
export function daysFrom(iso, now = Date.now()) {
  const at = Date.parse(iso);
  if (!Number.isFinite(at)) return null;
  const days = (at - now) / 86400000;
  return days >= 0 ? Math.ceil(days) : -Math.floor(-days);
}

export function followupComparison(item) {
  const later = item?.followup_analysis;
  if (!later) return null;
  if (later.abstained) return 'Follow-up photo: the model was not confident.';
  if (later.condition) return `Follow-up photo: ${later.condition} still detected.`;
  if (later.health_status === 'healthy') return 'Follow-up photo: the crop looks healthy.';
  return `Follow-up photo: ${later.health_status || 'result unknown'}.`;
}
