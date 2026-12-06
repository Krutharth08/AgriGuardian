// Mission page (§C.3, §E.7, §E.9, §G.3): map, spray-mode banner, plan review and hash-bound approval,
// .plan download, survey images, spot map and cell selection, weather preflight, take-off, flight log.
// The app never talks to a vehicle: the operator loads the approved .plan into a ground control station.
import { allChecklistTicked, buildApproveRequest, canSelectCells, checklistFor, checklistPayload, planDownloadAllowed, preflightIsValid, QUANTITY_UNITS, sprayModeBanner, startGate, toggleSelection, validateMissionLog } from './logic.js';
import { badge, button, checkbox, definitionList, el, formatDateTime, inputField, loading, message, pageHead, panel, readForm, selectField, shortId, showErrors, sourceLink, t } from './dom.js';
import { createBaseMap, drawCells, drawMission, mapLegend } from './missions-map.js';
import { missionStatusLabel, statusBadge } from './orders.js';

// ---- small per-user, per-device memory of ids the contract has no list endpoint for (ids only, never PII)
function storeKey(ctx, name) { return `agriguardian.drone.${ctx.profile?.id || 'anon'}.${name}`; }
function readMap(storage, key) { try { return JSON.parse(storage.getItem(key) || '{}') || {}; } catch { return {}; } }
function remember(storage, key, id, value) { const map = readMap(storage, key); map[id] = value; storage.setItem(key, JSON.stringify(map)); }

export function rememberSpotMap(ctx, missionId, spotMapId) { remember(localStorage, storeKey(ctx, 'spotmaps'), missionId, spotMapId); }
export function knownSpotMaps(ctx, surveyMissionIds) {
  const map = readMap(localStorage, storeKey(ctx, 'spotmaps'));
  return surveyMissionIds.map(id => map[id]).filter(Boolean);
}
function rememberLog(ctx, missionId, logId) { remember(localStorage, storeKey(ctx, 'logs'), missionId, logId); }
function knownLog(ctx, missionId) { return readMap(localStorage, storeKey(ctx, 'logs'))[missionId] || null; }
function rememberPreflight(ctx, missionId, value) { remember(sessionStorage, storeKey(ctx, 'preflight'), missionId, value); }
function knownPreflight(ctx, missionId) { return readMap(sessionStorage, storeKey(ctx, 'preflight'))[missionId] || null; }

const SPRAY_COMMANDS = new Set([181, 183, 187]);
const SPOT_STATUSES = ['queued', 'running', 'ok', 'abstained', 'model_unavailable', 'failed'];
export function spotStatusLabel(status) { return SPOT_STATUSES.includes(status) ? t(`spot_status_${status}`) : String(status || '–'); }
const pollCounts = new Map();
const MAX_SPOT_POLLS = 36;

function statsPanel(mission) {
  const params = mission.params || {};
  const notes = Array.isArray(mission.notes) ? mission.notes.filter(note => typeof note === 'string' && note) : [];
  return panel(t('mission_summary'), notes.length ? el('div', {}, el('h4', { text: t('mission_planner_notes') }), el('ul', { class: 'drone-plain' }, ...notes.map(note => el('li', { text: note })))) : null, definitionList([
    [t('mission_status'), missionStatusLabel(mission.status)],
    [t('mission_waypoints'), mission.waypoint_count ?? null],
    [t('mission_spray_area'), mission.mission_type === 'spray' ? (mission.spray_area_ha != null ? `${Number(mission.spray_area_ha).toFixed(3)} ha` : null) : undefined],
    [t('mission_distance'), mission.est_distance_m != null ? `${Math.round(mission.est_distance_m)} m` : null],
    [t('mission_duration'), mission.est_duration_s != null ? t('mission_minutes', { minutes: (mission.est_duration_s / 60).toFixed(1) }) : null],
    [t('mission_altitude'), params.altitude_m != null ? `${params.altitude_m} m` : null],
    [t('mission_speed'), params.speed_mps != null ? `${params.speed_mps} m/s` : null],
    [t('mission_swath'), params.swath_m != null ? `${params.swath_m} m` : undefined],
    [t('mission_plan_hash'), mission.plan_sha256 ?? null],
    [t('mission_approved'), mission.approved_at ? formatDateTime(mission.approved_at) : t('mission_not_approved')],
  ]));
}

