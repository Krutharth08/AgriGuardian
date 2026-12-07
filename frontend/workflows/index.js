// Workflow screens: the agronomist treatment review queue (#treatment-review), and the overview cards for
// treatment follow-ups and nearby outbreak alerts. app.js calls setupWorkflows() after sign-in,
// showWorkflowRoute() on navigation and workflowCardsSlot() while rendering the overview.
// All server text is set with textContent via el().
import { badge, button, checkbox, el, formatDateTime, inputField, message, pageHead, panel, readForm, selectField, showErrors, sourceLink } from '../drone/dom.js';
import {
  DECISION_LABELS, DRONE_PUBLISHERS, OUTCOMES, OUTCOME_LABELS, STATUS_LABELS, canReview, daysFrom, doseLine, entryTitle,
  followupComparison, groupByCrop, outbreakText, reviewPayload, validateReview,
} from './logic.js';

export const WORKFLOW_VIEWS = new Set(['treatment-review']);
export const WORKFLOW_ROUTE_LABELS = { 'treatment-review': 'navTreatmentReview' };
const CREDENTIALS_KEY = 'agriguardian.reviewer.credentials';
const enc = encodeURIComponent;
const json = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

let ctx = null;
let pending = null;

function req(path, options) { return ctx.api.request(`/api/v1${path}`, options); }

function storedCredentials() {
  try { return localStorage.getItem(CREDENTIALS_KEY) || ''; } catch { return ''; }
}
function rememberCredentials(value) {
  try { localStorage.setItem(CREDENTIALS_KEY, value); } catch { /* storage unavailable: nothing to remember */ }
}

// ---------------------------------------------------------------- overview cards
function followupRow(item, refresh) {
  const status = el('p', { class: 'farm-muted', attrs: { 'aria-live': 'polite' } });
  const when = daysFrom(item.diagnosed_at);
  const row = el('div', { class: 'workflow-row' },
    el('div', { class: 'workflow-row-main' },
      el('b', { text: item.condition || 'Condition' }),
      el('span', { class: 'farm-muted', text: [item.crop_name, when === null ? null : `observed ${Math.abs(when)} ${Math.abs(when) === 1 ? 'day' : 'days'} ago`].filter(Boolean).join(' · ') })));
  const comparison = followupComparison(item);
  if (comparison) row.append(el('p', { text: comparison }));
  row.append(el('p', { class: 'workflow-question', text: 'How is the crop doing now?' }));
  const actions = el('div', { class: 'workflow-actions' });
  const record = async body => {
    actions.querySelectorAll('button').forEach(node => { node.disabled = true; });
    try { await req(`/followups/${enc(item.id)}`, json('PATCH', body)); ctx.notify('Follow-up saved. Thank you — this helps check which treatments work.'); await refresh(); }
    catch (error) { status.textContent = `Could not save: ${error.message}`; actions.querySelectorAll('button').forEach(node => { node.disabled = false; }); }
  };
  for (const outcome of OUTCOMES) {
    actions.append(button(OUTCOME_LABELS[outcome], () => record({ outcome, followup_analysis_id: item.followup_analysis?.id || null }), outcome === 'improved' ? 'button button-primary' : 'button button-secondary'));
  }
  if (!item.followup_analysis && ctx.startFollowup) actions.append(button('Take follow-up photo', () => ctx.startFollowup(item)));
  actions.append(button('Dismiss', () => record({ dismiss: true }), 'text-button'));
  row.append(actions, status);
  return row;
}

