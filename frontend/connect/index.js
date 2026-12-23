// Soil check (#soil) and Agronomist Connect (#agronomists). app.js calls setupConnect() after sign-in and
// showConnectRoute() on every navigation. All server text is set with textContent via el().
import { badge, button, checkbox, el, formatDateTime, inputField, message, pageHead, panel, readForm, selectField, showErrors, sourceLink, t } from '../drone/dom.js';
import {
  SEASONS, SOIL_TEST_FIELDS, SOIL_TYPES, agronomistPayload, currentSeason, distanceText, telLink, validateAgronomist,
  validateSoil, whatsappLink, whatsappMessage,
} from './logic.js';

export const CONNECT_VIEWS = new Set(['soil', 'agronomists']);
export const CONNECT_ROUTE_LABELS = { soil: 'navSoil', agronomists: 'navAgronomists' };
const KCC = '1800-180-1551';
const SOIL_TEST_LABELS = { ph: 'soil_ph', ec_ds_m: 'soil_ec', organic_carbon_pct: 'soil_oc', nitrogen_kg_ha: 'soil_n', phosphorus_kg_ha: 'soil_p', potassium_kg_ha: 'soil_k' };
const RATING_LABELS = { nitrogen: 'soil_n', phosphorus: 'soil_p', potassium: 'soil_k', organic_carbon: 'soil_oc' };
const enc = encodeURIComponent;
const json = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

let ctx = null;
let pending = null;
let options = null;

function req(path, init) { return ctx.api.request(`/api/v1${path}`, init); }
function section(view) { return document.querySelector(`[data-view="${view}"]`); }

// ---------------------------------------------------------------- soil check
async function loadFields() {
  const farms = await ctx.api.getFarms().catch(() => []);
  const fields = [];
  for (const farm of farms || []) {
    const items = await ctx.api.getFields(farm.id).catch(() => []);
    for (const field of items || []) fields.push({ id: field.id, label: `${farm.name} · ${field.name}` });
  }
  return fields;
}

function sourceLine(source) {
  if (!source) return null;
  return el('small', { class: 'connect-source' }, `${t('soil_source')}: `, source.url ? sourceLink(source.title, source.url) : el('span', { text: source.title }), ` (${source.publisher})`);
}

function suggestionCard(item) {
  const tags = el('div', { class: 'connect-tags' });
  if (item.rotation_match) tags.append(badge(t('soil_rotation_tag'), 'ok'));
  if (item.soil_match) tags.append(badge(t('soil_match_tag'), 'info'));
  const reasons = el('ul', { class: 'connect-reasons' });
  for (const reason of item.reasons) reasons.append(el('li', {}, el('span', { text: reason.text }), sourceLine(reason.source)));
  return el('article', { class: 'connect-crop' }, el('h3', { text: item.name }), tags, el('details', {}, el('summary', { text: t('soil_why') }), reasons));
}