function weatherDetails(result) {
  const weather = result?.weather || {};
  const current = weather.current && typeof weather.current === 'object' ? weather.current : weather;
  const value = (key, unit) => (typeof current[key] === 'number' ? `${current[key]} ${unit}` : undefined);
  const nodes = [definitionList([
    [t('weather_wind'), value('wind_speed_10m', 'km/h')],
    [t('weather_gust'), value('wind_gusts_10m', 'km/h')],
    [t('weather_precip'), value('precipitation', 'mm')],
    [t('weather_temp'), value('temperature_2m', '°C')],
    [t('weather_humidity'), value('relative_humidity_2m', '%')],
    [t('weather_fetched'), weather.fetched_at ? formatDateTime(weather.fetched_at) : undefined],
    [t('weather_provider'), typeof weather.source_name === 'string' ? weather.source_name : (typeof weather.source === 'string' ? weather.source : undefined)],
  ])];
  // Provider credit (CC BY 4.0), e.g. "Weather data from MET Norway" when the fallback provider was used.
  if (typeof weather.attribution === 'string' && weather.attribution) nodes.push(el('small', { class: 'drone-hint' }, typeof weather.license_url === 'string' ? sourceLink(weather.attribution, weather.license_url) : weather.attribution));
  const thresholds = result?.thresholds && typeof result.thresholds === 'object' ? Object.entries(result.thresholds) : [];
  if (thresholds.length) {
    nodes.push(el('h4', { text: t('weather_configured_limits') }), el('ul', { class: 'drone-plain' }, ...thresholds.map(([key, limit]) => el('li', { text: `${key}: ${typeof limit === 'object' ? JSON.stringify(limit) : limit}` }))));
    nodes.push(el('p', { class: 'safety-note', text: t('weather_limits_placeholder') }));
  }
  nodes.push(el('small', { class: 'drone-hint', text: t('weather_source') }));
  return nodes;
}

function reasonsList(reasons) {
  const items = Array.isArray(reasons) ? reasons : [];
  return items.length ? el('ul', { class: 'drone-reasons' }, ...items.map(reason => el('li', { text: String(reason) }))) : null;
}

function preflightResultNode(result) {
  if (!result) return null;
  const pass = result.result === 'PASS';
  const valid = pass && preflightIsValid(result, result.mission_id);
  return el('div', { class: `drone-result drone-result-${pass ? 'pass' : 'blocked'}` },
    el('div', { class: 'drone-status-line' }, badge(pass ? t('preflight_pass') : t('preflight_blocked'), pass ? 'ok' : 'bad'), pass ? el('small', { text: valid ? t('preflight_valid_until', { when: formatDateTime(result.valid_until) }) : t('preflight_expired') }) : null),
    reasonsList(result.blocked_reasons),
    ...weatherDetails(result));
}

