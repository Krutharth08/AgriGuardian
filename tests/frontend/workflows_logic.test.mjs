// Run with: node --test tests/frontend/
// Pure logic for the workflow screens (frontend/workflows/logic.js) and the IST forecast-day fix.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as logic from '../../frontend/workflows/logic.js';
import { forecastView, istToday } from '../../frontend/farm/logic.js';

const base = { decision: 'verified', credentials: 'MSc Agri, KVK Anand', notes: 'Checked the current CIB&RC label.' };

test('only agronomists and admins can review', () => {
  assert.equal(logic.canReview('agronomist'), true);
  assert.equal(logic.canReview('admin'), true);
  assert.equal(logic.canReview('farmer'), false);
  assert.equal(logic.canReview(undefined), false);
});

test('review form mirrors the API rules', () => {
  assert.equal(logic.validateReview(base, 'chemical').ok, true);
  assert.ok(logic.validateReview({ ...base, credentials: '' }, 'chemical').errors.credentials);
  assert.ok(logic.validateReview({ ...base, notes: 'ok' }, 'chemical').errors.notes);
  assert.equal(logic.validateReview({ ...base, decision: 'pending_review', notes: '' }, 'chemical').ok, true);
  assert.ok(logic.validateReview({ ...base, decision: 'retired', approved_for_drone: true }, 'chemical').errors.approved_for_drone);
  assert.ok(logic.validateReview({ ...base, approved_for_drone: true }, 'non_chemical').errors.approved_for_drone);
  const missing = logic.validateReview({ ...base, approved_for_drone: true, drone_source_url: 'http://x' }, 'chemical').errors;
  assert.ok(missing.drone_evidence && missing.drone_source_url && missing.drone_publisher);
});

test('payload only carries drone approval for a verified decision', () => {
  const drone = { ...base, approved_for_drone: true, drone_evidence: ' Listed ', drone_source_url: 'https://ppqs.gov.in/x', drone_publisher: 'CIB&RC' };
  assert.deepEqual(logic.reviewPayload('maize.a.b', drone).drone_approval, { evidence: 'Listed', source_url: 'https://ppqs.gov.in/x', publisher_type: 'CIB&RC' });
  const retired = logic.reviewPayload('maize.a.b', { ...drone, decision: 'retired' });
  assert.equal(retired.approved_for_drone, false);
  assert.equal(retired.drone_approval, undefined);
});

test('dose and title text keep the source values', () => {
  const item = { type: 'chemical', product: { active_ingredient: 'Mancozeb', formulation: '75% WP' }, label_dose: { min: 1.5, max: 2, unit: 'kg/ha', water_volume_l_per_ha: null } };
  assert.equal(logic.entryTitle(item), 'Mancozeb 75% WP');
  assert.equal(logic.doseLine(item), '1.5–2 kg/ha');
  assert.equal(logic.doseLine({ label_dose: { min: 2, max: 2, unit: 'g/L', water_volume_l_per_ha: 500 } }), '2 g/L · water 500 L/ha');
  assert.equal(logic.entryTitle({ type: 'non_chemical' }), 'Non-chemical practice');
});

test('outbreak text never names other farms', () => {
  const alert = { condition: 'Fall Armyworm', field_name: 'North plot', fields_affected: 3, includes_your_field: true, within_km: 10 };
  assert.equal(logic.outbreakText(alert), 'Fall Armyworm was observed on North plot and on 2 other fields within 10 km.');
  assert.equal(logic.outbreakText({ ...alert, includes_your_field: false, fields_affected: 4 }), 'Fall Armyworm was observed on 4 other fields within 10 km of North plot.');
});

test('follow-up comparison describes the later photo', () => {
  assert.equal(logic.followupComparison({}), null);
  assert.match(logic.followupComparison({ followup_analysis: { health_status: 'healthy', condition: null } }), /healthy/);
  assert.match(logic.followupComparison({ followup_analysis: { condition: 'Rust' } }), /Rust still detected/);
  assert.equal(logic.daysFrom(new Date(Date.now() + 2.5 * 86400000).toISOString()), 3);
});

test('forecast never shows a day before today in India', () => {
  assert.equal(istToday(new Date('2026-12-07T19:00:00Z')), '2026-12-08');
  assert.equal(istToday(new Date('2026-12-07T18:00:00Z')), '2026-12-07');
  const payload = { status: 'ok', days: ['2026-12-07', '2026-12-08', '2026-12-09'].map(date => ({ date, weather_code: 1, coverage_hours: 1 })) };
  const view = forecastView(payload, '2026-12-08');
  assert.deepEqual(view.days.map(day => day.date), ['2026-12-08', '2026-12-09']);
  assert.equal(view.days[0].coverageHours, 1);
});
