// Run with: node --test tests/frontend/
// Pure logic for the drone spraying screens (frontend/drone/logic.js). No DOM and no network.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as logic from '../../frontend/drone/logic.js';
import { droneEnglish } from '../../frontend/drone/strings.js';

const SHA = 'a'.repeat(64);
const OTHER_SHA = 'b'.repeat(64);

test('exact KVK fallback and operator dose sentence match the spec', () => {
  assert.equal(logic.KVK_MESSAGE, 'No verified recommendation — contact your local KVK/agriculture officer.');
  assert.equal(logic.OPERATOR_DOSE_SENTENCE, 'Final dose is set by the licensed operator according to the label and SOP.');
  assert.equal(droneEnglish.mode_operator_manual, 'Spray area chosen by the operator on the map (aerial AI model not available)');
  assert.equal(droneEnglish.mode_full_field, 'Full-field spray (no spot map used)');
});

test('every order status in §C.2 has a label, and unknown statuses are not invented', () => {
  const expected = ['AWAITING_STORE', 'NO_STORE_AVAILABLE', 'AWAITING_OPERATOR', 'NO_OPERATOR_AVAILABLE', 'OPERATOR_ASSIGNED', 'SPRAY_PLAN_APPROVED', 'CHEMICAL_LOADED', 'IN_FLIGHT', 'FLIGHT_COMPLETED', 'CLOSED', 'CANCELLED'];
  assert.deepEqual([...logic.ORDER_STATUSES].sort(), [...expected].sort());
  for (const status of expected) {
    const key = logic.orderStatusKey(status);
    assert.equal(key, `order_status_${status}`);
    assert.ok(droneEnglish[key], `missing English label for ${status}`);
  }
  assert.equal(logic.orderStatusKey('SOMETHING_NEW'), null);
  assert.equal(logic.orderStatusTone('CANCELLED'), 'bad');
  assert.equal(logic.orderStatusTone('NO_STORE_AVAILABLE'), 'bad');
  assert.equal(logic.orderStatusTone('NO_OPERATOR_AVAILABLE'), 'bad');
  assert.equal(logic.orderStatusTone('CLOSED'), 'ok');
  assert.equal(logic.orderStatusTone('IN_FLIGHT'), 'live');
  assert.equal(logic.orderStatusTone('nope'), 'muted');
});

test('timeline steps show progress, blocked matching and where an order was cancelled', () => {
  const states = status => logic.orderSteps(status).map(step => step.state);
  assert.deepEqual(states('AWAITING_STORE'), ['current', 'todo', 'todo', 'todo', 'todo', 'todo', 'todo', 'todo']);
  assert.deepEqual(states('CHEMICAL_LOADED'), ['done', 'done', 'done', 'done', 'current', 'todo', 'todo', 'todo']);
  assert.deepEqual(states('CLOSED'), Array(8).fill('done'));
  assert.deepEqual(states('NO_STORE_AVAILABLE'), ['blocked', 'todo', 'todo', 'todo', 'todo', 'todo', 'todo', 'todo']);
  assert.deepEqual(states('NO_OPERATOR_AVAILABLE'), ['done', 'blocked', 'todo', 'todo', 'todo', 'todo', 'todo', 'todo']);
  assert.deepEqual(logic.orderSteps('CANCELLED', 'SPRAY_PLAN_APPROVED').map(step => step.state), ['done', 'done', 'done', 'cancelled', 'todo', 'todo', 'todo', 'todo']);
  assert.deepEqual(logic.orderSteps('CANCELLED', 'NO_OPERATOR_AVAILABLE').map(step => step.state), ['done', 'cancelled', 'todo', 'todo', 'todo', 'todo', 'todo', 'todo']);
  assert.deepEqual(states('CANCELLED'), Array(8).fill('todo'), 'unknown origin shows no fake progress');
  assert.equal(logic.cancelledFrom([{ to_status: 'AWAITING_STORE', from_status: null }, { to_status: 'CANCELLED', from_status: 'AWAITING_STORE' }]), 'AWAITING_STORE');
  assert.equal(logic.cancelledFrom(null), null);
});