function reviewPanel(ctx, mission, rerender) {
  const box = panel(t('review_title'), el('p', { text: t('review_help') }));
  const summary = el('div');
  const confirm = checkbox(t('review_confirm', { hash: shortId(mission.plan_sha256) }), 'confirm_reviewed');
  confirm.input.disabled = true;
  const approve = el('button', { class: 'button button-primary', text: t('review_approve'), attrs: { type: 'button', disabled: true } });
  const status = el('div');
  const review = { missionId: mission.id, headerSha256: null, confirmed: false };
  const load = button(t('review_load'), async () => {
    load.disabled = true; summary.replaceChildren(el('p', { text: t('loading') }));
    try {
      const { plan, headerSha256 } = await ctx.drone.getPlan(mission.id);
      review.headerSha256 = headerSha256;
      const items = Array.isArray(plan?.mission?.items) ? plan.mission.items : [];
      const firmware = plan?.mission?.firmwareType === 12 ? 'PX4' : plan?.mission?.firmwareType === 3 ? 'ArduPilot' : String(plan?.mission?.firmwareType ?? '–');
      summary.replaceChildren(
        definitionList([
          [t('review_items'), String(items.length)],
          [t('review_spray_commands'), String(items.filter(item => SPRAY_COMMANDS.has(item?.command)).length)],
          [t('review_firmware'), firmware],
          [t('review_geofence'), String(plan?.geoFence?.polygons?.length ?? 0)],
          [t('review_hash'), headerSha256 || t('review_hash_header_missing')],
        ]),
        headerSha256 && headerSha256 !== String(mission.plan_sha256).toLowerCase() ? message(t('approve_err_changed')) : null,
        el('details', {}, el('summary', { text: t('review_raw') }), el('pre', { class: 'drone-pre', text: JSON.stringify(plan, null, 2) })));
      confirm.input.disabled = false;
    } catch (error) { summary.replaceChildren(message(error.message)); load.disabled = false; }
  });
  confirm.input.addEventListener('change', () => { review.confirmed = confirm.input.checked; approve.disabled = !confirm.input.checked; });
  approve.addEventListener('click', async () => {
    status.replaceChildren();
    let payload;
    try { payload = buildApproveRequest(mission, review); }
    catch (error) { status.replaceChildren(message(t(error.message))); return; }
    if (!window.confirm(t('review_approve_confirm'))) return;
    approve.disabled = true;
    try { await ctx.drone.approveMission(mission.id, payload); ctx.notify(t('review_approved')); await rerender(); }
    catch (error) {
      const code = error.detail && typeof error.detail === 'object' ? error.detail.code : null;
      status.replaceChildren(message(code === 'plan_hash_mismatch' ? t('approve_err_changed') : error.message));
      approve.disabled = false;
    }
  });
  box.append(load, summary, confirm.wrapper, approve, status);
  return box;
}

function downloadPanel(ctx, mission, orderStatus) {
  const box = panel(t('download_title'));
  if (planDownloadAllowed(mission, orderStatus)) {
    const status = el('div');
    const run = fn => async () => { status.replaceChildren(); try { await fn(); } catch (error) { status.replaceChildren(message(error.message)); } };
    box.append(el('p', { text: t('download_help') }), el('div', { class: 'dialog-actions' },
      button(t('download_plan'), run(() => ctx.drone.downloadPlan(mission.id)), 'button button-primary'),
      button(t('download_meta'), run(() => ctx.drone.downloadPlanMeta(mission.id)))), status);
  } else {
    const reason = mission.status === 'DRAFT' ? 'download_need_approval' : ['APPROVED', 'IN_FLIGHT'].includes(mission.status) ? 'download_need_load' : 'download_not_available';
    box.append(message(t(reason), 'info'));
  }
  return box;
}

