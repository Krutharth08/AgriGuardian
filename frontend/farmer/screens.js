// Farmer-facing screen builders used by app.js: the Overview page and the Crop health history cards.
// Every text node goes through ft() (./result.js), so the screens follow the chosen language and fall back to
// English for missing keys; app.js re-renders them when the language changes (QA 2026-12-09 Q2).
// Each saved analysis shows the farmer result card by default; the model output sits in a collapsed
// "Details for experts" block (Q4). "Calibrated" is said only for V4 model results (Q3).
// DOM text is always set with textContent.
import { conditionName, currentLanguage, farmerResultCard, farmerView, ft, isDraftLanguage } from './result.js';

function node(tag, className = '', text = null) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text != null && text !== '') element.textContent = text;
  return element;
}

function percent(value) { return `${(Number(value || 0) * 100).toFixed(1)}%`; }
function shortId(id) { return String(id || '').slice(0, 8) || 'unknown'; }

/** Only the V4 models (BioCLIP v4 health + condition heads) are temperature-calibrated with abstention thresholds. */
export function isCalibratedModel(version) {
  return /^v4(?![0-9])/i.test(String(version ?? '').trim());
}

/** Plain-language note about the AI; always says "AI observation, not a diagnosis". */
export function aiNote(version, language = currentLanguage()) {
  return ft(isCalibratedModel(version) ? 'ai_note_calibrated' : 'ai_note_uncalibrated', {}, language);
}

function localeFor(language) { return language === 'en' ? 'en-IN' : `${language}-IN`; }

export function formatCheckedDate(value, language = currentLanguage()) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  try { return date.toLocaleDateString(localeFor(language), { day: 'numeric', month: 'short', year: 'numeric' }); }
  catch { return date.toISOString().slice(0, 10); }
}

// ---------------------------------------------------------------- overview

/** Stat values for the overview; null means the number could not be loaded. */
export function overviewStats(records, analysesResult) {
  const fields = records.flatMap(record => record.fields);
  const cycles = fields.flatMap(field => field.cropCycles || []);
  return [
    { key: 'ov_stat_farms', value: records.length },
    { key: 'ov_stat_fields', value: fields.length },
    { key: 'ov_stat_cycles', value: cycles.filter(cycle => String(cycle.status || '').toLowerCase() === 'active').length },
    { key: 'ov_stat_analyses', value: analysesResult?.status === 'fulfilled' ? analysesResult.value.length : null },
  ];
}

/**
 * Fill the overview section. `slots()` returns the follow-up/outbreak and weather card elements (built by
 * app.js so the farm and workflow modules stay wired there). On phones the stats collapse to one compact
 * line placed after those cards (CSS order, see styles.css).
 */
export function renderOverview(section, { records, analysesResult, onCreateFarm, slots = () => [], language = currentLanguage() }) {
  section.replaceChildren();
  section.classList.add('overview-page');
  const header = node('div', 'subpage-head');
  const title = node('div');
  title.append(node('h1', '', ft('ov_title', {}, language)), node('p', '', ft('ov_subtitle', {}, language)));
  const create = node('button', 'button button-primary', ft('ov_create_farm', {}, language));
  create.setAttribute('type', 'button');
  if (onCreateFarm) create.addEventListener('click', onCreateFarm);
  header.append(title, create);
  section.append(header);
  // The one thing most farmers come for: a big, obvious way to check a crop with the camera.
  const check = node('a', 'farmer-check-cta');
  check.href = '#analysis';
  const copy = node('span');
  copy.append(node('b', '', ft('fr_cta_title', {}, language)), node('small', '', ft('fr_cta_body', {}, language)));
  check.append(node('span', 'farmer-check-icon', '📷'), copy);
  section.append(check);
  if (isDraftLanguage(language)) section.append(node('p', 'farmer-draft-note overview-draft-note', ft('fr_draft_note', {}, language)));
  const metrics = node('div', 'farm-summary-cards overview-stats');
  metrics.setAttribute('role', 'group');
  metrics.setAttribute('aria-label', ft('ov_title', {}, language));
  for (const { key, value } of overviewStats(records, analysesResult)) {
    const card = node('article', 'summary-card');
    const status = value == null ? 'ov_stat_unavailable' : value ? 'ov_stat_saved' : 'ov_stat_none';
    card.append(node('small', '', ft(key, {}, language)), node('strong', '', value == null ? '–' : String(value)), node('span', '', ft(status, {}, language)));
    metrics.append(card);
  }
  section.append(metrics);
  const fieldCount = records.reduce((sum, record) => sum + record.fields.length, 0);
  if (fieldCount) for (const slot of slots()) if (slot) { slot.classList?.add('overview-live-slot'); section.append(slot); }
  if (!records.length) {
    const empty = node('article', 'panel product-empty-state');
    empty.append(node('h2', '', ft('ov_no_farms_title', {}, language)), node('p', '', ft('ov_no_farms_body', {}, language)));
    section.append(empty);
    return section;
  }
  const list = node('article', 'panel farms-list');
  list.append(node('h2', '', ft('ov_farms_list', {}, language)));
  for (const record of records) {
    const item = node('div', 'farm-row');
    item.append(node('div', 'farm-row-main', record.farm.name));
    item.append(node('span', '', [record.farm.village, record.farm.district, record.farm.state].filter(Boolean).join(', ')));
    const count = record.fields.length;
    item.append(node('span', '', record.fieldsError ? ft('ov_fields_unavailable', {}, language) : count === 1 ? ft('ov_field_one', {}, language) : ft('ov_field_many', { count }, language)));
    list.append(item);
  }
  section.append(list);
  return section;
}