test('order actions follow the state machine and the viewing role', () => {
  const order = status => ({ status });
  for (const status of ['AWAITING_STORE', 'NO_STORE_AVAILABLE', 'AWAITING_OPERATOR', 'NO_OPERATOR_AVAILABLE', 'OPERATOR_ASSIGNED', 'SPRAY_PLAN_APPROVED', 'CHEMICAL_LOADED']) {
    assert.equal(logic.orderActions(order(status), 'farmer').cancel, true, status);
    assert.equal(logic.orderActions(order(status), 'admin').cancel, true, status);
    assert.equal(logic.orderActions(order(status), 'store').cancel, false, status);
    assert.equal(logic.orderActions(order(status), 'operator').cancel, false, status);
  }
  for (const status of ['IN_FLIGHT', 'FLIGHT_COMPLETED', 'CLOSED', 'CANCELLED']) assert.equal(logic.orderActions(order(status), 'farmer').cancel, false, status);
  assert.equal(logic.orderActions({ status: 'IN_FLIGHT', allowed_actions: ['cancel'] }, 'admin').cancel, false, 'IN_FLIGHT can never be cancelled');
  assert.equal(logic.orderActions(order('NO_STORE_AVAILABLE'), 'farmer').retry, true);
  assert.equal(logic.orderActions(order('AWAITING_STORE'), 'farmer').retry, false);
  assert.equal(logic.orderActions(order('FLIGHT_COMPLETED'), 'farmer').feedback, true);
  assert.equal(logic.orderActions(order('CLOSED'), 'farmer').feedback, false);
  assert.equal(logic.orderActions(order('SPRAY_PLAN_APPROVED'), 'store').load, true);
  assert.equal(logic.orderActions({ ...order('SPRAY_PLAN_APPROVED'), chemical_load: { batch_number: 'x' } }, 'store').load, false);
  assert.equal(logic.orderActions(order('OPERATOR_ASSIGNED'), 'store').load, false);
  assert.equal(logic.orderActions(order('SPRAY_PLAN_APPROVED'), 'farmer').load, false);
  assert.equal(logic.orderActions(order('OPERATOR_ASSIGNED'), 'operator').spray, true);
  assert.equal(logic.orderActions(order('IN_FLIGHT'), 'operator').spray, false);
  assert.equal(logic.orderActions(order('AWAITING_OPERATOR'), 'operator').survey, false);
  assert.equal(logic.orderActions({ status: 'X', allowed_actions: ['feedback'] }, 'farmer').feedback, true, 'server allowed_actions is honoured');
  assert.equal(logic.orderActions({ status: 'FLIGHT_COMPLETED', allowed_actions: [] }, 'farmer').feedback, false, 'feedback already given: the server list wins');
  assert.equal(logic.orderActions({ status: 'AWAITING_STORE', allowed_actions: [] }, 'farmer').cancel, false, 'the server list wins over the status fallback');
  assert.equal(logic.orderActions({ status: 'OPERATOR_ASSIGNED', allowed_actions: ['generate_survey', 'generate_spray'] }, 'operator').spray, true);
  assert.equal(logic.orderActions({ status: 'OPERATOR_ASSIGNED', allowed_actions: ['generate_survey', 'generate_spray'] }, 'store').spray, false, 'context still applies');
  assert.equal(logic.orderActions({ status: 'SPRAY_PLAN_APPROVED', allowed_actions: ['load'] }, 'store').load, true);
});

test('treatment lookup: anything but verified shows exactly the KVK message and no products', () => {
  for (const status of ['no_verified_recommendation', 'analysis_abstained', 'analysis_not_completed', 'crop_unknown', 'healthy', 'weird']) {
    const view = logic.treatmentView({ status, chemical: [{ product_key: 'p', approved_for_drone: true, label_dose: { min: 1, max: 2, unit: 'g/ha' } }], message: 'server text' });
    assert.equal(view.message, logic.KVK_MESSAGE, status);
    assert.deepEqual(view.chemical, []);
    assert.deepEqual(view.orderable, []);
  }
  assert.equal(logic.treatmentView(null).message, logic.KVK_MESSAGE);
  const empty = logic.treatmentView({ status: 'verified', chemical: [], non_chemical: [] });
  assert.equal(empty.state, 'no_verified_recommendation');
  assert.equal(empty.message, logic.KVK_MESSAGE);
  const drone = { product_key: 'a', approved_for_drone: true, label_dose: { min: 1, max: 2, unit: 'ml/ha' } };
  const notDrone = { product_key: 'b', approved_for_drone: false, label_dose: { min: 1, max: 2, unit: 'ml/ha' } };
  const noDose = { product_key: 'c', approved_for_drone: true, label_dose: null };
  const view = logic.treatmentView({ status: 'verified', chemical: [drone, notDrone, noDose], non_chemical: [] });
  assert.equal(view.state, 'verified');
  assert.deepEqual(view.orderable, [drone]);
});

