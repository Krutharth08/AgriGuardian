// Admin: manual verification of stores, operators and drones (§E.6), the order list, and the mission-log CSV.
// Treatment KB entries have no in-app review in v1 (§J open question 2): they are verified by editing the KB files.
import { ADMIN_DECISIONS, ORDER_STATUSES, inFlightMission, validateAdminDecision, validateReason } from './logic.js';
import { badge, checkbox, el, formatDateTime, loading, message, pageHead, panel, readForm, selectField, showErrors, t } from './dom.js';
import { orderList, renderOrderDetail, statusLabel } from './orders.js';
import { readPoint, verificationTone } from './partner-forms.js';
import { csvExportForm } from './operator.js';

const KINDS = ['store', 'operator', 'drone'];
const HIDDEN_KEYS = new Set(['id']);

function displayValue(key, value) {
  if (value === null || value === undefined || value === '') return t('value_not_provided');
  const point = (key === 'location' || key === 'base_location') ? readPoint(value) : null;
  if (point) return `${point.lat.toFixed(5)}, ${point.lon.toFixed(5)}`;
  if (typeof value === 'object') return JSON.stringify(value);
  if (/_at$/.test(key)) return formatDateTime(value);
  return String(value);
}

function submittedFields(item) {
  const list = el('dl', { class: 'drone-dl' });
  for (const [key, value] of Object.entries(item || {})) {
    if (HIDDEN_KEYS.has(key)) continue;
    list.append(el('dt', { text: key.replaceAll('_', ' ') }), el('dd', { text: displayValue(key, value) }));
  }
  return list;
}

