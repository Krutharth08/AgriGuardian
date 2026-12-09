import test from 'node:test';
import assert from 'node:assert/strict';

const { SCREEN_STRINGS } = await import('../../frontend/farmer/screen-strings.js');
const { outbreakText } = await import('../../frontend/workflows/logic.js');

const KEYS = ['wf_scheduled_one', 'wf_scheduled_many', 'wf_due_today', 'wf_due_in_one', 'wf_due_in_many', 'wf_outcomes',
  'wf_rule', 'wf_fields_badge', 'wf_last_seen', 'wf_no_location_one', 'wf_no_location_many', 'wf_outbreak_yours',
  'wf_outbreak_other', 'ai_status_ready', 'ai_status_not_ready', 'ai_status_checking'];

test('follow-up, outbreak and AI status sentences exist in all seven languages with the same placeholders', () => {
  for (const code of ['en', 'hi', 'gu', 'mr', 'te', 'ta', 'pa']) {
    for (const key of KEYS) {
      const text = SCREEN_STRINGS[code][key];
      assert.ok(text, `${code}.${key} missing`);
      const placeholders = text.match(/\{\w+\}/g)?.sort().join() || '';
      const english = SCREEN_STRINGS.en[key].match(/\{\w+\}/g)?.sort().join() || '';
      assert.equal(placeholders, english, `${code}.${key} placeholders`);
    }
  }
});

test('outbreak sentence in Hindi', () => {
  const translate = (key, vars) => SCREEN_STRINGS.hi[key].replace(/\{(\w+)\}/g, (_, name) => String(vars[name]));
  const alert = { includes_your_field: false, fields_affected: 3, condition: 'Rust', field_name: 'North plot', within_km: 10 };
  assert.equal(outbreakText(alert, translate), 'Rust North plot से 10 कि.मी. के भीतर 3 दूसरे खेतों पर दिखा।');
  assert.match(outbreakText(alert), /^Rust was observed on 3 other fields within 10 km of North plot\.$/);
});