test('dose is always shown as the label range, never a single computed number', () => {
  assert.equal(logic.doseRangeText({ min: 200, max: 250, unit: 'ml/ha' }), '200–250 ml/ha');
  assert.equal(logic.doseRangeText({ min: 1.5, max: 1.5, unit: 'g/L', water_volume_l_per_ha: 500 }), '1.5–1.5 g/L · water 500 L/ha');
  assert.equal(logic.doseRangeText({ min: 1, unit: 'g/ha' }), null);
  assert.equal(logic.doseRangeText({ min: 1, max: 2 }), null);
  assert.equal(logic.doseRangeText(null), null);
});

test('only https source links are linkable', () => {
  assert.equal(logic.safeHttpsUrl('https://icar.org.in/x'), 'https://icar.org.in/x');
  assert.equal(logic.safeHttpsUrl('http://example.org'), null);
  assert.equal(logic.safeHttpsUrl('javascript:alert(1)'), null);
  assert.equal(logic.safeHttpsUrl('data:text/html,hi'), null);
  assert.equal(logic.safeHttpsUrl(42), null);
});

test('video pre-checks follow the spec limits (50 MB, 2–30 s, MP4/MOV/WEBM)', () => {
  const file = (name, type, size) => ({ name, type, size });
  assert.equal(logic.validateVideoFile(file('a.mp4', 'video/mp4', 1024)), null);
  assert.equal(logic.validateVideoFile(file('a.mov', 'video/quicktime', 1024)), null);
  assert.equal(logic.validateVideoFile(file('a.webm', '', 1024)), null, 'extension is used when the browser gives no type');
  assert.equal(logic.validateVideoFile(file('a.avi', 'video/x-msvideo', 1024)), 'video_err_type');
  assert.equal(logic.validateVideoFile(file('a.gif', 'image/gif', 1024)), 'video_err_type');
  assert.equal(logic.validateVideoFile(file('a.mp4', 'video/mp4', 50 * 1024 * 1024 + 1)), 'video_err_size');
  assert.equal(logic.validateVideoFile(file('a.mp4', 'video/mp4', 50 * 1024 * 1024)), null);
  assert.equal(logic.validateVideoFile(file('a.mp4', 'video/mp4', 0)), 'video_err_empty');
  assert.equal(logic.validateVideoFile(null), 'video_err_missing');
  assert.equal(logic.validateVideoDuration(0.5).error, 'video_err_short');
  assert.equal(logic.validateVideoDuration(45).error, 'video_err_long');
  assert.equal(logic.validateVideoDuration(10).error, null);
  assert.equal(logic.validateVideoDuration(Infinity).warning, 'video_warn_duration_unknown');
  assert.equal(logic.validateVideoDuration(Infinity).error, null);
});

test('video results are honest about abstention and frame counts', () => {
  const abstained = logic.videoResultView({ status: 'completed', abstained: true, disease_name: null, frame_summary: { media: { frames_sampled: 12, frames_usable: 2 }, aggregation: { reason: 'too few clear frames' } } });
  assert.equal(abstained.state, 'abstained');
  assert.equal(abstained.canLookUpTreatment, false);
  assert.deepEqual(abstained.frames, { sampled: 12, usable: 2 });
  assert.equal(abstained.reason, 'too few clear frames');
  const found = logic.videoResultView({ status: 'completed', abstained: false, disease_name: 'Brown Spot', frame_summary: { frames_sampled: 10 } });
  assert.equal(found.state, 'condition');
  assert.equal(found.canLookUpTreatment, true);
  assert.equal(found.frames.sampled, 10);
  assert.equal(logic.videoResultView({ status: 'failed' }).state, 'failed');
  assert.equal(logic.videoResultView({ status: 'pending' }).state, 'pending');
});

test('approve request is bound to the reviewed plan hash', () => {
  const mission = { id: 'm1', status: 'DRAFT', plan_sha256: SHA.toUpperCase() };
  assert.deepEqual(logic.buildApproveRequest(mission, { missionId: 'm1', headerSha256: SHA, confirmed: true }), { plan_sha256: SHA, confirm_reviewed: true });
  assert.deepEqual(logic.buildApproveRequest(mission, { missionId: 'm1', headerSha256: null, confirmed: true }), { plan_sha256: SHA, confirm_reviewed: true });
  assert.throws(() => logic.buildApproveRequest(mission, { missionId: 'm1', headerSha256: OTHER_SHA, confirmed: true }), /approve_err_changed/);
  assert.throws(() => logic.buildApproveRequest(mission, { missionId: 'm1', headerSha256: SHA, confirmed: false }), /approve_err_confirm/);
  assert.throws(() => logic.buildApproveRequest(mission, null), /approve_err_not_reviewed/);
  assert.throws(() => logic.buildApproveRequest(mission, { missionId: 'other', headerSha256: SHA, confirmed: true }), /approve_err_not_reviewed/);
  assert.throws(() => logic.buildApproveRequest({ ...mission, status: 'APPROVED' }, { missionId: 'm1', confirmed: true }), /approve_err_status/);
  assert.throws(() => logic.buildApproveRequest({ ...mission, plan_sha256: 'abc' }, { missionId: 'm1', confirmed: true }), /approve_err_hash/);
});

