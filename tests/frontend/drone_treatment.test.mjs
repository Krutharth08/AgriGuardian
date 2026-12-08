// Run with: node --test tests/frontend/
// Treatment options page (QA Q5) and admin routing (QA Q6): dose conversions, registration rows,
// sourced non-chemical guidance, and the rendered card against the minimal fake DOM.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { installFakeDom, flush } from './farm_fake_dom.mjs';
import { droneEnglish, droneHindi } from '../../frontend/drone/strings.js';

installFakeDom('en');
const logic = await import('../../frontend/drone/logic.js');
const { renderTreatmentRoute } = await import('../../frontend/drone/treatment.js');

const kbDir = fileURLToPath(new URL('../../data/treatments/', import.meta.url));
const kbEntry = (file, id) => JSON.parse(readFileSync(`${kbDir}${file}`, 'utf8')).entries.find(entry => entry.id === id);
/** The shape backend/app/services/treatment_kb.py chemical_view() returns, built from a real KB entry. */
function chemicalView(entry, crop) {
  return {
    product_key: entry.id, active_ingredient: entry.product.active_ingredient, formulation: entry.product.formulation,
    trade_name: entry.product.trade_name, cib_rc_registration_no: entry.product.cib_rc_registration_no,
    label_dose: entry.label_dose, phi_days: entry.phi_days ?? null, approved_for_drone: entry.approved_for_drone,
    drone_approval: entry.drone_approval, target_type: entry.target_type, sources: entry.sources, review_status: entry.review.status, crop,
  };
}
const WHEAT_PROPICONAZOLE = kbEntry('wheat.json', 'wheat.rust.propiconazole.25_ec');

test('per-acre dose is shown for per-hectare label doses with field rounding', () => {
  assert.equal(logic.ACRES_PER_HECTARE, 2.471);
  assert.equal(logic.perAcreDoseText({ min: 500, max: 500, unit: 'ml/ha' }), '≈ 200 ml per acre'); // 202.3
  assert.equal(logic.perAcreDoseText({ min: 200, max: 250, unit: 'ml/ha' }), '≈ 81–100 ml per acre');
  assert.equal(logic.perAcreDoseText({ min: 1, max: 1.5, unit: 'kg/ha' }), '≈ 405–605 g per acre');
  assert.equal(logic.perAcreDoseText({ min: 2.5, max: 5, unit: 'kg/ha' }), '≈ 1–2 kg per acre');
  assert.equal(logic.perAcreDoseText({ min: 2, max: 3, unit: 'kg/ha' }), '≈ 810 g – 1.2 kg per acre');
  assert.equal(logic.perAcreDoseText({ min: 15, max: 15, unit: 'g/ha' }), '≈ 6.1 g per acre');
  assert.equal(logic.perAcreDoseText({ min: 1, max: 1, unit: 'L/ha' }), '≈ 405 ml per acre');
  // Already per acre, a concentration or a percentage: nothing to convert.
  for (const unit of ['g/acre', 'ml/acre', 'g/L', 'ml/10L', '%']) assert.equal(logic.perAcreDoseText({ min: 1, max: 2, unit }), null, unit);
  assert.equal(logic.perAcreDoseText({ min: 2, max: 1, unit: 'g/ha' }), null);
  assert.equal(logic.perAcreDoseText(null), null);
});

test('per 15-litre tank only when the KB entry states the water volume per hectare', () => {
  assert.equal(logic.perTankDoseText({ min: 500, max: 500, unit: 'ml/ha', water_volume_l_per_ha: 750 }), '≈ 10 ml per 15-litre tank');
  assert.equal(logic.perTankDoseText({ min: 750, max: 750, unit: 'ml/ha', water_volume_l_per_ha: 500 }), '≈ 23 ml per 15-litre tank'); // 22.5
  assert.equal(logic.perTankDoseText({ min: 1.5, max: 2, unit: 'g/L', water_volume_l_per_ha: 500 }), '≈ 23–30 g per 15-litre tank');
  assert.equal(logic.perTankDoseText({ min: 10, max: 10, unit: 'ml/10L', water_volume_l_per_ha: 500 }), '≈ 15 ml per 15-litre tank');
  assert.equal(logic.perTankDoseText({ min: 200, max: 200, unit: 'ml/acre', water_volume_l_per_ha: 500 }), '≈ 15 ml per 15-litre tank'); // 14.8
  // No stated water volume: never assume one, even for concentrations.
  for (const dose of [{ min: 500, max: 500, unit: 'ml/ha', water_volume_l_per_ha: null }, { min: 1.5, max: 2, unit: 'g/L' }, { min: 0.1, max: 0.1, unit: '%', water_volume_l_per_ha: 500 }]) {
    assert.equal(logic.perTankDoseText(dose), null, JSON.stringify(dose));
  }
});

test('every KB dose either converts or stays as the label states it, never NaN', () => {
  for (const file of ['rice.json', 'wheat.json', 'tomato.json', 'chilli.json', 'maize.json', 'potato.json']) {
    for (const entry of JSON.parse(readFileSync(`${kbDir}${file}`, 'utf8')).entries) {
      if (!entry.label_dose) continue;
      for (const text of [logic.perAcreDoseText(entry.label_dose), logic.perTankDoseText(entry.label_dose)]) {
        if (text !== null) assert.match(text, /^≈ \d+(\.\d+)?( (g|ml|kg|L))?(–| – )?(\d+(\.\d+)? )?(g|ml|kg|L) per (acre|15-litre tank)$/, `${entry.id}: ${text}`);
      }
      if (entry.label_dose.water_volume_l_per_ha == null) assert.equal(logic.perTankDoseText(entry.label_dose), null, entry.id);
    }
  }
});