async function renderFollowups(card) {
  const body = el('div', {}, el('p', { class: 'drone-loading', text: 'Loading follow-ups…' }));
  card.replaceChildren(el('div', { class: 'panel-heading' }, el('div', {}, el('h2', { text: 'Treatment follow-ups' }),
    el('p', { class: 'farm-muted', text: 'A week after a disease is found, record whether the crop improved. These real outcomes show which treatments work.' }))), body);
  let data;
  try { data = await req('/followups'); }
  catch (error) { body.replaceChildren(message(`Follow-ups unavailable: ${error.message}`, 'warn')); return; }
  const refresh = () => renderFollowups(card);
  const parts = [];
  if (data.due.length) for (const item of data.due) parts.push(followupRow(item, refresh));
  else parts.push(el('p', { text: 'No follow-ups due right now.' }));
  if (data.upcoming.length) {
    const next = data.upcoming[0];
    const days = daysFrom(next.due_at);
    parts.push(el('p', { class: 'farm-muted', text: `${data.upcoming.length} ${data.upcoming.length === 1 ? 'check is' : 'checks are'} scheduled; the next one (${next.condition}) is due ${days <= 0 ? 'today' : `in ${days} ${days === 1 ? 'day' : 'days'}`}.` }));
  }
  if (data.completed.length) {
    const counts = {};
    for (const item of data.completed) if (item.outcome) counts[item.outcome] = (counts[item.outcome] || 0) + 1;
    const summary = Object.entries(counts).map(([key, value]) => `${OUTCOME_LABELS[key]}: ${value}`).join(' · ');
    if (summary) parts.push(el('p', { class: 'farm-muted', text: `Your recorded outcomes — ${summary}` }));
  }
  body.replaceChildren(...parts);
}

async function renderOutbreaks(card) {
  const body = el('div', {}, el('p', { class: 'drone-loading', text: 'Checking nearby reports…' }));
  card.replaceChildren(el('div', { class: 'panel-heading' }, el('div', {}, el('h2', { text: 'Disease reported nearby' }),
    el('p', { class: 'farm-muted', text: 'Early warning from other AgriGuardian fields around yours. Other farms are shown only as a count and a distance.' }))), body);
  let data;
  try { data = await req('/outbreaks'); }
  catch (error) { body.replaceChildren(message(`Nearby reports unavailable: ${error.message}`, 'warn')); return; }
  const settings = data.settings || {};
  const rule = `An alert needs ${settings.min_fields} or more fields within ${settings.radius_km} km with the same condition in the last ${settings.window_days} days (confident or farmer-confirmed results only).`;
  const parts = [];
  if (!data.alerts.length) parts.push(el('p', { text: 'No disease outbreaks reported near your fields.' }));
  for (const alert of data.alerts) {
    parts.push(el('div', { class: 'workflow-row workflow-alert' },
      el('div', { class: 'workflow-row-main' }, badge(`${alert.fields_affected} fields`, 'warn'), el('b', { text: alert.condition })),
      el('p', { text: outbreakText(alert) }),
      el('p', { class: 'farm-muted', text: `Last seen ${formatDateTime(alert.latest_seen)}${alert.crops.length ? ` · ${alert.crops.join(', ')}` : ''}. Scout this field this week and photograph any symptoms.` }),
      el('div', { class: 'workflow-actions' }, el('a', { class: 'button button-secondary', text: 'Photograph this field', attrs: { href: '#analysis' } }))));
  }
  if (data.fields_without_location) parts.push(el('p', { class: 'farm-muted', text: `${data.fields_without_location} ${data.fields_without_location === 1 ? 'field has' : 'fields have'} no location, so ${data.fields_without_location === 1 ? 'it is' : 'they are'} not checked. Draw the field boundary to include ${data.fields_without_location === 1 ? 'it' : 'them'}.` }));
  parts.push(el('small', { class: 'farm-muted', text: rule }));
  body.replaceChildren(...parts);
}

/** Overview cards (follow-ups + nearby outbreaks), rendered asynchronously into the returned slot. */
export function workflowCardsSlot() {
  const slot = el('div', { class: 'workflow-cards' });
  if (!ctx) return slot;
  const followups = el('article', { class: 'panel live-farm-card workflow-card' });
  const outbreaks = el('article', { class: 'panel live-farm-card workflow-card' });
  slot.append(outbreaks, followups);
  renderOutbreaks(outbreaks);
  renderFollowups(followups);
  return slot;
}

// ---------------------------------------------------------------- treatment review queue
function sourceList(sources) {
  const list = el('ul', { class: 'workflow-sources' });
  for (const source of sources || []) {
    const label = `${source.publisher}${source.title ? ` — ${source.title}` : ''}${source.accessed_on ? ` (accessed ${source.accessed_on})` : ''}`;
    list.append(el('li', {}, source.url ? sourceLink(label, source.url) : label));
  }
  return list;
}