test('.plan download and take-off are offered only when the server would allow them', () => {
  const spray = status => ({ id: 'm', mission_type: 'spray', status });
  assert.equal(logic.planDownloadAllowed(spray('DRAFT'), 'CHEMICAL_LOADED'), false);
  assert.equal(logic.planDownloadAllowed(spray('APPROVED'), 'SPRAY_PLAN_APPROVED'), false);
  assert.equal(logic.planDownloadAllowed(spray('APPROVED'), 'CHEMICAL_LOADED'), true);
  assert.equal(logic.planDownloadAllowed(spray('IN_FLIGHT'), 'IN_FLIGHT'), true);
  assert.equal(logic.planDownloadAllowed(spray('SUPERSEDED'), 'CHEMICAL_LOADED'), false);
  assert.equal(logic.planDownloadAllowed({ mission_type: 'survey', status: 'APPROVED' }, 'OPERATOR_ASSIGNED'), true);
  const now = Date.parse('2026-12-02T10:00:00Z');
  const pass = { preflight_id: 'p', result: 'PASS', mission_id: 'm', valid_until: '2026-12-02T10:20:00Z' };
  assert.deepEqual(logic.startGate(spray('APPROVED'), 'CHEMICAL_LOADED', pass, now), { ok: true, reason: null });
  assert.equal(logic.startGate(spray('DRAFT'), 'CHEMICAL_LOADED', pass, now).reason, 'start_err_not_approved');
  assert.equal(logic.startGate(spray('APPROVED'), 'SPRAY_PLAN_APPROVED', pass, now).reason, 'start_err_not_loaded');
  assert.equal(logic.startGate(spray('APPROVED'), 'CHEMICAL_LOADED', { ...pass, result: 'BLOCKED' }, now).reason, 'start_err_preflight');
  assert.equal(logic.startGate(spray('APPROVED'), 'CHEMICAL_LOADED', { ...pass, valid_until: '2026-12-02T09:59:00Z' }, now).reason, 'start_err_preflight');
  assert.equal(logic.startGate(spray('APPROVED'), 'CHEMICAL_LOADED', { ...pass, mission_id: 'other' }, now).reason, 'start_err_preflight');
  assert.equal(logic.startGate({ id: 'm', mission_type: 'survey', status: 'APPROVED' }, 'OPERATOR_ASSIGNED', pass, now).ok, true, 'a survey needs no chemical load');
});

test('spray mode banner names the source and keeps the server fallback notice verbatim', () => {
  assert.equal(logic.sprayModeBanner({ mission_type: 'spray', spray_cell_source: 'full_field' }).key, 'mode_full_field');
  assert.equal(logic.sprayModeBanner({ mission_type: 'spray', spray_cell_source: 'operator_manual' }).key, 'mode_operator_manual');
  assert.equal(logic.sprayModeBanner({ mission_type: 'spray', spray_cell_source: 'aerial_model' }).key, 'mode_aerial_model');
  assert.equal(logic.sprayModeBanner({ mission_type: 'spray', spray_cell_source: 'aerial_model_edited' }).key, 'mode_aerial_model_edited');
  assert.equal(logic.sprayModeBanner({ mission_type: 'survey' }).key, 'mode_survey');
  const unknown = logic.sprayModeBanner({ mission_type: 'spray', spray_cell_source: null });
  assert.equal(unknown.key, 'mode_unknown');
  assert.equal(unknown.tone, 'bad');
  const notice = 'Spray area chosen by the operator on the map (aerial AI model not available)';
  assert.equal(logic.sprayModeBanner({ mission_type: 'spray', spray_cell_source: 'operator_manual', fallback_notice: notice }).notice, notice);
});