function decisionForm(ctx, kind, item, onDone) {
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const decision = selectField(t('admin_decision'), 'decision', [['', t('choose')], ...ADMIN_DECISIONS.map(value => [value, t(`admin_decision_${value}`)])], '', { required: true });
  const note = el('textarea', { attrs: { name: 'note', maxlength: 2000, rows: 2, required: true, placeholder: t('admin_note_placeholder') } });
  const checked = checkbox(t(`admin_document_checked_${kind}`), 'document_checked');
  const submit = el('button', { class: 'button button-primary', text: t('admin_decide'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(decision.wrapper, el('label', { class: 'drone-wide' }, el('span', { text: t('admin_note') }), note, el('small', { class: 'drone-field-error', attrs: { 'data-error-for': 'note' } })), checked.wrapper, submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    if (!showErrors(form, validateAdminDecision(values).errors)) return;
    if (!window.confirm(t('admin_decide_confirm', { decision: t(`admin_decision_${values.decision}`) }))) return;
    submit.disabled = true; status.replaceChildren();
    try { await ctx.drone.adminDecide(kind, item.id, { decision: values.decision, note: values.note.trim(), document_checked: values.document_checked === true }); ctx.notify(t('admin_decided')); await onDone(); }
    catch (error) { status.replaceChildren(message(error.message)); submit.disabled = false; }
  });
  return form;
}

async function verificationQueue(ctx, state, rerender) {
  const box = panel(t('admin_verifications'));
  const kind = selectField(t('admin_kind'), 'kind', KINDS.map(value => [value, t(`admin_kind_${value}`)]), state.kind);
  const status = selectField(t('admin_status'), 'status', ['PENDING', 'VERIFIED', 'REJECTED'].map(value => [value, t(`verification_${value}`)]), state.status);
  const change = () => { state.kind = kind.select.value; state.status = status.select.value; rerender(); };
  kind.select.addEventListener('change', change); status.select.addEventListener('change', change);
  box.append(el('div', { class: 'drone-inline' }, kind.wrapper, status.wrapper), el('p', { class: 'drone-hint', text: t('admin_verify_help') }));
  let items;
  try { items = await ctx.drone.adminVerifications(state.kind, state.status); }
  catch (error) { box.append(message(error.message)); return box; }
  if (!items.length) { box.append(el('p', { text: t('admin_queue_empty') })); return box; }
  for (const item of items) {
    const title = item.business_name || item.full_name || [item.uin, item.make_model].filter(Boolean).join(' · ') || item.id;
    box.append(el('article', { class: 'drone-card' },
      el('h3', { text: title }),
      el('div', { class: 'drone-status-line' }, badge(item.suspended_at ? t('verification_SUSPENDED') : ['PENDING', 'VERIFIED', 'REJECTED'].includes(item.verification_status) ? t(`verification_${item.verification_status}`) : String(item.verification_status || '–'), verificationTone(item.verification_status, item.suspended_at))),
      el('details', {}, el('summary', { text: t('admin_submitted_fields') }), submittedFields(item)),
      decisionForm(ctx, state.kind, item, rerender)));
  }
  return box;
}

async function ordersPanel(ctx, state, rerender) {
  const box = panel(t('admin_orders'));
  const status = selectField(t('admin_status'), 'order_status', [['', t('admin_all_statuses')], ...ORDER_STATUSES.map(value => [value, statusLabel(value)])], state.orderStatus);
  status.select.addEventListener('change', () => { state.orderStatus = status.select.value; rerender(); });
  box.append(status.wrapper);
  try { box.append(orderList(await ctx.drone.adminOrders(state.orderStatus || undefined), order => `#admin-drone/order/${encodeURIComponent(order.id)}`, t('admin_orders_empty'))); }
  catch (error) { box.append(message(error.message)); }
  return box;
}

/** QA-02: an admin can take a stuck in-flight mission out of flight, with a reason. */
function abortPanel(ctx, order, rerender) {
  const mission = inFlightMission(order);
  if (!mission) return [];
  const box = panel(t('admin_abort_title'), el('p', { class: 'drone-hint', text: t('admin_abort_help') }));
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const reason = el('textarea', { attrs: { name: 'reason', maxlength: 1000, rows: 2, required: true } });
  const submit = el('button', { class: 'button button-secondary drone-danger', text: t('admin_abort_button'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(el('label', { class: 'drone-wide' }, el('span', { text: t('admin_abort_reason') }), reason, el('small', { class: 'drone-field-error', attrs: { 'data-error-for': 'reason' } })), submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    if (!showErrors(form, validateReason(values).errors)) return;
    if (!window.confirm(t('admin_abort_confirm'))) return;
    submit.disabled = true; status.replaceChildren();
    try { await ctx.drone.adminAbortMission(mission.id, values.reason.trim()); ctx.notify(t('admin_aborted')); await rerender(); }
    catch (error) { status.replaceChildren(message(error.message)); submit.disabled = false; }
  });
  box.append(form);
  return [box];
}

const adminState = { kind: 'store', status: 'PENDING', orderStatus: '' };

/** #admin-drone, #admin-drone/order/<id>, #admin-drone/mission/<id> */
export async function renderAdminDroneRoute(target, ctx, params, { renderMission }) {
  const head = pageHead(t('admin_drone_eyebrow'), t('admin_drone_title'), t('admin_drone_subtitle'));
  if (ctx.profile?.role !== 'admin') { target.replaceChildren(head, message(t('admin_only'), 'info')); return; }
  if (params[0] === 'order' && params[1]) { await renderOrderDetail(target, ctx, params[1], { context: 'admin', backHref: '#admin-drone', extras: abortPanel }); return; }
  if (params[0] === 'mission' && params[1]) { await renderMission(target, ctx, params[1], { context: 'admin', backHref: '#admin-drone' }); return; }
  loading(target);
  const rerender = () => renderAdminDroneRoute(target, ctx, params, { renderMission });
  const [queue, orders] = await Promise.all([verificationQueue(ctx, adminState, rerender), ordersPanel(ctx, adminState, rerender)]);
  target.replaceChildren(head, queue, orders,
    csvExportForm(query => ctx.drone.adminExportCsv(query), { title: t('csv_title_admin') }),
    panel(t('admin_kb_title'), el('p', { text: t('admin_kb_help') })));
}