function renderResult(target, rec) {
  const parts = [el('h2', { text: t('soil_results_title', { season: t(`season_${rec.season}`) }) })];
  for (const warning of rec.warnings || []) parts.push(el('div', { class: 'connect-warning', attrs: { role: 'note' } }, el('p', { text: warning.text }), sourceLine(warning.source)));
  if (rec.suggestions.length) parts.push(el('div', { class: 'connect-crops' }, ...rec.suggestions.map(suggestionCard)));
  else parts.push(message(t('soil_no_match'), 'warn'));
  if (rec.avoid?.length) parts.push(el('div', { class: 'connect-avoid' }, el('h3', { text: t('soil_avoid_title') }), ...rec.avoid.map(item => el('p', { text: `✕ ${item.name}` }))));
  if (rec.soil_test) {
    const rows = el('div', { class: 'connect-ratings' });
    for (const [name, level] of Object.entries(rec.soil_test.ratings)) rows.append(el('span', { class: `connect-rating connect-rating-${level}`, text: `${t(RATING_LABELS[name] || name)}: ${t(`soil_rating_${level}`)}` }));
    const advice = (rec.soil_test.advice || []).map(item => el('p', { text: item.text }));
    parts.push(el('div', { class: 'connect-soiltest' }, el('h3', { text: t('soil_test_title') }), rows, ...advice, sourceLine(rec.soil_test.source)));
  }
  parts.push(el('p', { class: 'farm-muted', text: t('soil_disclaimer') }));
  target.replaceChildren(panel(null, ...parts));
  target.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

async function renderHistory(target) {
  try {
    const data = await req('/soil/checks?limit=5');
    if (!data.items.length) { target.replaceChildren(el('p', { class: 'farm-muted', text: t('soil_history_empty') })); return; }
    target.replaceChildren(...data.items.map(item => el('p', {},
      el('b', { text: `${options?.soil_types.find(s => s.key === item.soil_type)?.name || item.soil_type} · ${t(`season_${item.season}`)}` }),
      ` — ${formatDateTime(item.created_at)} · ${item.recommendations.suggestions.slice(0, 3).map(s => s.name).join(', ') || '–'}`)));
  } catch (error) { target.replaceChildren(message(error.message, 'warn')); }
}

async function renderSoil() {
  const root = section('soil');
  root.replaceChildren(el('p', { class: 'drone-loading', text: t('soil_loading') }));
  try { options = options || await req('/soil/options'); }
  catch (error) { root.replaceChildren(message(t('soil_failed', { reason: error.message }))); return; }
  const fields = await loadFields();

  const form = el('form', { class: 'live-create-form drone-form connect-form', attrs: { novalidate: true } });
  const photo = inputField(t('soil_photo'), { type: 'file', name: 'photo', accept: 'image/jpeg,image/png,image/webp' });
  photo.input.setAttribute('capture', 'environment');
  const field = selectField(t('soil_field'), 'field_id', [['', t('soil_field_none')], ...fields.map(item => [item.id, item.label])], '', { wide: true });
  const fieldNote = el('small', { class: 'drone-hint', attrs: { 'aria-live': 'polite' } });
  field.wrapper.append(fieldNote);

  const soilGrid = el('fieldset', { class: 'connect-soil-grid drone-wide' }, el('legend', { text: t('soil_type') }));
  for (const item of options.soil_types) {
    const input = el('input', { attrs: { type: 'radio', name: 'soil_type', value: item.key, required: true } });
    soilGrid.append(el('label', { class: 'connect-soil-option' }, input, el('b', { text: item.name }), el('small', { text: item.looks })));
  }
  soilGrid.append(el('small', { class: 'drone-field-error', attrs: { 'data-error-for': 'soil_type', 'aria-live': 'polite' } }));

  const season = selectField(t('soil_season'), 'season', SEASONS.map(key => [key, t(`season_${key}`)]), currentSeason(), { required: true });
  const previous = selectField(t('soil_previous'), 'previous_crop', [['', t('soil_previous_none')], ...options.crops.map(crop => [crop.key, crop.name])], '');
  field.select.addEventListener('change', async () => {
    fieldNote.textContent = '';
    if (!field.select.value) return;
    try {
      const history = await req(`/soil/fields/${enc(field.select.value)}/history`);
      if (history.previous_crop) {
        previous.select.value = history.previous_crop;
        const crop = options.crops.find(item => item.key === history.previous_crop);
        fieldNote.textContent = t('soil_previous_from_field', { crop: crop?.name || history.previous_crop, count: history.same_crop_seasons });
      }
    } catch { /* history is a convenience; the farmer can still pick the previous crop */ }
  });

  const card = el('fieldset', { class: 'connect-card drone-wide' }, el('legend', { text: t('soil_card_title') }), el('small', { class: 'drone-hint', text: t('soil_card_help') }));
  for (const [name, min, max, step] of SOIL_TEST_FIELDS) card.append(inputField(t(SOIL_TEST_LABELS[name]), { type: 'number', name, min, max, step, inputmode: 'decimal' }).wrapper);

  const submit = el('button', { class: 'button button-primary drone-wide', text: t('soil_submit'), attrs: { type: 'submit' } });
  const status = el('div', { attrs: { 'aria-live': 'polite' } });
  form.append(el('p', { class: 'connect-note drone-wide', text: t('soil_model_note') }), photo.wrapper, field.wrapper, soilGrid, season.wrapper, previous.wrapper, card, submit, status);

  const result = el('div', { class: 'connect-result' });
  const history = el('div');
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    values.soil_type = form.querySelector('input[name="soil_type"]:checked')?.value || '';
    if (!showErrors(form, validateSoil(values))) return;
    const body = new FormData();
    for (const key of ['soil_type', 'season', 'field_id', 'previous_crop', ...SOIL_TEST_FIELDS.map(item => item[0])]) {
      if (values[key] !== undefined && values[key] !== null && String(values[key]).trim() !== '') body.append(key, String(values[key]).trim());
    }
    if (values.photo) body.append('photo', values.photo, values.photo.name);
    submit.disabled = true; submit.textContent = t('soil_saving'); status.replaceChildren();
    try {
      const saved = await req('/soil/checks', { method: 'POST', body });
      renderResult(result, saved.recommendations);
      renderHistory(history);
    } catch (error) { status.replaceChildren(message(t('soil_failed', { reason: error.message }))); }
    finally { submit.disabled = false; submit.textContent = t('soil_submit'); }
  });

  root.replaceChildren(pageHead(t('soil_eyebrow'), t('soil_title'), t('soil_subtitle')), panel(null, form), result,
    panel(t('soil_history'), history));
  renderHistory(history);
}