function reviewForm(item, onSaved) {
  const form = el('form', { class: 'live-create-form drone-form workflow-review-form', attrs: { novalidate: true } });
  const decision = selectField('Decision', 'decision', Object.entries(DECISION_LABELS), item.status === 'pending_review' ? 'verified' : 'pending_review', { required: true });
  const credentials = inputField('Your qualification and organisation', { name: 'credentials', value: storedCredentials(), required: true, maxlength: 120, placeholder: 'e.g. MSc Agri (Plant Pathology), KVK Anand', wide: true });
  const notes = el('label', { class: 'drone-wide' }, el('span', { text: 'What did you check?' }),
    el('textarea', { attrs: { name: 'notes', rows: 3, maxlength: 4000, placeholder: 'e.g. Dose matches the current CIB&RC label for this crop and pest; PHI 21 days.' } }),
    el('small', { class: 'drone-field-error', attrs: { 'data-error-for': 'notes', 'aria-live': 'polite' } }));
  form.append(decision.wrapper, credentials.wrapper, notes);
  let droneFields = null;
  if (item.type === 'chemical') {
    const drone = checkbox('Approve for drone spraying (needs an official CIB&RC / MoA&FW / DPPQS drone-use approval)', 'approved_for_drone', item.approved_for_drone);
    const evidence = inputField('Official approval (what it says)', { name: 'drone_evidence', value: item.drone_approval?.evidence, maxlength: 2000, wide: true });
    const url = inputField('Link to the official approval', { name: 'drone_source_url', type: 'url', value: item.drone_approval?.source_url, maxlength: 2000, wide: true });
    const publisher = selectField('Issued by', 'drone_publisher', [['', 'Choose…'], ...DRONE_PUBLISHERS.map(value => [value, value])], item.drone_approval?.publisher_type || '', { wide: true });
    droneFields = el('div', { class: 'drone-wide workflow-drone-fields' }, evidence.wrapper, url.wrapper, publisher.wrapper);
    const sync = () => { droneFields.hidden = !drone.input.checked; };
    drone.input.addEventListener('change', sync); sync();
    form.append(drone.wrapper, droneFields);
  }
  const status = el('div', { class: 'drone-wide', attrs: { 'aria-live': 'polite' } });
  const submit = el('button', { class: 'button button-primary', text: 'Save decision', attrs: { type: 'submit' } });
  form.append(submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    values.approved_for_drone = form.querySelector('[name="approved_for_drone"]')?.checked === true;
    const { errors } = validateReview(values, item.type);
    if (!showErrors(form, errors)) return;
    submit.disabled = true;
    try {
      const result = await req('/treatment-reviews', json('POST', reviewPayload(item.entry_id, values)));
      rememberCredentials(String(values.credentials).trim());
      ctx.notify(`Saved: ${STATUS_LABELS[result.item?.status] || 'decision recorded'}.`);
      await onSaved(result);
    } catch (error) {
      status.replaceChildren(message(`Not saved: ${error.message}`));
      submit.disabled = false;
    }
  });
  return form;
}