// ---------------------------------------------------------------- crop health history

/** Map a saved analysis record (GET /analyses) to the payload shape the farmer card understands. */
export function recordToPayload(item) {
  return {
    status: item.status,
    condition: item.disease_name || null,
    confidence: item.confidence,
    abstained: Boolean(item.abstained),
    health_status: item.health_status,
    health_confidence: item.health_confidence,
    condition_classifier_used: item.condition_classifier_used,
    analysis_id: item.id,
    model_version: item.model_version,
  };
}

/** Technical model output for agronomists and reviewers (English), shown collapsed. */
export function expertDetailNodes(item, { cropCheckText = () => null } = {}) {
  const calibrated = isCalibratedModel(item.model_version);
  const scoreKind = calibrated ? 'calibrated' : 'uncalibrated';
  const nodes = [];
  const health = item.health_confidence == null ? '' : ` · ${percent(item.health_confidence)} (${scoreKind})`;
  nodes.push(node('p', '', `Health check: ${item.health_status || 'unknown'}${health}`));
  if (item.abstained) nodes.push(node('p', '', 'The model abstained: its score was below the threshold, so no condition is reported.'));
  else if (item.disease_name && item.confidence != null) nodes.push(node('p', '', `Condition: ${item.disease_name} · ${percent(item.confidence)} (${scoreKind} score)`));
  else if (item.health_status === 'healthy' && !item.condition_classifier_used) nodes.push(node('p', '', 'The leaf passed the health check, so the condition model was not run.'));
  const predictions = item.top_predictions || [];
  if (predictions.length) {
    nodes.push(node('h4', '', `Other possibilities the AI considered (${scoreKind} scores, not a diagnosis)`));
    const list = node('ol', 'prediction-list');
    for (const prediction of predictions) list.append(node('li', '', `${prediction.condition}: ${percent(prediction.confidence)}`));
    nodes.push(list);
  }
  const cropText = cropCheckText(item.crop_check);
  if (cropText) nodes.push(node('p', item.crop_check?.matches === false ? 'form-message' : '', cropText));
  if (item.notes) nodes.push(node('p', '', `Notes: ${item.notes}`));
  const latency = item.inference_ms == null ? 'latency not recorded' : `${Number(item.inference_ms).toFixed(1)} ms`;
  const created = Number.isNaN(new Date(item.created_at).getTime()) ? 'time not recorded' : new Date(item.created_at).toLocaleString();
  nodes.push(node('small', 'result-file', `${item.model_name || 'Unknown model'} · ${item.model_version || 'unknown version'} · ${item.device || 'device not recorded'} · ${latency} · ${created} · ID ${shortId(item.id)}`));
  return nodes;
}