function imagesPanel(ctx, mission, rerender) {
  const box = panel(t('images_title'), el('p', { class: 'drone-hint', text: t('images_help') }));
  const input = el('input', { attrs: { type: 'file', accept: 'image/jpeg,.jpg,.jpeg', multiple: true, name: 'images' } });
  const progress = el('p', { attrs: { 'aria-live': 'polite' } });
  const results = el('div');
  const upload = button(t('images_upload'), async () => {
    const files = [...(input.files || [])];
    if (!files.length) { progress.textContent = t('images_choose'); return; }
    upload.disabled = true; results.replaceChildren();
    let accepted = 0; const rejected = [];
    try {
      for (let start = 0; start < files.length; start += 50) {
        progress.textContent = t('images_progress', { done: start, total: files.length });
        const response = await ctx.drone.uploadSurveyImages(mission.id, files.slice(start, start + 50));
        accepted += (response?.accepted || []).length;
        rejected.push(...(response?.rejected || []));
      }
      progress.textContent = t('images_done', { accepted, rejected: rejected.length });
      if (rejected.length) results.append(el('ul', { class: 'drone-reasons' }, ...rejected.map(item => el('li', { text: `${item.filename || '–'}: ${item.reason || '–'}` }))));
      input.value = '';
    } catch (error) { results.replaceChildren(message(error.message)); }
    finally { upload.disabled = false; }
  });
  box.append(el('label', {}, el('span', { text: t('images_choose') }), input), upload, progress, results);
  if (mission.status === 'COMPLETED') {
    const status = el('div');
    const request = button(t('spot_request'), async () => {
      request.disabled = true; status.replaceChildren();
      try { const created = await ctx.drone.requestSpotMap(mission.id); rememberSpotMap(ctx, mission.id, created.spot_map_id); ctx.notify(t('spot_requested')); await rerender(); }
      catch (error) { status.replaceChildren(message(error.message)); request.disabled = false; }
    }, 'button button-primary');
    box.append(el('p', { class: 'drone-hint', text: t('spot_request_help') }), request, status);
  }
  return box;
}

function spotMapPanel(ctx, spotMap, { editable, cellsControl, onSelectionChange, scheduleRefresh }) {
  const box = panel(t('spot_title'));
  const status = spotMap.status;
  box.append(el('div', { class: 'drone-status-line' }, badge(spotStatusLabel(status), status === 'ok' ? 'ok' : status === 'failed' ? 'bad' : 'warn')));
  if (status === 'model_unavailable') box.append(message(t('spot_model_unavailable'), 'warn'));
  if (status === 'abstained') box.append(message(t('spot_abstained'), 'warn'));
  if (status === 'queued' || status === 'running') { box.append(message(t('spot_pending'), 'info')); scheduleRefresh(); }
  if (spotMap.reason) box.append(el('p', { class: 'drone-hint', text: t('spot_reason', { reason: spotMap.reason }) }));
  box.append(definitionList([
    [t('spot_model'), spotMap.model_name ? `${spotMap.model_name} ${spotMap.model_version || ''}`.trim() : null],
    [t('spot_threshold'), spotMap.threshold ?? null],
    [t('spot_abstained_fraction'), typeof spotMap.abstained_fraction === 'number' ? `${(spotMap.abstained_fraction * 100).toFixed(0)}%` : null],
    [t('spot_cells'), Array.isArray(spotMap.cells) ? String(spotMap.cells.length) : null],
  ]));
  if (Array.isArray(spotMap.cells) && spotMap.cells.length) box.append(el('p', { class: 'drone-hint', text: typeof spotMap.assumptions === 'string' && spotMap.assumptions ? spotMap.assumptions : t('spot_georef_note') }));
  if (editable && canSelectCells(spotMap) && cellsControl) {
    let selection = Array.isArray(spotMap.operator_selection) ? [...spotMap.operator_selection] : [];
    const counter = el('p', { attrs: { 'aria-live': 'polite' } });
    const result = el('div');
    const show = () => { counter.textContent = t('spot_selected_count', { count: selection.length }); cellsControl.update(selection); };
    onSelectionChange(id => { selection = toggleSelection(selection, id); show(); });
    const clear = button(t('spot_clear'), () => { selection = []; show(); });
    const flagged = button(t('spot_use_flagged'), () => { selection = spotMap.cells.filter(cell => cell.flagged).map(cell => cell.id); show(); });
    const save = button(t('spot_save'), async () => {
      save.disabled = true; result.replaceChildren();
      try { await ctx.drone.saveSelection(spotMap.id, selection); result.replaceChildren(message(t('spot_saved'), 'info')); }
      catch (error) { result.replaceChildren(message(error.message)); }
      finally { save.disabled = false; }
    }, 'button button-primary');
    box.append(el('p', { text: t('spot_select_help') }), counter, el('div', { class: 'dialog-actions' }, flagged, clear, save), result);
    show();
  }
  return box;
}