test('spot-map cells are coloured by probability; no data is grey and dashed; selection is blue', () => {
  assert.equal(logic.probabilityColor(0), '#f7f4c6');
  assert.equal(logic.probabilityColor(0.5), '#f2b95a');
  assert.equal(logic.probabilityColor(1), '#c8432f');
  assert.equal(logic.probabilityColor(7), '#c8432f', 'clamped');
  assert.equal(logic.probabilityColor(-1), '#f7f4c6', 'clamped');
  assert.equal(logic.probabilityColor(null), '#9aa3a0');
  assert.equal(logic.probabilityColor(Number.NaN), '#9aa3a0');
  const low = parseInt(logic.probabilityColor(0.25).slice(5, 7), 16);
  const high = parseInt(logic.probabilityColor(0.75).slice(5, 7), 16);
  assert.ok(high < low, 'blue channel falls as probability rises');
  const empty = logic.cellStyle({ id: 'r1c1', score: null });
  assert.equal(empty.fillColor, '#9aa3a0');
  assert.equal(empty.dashArray, '3 3');
  const flagged = logic.cellStyle({ id: 'r1c2', score: 0.9, flagged: true });
  assert.equal(flagged.color, '#8f1d12');
  assert.equal(flagged.weight, 2);
  const selected = logic.cellStyle({ id: 'r1c3', score: null }, { selected: true });
  assert.equal(selected.color, '#1f5fbf');
  assert.equal(selected.dashArray, null);
  assert.deepEqual(logic.toggleSelection(['a'], 'b'), ['a', 'b']);
  assert.deepEqual(logic.toggleSelection(['a', 'b'], 'a'), ['b']);
  assert.deepEqual(logic.toggleSelection(undefined, 'a'), ['a']);
  assert.equal(logic.canSelectCells({ status: 'model_unavailable', cells: [{ id: 'r0c0' }] }), true);
  assert.equal(logic.canSelectCells({ status: 'queued', cells: [{ id: 'r0c0' }] }), false);
  assert.equal(logic.canSelectCells({ status: 'model_unavailable', cells: [] }), false);
  assert.equal(logic.spotMapUsableForAerial({ status: 'model_unavailable' }), false);
  assert.equal(logic.spotMapUsableForAerial({ status: 'ok' }), true);
});

test('preflight checklist has all §E.9 items; spray-only items are excluded for surveys; all must be ticked', () => {
  const spray = logic.checklistFor('spray').map(item => item.key);
  const survey = logic.checklistFor('survey').map(item => item.key);
  assert.equal(spray.length, 12);
  assert.equal(survey.length, 8);
  for (const key of ['ppe_worn', 'buffer_from_water_and_non_target_crops', 'chemical_approved_for_drone_at_label_dose', 'chemical_batch_matches_load']) {
    assert.ok(spray.includes(key)); assert.ok(!survey.includes(key));
  }
  for (const key of spray) assert.ok(droneEnglish[`check_${key}`], `label for ${key}`);
  const allTrue = Object.fromEntries(spray.map(key => [key, true]));
  assert.equal(logic.allChecklistTicked('spray', allTrue), true);
  assert.equal(logic.allChecklistTicked('spray', { ...allTrue, ppe_worn: false }), false);
  assert.equal(logic.allChecklistTicked('survey', { ...allTrue, ppe_worn: false }), true);
  assert.equal(logic.allChecklistTicked('spray', { ...allTrue, vlos_maintained: 'yes' }), false, 'only literal true counts');
  assert.deepEqual(Object.keys(logic.checklistPayload('survey', allTrue)).sort(), [...survey].sort());
});

test('navigation entries depend on role and profiles', () => {
  assert.deepEqual(logic.droneNavVisibility({ role: 'farmer' }), { video: true, orders: true, store: false, operator: false, partner: true, adminDrone: false });
  assert.deepEqual(logic.droneNavVisibility({ role: 'farmer', hasStoreProfile: true }), { video: true, orders: true, store: true, operator: false, partner: false, adminDrone: false });
  assert.deepEqual(logic.droneNavVisibility({ role: 'operator', hasOperatorProfile: true }), { video: true, orders: true, store: false, operator: true, partner: false, adminDrone: false });
  assert.deepEqual(logic.droneNavVisibility({ role: 'store' }), { video: true, orders: true, store: true, operator: false, partner: false, adminDrone: false });
  assert.deepEqual(logic.droneNavVisibility({ role: 'admin' }), { video: true, orders: true, store: false, operator: false, partner: false, adminDrone: true });
  assert.deepEqual(logic.droneNavVisibility({}), { video: false, orders: false, store: false, operator: false, partner: false, adminDrone: false });
});

