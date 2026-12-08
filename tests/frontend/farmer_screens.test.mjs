// Run with: node --test tests/frontend/
// Farmer screens (frontend/farmer/screens.js): Overview and Crop health history follow the chosen language
// (QA 2026-12-09 Q2), saved analyses show the farmer card with expert details collapsed (Q4), and the AI copy
// says "calibrated" only for V4 results while always keeping "not a diagnosis" (Q3).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { installFakeDom, findAll } from './farm_fake_dom.mjs';

installFakeDom('en');
const { aiNote, historyCard, isCalibratedModel, overviewStats, renderHistory, renderOverview } = await import('../../frontend/farmer/screens.js');
const { FARMER_STRINGS } = await import('../../frontend/farmer/strings.js');
const { translations } = await import('../../frontend/i18n.js');

const root = fileURLToPath(new URL('../../frontend/', import.meta.url));
const records = [{ farm: { name: 'Test farm', district: 'Anand' }, fields: [{ id: 'f1', name: 'North', cropCycles: [{ status: 'active' }] }] }];
const analyses = { status: 'fulfilled', value: [{ id: 'a1' }, { id: 'a2' }] };
const text = node => node.textContent;
const byClass = (root, name) => root.all().filter(node => node.classList.contains(name));

function v4Record(overrides = {}) {
  return {
    id: 'aaaaaaaa-1111', field_id: 'f1', status: 'completed', health_status: 'unhealthy', health_confidence: 0.97,
    disease_name: 'Rust', confidence: 0.91, condition_classifier_used: true, abstained: false,
    top_predictions: [{ condition: 'Rust', confidence: 0.91 }, { condition: 'Brown Spot', confidence: 0.05 }],
    model_name: 'BioCLIP v4', model_version: 'V4', device: 'cpu', inference_ms: 812.4, crop_name: 'Wheat',
    created_at: '2026-12-08T10:00:00Z', ...overrides,
  };
}

test('Hindi Overview renders the Hindi "Check my crop" CTA and stat labels', () => {
  document.documentElement.lang = 'hi';
  const section = document.createElement('section');
  renderOverview(section, { records, analysesResult: analyses, language: 'hi' });
  const cta = section.querySelector('.farmer-check-cta');
  assert.ok(cta, 'CTA rendered');
  assert.match(text(cta), /मेरी फसल जाँचें/);
  assert.doesNotMatch(text(cta), /Check my crop/);
  assert.equal(text(section.querySelector('h1')), FARMER_STRINGS.hi.ov_title);
  const labels = findAll(section.querySelector('.overview-stats'), 'small').map(text);
  assert.deepEqual(labels, ['ov_stat_farms', 'ov_stat_fields', 'ov_stat_cycles', 'ov_stat_analyses'].map(key => FARMER_STRINGS.hi[key]));
  assert.ok(section.querySelector('.farmer-draft-note'), 'auto-translated text is flagged as an unreviewed draft');
});

test('re-rendering after a language change replaces the English text', () => {
  const section = document.createElement('section');
  renderOverview(section, { records, analysesResult: analyses, language: 'en' });
  assert.match(text(section.querySelector('.farmer-check-cta')), /Check my crop/);
  assert.equal(section.querySelector('.farmer-draft-note'), null, 'English is the reviewed source text');
  renderOverview(section, { records, analysesResult: analyses, language: 'hi' });
  assert.match(text(section.querySelector('.farmer-check-cta')), /मेरी फसल जाँचें/);
  assert.equal(section.querySelectorAll('.farmer-check-cta').length, 1, 'no duplicate content after re-render');
});

test('gu, mr, te, ta and pa have drafted Overview text; other languages fall back to English', () => {
  for (const code of ['gu', 'mr', 'te', 'ta', 'pa']) {
    const section = document.createElement('section');
    renderOverview(section, { records, analysesResult: analyses, language: code });
    assert.equal(text(findAll(section.querySelector('.farmer-check-cta'), 'b')[0]), FARMER_STRINGS[code].fr_cta_title, code);
    assert.notEqual(FARMER_STRINGS[code].fr_cta_title, FARMER_STRINGS.en.fr_cta_title, code);
  }
  const kannada = document.createElement('section');
  renderOverview(kannada, { records, analysesResult: analyses, language: 'kn' });
  assert.equal(text(findAll(kannada.querySelector('.farmer-check-cta'), 'b')[0]), 'Check my crop');
  assert.equal(translations.kn.ov_stat_farms, 'Farms', 'missing keys fall back to English in the i18n table');
  assert.equal(translations.hi.ov_stat_farms, FARMER_STRINGS.hi.ov_stat_farms, 'screen strings are merged into i18n');
});

