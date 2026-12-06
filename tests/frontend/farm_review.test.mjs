// Run with: node --test tests/frontend/
// Regression tests from the farm planning security/QA review (docs/farm_planning/REVIEW.md).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as logic from '../../frontend/farm/logic.js';

const baseForm = { crop_name: 'Wheat', growth_stage: 'sowing', season: 'Rabi 2026', status: 'ACTIVE' };

test('Q-03: sown area exactly field area + 5% is accepted despite float rounding', () => {
  for (const [area, sown] of [[0.57, '0.5985'], [0.69, '0.7245'], [2, '2.1']]) {
    assert.equal(logic.validateCropRecord({ ...baseForm, sown_area_ha: sown }, { fieldAreaHa: area }).errors.sown_area_ha, undefined, `${area} -> ${sown}`);
  }
  assert.equal(logic.validateCropRecord({ ...baseForm, sown_area_ha: '0.5986' }, { fieldAreaHa: 0.57 }).errors.sown_area_ha, 'err_area_exceeds_field');
});

test('provider URLs: only https becomes a link', () => {
  for (const url of ['javascript:alert(1)', 'JAVASCRIPT:alert(1)', ' javascript:alert(1)', 'data:text/html,x', 'http://pib.gov.in', 'vbscript:x']) {
    assert.equal(logic.safeHttpsUrl(url), null, url);
  }
  assert.equal(logic.safeHttpsUrl('https://www.pib.gov.in/PressReleasePage.aspx?PRID=2260617'), 'https://www.pib.gov.in/PressReleasePage.aspx?PRID=2260617');
});