function checklistDetails(item, order, operatorProfile) {
  if (item.key === 'drone_uin_matches') return t('check_detail_uin', { uin: order?.drone?.uin || t('value_not_provided') });
  if (item.key === 'rpc_valid') return t('check_detail_rpc', { rpc: operatorProfile?.rpc_number || order?.operator?.rpc_number || t('value_not_provided'), until: operatorProfile?.rpc_valid_until || t('value_not_provided') });
  if (item.key === 'chemical_batch_matches_load') {
    const load = order?.chemical_load;
    return load ? t('check_detail_batch', { batch: load.batch_number || '–', quantity: `${load.quantity_value ?? '–'} ${load.quantity_unit || ''}`.trim() }) : t('check_detail_no_load');
  }
  return null;
}

function preflightPanel(ctx, mission, order, rerender) {
  const box = panel(t('preflight_title'), el('p', { text: t('preflight_help') }));
  const weatherBox = el('div');
  const check = button(t('weather_check'), async () => {
    check.disabled = true; weatherBox.replaceChildren(el('p', { text: t('loading') }));
    try {
      const result = await ctx.drone.missionWeather(mission.id);
      const ok = result?.weather_ok === true || result?.result === 'PASS';
      weatherBox.replaceChildren(el('div', { class: 'drone-status-line' }, badge(ok ? t('weather_ok') : t('weather_not_ok'), ok ? 'ok' : 'bad'), el('small', { text: t('weather_not_recorded') })), reasonsList(result?.blocked_reasons), ...weatherDetails(result));
    } catch (error) {
      const code = error.detail && typeof error.detail === 'object' ? error.detail.code : null;
      weatherBox.replaceChildren(message(code === 'weather_unavailable' ? t('weather_unavailable') : error.message));
    } finally { check.disabled = false; }
  });
  box.append(check, weatherBox);
  const form = el('form', { class: 'drone-checklist', attrs: { novalidate: true } });
  form.append(el('h3', { text: t('checklist_title') }), el('p', { class: 'drone-hint', text: t('checklist_help') }));
  for (const item of checklistFor(mission.mission_type)) {
    const entry = checkbox(t(`check_${item.key}`), item.key);
    const detail = checklistDetails(item, order, ctx.profiles?.operator);
    if (detail) entry.wrapper.append(el('small', { class: 'drone-hint', text: detail }));
    form.append(entry.wrapper);
  }
  const submit = el('button', { class: 'button button-primary', text: t('preflight_record'), attrs: { type: 'submit', disabled: true } });
  const status = el('div');
  const previous = knownPreflight(ctx, mission.id);
  form.append(submit, status);
  form.addEventListener('change', () => { submit.disabled = !allChecklistTicked(mission.mission_type, readForm(form)); });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    if (!allChecklistTicked(mission.mission_type, values)) { status.replaceChildren(message(t('checklist_incomplete'))); return; }
    submit.disabled = true; status.replaceChildren(el('p', { text: t('loading') }));
    try {
      const result = await ctx.drone.preflight(mission.id, checklistPayload(mission.mission_type, values));
      rememberPreflight(ctx, mission.id, { ...result, mission_id: mission.id });
      await rerender();
    } catch (error) { status.replaceChildren(message(error.message)); submit.disabled = false; }
  });
  box.append(form);
  if (previous) box.append(el('h3', { text: t('preflight_latest') }), preflightResultNode(previous));
  return box;
}

