import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  agronomistPayload, currentSeason, splitList, telLink, validateAgronomist, validateSoil, whatsappLink, whatsappMessage,
} from '../../frontend/connect/logic.js';
import { connectEnglish } from '../../frontend/connect/strings.js';

test('season follows the Indian crop calendar', () => {
  assert.equal(currentSeason(new Date(2026, 6, 1)), 'kharif');
  assert.equal(currentSeason(new Date(2026, 11, 23)), 'rabi');
  assert.equal(currentSeason(new Date(2027, 3, 10)), 'zaid');
});

test('soil form needs a soil type and season; soil test values are range-checked', () => {
  assert.deepEqual(validateSoil({ soil_type: 'alluvial', season: 'rabi' }), {});
  const errors = validateSoil({ soil_type: 'sand', season: 'monsoon', ph: '15', nitrogen_kg_ha: 'abc' });
  assert.equal(errors.soil_type, 'soil_err_type');
  assert.equal(errors.season, 'soil_err_season');
  assert.equal(errors.ph, 'soil_err_range');
  assert.equal(errors.nitrogen_kg_ha, 'soil_err_range');
  assert.deepEqual(validateSoil({ soil_type: 'black', season: 'kharif', ph: '' }), {});
});

test('call and WhatsApp links are built only from valid numbers', () => {
  assert.equal(telLink('+91 98765 43210'), 'tel:+919876543210');
  assert.equal(telLink('123'), null);
  assert.equal(whatsappLink('98765 43210'), 'https://wa.me/919876543210');
  assert.equal(whatsappLink('12'), null);
  const link = whatsappLink('9876543210', whatsappMessage({ urgent: true }));
  assert.match(link, /^https:\/\/wa\.me\/919876543210\?text=URGENT/);
  assert.doesNotMatch(whatsappMessage({ urgent: false }), /URGENT/);
});

test('agronomist listing needs credentials, a phone and consent', () => {
  const errors = validateAgronomist({});
  for (const key of ['full_name', 'qualification', 'organisation', 'credential_note', 'phone', 'languages', 'district', 'state', 'available_hours', 'consent_to_share_contact']) {
    assert.ok(errors[key], `missing error for ${key}`);
  }
  const ok = {
    full_name: 'Dr. Asha Patel', qualification: 'M.Sc. Agronomy', organisation: 'KVK Anand', credential_note: 'Subject matter specialist since 2015',
    phone: '9876543210', languages: 'Gujarati, Hindi, Gujarati', district: 'Anand', state: 'Gujarat', available_hours: '9am-5pm Mon-Sat',
    consent_to_share_contact: true, latitude: '', longitude: '22.5',
  };
  assert.deepEqual(validateAgronomist(ok), {});
  const payload = agronomistPayload(ok);
  assert.deepEqual(payload.languages, ['Gujarati', 'Hindi']);
  assert.equal(payload.latitude, null);
  assert.equal(payload.longitude, 22.5);
  assert.equal(payload.whatsapp, null);
  assert.deepEqual(splitList(' a, ,b '), ['a', 'b']);
});

test('every text key the screens use has an English string', () => {
  const source = readFileSync(new URL('../../frontend/connect/index.js', import.meta.url), 'utf8')
    + readFileSync(new URL('../../frontend/connect/logic.js', import.meta.url), 'utf8');
  const keys = new Set([...source.matchAll(/\bt\('([a-z_]+)'/g)].map(match => match[1]));
  for (const match of source.matchAll(/'((?:soil|ag)_err_[a-z_]+)'/g)) keys.add(match[1]);
  for (const season of ['kharif', 'rabi', 'zaid']) keys.add(`season_${season}`);
  for (const level of ['low', 'medium', 'high']) keys.add(`soil_rating_${level}`);
  const missing = [...keys].filter(key => !(key in connectEnglish));
  assert.deepEqual(missing, []);
});