test('registration rows show only what the KB has', () => {
  assert.deepEqual(logic.registrationRows({ trade_name: null, cib_rc_registration_no: null }), { tradeName: null, cibrc: null, missing: true });
  assert.deepEqual(logic.registrationRows({ trade_name: '  ', cib_rc_registration_no: undefined }), { tradeName: null, cibrc: null, missing: true });
  assert.deepEqual(logic.registrationRows({ trade_name: 'Tilt', cib_rc_registration_no: null }), { tradeName: 'Tilt', cibrc: null, missing: false });
});

test('non-chemical guidance is shown only with steps and an https source', () => {
  const sourced = kbEntry('tomato.json', 'tomato.leaf_curl_virus.non_chemical.vector_and_roguing');
  assert.ok(logic.hasSourcedSteps(sourced));
  assert.equal(logic.hasSourcedSteps({ ...sourced, sources: [] }), false);
  assert.equal(logic.hasSourcedSteps({ ...sourced, steps: [] }), false);
  assert.equal(logic.hasSourcedSteps({ ...sourced, sources: [{ url: 'http://example.org' }] }), false);
  const view = logic.treatmentView({ status: 'sourced_unverified', chemical: [], non_chemical: [{ ...sourced, sources: [] }] });
  assert.equal(view.state, 'no_verified_recommendation');
  assert.equal(logic.treatmentView({ status: 'sourced_unverified', chemical: [], non_chemical: [sourced] }).nonChemical.length, 1);
});

test('the chemical card drops empty registration rows and shows per-acre / per-tank amounts', async () => {
  assert.equal(WHEAT_PROPICONAZOLE.product.trade_name, null);
  assert.equal(WHEAT_PROPICONAZOLE.review.status, 'pending_review');
  const lookup = { status: 'sourced_unverified', analysis_id: 'a1', crop: 'Wheat', condition: 'Rust', chemical: [chemicalView(WHEAT_PROPICONAZOLE, 'Wheat')], non_chemical: [], message: 'not yet checked' };
  const target = document.createElement('div');
  await renderTreatmentRoute(target, { drone: { treatmentLookup: async () => lookup } }, ['a1']);
  await flush();
  const text = target.textContent;
  assert.doesNotMatch(text, /Not provided/);
  assert.doesNotMatch(text, /Trade name/);
  assert.doesNotMatch(text, /CIB&RC registration no\./);
  assert.match(text, /Registration details not yet added — check the product label before buying\./);
  assert.equal(text.split('Registration details not yet added').length - 1, 1);
  assert.match(text, /500 ml\/ha · water 750 L\/ha/);
  assert.match(text, /Per acre≈ 200 ml per acre/);
  assert.match(text, /Per 15-litre tank≈ 10 ml per 15-litre tank/);
  assert.match(text, /Not yet checked by an agronomist/);
  assert.doesNotMatch(text, /Checked by an agronomist(?!.)/);
  assert.match(text, /Final dose is set by the licensed operator according to the label and SOP\./);
});

test('a product without a stated water volume shows no tank amount', async () => {
  const entry = { ...chemicalView(WHEAT_PROPICONAZOLE, 'Wheat'), label_dose: { ...WHEAT_PROPICONAZOLE.label_dose, water_volume_l_per_ha: null }, trade_name: 'Label name', cib_rc_registration_no: null };
  const target = document.createElement('div');
  await renderTreatmentRoute(target, { drone: { treatmentLookup: async () => ({ status: 'sourced_unverified', analysis_id: 'a1', chemical: [entry], non_chemical: [] }) } }, ['a1']);
  const text = target.textContent;
  assert.match(text, /Trade nameLabel name/);
  assert.doesNotMatch(text, /CIB&RC/);
  assert.doesNotMatch(text, /Registration details not yet added/);
  assert.doesNotMatch(text, /15-litre tank/);
  assert.match(text, /Per acre/);
});

test('admins never see store, operator or partner screens', () => {
  for (const flags of [{}, { hasStoreProfile: true }, { hasOperatorProfile: true }]) {
    const visible = logic.droneNavVisibility({ role: 'admin', ...flags });
    assert.equal(visible.store, false);
    assert.equal(visible.operator, false);
    assert.equal(visible.partner, false);
    assert.equal(visible.adminDrone, true);
  }
  for (const view of ['store', 'operator', 'partner']) assert.equal(logic.droneRouteRedirect(view, 'admin'), 'admin-drone');
  for (const view of ['orders', 'video', 'treatment', 'admin-drone']) assert.equal(logic.droneRouteRedirect(view, 'admin'), null);
  for (const role of ['farmer', 'store', 'operator', undefined]) assert.equal(logic.droneRouteRedirect('store', role), null);
});

test('new treatment strings exist, Hindi keys have English sources, and video scores read neutrally', () => {
  assert.equal(droneEnglish.treatment_registration_missing, 'Registration details not yet added — check the product label before buying.');
  for (const key of ['treatment_dose_per_acre', 'treatment_dose_per_tank', 'treatment_dose_converted_note']) assert.ok(droneEnglish[key], key);
  for (const key of Object.keys(droneHindi)) assert.ok(key in droneEnglish, key);
  assert.equal(droneEnglish.video_top_scores, 'Top model scores (not a diagnosis)');
  assert.doesNotMatch(JSON.stringify(droneEnglish), /uncalibrated/i);
});