function startPanel(ctx, mission, order, rerender) {
  const box = panel(t('start_title'), el('p', { class: 'safety-note', text: t('start_never_autonomous') }));
  const preflight = knownPreflight(ctx, mission.id);
  const gate = startGate(mission, order?.status, preflight);
  if (!gate.ok) { box.append(message(t(gate.reason), 'info')); return box; }
  const status = el('div');
  const start = button(t('start_button'), async () => {
    if (!window.confirm(t('start_confirm'))) return;
    start.disabled = true;
    try { await ctx.drone.startMission(mission.id, preflight.preflight_id); ctx.notify(t('start_done')); await rerender(); }
    catch (error) {
      const code = error.detail && typeof error.detail === 'object' ? error.detail.code : null;
      status.replaceChildren(message(code === 'preflight_required' ? `${t('start_err_preflight')} ${error.message}` : error.message)); start.disabled = false;
    }
  }, 'button button-primary');
  box.append(start, status);
  return box;
}

function toIso(local) { const date = new Date(local); return Number.isNaN(date.getTime()) ? '' : date.toISOString(); }

function logPanel(ctx, mission, rerender) {
  const spray = mission.mission_type === 'spray';
  const box = panel(t('log_title'), el('p', { text: t('log_help') }));
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const outcome = selectField(t('log_outcome'), 'outcome', [['completed', t('log_outcome_completed')], ['aborted', t('log_outcome_aborted')]], 'completed', { required: true });
  const simulation = selectField(t('log_simulation'), 'is_simulation', [['', t('choose')], ['true', t('log_simulation_yes')], ['false', t('log_simulation_no')]], '', { required: true });
  const started = inputField(t('log_started'), { type: 'datetime-local', name: 'started_at', required: true });
  const ended = inputField(t('log_ended'), { type: 'datetime-local', name: 'ended_at', required: true });
  const sprayFields = spray ? [
    inputField(t('log_area'), { type: 'number', name: 'area_sprayed_ha', min: 0, step: 'any', inputmode: 'decimal', hint: mission.spray_area_ha != null ? t('log_area_hint', { max: (Number(mission.spray_area_ha) * 1.05).toFixed(3) }) : null }),
    inputField(t('log_volume'), { type: 'number', name: 'spray_volume_l', min: 0, step: 'any', inputmode: 'decimal' }),
    inputField(t('log_product_used'), { type: 'number', name: 'product_quantity_used', min: 0, step: 'any', inputmode: 'decimal' }),
  ] : [];
  const unit = spray ? selectField(t('log_product_unit'), 'product_quantity_unit', [['', t('choose')], ...QUANTITY_UNITS.map(value => [value, value])], '') : null;
  const notes = el('textarea', { attrs: { name: 'notes', maxlength: 4000, rows: 2 } });
  const telemetry = inputField(t('log_telemetry'), { type: 'file', name: 'telemetry', accept: '.ulg,.bin,.tlog', hint: t('log_telemetry_hint') });
  const submit = el('button', { class: 'button button-primary', text: t('log_submit_completed'), attrs: { type: 'submit' } });
  outcome.select.addEventListener('change', () => { submit.textContent = t(outcome.select.value === 'aborted' ? 'log_submit_aborted' : 'log_submit_completed'); });
  const status = el('div', { class: 'drone-wide' });
  form.append(outcome.wrapper, simulation.wrapper, started.wrapper, ended.wrapper, ...sprayFields.map(f => f.wrapper), unit?.wrapper,
    el('label', { class: 'drone-wide' }, el('span', { text: t('log_notes') }), notes, el('small', { class: 'drone-field-error', attrs: { 'data-error-for': 'notes' } })), telemetry.wrapper,
    el('p', { class: 'drone-hint drone-wide', text: t('log_snapshot_note') }), submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const raw = readForm(form);
    const values = { ...raw, started_at: toIso(raw.started_at), ended_at: toIso(raw.ended_at), is_simulation: raw.is_simulation === '' ? null : raw.is_simulation === 'true', telemetry: raw.telemetry };
    if (!showErrors(form, validateMissionLog(values, mission).errors)) return;
    if (values.outcome === 'aborted' && !window.confirm(t('log_abort_confirm'))) return;
    const payload = { outcome: values.outcome, is_simulation: values.is_simulation, started_at: values.started_at, ended_at: values.ended_at, notes: raw.notes.trim() || null };
    if (spray) {
      for (const key of ['area_sprayed_ha', 'spray_volume_l', 'product_quantity_used']) if (raw[key] !== '') payload[key] = Number(raw[key]);
      if (raw.product_quantity_used !== '') payload.product_quantity_unit = raw.product_quantity_unit;
    }
    submit.disabled = true; status.replaceChildren();
    try {
      let log;
      if (values.outcome === 'aborted' && !values.telemetry) { const { outcome: _omit, ...rest } = payload; log = await ctx.drone.abortMission(mission.id, rest); }
      else log = await ctx.drone.submitLog(mission.id, payload, values.telemetry || null);
      if (log?.id) rememberLog(ctx, mission.id, log.id);
      ctx.notify(t(values.outcome === 'aborted' ? 'log_aborted_done' : 'log_done'));
      await rerender();
    } catch (error) { status.replaceChildren(message(error.message)); submit.disabled = false; }
  });
  box.append(form);
  return box;
}