test('store and operator profile validation', () => {
  const today = '2026-12-02';
  const store = { business_name: 'Agro Kendra', licence_number: 'L-1', licence_issuing_authority: 'District Agriculture Officer', licence_valid_until: '2027-03-31', contact_phone: '+91 98765 43210', address: 'Main road', district: 'Nashik', state: 'Maharashtra', location: { lat: 19.99, lon: 73.79 }, service_radius_km: '25' };
  assert.deepEqual(logic.validateStoreProfile(store, today), { ok: true, errors: {} });
  assert.equal(logic.validateStoreProfile({ ...store, licence_valid_until: '2026-12-01' }, today).errors.licence_valid_until, 'err_expired');
  assert.equal(logic.validateStoreProfile({ ...store, location: { lat: NaN, lon: 73 } }, today).errors.location, 'err_location_required');
  assert.equal(logic.validateStoreProfile({ ...store, location: { lat: 95, lon: 73 } }, today).errors.location, 'err_location_range');
  assert.equal(logic.validateStoreProfile({ ...store, service_radius_km: '101' }, today).errors.service_radius_km, 'err_range');
  assert.equal(logic.validateStoreProfile({ ...store, contact_phone: 'call me' }, today).errors.contact_phone, 'err_phone');
  assert.equal(logic.validateStoreProfile({ ...store, contact_phone: '(0253) 2345' }, today).errors.contact_phone, 'err_phone', 'same rule as the API');
  assert.equal(logic.validateStoreProfile({ ...store, contact_phone: '0253-234567' }, today).ok, true);
  assert.equal(logic.validateStoreProfile({ ...store, business_name: '  ' }, today).errors.business_name, 'err_required');
  const operator = { full_name: 'R. Pilot', rpc_number: 'RPC-1', rpc_category: '', rpc_valid_until: '2027-01-01', rpto_name: '', contact_phone: '9876543210', base_location: { lat: 19, lon: 73 }, service_radius_km: '50' };
  assert.equal(logic.validateOperatorProfile(operator, today).ok, true);
  assert.equal(logic.validateOperatorProfile({ ...operator, service_radius_km: '201' }, today).errors.service_radius_km, 'err_range');
  assert.equal(logic.validateOperatorProfile({ ...operator, rpc_valid_until: '' }, today).errors.rpc_valid_until, 'err_date');
});

test('drone validation covers UIN, tank, swath, actuator and optional camera', () => {
  const drone = { uin: 'UA-1', make_model: 'Agri X', type_certificate_number: '', autopilot: 'px4', tank_capacity_l: '10', spray_swath_m: '4', max_flow_l_per_min: '', spray_actuator: { kind: 'actuator', index: 1 }, camera: { hfov_deg: '', image_width_px: '', image_height_px: '' } };
  assert.equal(logic.validateDrone(drone).ok, true);
  assert.equal(logic.validateDrone({ ...drone, autopilot: 'betaflight' }).errors.autopilot, 'err_required');
  assert.equal(logic.validateDrone({ ...drone, tank_capacity_l: '0' }).errors.tank_capacity_l, 'err_range');
  assert.equal(logic.validateDrone({ ...drone, spray_swath_m: '16' }).errors.spray_swath_m, 'err_range');
  const ardu = { ...drone, autopilot: 'ardupilot' };
  assert.equal(logic.validateDrone({ ...ardu, spray_actuator: { kind: 'servo', channel: 9, pwm_on: 1900, pwm_off: 1100 } }).ok, true);
  assert.equal(logic.validateDrone({ ...ardu, spray_actuator: { kind: 'servo', channel: 20, pwm_on: 1900, pwm_off: 1100 } }).errors.spray_actuator, 'err_actuator');
  assert.equal(logic.validateDrone({ ...ardu, spray_actuator: { kind: 'relay', index: 0 } }).ok, true);
  assert.equal(logic.validateDrone({ ...ardu, spray_actuator: { kind: 'relay', index: 16 } }).errors.spray_actuator, 'err_actuator');
  assert.equal(logic.validateDrone({ ...drone, spray_actuator: { kind: 'actuator', index: 5 } }).errors.spray_actuator, 'err_actuator');
  assert.equal(logic.validateDrone({ ...drone, spray_actuator: { kind: 'servo', channel: 9, pwm_on: 1900, pwm_off: 1100 } }).errors.spray_actuator, 'err_actuator_autopilot', 'PX4 needs an actuator output');
  assert.equal(logic.validateDrone({ ...ardu, spray_actuator: { kind: 'actuator', index: 1 } }).errors.spray_actuator, 'err_actuator_autopilot');
  assert.equal(logic.validateDrone({ ...drone, camera: { hfov_deg: '84', image_width_px: '32', image_height_px: '3000' } }).errors.camera, 'err_range');
  assert.equal(logic.validateDrone({ ...drone, spray_actuator: {} }).errors.spray_actuator, 'err_actuator');
  assert.equal(logic.validateDrone({ ...drone, camera: { hfov_deg: '84', image_width_px: '', image_height_px: '' } }).errors.camera, 'err_camera_partial');
  assert.equal(logic.validateDrone({ ...drone, camera: { hfov_deg: '84', image_width_px: '4000', image_height_px: '3000' } }).ok, true);
});

