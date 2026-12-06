// Treatment orders: farmer list, the shared order detail (farmer/store/operator/admin views),
// status timeline, cancel, retry matching and feedback (§C.2, §E.3).
import { cancelledFrom, doseRangeText, EFFICACY_VALUES, OPERATOR_DOSE_SENTENCE, orderActions, orderContext, orderHref, orderStatusKey, orderStatusTone, orderSteps, sprayModeBanner, validateFeedback, validateReason, validateRetryRadius } from './logic.js';
import { badge, button, definitionList, el, formatDateTime, inputField, loading, message, pageHead, panel, readForm, selectField, shortId, showErrors, t } from './dom.js';
import { createBaseMap, drawMission } from './missions-map.js';

export function statusLabel(status) {
  const key = orderStatusKey(status);
  return key ? t(key) : String(status || t('value_not_provided'));
}

export function statusBadge(status) {
  return badge(statusLabel(status), orderStatusTone(status));
}

export function missionStatusLabel(status) {
  const known = ['DRAFT', 'APPROVED', 'IN_FLIGHT', 'COMPLETED', 'ABORTED', 'SUPERSEDED'];
  return known.includes(status) ? t(`mission_status_${status}`) : String(status || t('value_not_provided'));
}

function roleLabel(role) {
  return ['farmer', 'store', 'operator', 'admin', 'system'].includes(role) ? t(`role_${role}`) : String(role || t('role_system'));
}

/** Progress stepper for an order. */
export function orderStepper(status, previousStatus) {
  const list = el('ol', { class: 'drone-steps', attrs: { 'aria-label': t('order_progress') } });
  for (const step of orderSteps(status, previousStatus)) {
    const suffix = step.state === 'blocked' ? ` — ${statusLabel(status)}` : step.state === 'cancelled' ? ` — ${t('order_status_CANCELLED')}` : '';
    list.append(el('li', { class: `drone-step drone-step-${step.state}`, attrs: { 'aria-current': step.state === 'current' ? 'step' : null } }, el('span', { class: 'drone-step-dot', attrs: { 'aria-hidden': 'true' } }), el('span', { text: statusLabel(step.status) + suffix })));
  }
  return list;
}

function timelinePanel(entries) {
  const box = panel(t('order_timeline'));
  if (!Array.isArray(entries) || !entries.length) { box.append(el('p', { text: t('order_timeline_empty') })); return box; }
  const sorted = [...entries].sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)));
  const list = el('ol', { class: 'drone-timeline' });
  for (const entry of sorted) {
    const transition = entry.from_status ? `${statusLabel(entry.from_status)} → ${statusLabel(entry.to_status)}` : statusLabel(entry.to_status);
    list.append(el('li', {}, el('time', { text: formatDateTime(entry.created_at) }), el('b', { text: transition }), el('small', { text: t('order_timeline_by', { role: roleLabel(entry.actor_role) }) }), entry.reason ? el('p', { text: entry.reason }) : null));
  }
  box.append(list);
  return box;
}

function partyRows(order) {
  const rows = [];
  rows.push([t('order_farmer'), order.farmer ? [order.farmer.name, order.farmer.phone].filter(Boolean).join(' · ') || t('value_not_provided') : t('order_not_shared')]);
  rows.push([t('order_store'), order.store ? [order.store.business_name, order.store.licence_number ? t('order_licence', { number: order.store.licence_number }) : null, order.store.phone].filter(Boolean).join(' · ') : t('order_not_assigned')]);
  rows.push([t('order_operator'), order.operator ? [order.operator.full_name, order.operator.rpc_number ? t('order_rpc', { number: order.operator.rpc_number }) : null, order.operator.phone].filter(Boolean).join(' · ') : t('order_not_assigned')]);
  rows.push([t('order_drone'), order.drone ? [order.drone.uin ? t('order_uin', { uin: order.drone.uin }) : null, order.drone.make_model].filter(Boolean).join(' · ') : t('order_not_assigned')]);
  return rows;
}

function productPanel(order) {
  const product = order.product || {};
  const dose = doseRangeText(product.label_dose);
  return panel(t('order_treatment'),
    definitionList([
      [t('order_crop'), order.crop_name ?? null],
      [t('order_condition'), order.target_condition ?? null],
      [t('treatment_active_ingredient'), product.active_ingredient ?? null],
      [t('treatment_formulation'), product.formulation ?? null],
      [t('treatment_label_dose'), dose],
    ]),
    el('p', { class: 'safety-note', text: OPERATOR_DOSE_SENTENCE, attrs: { role: 'note' } }));
}