test('overview stats count active cycles and report an unavailable analysis count honestly', () => {
  assert.deepEqual(overviewStats(records, analyses).map(item => item.value), [1, 1, 1, 2]);
  assert.equal(overviewStats(records, { status: 'rejected', reason: new Error('x') })[3].value, null);
});

test('overview places the live cards after the stats and calls the slot builders', () => {
  const section = document.createElement('section');
  const slot = document.createElement('div');
  renderOverview(section, { records, analysesResult: analyses, language: 'en', slots: () => [slot] });
  const children = section.children;
  assert.ok(children.indexOf(slot) > children.indexOf(section.querySelector('.overview-stats')));
  assert.ok(slot.classList.contains('overview-live-slot'));
});

test('"calibrated" only for V4 results; "not a diagnosis" always', () => {
  assert.equal(isCalibratedModel('V4'), true);
  assert.equal(isCalibratedModel('v4'), true);
  for (const version of ['V2', 'V2.1', 'V40', '', null, undefined, 'BioCLIP v4']) assert.equal(isCalibratedModel(version), false, String(version));
  assert.match(aiNote('V4', 'en'), /not a diagnosis/);
  assert.match(aiNote('V4', 'en'), /\bcalibrated\b/);
  assert.doesNotMatch(aiNote('V4', 'en'), /uncalibrated/);
  assert.match(aiNote('V2', 'en'), /not a diagnosis/);
  assert.match(aiNote('V2', 'en'), /uncalibrated/);
  assert.doesNotMatch(aiNote('V4', 'en') + aiNote('V2', 'en'), /57 crops|recogni[sz]es? (the )?crop/i, 'never claims crop recognition');
});

test('a saved V4 analysis shows the farmer card with KCC, WhatsApp, treatment, and collapsed expert details', () => {
  const card = historyCard(v4Record(), { language: 'en', onFollowup: () => {}, onFeedback: () => {} });
  const farmer = card.querySelector('.farmer-result');
  assert.ok(farmer, 'farmer card is the default view');
  assert.match(text(farmer.querySelector('.farmer-result-title')), /Problem found: Rust/);
  assert.ok(farmer.querySelector('.farmer-result-steps'), 'what to do now');
  const links = findAll(card, 'a');
  assert.ok(links.some(link => link.href === 'tel:18001801551'), 'Call Kisan Call Centre 1800-180-1551');
  assert.ok(links.some(link => String(link.href).startsWith('https://wa.me/')), 'WhatsApp share');
  assert.ok(links.some(link => link.href === '#treatment/aaaaaaaa-1111'), 'Treatment options stays visible');
  const details = findAll(card, 'details');
  assert.equal(details.length, 1);
  assert.equal(details[0].getAttribute('open'), null, 'expert details are collapsed');
  assert.equal(text(findAll(details[0], 'summary')[0]), 'Details for experts');
  assert.match(text(details[0]), /BioCLIP v4 · V4/);
  assert.match(text(details[0]), /calibrated scores, not a diagnosis/);
  assert.doesNotMatch(text(details[0]), /uncalibrated|Raw confidence/);
  assert.match(text(farmer.querySelector('.farmer-result-note')), /not a diagnosis/);
  const buttons = findAll(card, 'button').map(text);
  assert.ok(buttons.includes('Upload follow-up image'));
  assert.ok(buttons.includes('Give feedback'));
  // Expert details live inside the farmer card, below the farmer content.
  assert.ok(farmer.all().includes(details[0]));
});