test('chemical load, mission log, feedback, order approval and admin decision validation', () => {
  const today = '2026-12-02';
  const load = { drone_id: 'd1', batch_number: 'B-77', quantity_value: '2.5', quantity_unit: 'L', manufacture_date: '', expiry_date: '2027-06-01', confirm: true };
  assert.equal(logic.validateChemicalLoad(load, today).ok, true);
  assert.equal(logic.validateChemicalLoad({ ...load, expiry_date: '2026-11-30' }, today).errors.expiry_date, 'err_expired');
  assert.equal(logic.validateChemicalLoad({ ...load, quantity_value: '0' }, today).errors.quantity_value, 'err_range');
  assert.equal(logic.validateChemicalLoad({ ...load, quantity_unit: 'gal' }, today).errors.quantity_unit, 'err_required');
  assert.equal(logic.validateChemicalLoad({ ...load, confirm: false }, today).errors.confirm, 'err_confirm');
  assert.equal(logic.validateChemicalLoad({ ...load, drone_id: '' }, today).errors.drone_id, 'err_drone_unknown');
  assert.equal(logic.validateChemicalLoad({ ...load, manufacture_date: '2027-01-01' }, today).errors.manufacture_date, 'err_manufacture_date');

  const mission = { mission_type: 'spray', spray_area_ha: 1 };
  const log = { outcome: 'completed', is_simulation: true, started_at: '2026-12-02T05:00:00Z', ended_at: '2026-12-02T05:20:00Z', area_sprayed_ha: '0.9', spray_volume_l: '', product_quantity_used: '', product_quantity_unit: '', notes: '' };
  assert.equal(logic.validateMissionLog(log, mission).ok, true);
  assert.equal(logic.validateMissionLog({ ...log, area_sprayed_ha: '1.06' }, mission).errors.area_sprayed_ha, 'err_area_too_large');
  assert.equal(logic.validateMissionLog({ ...log, area_sprayed_ha: '1.05' }, mission).ok, true);
  assert.equal(logic.validateMissionLog({ ...log, area_sprayed_ha: '' }, mission).errors.area_sprayed_ha, 'err_area_required');
  assert.equal(logic.validateMissionLog({ ...log, outcome: 'aborted', area_sprayed_ha: '' }, mission).ok, true, 'an abort may have no sprayed area');
  assert.equal(logic.validateMissionLog({ ...log, is_simulation: null }, mission).errors.is_simulation, 'err_required');
  assert.equal(logic.validateMissionLog({ ...log, ended_at: '2026-12-02T04:00:00Z' }, mission).errors.ended_at, 'err_end_before_start');
  assert.equal(logic.validateMissionLog({ ...log, product_quantity_used: '2' }, mission).errors.product_quantity_unit, 'err_required');
  assert.equal(logic.validateMissionLog({ ...log, telemetry: { name: 'flight.mp4', size: 10 } }, mission).errors.telemetry, 'err_telemetry_type');
  assert.equal(logic.validateMissionLog({ ...log, telemetry: { name: 'flight.ulg', size: 201 * 1024 * 1024 } }, mission).errors.telemetry, 'err_telemetry_size');
  assert.equal(logic.validateMissionLog({ ...log, area_sprayed_ha: '' }, { mission_type: 'survey' }).ok, true);

  assert.equal(logic.validateFeedback({ rating: '4', efficacy: 'improved', comment: '' }).ok, true);
  assert.equal(logic.validateFeedback({ rating: '6', efficacy: 'improved' }).errors.rating, 'err_rating');
  assert.equal(logic.validateFeedback({ rating: '3', efficacy: 'great' }).errors.efficacy, 'err_required');
  assert.equal(logic.validateFeedback({ rating: '3', efficacy: 'worse', comment: 'x'.repeat(2001) }).errors.comment, 'err_too_long');

  assert.equal(logic.validateOrderApproval({ ack_ai_observation: true, ack_label_dose: true, search_radius_km: '25' }).ok, true);
  assert.equal(logic.validateOrderApproval({ ack_ai_observation: true, ack_label_dose: false, search_radius_km: '25' }).errors.ack_label_dose, 'err_ack');
  assert.equal(logic.validateOrderApproval({ ack_ai_observation: true, ack_label_dose: true, search_radius_km: '150' }).errors.search_radius_km, 'err_range');
  assert.equal(logic.validateRetryRadius({ search_radius_km: '100' }).ok, true);
  assert.equal(logic.validateRetryRadius({ search_radius_km: '101' }).ok, false);
  assert.equal(logic.validateReason({ reason: ' ' }).errors.reason, 'err_required');

  assert.equal(logic.validateAdminDecision({ decision: 'APPROVE', note: 'licence copy seen', document_checked: true }).ok, true);
  assert.equal(logic.validateAdminDecision({ decision: 'APPROVE', note: 'licence copy seen', document_checked: false }).errors.document_checked, 'err_document_checked');
  assert.equal(logic.validateAdminDecision({ decision: 'APPROVE', note: '', document_checked: true }).errors.note, 'err_note_required');
  assert.equal(logic.validateAdminDecision({ decision: 'APPROVE', note: 'ok', document_checked: true }).errors.note, 'err_note_short');
  assert.equal(logic.validateAdminDecision({ decision: 'REJECT', note: 'expired', document_checked: false }).ok, true);
});