function fieldPanel(order) {
  const field = order.field || {};
  const box = panel(t('order_field'), definitionList([
    [t('order_area'), typeof field.area_ha === 'number' ? `${field.area_ha.toFixed(2)} ha` : null],
    [t('order_location'), [field.village, field.district, field.state].filter(Boolean).join(', ') || null],
    [t('order_centroid'), Array.isArray(field.centroid) ? field.centroid.map(value => Number(value).toFixed(4)).join(', ') : undefined],
  ]));
  if (field.boundary) {
    const holder = el('div');
    box.append(holder);
    const map = createBaseMap(holder);
    if (map) drawMission(map, { boundary: field.boundary });
  }
  return box;
}

function loadPanel(load) {
  if (!load) return null;
  const quantity = load.quantity_value != null ? `${load.quantity_value} ${load.quantity_unit || ''}`.trim() : null;
  return panel(t('order_chemical_load'), definitionList([
    [t('load_batch'), load.batch_number ?? null],
    [t('load_quantity'), quantity],
    [t('load_expiry'), load.expiry_date ?? null],
    [t('load_confirmed_at'), load.confirmed_at ? formatDateTime(load.confirmed_at) : null],
  ]));
}

export function missionLink(context, order, mission) {
  if (context === 'farmer') return `#orders/${encodeURIComponent(order.id)}/mission/${encodeURIComponent(mission.id)}`;
  if (context === 'operator') return `#operator/mission/${encodeURIComponent(mission.id)}`;
  if (context === 'admin') return `#admin-drone/mission/${encodeURIComponent(mission.id)}`;
  return null;
}

function missionsPanel(order, context) {
  const missions = Array.isArray(order.missions) ? order.missions : [];
  const box = panel(t('order_missions'));
  if (!missions.length) { box.append(el('p', { text: t('order_missions_empty') })); return box; }
  for (const mission of missions) {
    const banner = sprayModeBanner(mission);
    const href = missionLink(context, order, mission);
    const row = el('div', { class: 'drone-row' },
      el('div', {}, el('b', { text: `${t(`mission_type_${mission.mission_type === 'survey' ? 'survey' : 'spray'}`)} · ${shortId(mission.id)}` }), el('small', { text: mission.mission_type === 'spray' ? (banner.notice || t(banner.key)) : t('mode_survey') })),
      badge(missionStatusLabel(mission.status), mission.status === 'SUPERSEDED' || mission.status === 'ABORTED' ? 'muted' : mission.status === 'COMPLETED' ? 'ok' : 'info'),
      href ? el('a', { class: 'button button-secondary', text: t('mission_open'), attrs: { href } }) : null);
    box.append(row);
  }
  return box;
}