// ---------------------------------------------------------------- agronomist connect
async function position() {
  if (!navigator.geolocation) return null;
  return new Promise(resolve => navigator.geolocation.getCurrentPosition(
    pos => resolve({ lat: pos.coords.latitude, lon: pos.coords.longitude }), () => resolve(null), { timeout: 8000, maximumAge: 600000 }));
}

function agronomistCard(item, urgentToggle) {
  const contact = channel => () => { req(`/agronomists/${enc(item.id)}/contact`, json('POST', { channel, urgent: urgentToggle.checked })).catch(() => {}); };
  const actions = el('div', { class: 'connect-actions' });
  const tel = telLink(item.phone);
  if (tel) actions.append(el('a', { class: 'button button-primary', text: t('ag_call'), attrs: { href: tel }, on: { click: contact('call') } }));
  const wa = whatsappLink(item.whatsapp || item.phone, whatsappMessage({ urgent: urgentToggle.checked }));
  if (wa) actions.append(el('a', { class: 'button button-secondary', text: t('ag_whatsapp'), attrs: { href: wa, target: '_blank', rel: 'noopener noreferrer' }, on: { click: event => {
    event.currentTarget.href = whatsappLink(item.whatsapp || item.phone, whatsappMessage({ urgent: urgentToggle.checked }));
    contact('whatsapp')();
  } } }));
  return el('article', { class: 'connect-agro' },
    el('div', { class: 'connect-agro-head' }, el('h3', { text: item.full_name }), badge(`✓ ${t('ag_verified')}`, 'ok')),
    el('p', { text: `${item.qualification} · ${item.organisation}` }),
    el('p', { class: 'farm-muted', text: [`${item.district}, ${item.state}`, distanceText(item.distance_km)].filter(Boolean).join(' · ') }),
    item.languages?.length ? el('p', { text: `${t('ag_languages')}: ${item.languages.join(', ')}` }) : null,
    item.crops?.length ? el('p', { text: `${t('ag_crops')}: ${item.crops.join(', ')}` }) : null,
    el('p', { text: `${t('ag_hours')}: ${item.available_hours}` }), actions);
}

function listingForm(existing, onSaved) {
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const fields = [
    ['full_name', 'ag_full_name'], ['qualification', 'ag_qualification'], ['organisation', 'ag_organisation'],
    ['credential_note', 'ag_credential_note', { wide: true }], ['phone', 'ag_phone', { type: 'tel', inputmode: 'tel' }],
    ['whatsapp', 'ag_whatsapp_number', { type: 'tel', inputmode: 'tel' }], ['languages', 'ag_languages_field'],
    ['crops', 'ag_crops_field'], ['district', 'ag_district'], ['state', 'ag_state'],
    ['latitude', 'ag_lat', { type: 'number', step: 'any', min: -90, max: 90 }], ['longitude', 'ag_lon', { type: 'number', step: 'any', min: -180, max: 180 }],
    ['available_hours', 'ag_hours_field', { wide: true }],
  ];
  for (const [name, label, extra = {}] of fields) {
    let value = existing?.[name];
    if (Array.isArray(value)) value = value.join(', ');
    form.append(inputField(t(label), { name, value, ...extra }).wrapper);
  }
  form.append(checkbox(t('ag_consent'), 'consent_to_share_contact', Boolean(existing?.consent_to_share_contact)).wrapper);
  const status = el('div', { attrs: { 'aria-live': 'polite' } });
  form.append(el('button', { class: 'button button-primary drone-wide', text: t('ag_save'), attrs: { type: 'submit' } }), status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    if (!showErrors(form, validateAgronomist(values))) return;
    try {
      const saved = await req(existing ? '/agronomists/me' : '/agronomists/register', json(existing ? 'PUT' : 'POST', agronomistPayload(values)));
      ctx.notify(t('ag_saved'));
      onSaved(saved);
    } catch (error) { status.replaceChildren(message(error.message)); }
  });
  return form;
}