function reportedPanel(ctx, mission) {
  const logId = mission.mission_log_id || mission.log?.id || mission.mission_log?.id || knownLog(ctx, mission.id);
  const box = panel(t('reported_title'), el('p', { text: t('reported_help') }));
  if (!logId) { box.append(message(t('reported_no_log_id'), 'info')); return box; }
  const form = el('form', { class: 'live-create-form drone-form', attrs: { novalidate: true } });
  const today = new Date().toISOString().slice(0, 10);
  const date = inputField(t('reported_on'), { type: 'date', name: 'reported_on', max: today, value: today, required: true });
  const reference = inputField(t('reported_reference'), { name: 'reference', maxlength: 200 });
  const submit = el('button', { class: 'button button-secondary', text: t('reported_submit'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(date.wrapper, reference.wrapper, submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(values.reported_on) || values.reported_on > today) { showErrors(form, { reported_on: 'err_date' }); return; }
    submit.disabled = true;
    try { await ctx.drone.markReported(logId, { reported_on: values.reported_on, reference: values.reference.trim() || null }); status.replaceChildren(message(t('reported_done'), 'info')); }
    catch (error) { status.replaceChildren(message(error.message)); submit.disabled = false; }
  });
  box.append(form);
  return box;
}

/** Render a mission. context 'operator' gets the controls; 'farmer' and 'admin' are read-only. */
export async function renderMission(target, ctx, missionId, { context = 'operator', backHref = '#operator' } = {}) {
  loading(target);
  const route = location.hash;
  const rerender = () => renderMission(target, ctx, missionId, { context, backHref });
  let mission;
  try { mission = await ctx.drone.getMission(missionId); }
  catch (error) { target.replaceChildren(pageHead(null, t('mission_title_unknown'), null, el('a', { class: 'button button-secondary', text: t('back'), attrs: { href: backHref } })), message(error.status === 404 ? t('mission_not_found') : error.message)); return; }
  let order = null; let orderError = null;
  try { order = await ctx.drone.getOrder(mission.order_id); } catch (error) { orderError = error.message; }
  const back = context === 'operator' && order ? `#operator/order/${encodeURIComponent(order.id)}` : backHref;
  const spotMapId = mission.spot_map_id || mission.latest_spot_map_id || (mission.mission_type === 'survey' ? knownSpotMaps(ctx, [mission.id])[0] : null);
  let spotMap = null; let spotMapError = null;
  if (spotMapId) { try { spotMap = await ctx.drone.getSpotMap(spotMapId); } catch (error) { spotMapError = error.message; } }

  const banner = sprayModeBanner(mission);
  const nodes = [
    pageHead(t('mission_eyebrow'), t(mission.mission_type === 'survey' ? 'mission_title_survey' : 'mission_title_spray', { id: shortId(mission.id) }), order ? [order.crop_name, order.target_condition].filter(Boolean).join(' · ') : null,
      el('a', { class: 'button button-secondary', text: t('back'), attrs: { href: back } }), button(t('refresh'), () => rerender())),
    el('div', { class: 'drone-status-line' }, badge(missionStatusLabel(mission.status), mission.status === 'COMPLETED' ? 'ok' : ['SUPERSEDED', 'ABORTED'].includes(mission.status) ? 'muted' : 'info'), order ? statusBadge(order.status) : null),
    el('div', { class: `drone-banner drone-banner-${banner.tone}`, attrs: { role: 'note' } }, el('b', { text: t(banner.key) }), banner.notice ? el('span', { text: banner.notice }) : null),
  ];
  if (orderError) nodes.push(message(orderError));
  if (mission.status === 'SUPERSEDED') nodes.push(message(t('mission_superseded'), 'warn'));
  nodes.push(statsPanel(mission));

  const mapBox = panel(t('mission_map'));
  const mapHolder = el('div');
  mapBox.append(mapHolder, mapLegend({ cells: Boolean(spotMap?.cells?.length) }));
  if (spotMapError) mapBox.append(message(spotMapError));
  nodes.push(mapBox);

  let cellsControl = null;
  let toggleHandler = null;
  const editableSpotMap = context === 'operator' && mission.mission_type === 'survey' && order && !['CLOSED', 'CANCELLED'].includes(order.status);
  const later = [];
  if (context === 'operator') {
    if (mission.status === 'DRAFT') later.push(() => reviewPanel(ctx, mission, rerender));
    later.push(() => downloadPanel(ctx, mission, order?.status));
    if (mission.mission_type === 'survey' && ['APPROVED', 'IN_FLIGHT', 'COMPLETED'].includes(mission.status)) later.push(() => imagesPanel(ctx, mission, rerender));
    if (mission.status === 'APPROVED') { later.push(() => preflightPanel(ctx, mission, order, rerender)); later.push(() => startPanel(ctx, mission, order, rerender)); }
    if (mission.status === 'IN_FLIGHT') later.push(() => logPanel(ctx, mission, rerender));
    if (['COMPLETED', 'ABORTED'].includes(mission.status)) later.push(() => reportedPanel(ctx, mission));
  } else nodes.push(message(t('mission_read_only'), 'info'));

  target.replaceChildren(...nodes.filter(Boolean));
  // The map needs its container in the document before Leaflet measures it.
  const map = createBaseMap(mapHolder);
  if (map) {
    drawMission(map, { boundary: order?.field?.boundary || null, geofence: mission.geofence || null, path: mission.path || null, spraySegments: mission.spray_segments || null });
    if (spotMap?.cells?.length) {
      cellsControl = drawCells(map, spotMap.cells, { selection: spotMap.operator_selection || [], selectable: editableSpotMap && canSelectCells(spotMap), onToggle: id => toggleHandler?.(id) });
    }
  }
  let scheduled = false;
  const scheduleRefresh = () => {
    const count = pollCounts.get(missionId) || 0;
    if (scheduled || count >= MAX_SPOT_POLLS) return;
    scheduled = true; pollCounts.set(missionId, count + 1);
    setTimeout(() => { if (target.isConnected && location.hash === route) rerender(); }, 5000);
  };
  if (spotMap) target.append(spotMapPanel(ctx, spotMap, { editable: editableSpotMap, cellsControl, onSelectionChange: handler => { toggleHandler = handler; }, scheduleRefresh }));
  else if (mission.mission_type === 'survey' && context === 'operator' && mission.status === 'COMPLETED') target.append(panel(t('spot_title'), el('p', { text: t('spot_none_yet') })));
  for (const build of later) target.append(build());
}