function cancelForm(ctx, order, rerender) {
  const box = panel(t('order_cancel_title'));
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const reason = el('textarea', { attrs: { name: 'reason', maxlength: 1000, rows: 2, required: true } });
  form.append(el('label', { class: 'drone-wide' }, el('span', { text: t('order_cancel_reason') }), reason, el('small', { class: 'drone-field-error', attrs: { 'data-error-for': 'reason' } })));
  if (order.status === 'CHEMICAL_LOADED') form.append(el('p', { class: 'safety-note drone-wide', text: t('order_cancel_loaded_warning') }));
  const submit = el('button', { class: 'button button-secondary drone-danger', text: t('order_cancel_button'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    if (!showErrors(form, validateReason(values).errors)) return;
    if (!window.confirm(t('order_cancel_confirm'))) return;
    submit.disabled = true; status.replaceChildren();
    try { await ctx.drone.cancelOrder(order.id, values.reason.trim()); ctx.notify(t('order_cancelled_toast')); await rerender(); }
    catch (error) { status.replaceChildren(message(error.message)); submit.disabled = false; }
  });
  box.append(form);
  return box;
}

function retryForm(ctx, order, rerender) {
  const box = panel(t('order_retry_title'), el('p', { text: t(order.status === 'NO_STORE_AVAILABLE' ? 'order_no_store_help' : 'order_no_operator_help') }));
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const radius = inputField(t('order_search_radius'), { type: 'number', name: 'search_radius_km', min: 1, max: 100, step: 1, value: Math.min(100, Number(order.search_radius_km) || 25), required: true, hint: t('order_search_radius_hint') });
  const submit = el('button', { class: 'button button-primary', text: t('order_retry_button'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(radius.wrapper, submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    if (!showErrors(form, validateRetryRadius(values).errors)) return;
    submit.disabled = true; status.replaceChildren();
    try { await ctx.drone.retryMatching(order.id, Number(values.search_radius_km)); ctx.notify(t('order_retry_toast')); await rerender(); }
    catch (error) { status.replaceChildren(message(error.message)); submit.disabled = false; }
  });
  box.append(form);
  return box;
}

function feedbackForm(ctx, order, rerender) {
  const box = panel(t('feedback_title'), el('p', { text: t('feedback_help') }));
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const rating = selectField(t('feedback_rating'), 'rating', [['', t('choose')], ...[5, 4, 3, 2, 1].map(value => [String(value), t(`feedback_rating_${value}`)])], '', { required: true });
  const efficacy = selectField(t('feedback_efficacy'), 'efficacy', [['', t('choose')], ...EFFICACY_VALUES.map(value => [value, t(`efficacy_${value}`)])], '', { required: true });
  const followUp = selectField(t('feedback_follow_up'), 'follow_up_analysis_id', [['', t('feedback_follow_up_none')]], '');
  const comment = el('textarea', { attrs: { name: 'comment', maxlength: 2000, rows: 3 } });
  const submit = el('button', { class: 'button button-primary', text: t('feedback_submit'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(rating.wrapper, efficacy.wrapper, followUp.wrapper, el('label', { class: 'drone-wide' }, el('span', { text: t('feedback_comment') }), comment, el('small', { class: 'drone-field-error', attrs: { 'data-error-for': 'comment' } })), submit, status);
  // Optional link to a later analysis of the same field (the farmer's own records only).
  ctx.api.getAnalyses().then(analyses => {
    for (const item of analyses || []) {
      if (item.field_id !== order.field?.id || String(item.status).toLowerCase() !== 'completed' || Date.parse(item.created_at) < Date.parse(order.created_at)) continue;
      followUp.select.add(new Option(`${formatDateTime(item.created_at)} · ${item.abstained ? t('analysis_abstained_short') : item.disease_name || item.health_status || '–'}`, item.id));
    }
  }).catch(() => { /* the follow-up link is optional */ });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    if (!showErrors(form, validateFeedback(values).errors)) return;
    submit.disabled = true; status.replaceChildren();
    try {
      await ctx.drone.orderFeedback(order.id, { rating: Number(values.rating), efficacy: values.efficacy, comment: values.comment.trim() || null, follow_up_analysis_id: values.follow_up_analysis_id || null });
      ctx.notify(t('feedback_thanks')); await rerender();
    } catch (error) {
      status.replaceChildren(message(error.status === 409 ? t('feedback_already') : error.message));
      submit.disabled = error.status === 409;
    }
  });
  box.append(form);
  return box;
}

function statusBanner(order, previousStatus) {
  const status = order.status;
  if (status === 'NO_STORE_AVAILABLE') return message(t('order_banner_no_store'), 'warn');
  if (status === 'NO_OPERATOR_AVAILABLE') return message(t('order_banner_no_operator'), 'warn');
  if (status === 'CANCELLED') return message([t('order_banner_cancelled', { from: previousStatus ? statusLabel(previousStatus) : t('value_not_provided') }), order.cancel_reason ? t('order_banner_cancel_reason', { reason: order.cancel_reason }) : null].filter(Boolean).join(' '), 'warn');
  if (status === 'IN_FLIGHT') return message(t('order_banner_in_flight'), 'info');
  if (status === 'FLIGHT_COMPLETED') return message(t('order_banner_completed'), 'info');
  return null;
}

/**
 * Render one order into target. context: 'farmer' | 'store' | 'operator' | 'admin'.
 * extras(order, ctx, rerender) may return extra panels for the context (store load form, operator missions).
 */
export async function renderOrderDetail(target, ctx, orderId, { context = 'farmer', backHref = '#orders', extras } = {}) {
  loading(target);
  const rerender = () => renderOrderDetail(target, ctx, orderId, { context, backHref, extras });
  let order;
  try { order = await ctx.drone.getOrder(orderId); }
  catch (error) {
    target.replaceChildren(pageHead(null, t('order_title_unknown'), null, el('a', { class: 'button button-secondary', text: t('back'), attrs: { href: backHref } })), message(error.status === 404 ? t('order_not_found') : error.message));
    return;
  }
  let timeline = null; let timelineError = null;
  try { timeline = await ctx.drone.orderTimeline(orderId); } catch (error) { timelineError = error.message; }
  const previousStatus = cancelledFrom(timeline);
  const actions = orderActions(order, context);
  const refresh = button(t('refresh'), () => rerender());
  const nodes = [
    pageHead(t('order_eyebrow'), t('order_title', { id: shortId(order.id) }), t('order_created', { when: formatDateTime(order.created_at) }), el('a', { class: 'button button-secondary', text: t('back'), attrs: { href: backHref } }), refresh),
    el('div', { class: 'drone-status-line' }, statusBadge(order.status)),
    statusBanner(order, previousStatus),
    orderStepper(order.status, previousStatus),
  ];
  if (actions.retry && (order.status === 'NO_STORE_AVAILABLE' || order.status === 'NO_OPERATOR_AVAILABLE')) nodes.push(retryForm(ctx, order, rerender));
  if (actions.feedback) nodes.push(feedbackForm(ctx, order, rerender));
  if (extras) { try { nodes.push(...(await extras(order, ctx, rerender) || [])); } catch (error) { nodes.push(message(error.message)); } }
  nodes.push(el('div', { class: 'drone-grid' }, productPanel(order), panel(t('order_parties'), definitionList(partyRows(order)))));
  nodes.push(fieldPanel(order));
  const load = loadPanel(order.chemical_load);
  if (load) nodes.push(load);
  if (context !== 'store') nodes.push(missionsPanel(order, context));
  nodes.push(timelineError ? panel(t('order_timeline'), message(timelineError)) : timelinePanel(timeline));
  if (actions.cancel) nodes.push(cancelForm(ctx, order, rerender));
  target.replaceChildren(...nodes.filter(Boolean));
}

/** A compact list of orders; each row links to hrefFor(order). */
export function orderList(orders, hrefFor, emptyText) {
  if (!Array.isArray(orders) || !orders.length) return el('p', { class: 'product-empty-state', text: emptyText });
  const list = el('div', { class: 'drone-list' });
  for (const order of orders) {
    list.append(el('a', { class: 'drone-row drone-row-link', attrs: { href: hrefFor(order) } },
      el('div', {}, el('b', { text: [order.crop_name, order.target_condition].filter(Boolean).join(' · ') || t('order_title', { id: shortId(order.id) }) }),
        el('small', { text: [order.product?.active_ingredient, order.field?.district, formatDateTime(order.created_at), `#${shortId(order.id)}`].filter(Boolean).join(' · ') })),
      statusBadge(order.status)));
  }
  return list;
}

/** #orders (farmer list) and #orders/<id>[/mission/<missionId>]. */
export async function renderOrdersRoute(target, ctx, params, { renderMission }) {
  const [orderId, sub, missionId] = params;
  if (orderId && sub === 'mission' && missionId) { await renderMission(target, ctx, missionId, { context: 'farmer', backHref: `#orders/${encodeURIComponent(orderId)}` }); return; }
  if (orderId) { await renderOrderDetail(target, ctx, orderId, { context: 'farmer', backHref: '#orders' }); return; }
  loading(target);
  const head = pageHead(t('orders_eyebrow'), t('orders_title'), t('orders_subtitle'), el('a', { class: 'button button-secondary', text: t('orders_new_video'), attrs: { href: '#video' } }), el('a', { class: 'button button-secondary', text: t('orders_open_history'), attrs: { href: '#health' } }));
  const pushSlot = el('div');
  let content;
  try {
    const orders = await ctx.drone.listOrders();
    // GET /orders also returns orders the caller serves as a store or operator; each opens in its own view.
    const own = orders.filter(order => orderContext(order, 'farmer') === 'farmer');
    content = panel(t('orders_mine'), orderList(own, order => orderHref(order, 'farmer'), t('orders_empty')));
    if (own.length < orders.length) content.append(el('p', { class: 'drone-hint', text: t('orders_role_scoped') }));
  } catch (error) { content = panel(t('orders_mine'), message(error.message)); }
  const help = panel(t('orders_how_title'), el('ol', { class: 'drone-how' }, ...['orders_how_1', 'orders_how_2', 'orders_how_3', 'orders_how_4'].map(key => el('li', { text: t(key) }))));
  target.replaceChildren(head, pushSlot, content, help);
  ctx.renderPushControl?.(pushSlot);
}

