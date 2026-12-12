// Licensed drone operator dashboard (§B, §E.5, §E.7): registration, drones, offers, assigned orders,
// mission generation and mission-log CSV export. The mission page itself is in ./mission.js.
import { isNoProfileError, orderActions, orderContext, validateDrone, validateOperatorProfile } from './logic.js';
import { badge, button, checkbox, definitionList, el, inputField, loading, message, pageHead, panel, readForm, selectField, shortId, showErrors, t } from './dom.js';
import { locationField, offerCard, offerError, readPoint, verificationPanel, verificationTone } from './partner-forms.js';
import { renderOrderDetail } from './orders.js';
import { countdownBadge, inboxCounts, newRequestBanner, orderTabs, startCountdowns, startLiveRefresh, summaryTiles } from './inbox.js';
import { knownSpotMaps, spotStatusLabel } from './mission.js';

function operatorForm(ctx, profile, onSaved) {
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  form.append(el('h2', { text: profile ? t('operator_edit_title') : t('operator_register_title') }));
  form.append(el('p', { class: 'drone-wide ' + (profile ? 'safety-note' : 'drone-hint'), text: profile ? t('operator_edit_reverify') : t('operator_register_help') }));
  const fields = [
    inputField(t('operator_full_name'), { name: 'full_name', maxlength: 150, required: true, value: profile?.full_name, autocomplete: 'name' }),
    inputField(t('operator_rpc_number'), { name: 'rpc_number', maxlength: 80, required: true, value: profile?.rpc_number }),
    inputField(t('operator_rpc_category'), { name: 'rpc_category', maxlength: 40, value: profile?.rpc_category }),
    inputField(t('operator_rpc_valid_until'), { type: 'date', name: 'rpc_valid_until', required: true, value: profile?.rpc_valid_until }),
    inputField(t('operator_rpto_name'), { name: 'rpto_name', maxlength: 150, value: profile?.rpto_name }),
    inputField(t('contact_phone'), { type: 'tel', name: 'contact_phone', maxlength: 32, required: true, value: profile?.contact_phone, autocomplete: 'tel' }),
    inputField(t('service_radius_km'), { type: 'number', name: 'service_radius_km', min: 1, max: 200, step: 1, required: true, value: profile?.service_radius_km ?? 50, hint: t('service_radius_operator_hint') }),
  ];
  const base = locationField(t('operator_base_location'), 'base_location', profile?.base_location);
  const submit = el('button', { class: 'button button-primary', text: profile ? t('save_changes') : t('operator_register_button'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(...fields.map(field => field.wrapper), base.wrapper, submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const raw = readForm(form);
    const values = {
      full_name: raw.full_name.trim(), rpc_number: raw.rpc_number.trim(), rpc_category: raw.rpc_category.trim(), rpc_valid_until: raw.rpc_valid_until,
      rpto_name: raw.rpto_name.trim(), contact_phone: raw.contact_phone.trim(), base_location: base.read(), service_radius_km: raw.service_radius_km,
    };
    if (!showErrors(form, validateOperatorProfile(values).errors)) return;
    const payload = { ...values, rpc_category: values.rpc_category || null, rpto_name: values.rpto_name || null, service_radius_km: Number(values.service_radius_km) };
    if (profile && profile.verification_status === 'VERIFIED' && (profile.rpc_number !== payload.rpc_number || String(profile.rpc_valid_until) !== payload.rpc_valid_until) && !window.confirm(t('operator_reverify_confirm'))) return;
    submit.disabled = true; status.replaceChildren();
    try {
      if (profile) await ctx.drone.operatorUpdate(payload); else await ctx.drone.operatorRegister(payload);
      ctx.notify(profile ? t('saved') : t('operator_registered'));
      await ctx.refreshProfiles();
      await onSaved();
    } catch (error) { status.replaceChildren(message(error.status === 409 ? `${t('register_conflict')} ${error.message}` : error.message)); submit.disabled = false; }
  });
  return form;
}

function droneForm(ctx, drone, onSaved) {
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  form.append(el('h3', { text: drone ? t('drone_edit_title', { uin: drone.uin }) : t('drone_add_title') }));
  form.append(el('p', { class: 'drone-wide drone-hint', text: drone ? t('drone_edit_reverify') : t('drone_add_help') }));
  const actuator = drone?.spray_actuator || {};
  const camera = drone?.camera || {};
  const fields = [
    inputField(t('drone_uin'), { name: 'uin', maxlength: 40, required: true, value: drone?.uin }),
    inputField(t('drone_make_model'), { name: 'make_model', maxlength: 150, required: true, value: drone?.make_model }),
    inputField(t('drone_type_certificate'), { name: 'type_certificate_number', maxlength: 80, value: drone?.type_certificate_number }),
  ];
  const autopilot = selectField(t('drone_autopilot'), 'autopilot', [['', t('choose')], ['px4', 'PX4'], ['ardupilot', 'ArduPilot']], drone?.autopilot || '', { required: true });
  const numbers = [
    inputField(t('drone_tank_l'), { type: 'number', name: 'tank_capacity_l', min: 0, step: 'any', required: true, value: drone?.tank_capacity_l, inputmode: 'decimal' }),
    inputField(t('drone_swath_m'), { type: 'number', name: 'spray_swath_m', min: 1, max: 15, step: 'any', required: true, value: drone?.spray_swath_m, inputmode: 'decimal' }),
    inputField(t('drone_max_flow'), { type: 'number', name: 'max_flow_l_per_min', min: 0, max: 100, step: 'any', value: drone?.max_flow_l_per_min, inputmode: 'decimal' }),
  ];
  const kind = selectField(t('drone_actuator_kind'), 'actuator_kind', [['', t('choose')], ['servo', t('drone_actuator_servo')], ['relay', t('drone_actuator_relay')], ['actuator', t('drone_actuator_actuator')]], actuator.kind || '', { required: true });
  const channel = inputField(t('drone_actuator_channel'), { type: 'number', name: 'actuator_channel', min: 1, max: 16, step: 1, value: actuator.channel });
  const pwmOn = inputField(t('drone_actuator_pwm_on'), { type: 'number', name: 'actuator_pwm_on', min: 800, max: 2200, step: 1, value: actuator.pwm_on ?? 1900 });
  const pwmOff = inputField(t('drone_actuator_pwm_off'), { type: 'number', name: 'actuator_pwm_off', min: 800, max: 2200, step: 1, value: actuator.pwm_off ?? 1100 });
  const index = inputField(t('drone_actuator_index'), { type: 'number', name: 'actuator_index', min: 0, max: 32, step: 1, value: actuator.index });
  const actuatorError = el('small', { class: 'drone-field-error drone-wide', attrs: { 'data-error-for': 'spray_actuator' } });
  const updateKind = () => {
    const value = kind.select.value;
    for (const part of [channel, pwmOn, pwmOff]) part.wrapper.hidden = value !== 'servo';
    index.wrapper.hidden = !(value === 'relay' || value === 'actuator');
  };
  kind.select.addEventListener('change', updateKind); updateKind();
  const cameraFields = [
    inputField(t('drone_camera_hfov'), { type: 'number', name: 'camera_hfov_deg', min: 1, max: 179, step: 'any', value: camera.hfov_deg }),
    inputField(t('drone_camera_width'), { type: 'number', name: 'camera_image_width_px', min: 64, max: 20000, step: 1, value: camera.image_width_px }),
    inputField(t('drone_camera_height'), { type: 'number', name: 'camera_image_height_px', min: 64, max: 20000, step: 1, value: camera.image_height_px }),
  ];
  const cameraError = el('small', { class: 'drone-field-error drone-wide', attrs: { 'data-error-for': 'camera' } });
  const submit = el('button', { class: 'button button-primary', text: drone ? t('save_changes') : t('drone_add_button'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(...fields.map(f => f.wrapper), autopilot.wrapper, ...numbers.map(f => f.wrapper),
    el('h4', { class: 'drone-wide', text: t('drone_actuator_title') }), kind.wrapper, channel.wrapper, pwmOn.wrapper, pwmOff.wrapper, index.wrapper, actuatorError,
    el('h4', { class: 'drone-wide', text: t('drone_camera_title') }), el('p', { class: 'drone-wide drone-hint', text: t('drone_camera_help') }), ...cameraFields.map(f => f.wrapper), cameraError,
    submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const raw = readForm(form);
    const actuatorKind = raw.actuator_kind;
    const sprayActuator = actuatorKind === 'servo' ? { kind: 'servo', channel: Number(raw.actuator_channel), pwm_on: Number(raw.actuator_pwm_on), pwm_off: Number(raw.actuator_pwm_off) }
      : actuatorKind ? { kind: actuatorKind, index: raw.actuator_index === '' ? NaN : Number(raw.actuator_index) } : {};
    const cameraValues = { hfov_deg: raw.camera_hfov_deg, image_width_px: raw.camera_image_width_px, image_height_px: raw.camera_image_height_px };
    const values = { uin: raw.uin.trim(), make_model: raw.make_model.trim(), type_certificate_number: raw.type_certificate_number.trim(), autopilot: raw.autopilot, tank_capacity_l: raw.tank_capacity_l, spray_swath_m: raw.spray_swath_m, max_flow_l_per_min: raw.max_flow_l_per_min, spray_actuator: sprayActuator, camera: cameraValues };
    if (!showErrors(form, validateDrone(values).errors)) return;
    const hasCamera = cameraValues.hfov_deg !== '';
    const payload = {
      ...values, type_certificate_number: values.type_certificate_number || null, tank_capacity_l: Number(values.tank_capacity_l), spray_swath_m: Number(values.spray_swath_m),
      max_flow_l_per_min: values.max_flow_l_per_min === '' ? null : Number(values.max_flow_l_per_min),
      camera: hasCamera ? { hfov_deg: Number(cameraValues.hfov_deg), image_width_px: Number(cameraValues.image_width_px), image_height_px: Number(cameraValues.image_height_px) } : null,
    };
    submit.disabled = true; status.replaceChildren();
    try {
      if (drone) await ctx.drone.operatorUpdateDrone(drone.id, payload); else await ctx.drone.operatorAddDrone(payload);
      ctx.notify(drone ? t('saved') : t('drone_added')); await onSaved();
    } catch (error) { status.replaceChildren(message(error.message)); submit.disabled = false; }
  });
  return form;
}

function droneCard(ctx, drone, rerender) {
  const editHolder = el('div');
  const edit = button(t('drone_edit'), () => { edit.remove(); editHolder.replaceChildren(droneForm(ctx, drone, rerender)); });
  const status = drone.verification_status || 'PENDING';
  return el('article', { class: 'drone-card' },
    el('h3', { text: `${drone.make_model || '–'} · ${t('order_uin', { uin: drone.uin || '–' })}` }),
    el('div', { class: 'drone-status-line' }, badge(drone.suspended_at ? t('verification_SUSPENDED') : ['PENDING', 'VERIFIED', 'REJECTED'].includes(status) ? t(`verification_${status}`) : status, verificationTone(status, drone.suspended_at))),
    definitionList([
      [t('drone_autopilot'), drone.autopilot ?? null],
      [t('drone_tank_l'), drone.tank_capacity_l != null ? `${drone.tank_capacity_l} L` : null],
      [t('drone_swath_m'), drone.spray_swath_m != null ? `${drone.spray_swath_m} m` : null],
      [t('drone_camera_title'), drone.camera ? `${drone.camera.hfov_deg}° · ${drone.camera.image_width_px}×${drone.camera.image_height_px}px` : t('drone_camera_none')],
    ]),
    drone.verification_note ? el('p', { class: 'drone-hint', text: t('verification_note', { note: drone.verification_note }) }) : null,
    edit, editHolder);
}

function offersPanel(ctx, drones, offers, offersError, rerender) {
  const box = panel(t('offers_title'), el('p', { class: 'drone-hint', text: t('operator_offers_help') }));
  const verifiedDrones = drones.filter(drone => drone.verification_status === 'VERIFIED' && !drone.suspended_at);
  if (offersError) { box.append(offerError(offersError)); return box; }
  if (!offers.length) { box.append(el('p', { text: t('offers_empty') })); return box; }
  if (!verifiedDrones.length) box.append(message(t('operator_no_verified_drone'), 'warn'));
  for (const offer of offers) {
    const status = el('div');
    const droneSelect = selectField(t('operator_offer_drone'), 'drone_id', [['', t('choose')], ...verifiedDrones.map(drone => [drone.id, `${drone.uin} · ${drone.make_model}`])], verifiedDrones.length === 1 ? verifiedDrones[0].id : '');
    const accept = button(t('offer_accept'), async () => {
      if (!droneSelect.select.value) { status.replaceChildren(message(t('operator_offer_pick_drone'))); return; }
      if (!window.confirm(t('operator_offer_accept_confirm'))) return;
      accept.disabled = true; decline.disabled = true;
      try { const order = await ctx.drone.operatorAccept(offer.offer_id, droneSelect.select.value); ctx.notify(t('offer_accepted')); location.hash = `#operator/order/${encodeURIComponent(order?.id || offer.order_id)}`; }
      catch (error) { status.replaceChildren(offerError(error)); if (error.detail?.code === 'offer_expired') setTimeout(rerender, 1500); else { accept.disabled = false; decline.disabled = false; } }
    }, 'button button-primary');
    accept.disabled = !verifiedDrones.length;
    const decline = button(t('offer_decline'), async () => {
      const reason = window.prompt(t('offer_decline_reason'), '');
      if (reason === null) return;
      accept.disabled = true; decline.disabled = true;
      try { await ctx.drone.operatorDecline(offer.offer_id, reason.trim().slice(0, 300) || null); ctx.notify(t('offer_declined')); await rerender(); }
      catch (error) { status.replaceChildren(offerError(error)); accept.disabled = false; decline.disabled = false; }
    });
    box.append(offerCard(offer, countdownBadge(offer.expires_at), droneSelect.wrapper, accept, decline, status));
  }
  return box;
}

export function csvExportForm(onExport, { title = t('csv_title') } = {}) {
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const from = inputField(t('csv_from'), { type: 'date', name: 'from' });
  const to = inputField(t('csv_to'), { type: 'date', name: 'to' });
  const sim = checkbox(t('csv_include_simulation'), 'include_simulation');
  const submit = el('button', { class: 'button button-secondary', text: t('csv_download'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(from.wrapper, to.wrapper, sim.wrapper, el('p', { class: 'drone-hint drone-wide', text: t('csv_help') }), submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    if (values.from && values.to && values.from > values.to) { status.replaceChildren(message(t('csv_range_error'))); return; }
    submit.disabled = true; status.replaceChildren();
    try { const name = await onExport({ from: values.from || undefined, to: values.to || undefined, include_simulation: values.include_simulation ? 'true' : 'false' }); status.replaceChildren(message(t('csv_done', { name }), 'info')); }
    catch (error) { status.replaceChildren(message(error.message)); }
    finally { submit.disabled = false; }
  });
  return panel(title, form);
}

function surveyForm(ctx, order) {
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const fields = [
    inputField(t('mission_altitude'), { type: 'number', name: 'altitude_m', min: 1, max: 120, step: 'any', value: 30, required: true }),
    inputField(t('mission_speed'), { type: 'number', name: 'speed_mps', min: 1, max: 10, step: 'any', value: 5, required: true }),
    inputField(t('mission_front_overlap'), { type: 'number', name: 'front_overlap', min: 0, max: 0.9, step: 0.05, value: 0.75, required: true }),
    inputField(t('mission_side_overlap'), { type: 'number', name: 'side_overlap', min: 0, max: 0.9, step: 0.05, value: 0.65, required: true }),
  ];
  const submit = el('button', { class: 'button button-primary', text: t('mission_generate_survey'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(el('p', { class: 'drone-wide drone-hint', text: t('mission_survey_help') }), ...fields.map(f => f.wrapper), submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    const nums = Object.fromEntries(Object.entries(values).map(([key, value]) => [key, Number(value)]));
    const errors = {};
    if (!(nums.altitude_m >= 1 && nums.altitude_m <= 120)) errors.altitude_m = 'err_range';
    if (!(nums.speed_mps >= 1 && nums.speed_mps <= 10)) errors.speed_mps = 'err_range';
    for (const key of ['front_overlap', 'side_overlap']) if (!(nums[key] >= 0 && nums[key] < 0.95)) errors[key] = 'err_range';
    if (!showErrors(form, errors)) return;
    submit.disabled = true; status.replaceChildren();
    try { const mission = await ctx.drone.createSurveyMission(order.id, nums); location.hash = `#operator/mission/${encodeURIComponent(mission.id)}`; }
    catch (error) { status.replaceChildren(message(error.message)); submit.disabled = false; }
  });
  return panel(t('mission_survey_title'), form);
}

async function sprayForm(ctx, order) {
  const surveyIds = (order.missions || []).filter(mission => mission.mission_type === 'survey').map(mission => mission.id);
  const spotMaps = [];
  for (const id of knownSpotMaps(ctx, surveyIds)) {
    try { spotMaps.push(await ctx.drone.getSpotMap(id)); } catch { /* skip maps that can no longer be read */ }
  }
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const source = selectField(t('mission_source'), 'source', [['full_field', t('source_full_field')], ['operator_manual', t('source_operator_manual')], ['aerial_model', t('source_aerial_model')]], 'full_field', { required: true, wide: true });
  const spot = selectField(t('mission_spot_map'), 'spot_map_id', [['', spotMaps.length ? t('choose') : t('mission_spot_map_none')], ...spotMaps.map(map => [map.id, `${shortId(map.id)} · ${spotStatusLabel(map.status)}${Array.isArray(map.operator_selection) ? ` · ${t('spot_selected_count', { count: map.operator_selection.length })}` : ''}`])], '');
  const fields = [
    inputField(t('mission_altitude'), { type: 'number', name: 'altitude_m', min: 1, max: 120, step: 'any', value: 3, required: true }),
    inputField(t('mission_speed'), { type: 'number', name: 'speed_mps', min: 1, max: 10, step: 'any', value: 4, required: true }),
    inputField(t('mission_swath'), { type: 'number', name: 'swath_m', min: 1, max: 15, step: 'any', hint: t('mission_swath_hint') }),
    inputField(t('mission_min_segment'), { type: 'number', name: 'min_segment_m', min: 0, max: 50, step: 'any', value: 3, required: true }),
  ];
  const sourceHelp = el('p', { class: 'drone-wide drone-hint' });
  const updateSource = () => {
    sourceHelp.textContent = t(`source_help_${source.select.value}`);
    spot.wrapper.hidden = source.select.value === 'full_field';
  };
  source.select.addEventListener('change', updateSource); updateSource();
  const superseding = (order.missions || []).some(mission => mission.mission_type === 'spray' && ['DRAFT', 'APPROVED'].includes(mission.status));
  const submit = el('button', { class: 'button button-primary', text: t('mission_generate_spray'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(source.wrapper, sourceHelp, spot.wrapper, ...fields.map(f => f.wrapper), superseding ? el('p', { class: 'safety-note drone-wide', text: t('mission_supersede_warning') }) : null, submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    const errors = {};
    const altitude = Number(values.altitude_m); const speed = Number(values.speed_mps);
    if (!(altitude >= 1 && altitude <= 120)) errors.altitude_m = 'err_range';
    if (!(speed >= 1 && speed <= 10)) errors.speed_mps = 'err_range';
    if (values.swath_m !== '' && !(Number(values.swath_m) >= 1 && Number(values.swath_m) <= 15)) errors.swath_m = 'err_range';
    if (!(Number(values.min_segment_m) >= 0 && Number(values.min_segment_m) <= 50)) errors.min_segment_m = 'err_range';
    if (values.source !== 'full_field' && !values.spot_map_id) errors.spot_map_id = 'err_spot_map_required';
    if (!showErrors(form, errors)) return;
    if (superseding && !window.confirm(t('mission_supersede_confirm'))) return;
    const payload = { source: values.source, altitude_m: altitude, speed_mps: speed, min_segment_m: Number(values.min_segment_m) };
    if (values.swath_m !== '') payload.swath_m = Number(values.swath_m);
    if (values.source !== 'full_field') payload.spot_map_id = values.spot_map_id;
    submit.disabled = true; status.replaceChildren();
    try { const mission = await ctx.drone.createSprayMission(order.id, payload); location.hash = `#operator/mission/${encodeURIComponent(mission.id)}`; }
    catch (error) { status.replaceChildren(message(error.message)); submit.disabled = false; }
  });
  return panel(t('mission_spray_title'), form);
}

/** #operator, #operator/order/<id>, #operator/mission/<id> */
export async function renderOperatorRoute(target, ctx, params, { renderMission }) {
  if (params[0] === 'mission' && params[1]) { await renderMission(target, ctx, params[1], { context: 'operator', backHref: '#operator' }); return; }
  if (params[0] === 'order' && params[1]) {
    await renderOrderDetail(target, ctx, params[1], {
      context: 'operator', backHref: '#operator',
      extras: async order => {
        const actions = orderActions(order, 'operator');
        const nodes = [];
        if (actions.spray) nodes.push(await sprayForm(ctx, order));
        if (actions.survey) nodes.push(surveyForm(ctx, order));
        return nodes;
      },
    });
    return;
  }
  loading(target);
  const rerender = () => renderOperatorRoute(target, ctx, params, { renderMission });
  const head = pageHead(t('operator_eyebrow'), t('operator_title'), t('operator_subtitle'));
  if (ctx.profile?.role === 'admin') { target.replaceChildren(head, message(t('register_admin_blocked'), 'info')); return; }
  let profile = null;
  try { profile = await ctx.drone.operatorMe(); }
  catch (error) { if (!isNoProfileError(error)) { target.replaceChildren(head, message(error.message)); return; } }
  if (!profile) {
    if (ctx.profiles?.store) { target.replaceChildren(head, message(t('register_operator_has_store'), 'info')); return; }
    target.replaceChildren(head, operatorForm(ctx, null, rerender));
    return;
  }
  let drones = []; let dronesError = null;
  try { drones = await ctx.drone.operatorDrones(); } catch (error) { dronesError = error.message; }
  const pushSlot = el('div');
  const nodes = [head, pushSlot, verificationPanel(profile, 'operator')];
  const verified = profile.verification_status === 'VERIFIED' && !profile.suspended_at;
  if (verified) {
    let offers = []; let offersError = null; let orders = []; let ordersError = null;
    await Promise.all([
      ctx.drone.operatorOffers().then(value => { offers = value || []; }, error => { offersError = error; }),
      ctx.drone.listOrders().then(value => { orders = (value || []).filter(order => orderContext(order, 'operator') === 'operator'); }, error => { ordersError = error; }),
    ]);
    const bannerSlot = el('div');
    nodes.push(bannerSlot, summaryTiles(inboxCounts(offers, orders, 'operator')), offersPanel(ctx, drones, offers, offersError, rerender));
    nodes.push(ordersError ? panel(t('operator_assigned_title'), message(ordersError.message)) : orderTabs(orders, 'operator', order => `#operator/order/${encodeURIComponent(order.id)}`));
    startLiveRefresh('#operator', () => ctx.drone.operatorOffers(), offers.map(offer => offer.offer_id),
      count => bannerSlot.replaceChildren(newRequestBanner(count, rerender)));
  } else nodes.push(panel(t('offers_title'), message(t('offers_after_verification'), 'info')));
  const dronePanel = panel(t('drones_title'));
  if (dronesError) dronePanel.append(message(dronesError));
  else if (!drones.length) dronePanel.append(el('p', { text: t('drones_empty') }));
  for (const drone of drones) dronePanel.append(droneCard(ctx, drone, rerender));
  const addHolder = el('div');
  const add = button(t('drone_add_title'), () => { add.remove(); addHolder.replaceChildren(droneForm(ctx, null, rerender)); }, 'button button-primary');
  dronePanel.append(add, addHolder);
  nodes.push(dronePanel);
  if (verified) nodes.push(csvExportForm(params => ctx.drone.exportCsv(params)));
  const editHolder = el('div');
  const edit = button(t('operator_edit_title'), () => { edit.remove(); editHolder.replaceChildren(operatorForm(ctx, profile, rerender)); });
  const point = readPoint(profile.base_location);
  nodes.push(panel(t('profile_title'), definitionList([
    [t('operator_rpc_number'), profile.rpc_number ?? null], [t('operator_rpc_valid_until'), profile.rpc_valid_until ?? null],
    [t('service_radius_km'), profile.service_radius_km != null ? `${profile.service_radius_km} km` : null],
    [t('operator_base_location'), point ? `${point.lat.toFixed(4)}, ${point.lon.toFixed(4)}` : null],
  ]), edit, editHolder));
  target.replaceChildren(...nodes);
  ctx.renderPushControl?.(pushSlot);
  startCountdowns('#operator');
}