test('minutesLeft floors at zero', () => {
  const now = Date.parse('2026-12-02T10:00:00Z');
  assert.equal(logic.minutesLeft('2026-12-02T10:30:30Z', now), 30);
  assert.equal(logic.minutesLeft('2026-12-02T09:00:00Z', now), 0);
  assert.equal(logic.minutesLeft('soon', now), null);
});

test('orders open in the view that matches the caller\'s role on that order', () => {
  const order = roles => ({ id: 'o 1', viewer_roles: roles });
  assert.equal(logic.orderContext(order(['farmer'])), 'farmer');
  assert.equal(logic.orderContext(order(['store'])), 'store');
  assert.equal(logic.orderContext(order(['farmer', 'operator']), 'operator'), 'operator', 'a farmer flying their own order (J.6)');
  assert.equal(logic.orderContext(order(['farmer', 'operator'])), 'farmer');
  assert.equal(logic.orderContext({ id: 'x' }, 'store'), 'store', 'no viewer_roles: keep the dashboard context');
  assert.equal(logic.orderHref(order(['store']), 'store'), '#store/order/o%201');
  assert.equal(logic.orderHref(order(['farmer']), 'farmer'), '#orders/o%201');
  assert.equal(logic.isNoProfileError({ status: 404 }), true);
  assert.equal(logic.isNoProfileError({ status: 403, detail: { code: 'role_required' } }), true);
  assert.equal(logic.isNoProfileError({ status: 403, detail: { code: 'profile_not_verified' } }), false);
  assert.equal(logic.isNoProfileError({ status: 500 }), false);
});

test('admin abort targets only the mission that is in flight (QA-02)', () => {
  assert.equal(logic.inFlightMission(null), null);
  assert.equal(logic.inFlightMission({ missions: [] }), null);
  assert.equal(logic.inFlightMission({ missions: [{ id: 's', status: 'COMPLETED' }, { id: 'p', status: 'APPROVED' }] }), null);
  assert.deepEqual(logic.inFlightMission({ missions: [{ id: 's', status: 'COMPLETED' }, { id: 'p', status: 'IN_FLIGHT' }] }), { id: 'p', status: 'IN_FLIGHT' });
  assert.equal(logic.validateReason({ reason: '   ' }).ok, false);
  assert.equal(logic.validateReason({ reason: 'operator suspended' }).ok, true);
});

test('sourced but unreviewed treatments are shown with a warning and are never orderable', () => {
  const pending = { product_key: 'p', approved_for_drone: true, review_status: 'pending_review', label_dose: { min: 1, max: 1, unit: 'g/ha' } };
  const view = logic.treatmentView({ status: 'sourced_unverified', chemical: [pending], non_chemical: [], message: 'not yet checked' });
  assert.equal(view.state, 'sourced_unverified');
  assert.equal(view.unverified, true);
  assert.equal(view.message, 'not yet checked');
  assert.deepEqual(view.orderable, []);
  const verified = { ...pending, review_status: 'verified' };
  assert.deepEqual(logic.treatmentView({ status: 'verified', chemical: [verified, pending] }).orderable, [verified]);
  assert.deepEqual(logic.treatmentView({ status: 'verified', crop_unknown: true, chemical: [verified] }).orderable, []);
});
