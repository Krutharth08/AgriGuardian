// Agro-chemical store dashboard (§B, §E.4): registration/profile, stock, offers inbox, accepted orders and load confirmation.
import { isNoProfileError, orderActions, orderContext, QUANTITY_UNITS, validateChemicalLoad, validateStoreProfile } from './logic.js';
import { button, checkbox, el, inputField, loading, message, pageHead, panel, readForm, selectField, showErrors, t } from './dom.js';
import { locationField, offerCard, offerError, readPoint, verificationPanel } from './partner-forms.js';
import { renderOrderDetail } from './orders.js';
import { countdownBadge, inboxCounts, newRequestBanner, orderTabs, startCountdowns, startLiveRefresh, stockSearch, summaryTiles } from './inbox.js';

const LICENCE_FIELDS = ['licence_number', 'licence_issuing_authority', 'licence_valid_until', 'location'];

function storeForm(ctx, profile, onSaved) {
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  form.append(el('h2', { text: profile ? t('store_edit_title') : t('store_register_title') }));
  if (!profile) form.append(el('p', { class: 'drone-wide drone-hint', text: t('store_register_help') }));
  else form.append(el('p', { class: 'drone-wide safety-note', text: t('store_edit_reverify') }));
  const fields = [
    inputField(t('store_business_name'), { name: 'business_name', maxlength: 150, required: true, value: profile?.business_name }),
    inputField(t('store_licence_number'), { name: 'licence_number', maxlength: 80, required: true, value: profile?.licence_number }),
    inputField(t('store_licence_authority'), { name: 'licence_issuing_authority', maxlength: 150, required: true, value: profile?.licence_issuing_authority }),
    inputField(t('store_licence_valid_until'), { type: 'date', name: 'licence_valid_until', required: true, value: profile?.licence_valid_until }),
    inputField(t('contact_phone'), { type: 'tel', name: 'contact_phone', maxlength: 32, required: true, value: profile?.contact_phone, autocomplete: 'tel' }),
    inputField(t('address'), { name: 'address', maxlength: 1000, required: true, value: profile?.address, wide: true }),
    inputField(t('district'), { name: 'district', maxlength: 100, required: true, value: profile?.district }),
    inputField(t('state'), { name: 'state', maxlength: 100, required: true, value: profile?.state }),
    inputField(t('service_radius_km'), { type: 'number', name: 'service_radius_km', min: 1, max: 100, step: 1, required: true, value: profile?.service_radius_km ?? 25, hint: t('service_radius_store_hint') }),
  ];
  const location = locationField(t('store_location'), 'location', profile?.location);
  const submit = el('button', { class: 'button button-primary', text: profile ? t('save_changes') : t('store_register_button'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(...fields.map(field => field.wrapper), location.wrapper, submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const raw = readForm(form);
    const values = {
      business_name: raw.business_name.trim(), licence_number: raw.licence_number.trim(), licence_issuing_authority: raw.licence_issuing_authority.trim(),
      licence_valid_until: raw.licence_valid_until, contact_phone: raw.contact_phone.trim(), address: raw.address.trim(), district: raw.district.trim(), state: raw.state.trim(),
      location: location.read(), service_radius_km: raw.service_radius_km,
    };
    if (!showErrors(form, validateStoreProfile(values).errors)) return;
    const payload = { ...values, service_radius_km: Number(values.service_radius_km) };
    if (profile) {
      const before = readPoint(profile.location);
      const changesLicence = LICENCE_FIELDS.some(name => name === 'location' ? (before?.lat !== payload.location.lat || before?.lon !== payload.location.lon) : String(profile[name] ?? '') !== String(payload[name]));
      if (changesLicence && profile.verification_status === 'VERIFIED' && !window.confirm(t('store_reverify_confirm'))) return;
    }
    submit.disabled = true; status.replaceChildren();
    try {
      if (profile) await ctx.drone.storeUpdate(payload); else await ctx.drone.storeRegister(payload);
      ctx.notify(profile ? t('saved') : t('store_registered'));
      await ctx.refreshProfiles();
      await onSaved();
    } catch (error) { status.replaceChildren(message(error.status === 409 ? `${t('register_conflict')} ${error.message}` : error.message)); submit.disabled = false; }
  });
  return form;
}

async function stockPanel(ctx) {
  const box = panel(t('stock_title'), el('p', { class: 'drone-hint', text: t('stock_help') }));
  let products; let stock;
  try { [products, stock] = await Promise.all([ctx.drone.treatmentProducts(), ctx.drone.storeStock()]); }
  catch (error) { box.append(message(error.message)); return box; }
  if (!Array.isArray(products) || !products.length) { box.append(message(t('stock_no_products'), 'info')); return box; }
  const inStock = new Map((stock || []).map(item => [item.product_key, item]));
  // Ticks live in `state`, not in the DOM, so a search that hides some products never clears their stock.
  const state = new Map(products.map(product => [product.product_key, Boolean(inStock.get(product.product_key)?.in_stock)]));
  const form = el('form', { class: 'drone-stock' });
  const renderGroup = items => items.map(product => {
    const current = inStock.get(product.product_key);
    const box2 = checkbox([product.active_ingredient, product.formulation, product.trade_name].filter(Boolean).join(' · ') || product.product_key, product.product_key, state.get(product.product_key));
    box2.input.addEventListener('change', () => state.set(product.product_key, box2.input.checked));
    box2.wrapper.append(el('small', { class: 'drone-hint', text: [product.target_condition, current?.updated_at ? t('stock_updated', { when: new Date(current.updated_at).toLocaleDateString() }) : null].filter(Boolean).join(' · ') }));
    return box2.wrapper;
  });
  const search = stockSearch(products, renderGroup);
  const save = el('button', { class: 'button button-primary', text: t('stock_save'), attrs: { type: 'submit' } });
  const status = el('div');
  form.append(search.input, search.list, save, status);
  form.addEventListener('submit', async event => {
    event.preventDefault(); save.disabled = true; status.replaceChildren();
    const items = products.map(product => ({ product_key: product.product_key, in_stock: state.get(product.product_key) === true }));
    try { await ctx.drone.storeStockSave(items); status.replaceChildren(message(t('stock_saved'), 'info')); }
    catch (error) { status.replaceChildren(message(error.message)); }
    finally { save.disabled = false; }
  });
  box.append(form);
  return box;
}

function offersPanel(ctx, offers, offersError, rerender) {
  const box = panel(t('offers_title'), el('p', { class: 'drone-hint', text: t('store_offers_help') }));
  if (offersError) { box.append(offerError(offersError)); return box; }
  if (!offers.length) { box.append(el('p', { text: t('offers_empty') })); return box; }
  for (const offer of offers) {
    const status = el('div');
    const accept = button(t('offer_accept'), async () => {
      if (!window.confirm(t('store_offer_accept_confirm'))) return;
      accept.disabled = true; decline.disabled = true;
      try { const order = await ctx.drone.storeAccept(offer.offer_id); ctx.notify(t('offer_accepted')); location.hash = `#store/order/${encodeURIComponent(order?.id || offer.order_id)}`; }
      catch (error) { status.replaceChildren(offerError(error)); if (error.detail?.code === 'offer_expired') setTimeout(rerender, 1500); else { accept.disabled = false; decline.disabled = false; } }
    }, 'button button-primary');
    const decline = button(t('offer_decline'), async () => {
      const reason = window.prompt(t('offer_decline_reason'), '');
      if (reason === null) return;
      accept.disabled = true; decline.disabled = true;
      try { await ctx.drone.storeDecline(offer.offer_id, reason.trim().slice(0, 300) || null); ctx.notify(t('offer_declined')); await rerender(); }
      catch (error) { status.replaceChildren(offerError(error)); accept.disabled = false; decline.disabled = false; }
    });
    box.append(offerCard(offer, countdownBadge(offer.expires_at), accept, decline, status));
  }
  return box;
}

function loadForm(ctx, order, rerender) {
  const box = panel(t('load_title'), el('p', { text: t('load_help') }));
  const droneId = order.drone?.id || order.drone_id || '';
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const hidden = el('input', { attrs: { type: 'hidden', name: 'drone_id' } }); hidden.value = droneId;
  const today = new Date().toISOString().slice(0, 10);
  const fields = [
    inputField(t('load_batch'), { name: 'batch_number', maxlength: 80, required: true }),
    inputField(t('load_quantity'), { type: 'number', name: 'quantity_value', min: 0, step: 'any', required: true, inputmode: 'decimal' }),
  ];
  const unit = selectField(t('load_unit'), 'quantity_unit', [['', t('choose')], ...QUANTITY_UNITS.map(value => [value, value])], '', { required: true });
  const made = inputField(t('load_manufacture_date'), { type: 'date', name: 'manufacture_date', max: today });
  const expiry = inputField(t('load_expiry'), { type: 'date', name: 'expiry_date', min: today, required: true });
  const confirm = checkbox(t('load_confirm', { product: order.product?.active_ingredient || order.product?.product_key || '–', uin: order.drone?.uin || t('value_not_provided') }), 'confirm');
  const submit = el('button', { class: 'button button-primary', text: t('load_submit'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(hidden, ...fields.map(field => field.wrapper), unit.wrapper, made.wrapper, expiry.wrapper, confirm.wrapper, el('small', { class: 'drone-field-error drone-wide', attrs: { 'data-error-for': 'drone_id' } }), submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    if (!showErrors(form, validateChemicalLoad(values).errors)) return;
    submit.disabled = true; status.replaceChildren();
    try {
      await ctx.drone.confirmLoad(order.id, { expected_version: order.version, drone_id: values.drone_id, batch_number: values.batch_number.trim(), quantity_value: Number(values.quantity_value), quantity_unit: values.quantity_unit, manufacture_date: values.manufacture_date || null, expiry_date: values.expiry_date });
      ctx.notify(t('load_done')); await rerender();
    } catch (error) { status.replaceChildren(message(error.message)); submit.disabled = false; }
  });
  box.append(form);
  return box;
}

/** #store, #store/order/<id> */
export async function renderStoreRoute(target, ctx, params) {
  if (params[0] === 'order' && params[1]) {
    await renderOrderDetail(target, ctx, params[1], {
      context: 'store', backHref: '#store',
      extras: order => {
        if (orderActions(order, 'store').load) return [loadForm(ctx, order, () => renderStoreRoute(target, ctx, params))];
        if (order.status === 'OPERATOR_ASSIGNED' || order.status === 'AWAITING_OPERATOR') return [message(t('load_wait_plan'), 'info')];
        return [];
      },
    });
    return;
  }
  loading(target);
  const rerender = () => renderStoreRoute(target, ctx, params);
  const head = pageHead(t('store_eyebrow'), t('store_title'), t('store_subtitle'));
  if (ctx.profile?.role === 'admin') { target.replaceChildren(head, message(t('register_admin_blocked'), 'info')); return; }
  let profile = null;
  try { profile = await ctx.drone.storeMe(); }
  catch (error) { if (!isNoProfileError(error)) { target.replaceChildren(head, message(error.message)); return; } }
  if (!profile) {
    if (ctx.profiles?.operator) { target.replaceChildren(head, message(t('register_store_has_operator'), 'info')); return; }
    target.replaceChildren(head, storeForm(ctx, null, rerender));
    return;
  }
  const pushSlot = el('div');
  const nodes = [head, pushSlot, verificationPanel(profile, 'store')];
  const verified = profile.verification_status === 'VERIFIED' && !profile.suspended_at;
  if (verified) {
    let offers = []; let offersError = null; let orders = []; let ordersError = null;
    await Promise.all([
      ctx.drone.storeOffers('OFFERED').then(value => { offers = value || []; }, error => { offersError = error; }),
      ctx.drone.listOrders().then(value => { orders = (value || []).filter(order => orderContext(order, 'store') === 'store'); }, error => { ordersError = error; }),
    ]);
    const bannerSlot = el('div');
    nodes.push(bannerSlot, summaryTiles(inboxCounts(offers, orders, 'store')), offersPanel(ctx, offers, offersError, rerender));
    nodes.push(ordersError ? panel(t('store_accepted_title'), message(ordersError.message)) : orderTabs(orders, 'store', order => `#store/order/${encodeURIComponent(order.id)}`));
    startLiveRefresh('#store', () => ctx.drone.storeOffers('OFFERED'), offers.map(offer => offer.offer_id),
      count => bannerSlot.replaceChildren(newRequestBanner(count, rerender)));
  } else nodes.push(panel(t('offers_title'), message(t('offers_after_verification'), 'info')));
  nodes.push(await stockPanel(ctx));
  const editHolder = el('div');
  const edit = button(t('store_edit_title'), () => { edit.remove(); editHolder.replaceChildren(storeForm(ctx, profile, rerender)); });
  nodes.push(panel(t('profile_title'), edit, editHolder));
  target.replaceChildren(...nodes);
  ctx.renderPushControl?.(pushSlot);
  startCountdowns('#store');
}