function entryCard(item, onSaved, efficacy) {
  const tone = item.status === 'verified' ? 'ok' : item.status === 'retired' ? 'bad' : 'warn';
  const card = el('article', { class: 'drone-card workflow-entry' },
    el('div', { class: 'workflow-row-main' }, badge(STATUS_LABELS[item.status] || item.status, tone),
      item.approved_for_drone ? badge('Drone approved', 'info') : null,
      item.review_outdated ? badge('Entry changed since review', 'bad') : null),
    el('h3', { text: `${item.target_condition} · ${entryTitle(item)}` }));
  const dose = doseLine(item);
  if (dose) card.append(el('p', {}, el('b', { text: 'Label dose: ' }), dose, item.phi_days != null ? ` · PHI ${item.phi_days} days` : ''));
  if (item.steps?.length) card.append(el('ol', {}, ...item.steps.map(step => el('li', { text: step }))));
  card.append(el('h4', { text: 'Sources' }), sourceList(item.sources));
  if (item.source_notes) card.append(el('p', { class: 'farm-muted' }, el('b', { text: 'Sourcing notes: ' }), item.source_notes));
  const outcomes = efficacy?.[item.target_condition];
  if (outcomes) card.append(el('p', { class: 'farm-muted', text: `Farmer follow-ups for ${item.target_condition}: improved ${outcomes.improved}, no change ${outcomes.no_change}, worse ${outcomes.worse}, not treated ${outcomes.not_treated}.` }));
  if (item.reviewed_by && item.status !== 'pending_review') card.append(el('p', {}, el('b', { text: 'Reviewed by: ' }), `${item.reviewed_by} on ${item.reviewed_on}`, item.review_notes ? ` — ${item.review_notes}` : ''));
  const actions = el('div', { class: 'workflow-actions' });
  const formSlot = el('div');
  const historySlot = el('div');
  const open = button(item.status === 'pending_review' ? 'Review this entry' : 'Change decision', () => {
    open.remove();
    formSlot.replaceChildren(reviewForm(item, onSaved));
  }, item.status === 'pending_review' ? 'button button-primary' : 'button button-secondary');
  const history = button('History', async () => {
    history.disabled = true;
    try {
      const rows = await req(`/treatment-reviews/history/${enc(item.entry_id)}`);
      historySlot.replaceChildren(rows.length
        ? el('ul', { class: 'workflow-history' }, ...rows.map(row => el('li', { text: `${formatDateTime(row.created_at)} · ${STATUS_LABELS[row.decision] || row.decision}${row.approved_for_drone ? ' + drone' : ''} · ${row.reviewer_name} (${row.reviewer_credentials}) — ${row.notes || 'no notes'}` })))
        : el('p', { class: 'farm-muted', text: 'No decisions recorded yet.' }));
    } catch (error) { historySlot.replaceChildren(message(error.message)); history.disabled = false; }
  }, 'text-button');
  actions.append(open, history);
  card.append(actions, formSlot, historySlot, el('small', { class: 'farm-muted', text: item.entry_id }));
  return card;
}

async function renderReviewersPanel(target) {
  const list = el('div', {}, el('p', { class: 'drone-loading', text: 'Loading reviewers…' }));
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const email = inputField('Email of a signed-up user', { name: 'email', type: 'email', required: true, maxlength: 320 });
  const status = el('div', { class: 'drone-wide', attrs: { 'aria-live': 'polite' } });
  form.append(email.wrapper, el('button', { class: 'button button-primary', text: 'Make agronomist', attrs: { type: 'submit' } }), status);
  const load = async () => {
    try {
      const rows = await req('/treatment-reviews/reviewers');
      list.replaceChildren(el('ul', { class: 'workflow-history' }, ...rows.map(row => {
        const li = el('li', { text: `${row.name || row.email} · ${row.role} · ${row.reviews} ${row.reviews === 1 ? 'decision' : 'decisions'} ` });
        if (row.role === 'agronomist') li.append(button('Remove', async () => {
          try { await req('/treatment-reviews/reviewers', json('POST', { email: row.email, grant: false })); await load(); } catch (error) { ctx.notify(error.message); }
        }, 'text-button'));
        return li;
      })));
    } catch (error) { list.replaceChildren(message(error.message)); }
  };
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const value = String(readForm(form).email || '').trim();
    if (!value.includes('@')) { status.replaceChildren(message('Enter an email address.')); return; }
    try { await req('/treatment-reviews/reviewers', json('POST', { email: value, grant: true })); status.replaceChildren(message('Agronomist role granted.', 'info')); form.reset(); await load(); }
    catch (error) { status.replaceChildren(message(error.message)); }
  });
  target.append(panel('Agronomists', el('p', { class: 'farm-muted', text: 'Only people with the agronomist or administrator role can verify treatments. Grant the role to a qualified agronomist after they sign up.' }), list, form));
  await load();
}