function followupLine(item, analyses, language) {
  if (!item.previous_analysis_id) return null;
  const prior = analyses.find(previous => previous.id === item.previous_analysis_id);
  const describe = record => farmerView(recordToPayload(record), language)?.title
    || conditionName(record.disease_name, language) || record.health_status || '–';
  const before = prior ? describe(prior) : ft('hx_previous_unavailable', {}, language);
  return node('p', 'history-followup', ft('hx_followup_compare', { before, after: describe(item) }, language));
}

/**
 * One saved analysis: farmer card first (traffic light, what to do, Listen, Call KCC, WhatsApp, treatment),
 * then follow-up / feedback buttons, with the expert details collapsed inside the card.
 */
export function historyCard(item, { analyses = [], feedbackGiven = false, cropCheckText, onFollowup, onFeedback, language = currentLanguage() } = {}) {
  const status = String(item.status || '').toLowerCase();
  const card = node('article', 'panel live-farm-card history-card');
  const meta = [ft('hx_checked', { date: formatCheckedDate(item.created_at, language) }, language), item.crop_name || ft('hx_crop_not_linked', {}, language)];
  card.append(node('p', 'history-meta', meta.filter(Boolean).join(' · ')));
  const details = expertDetailNodes(item, { cropCheckText });
  const farmerCard = status === 'completed' ? farmerResultCard(recordToPayload(item), details, { note: aiNote(item.model_version, language), language }) : null;
  if (farmerCard) card.append(farmerCard);
  else {
    card.append(node('h2', '', status === 'failed'
      ? ft('hx_failed', { reason: item.failure_reason || ft('hx_failed_unknown', {}, language) }, language)
      : ft('hx_running', { status: item.status || 'unknown' }, language)));
    const more = node('details', 'farmer-details');
    more.append(node('summary', '', ft('fr_details', {}, language)), ...details);
    card.append(more);
  }
  const followup = followupLine(item, analyses, language);
  if (followup) card.append(followup);
  if (status === 'completed') {
    const actions = node('div', 'dialog-actions history-actions');
    const followupButton = node('button', 'button button-secondary', ft('hx_upload_followup', {}, language));
    followupButton.setAttribute('type', 'button');
    if (onFollowup) followupButton.addEventListener('click', () => onFollowup(item));
    actions.append(followupButton);
    const feedbackSlot = node('div');
    if (feedbackGiven) actions.append(node('small', '', ft('hx_feedback_done', {}, language)));
    else {
      const feedbackButton = node('button', 'button button-secondary', ft('hx_feedback', {}, language));
      feedbackButton.setAttribute('type', 'button');
      if (onFeedback) feedbackButton.addEventListener('click', () => { feedbackButton.remove(); onFeedback(feedbackSlot, item); });
      actions.append(feedbackButton);
    }
    card.append(actions, feedbackSlot);
  }
  return card;
}

/** Fill the Crop health section with the history. */
export function renderHistory(section, { analysesResult, feedbackResult, cropCheckText, onFollowup, onFeedback, language = currentLanguage() }) {
  section.replaceChildren();
  // Each farmer card already carries the draft-translation note, so the page does not repeat it.
  section.append(node('h1', '', ft('hx_title', {}, language)), node('p', 'subheading', ft('hx_intro', {}, language)));
  if (analysesResult.status !== 'fulfilled') {
    section.append(node('article', 'panel product-empty-state', ft('hx_unavailable', { reason: analysesResult.reason?.message || 'Unavailable' }, language)));
    return section;
  }
  const analyses = analysesResult.value;
  const feedbackFor = new Set(feedbackResult?.status === 'fulfilled' ? feedbackResult.value.map(entry => entry.analysis_id) : []);
  if (!analyses.length) {
    const empty = node('article', 'panel product-empty-state');
    const open = node('a', 'button button-primary', ft('fr_cta_title', {}, language));
    open.href = '#analysis';
    empty.append(node('p', '', ft('hx_empty', {}, language)), open);
    section.append(empty);
    return section;
  }
  for (const item of analyses) {
    section.append(historyCard(item, { analyses, feedbackGiven: feedbackFor.has(item.id), cropCheckText, onFollowup, onFeedback, language }));
  }
  return section;
}