async function renderMyListing(target) {
  let mine = null;
  try { mine = await req('/agronomists/me'); } catch (error) { if (error.status !== 404) { target.replaceChildren(message(error.message, 'warn')); return; } }
  const refresh = () => renderMyListing(target);
  if (!mine) {
    const holder = el('div');
    target.replaceChildren(el('h2', { text: t('ag_join_title') }), el('p', { text: t('ag_join_body') }),
      button(t('ag_join_button'), () => holder.replaceChildren(listingForm(null, refresh))), holder);
    return;
  }
  target.replaceChildren(...[el('h2', { text: t('ag_my_listing') }), el('p', { text: t('ag_status', { status: mine.verification_status }) }),
    mine.verification_note ? el('p', { class: 'farm-muted', text: mine.verification_note }) : null, listingForm(mine, refresh)].filter(Boolean));
}

async function renderAdminQueue(target) {
  let data;
  try { data = await req('/admin/agronomists?status=PENDING'); } catch (error) { target.replaceChildren(message(error.message, 'warn')); return; }
  if (!data.items.length) { target.replaceChildren(el('h2', { text: t('ag_admin_title') }), el('p', { text: t('ag_admin_none') })); return; }
  const rows = data.items.map(item => {
    const note = inputField(t('ag_admin_note'), { name: 'note', wide: true });
    const decide = decision => async () => {
      try { await req(`/admin/agronomists/${enc(item.id)}/verification`, json('POST', { decision, note: note.input.value.trim() || `${decision.toLowerCase()} by administrator` })); renderAdminQueue(target); }
      catch (error) { ctx.notify(error.message); }
    };
    return el('article', { class: 'connect-agro' }, el('h3', { text: item.full_name }),
      el('p', { text: `${item.qualification} · ${item.organisation}` }), el('p', { text: item.credential_note }),
      el('p', { class: 'farm-muted', text: `${item.district}, ${item.state} · ${item.phone}` }), note.wrapper,
      el('div', { class: 'connect-actions' }, button(t('ag_admin_verify'), decide('VERIFIED'), 'button button-primary'),
        button(t('ag_admin_reject'), decide('REJECTED')), button(t('ag_admin_suspend'), decide('SUSPENDED'), 'text-button')));
  });
  target.replaceChildren(el('h2', { text: t('ag_admin_title') }), ...rows);
}

async function renderAgronomists() {
  const root = section('agronomists');
  const urgent = checkbox(t('ag_urgent_toggle'), 'urgent');
  const urgentBox = el('div', { class: 'connect-urgent', attrs: { role: 'note' } },
    el('h2', { text: t('ag_urgent_title') }), el('p', { text: t('ag_urgent_body') }),
    el('a', { class: 'button button-primary', text: t('ag_call_kcc'), attrs: { href: `tel:${KCC.replace(/-/g, '')}` } }), urgent.wrapper);
  const list = el('div', { class: 'connect-agros' }, el('p', { class: 'drone-loading', text: t('ag_loading') }));
  const mine = panel(null);
  const admin = ctx.profile?.role === 'admin' ? panel(null) : null;
  root.replaceChildren(...[pageHead(t('ag_eyebrow'), t('ag_title'), t('ag_subtitle')), urgentBox, list, admin || mine]);
  if (admin) renderAdminQueue(admin); else renderMyListing(mine);

  const coords = await position();
  const params = new URLSearchParams({ limit: '20' });
  if (coords) { params.set('lat', coords.lat.toFixed(3)); params.set('lon', coords.lon.toFixed(3)); }
  try {
    const data = await req(`/agronomists?${params}`);
    list.replaceChildren(...(data.items.length ? data.items.map(item => agronomistCard(item, urgent.input)) : [message(t('ag_none'), 'warn')]));
  } catch (error) { list.replaceChildren(message(t('ag_failed', { reason: error.message }), 'warn')); }
}

function render(view) {
  if (view === 'soil') renderSoil();
  if (view === 'agronomists') renderAgronomists();
}

export function setupConnect({ api, profile, notify }) {
  ctx = { api, profile, notify };
  if (pending) { const view = pending; pending = null; render(view); }
}

export function showConnectRoute(view) {
  if (!CONNECT_VIEWS.has(view)) return;
  if (!ctx) { pending = view; return; }
  render(view);
}