async function renderReviewRoute(target, params) {
  if (!canReview(ctx.profile?.role)) {
    target.replaceChildren(pageHead('AGRONOMIST WORKFLOW', 'Treatment review', null), message('This page is for agronomists and administrators.', 'info'));
    return;
  }
  const [statusParam = 'pending_review', cropParam = ''] = params;
  const head = pageHead('AGRONOMIST WORKFLOW', 'Treatment review',
    'Every treatment comes from a cited ICAR / state agricultural university source. Farmers see it as "not yet checked by an agronomist" until you verify it here, and only verified, drone-approved products can be ordered for spraying.');
  const body = el('div', {}, el('p', { class: 'drone-loading', text: 'Loading the review queue…' }));
  target.replaceChildren(head, body);
  let data;
  try { data = await req(`/treatment-reviews?status=${enc(statusParam)}${cropParam ? `&crop=${enc(cropParam)}` : ''}`); }
  catch (error) { body.replaceChildren(message(`Review queue unavailable: ${error.message}`)); return; }
  const summary = data.summary;
  const stats = el('div', { class: 'farm-summary-cards' }, ...[
    ['Pending review', summary.pending_review], ['Verified', summary.verified], ['Retired', summary.retired], ['Drone approved', summary.approved_for_drone],
  ].map(([label, value]) => el('article', { class: 'summary-card' }, el('small', { text: label.toUpperCase() }), el('strong', { text: String(value) }))));
  const filterStatus = selectField('Show', 'status', [['pending_review', 'Pending review'], ['verified', 'Verified'], ['retired', 'Retired'], ['all', 'All entries']], statusParam);
  const filterCrop = selectField('Crop', 'crop', [['', 'All crops'], ...summary.crops.map(crop => [crop, crop])], cropParam);
  const go = () => { location.hash = `#treatment-review/${enc(filterStatus.select.value)}${filterCrop.select.value ? `/${enc(filterCrop.select.value)}` : ''}`; };
  filterStatus.select.addEventListener('change', go);
  filterCrop.select.addEventListener('change', go);
  const filters = el('div', { class: 'live-create-form drone-form workflow-filters' }, filterStatus.wrapper, filterCrop.wrapper);
  const parts = [stats, filters];
  if (summary.review_outdated) parts.push(message(`${summary.review_outdated} reviewed ${summary.review_outdated === 1 ? 'entry has' : 'entries have'} changed since review and ${summary.review_outdated === 1 ? 'is' : 'are'} back to the file status. Please review again.`, 'warn'));
  const onSaved = () => renderReviewRoute(target, params);
  if (!data.items.length) parts.push(panel(null, el('p', { text: statusParam === 'pending_review' ? 'Nothing is waiting for review. 🎉' : 'No entries match this filter.' })));
  for (const group of groupByCrop(data.items)) {
    parts.push(panel(`${group.crop} · ${group.entries.length} ${group.entries.length === 1 ? 'entry' : 'entries'}`,
      el('div', { class: 'drone-grid' }, ...group.entries.map(item => entryCard(item, onSaved, data.efficacy)))));
  }
  body.replaceChildren(...parts);
  if (ctx.profile?.role === 'admin') await renderReviewersPanel(body);
}

// ---------------------------------------------------------------- wiring
async function render(view, params) {
  const section = document.querySelector(`[data-view="${view}"]`);
  if (!section) return;
  const target = el('div', { class: 'drone-page workflow-page' });
  section.replaceChildren(target);
  try {
    if (view === 'treatment-review') await renderReviewRoute(target, params);
  } catch (error) {
    target.replaceChildren(message(`This section failed to load: ${error.message}`));
  }
}

/** Called by app.js after the profile is loaded. startFollowup(item) opens image analysis linked to the analysis. */
export function setupWorkflows({ api, profile, notify, startFollowup }) {
  ctx = { api, profile, notify, startFollowup };
  document.querySelectorAll('[data-workflow-nav="treatment-review"]').forEach(node => { node.hidden = !canReview(profile?.role); });
  if (pending) { const { view, params } = pending; pending = null; render(view, params); }
}

/** Called by app.js on every navigation. */
export function showWorkflowRoute(view, params = []) {
  if (!WORKFLOW_VIEWS.has(view)) return;
  if (!ctx) { pending = { view, params }; return; }
  render(view, params);
}

/** Adds an "Open" link to follow-up and outbreak notifications in the notification dialog. */
export function decorateWorkflowNotification(row, item) {
  const target = item?.notification_type === 'followup_due' || item?.notification_type === 'outbreak_alert' ? '#overview' : null;
  if (!target) return;
  row.append(el('a', { class: 'text-button', text: 'Open on overview', attrs: { href: target }, on: { click: () => row.closest('dialog')?.close() } }));
}