test('a saved V2 analysis keeps "uncalibrated"', () => {
  const card = historyCard(v4Record({ model_name: 'ConvNeXt-Tiny condition classifier', model_version: 'V2.1' }), { language: 'en' });
  assert.match(text(card), /uncalibrated scores, not a diagnosis/);
  assert.match(text(card.querySelector('.farmer-result-note')), /uncalibrated/);
});

test('an abstained analysis stays honest: no condition, no treatment link', () => {
  const card = historyCard(v4Record({ abstained: true, disease_name: null, confidence: null, health_status: 'uncertain' }), { language: 'en' });
  assert.match(text(card.querySelector('.farmer-result-title')), /Not sure/);
  assert.ok(!findAll(card, 'a').some(link => String(link.href).startsWith('#treatment/')));
  assert.ok(findAll(card, 'a').some(link => link.href === 'tel:18001801551'));
  assert.match(text(card), /abstained/);
});

test('failed analyses show the reason and keep details collapsed; feedback state is respected', () => {
  const card = historyCard(v4Record({ status: 'failed', failure_reason: 'Image unreadable' }), { language: 'en' });
  assert.match(text(card.querySelector('h2')), /This check failed: Image unreadable/);
  assert.equal(card.querySelector('.farmer-result'), null);
  assert.equal(findAll(card, 'details').length, 1);
  const done = historyCard(v4Record(), { language: 'en', feedbackGiven: true });
  assert.ok(findAll(done, 'small').some(node => text(node) === 'Feedback submitted'));
});

test('Crop health history in Hindi uses translated headings, buttons and the follow-up comparison', () => {
  const section = document.createElement('section');
  const value = [v4Record({ id: 'b2', previous_analysis_id: 'b1', disease_name: null, confidence: null, health_status: 'healthy', health_confidence: 0.95, condition_classifier_used: false }), v4Record({ id: 'b1' })];
  renderHistory(section, { analysesResult: { status: 'fulfilled', value }, feedbackResult: { status: 'fulfilled', value: [] }, language: 'hi' });
  assert.equal(text(section.querySelector('h1')), FARMER_STRINGS.hi.hx_title);
  assert.match(text(section), /विशेषज्ञों के लिए विवरण/);
  assert.ok(findAll(section, 'button').some(node => text(node) === FARMER_STRINGS.hi.hx_upload_followup));
  assert.match(text(section.querySelector('.history-followup')), /रतुआ/);
  assert.match(text(section), /निदान नहीं/, 'Hindi "not a diagnosis"');
  const empty = document.createElement('section');
  renderHistory(empty, { analysesResult: { status: 'rejected', reason: new Error('offline') }, language: 'en' });
  assert.match(text(empty), /unavailable right now: offline/);
});

test('app.js re-renders the farmer pages on language change and uses the farmer screens', () => {
  const app = readFileSync(`${root}app.js`, 'utf8');
  assert.match(app, /languageSelect\.addEventListener\('change', \(\) => \{\s*applyLanguage\(languageSelect\.value\);\s*rerenderForLanguage\(\);/);
  assert.match(app, /from '\.\/farmer\/screens\.js'/);
  assert.ok(app.includes('renderOverview(views.get(\'overview\')'));
  assert.ok(app.includes('renderHistory(views.get(\'health\')'));
});

test('outdated AI copy is gone from the farmer screens (QA Q3)', () => {
  const sources = ['app.js', 'index.html', 'farmer/screens.js', 'farmer/result.js'].map(name => readFileSync(`${root}${name}`, 'utf8')).join('\n');
  for (const phrase of ['This image is sent to the Health Gate', 'Confidence is uncalibrated', 'Raw confidence', 'raw model confidence', 'Top model scores (uncalibrated, not a diagnosis)', 'Health Gate first, then the condition model', 'Crop identified:']) {
    assert.ok(!sources.includes(phrase), phrase);
  }
});

test('every data-i18n key in index.html exists in the English table', () => {
  const html = readFileSync(`${root}index.html`, 'utf8');
  const keys = [...html.matchAll(/data-i18n(?:-placeholder)?="([^"]+)"/g)].map(match => match[1]);
  assert.ok(keys.includes('an_submit') && keys.includes('an_step2_body'));
  for (const key of keys) assert.ok(translations.en[key], key);
});
