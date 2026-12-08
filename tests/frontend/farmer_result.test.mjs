// Run with: node --test tests/frontend/
// Farmer result card logic (frontend/farmer/result.js) and the drafted translations (frontend/farmer/strings.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { conditionName, farmerView, ft, sureness, whatsappUrl } from '../../frontend/farmer/result.js';
import { CONDITION_NAMES, FARMER_STRINGS } from '../../frontend/farmer/strings.js';

const CONDITIONS = ['Anthracnose', 'Aphid', 'Bacterial Leaf Blight', 'Blast', 'Brown Spot', 'Cercospora Leaf Spot', 'Curvularia Leaf Spot', 'Early Blight', 'Fall Armyworm', 'Fall Armyworm Symptoms', 'False Smut', 'Iris Yellow Spot Virus', 'Late Blight', 'Leaf Crinkle Virus', 'Leaf Curl Virus', 'Leaf Folder', 'Leaf Miner', 'Leaf Sheath Blight', 'Maydis Leaf Blight', 'Mites', 'Mosaic Virus', 'Papaya Ring Spot Virus', 'Powdery Mildew', 'Rice Skipper', 'Rust', 'Shoot and Fruit Borer', 'Sigatoka Leaf Spot', 'Sorghum Downy Mildew', 'Thrips', 'Tikka Leaf Spot', 'Tungro', 'Turcicum Leaf Blight', 'White Stem Borer', 'Yellow Stem Borer'];

test('every language has every farmer string', () => {
  const keys = Object.keys(FARMER_STRINGS.en);
  for (const [code, table] of Object.entries(FARMER_STRINGS)) assert.deepEqual(Object.keys(table).sort(), [...keys].sort(), code);
});

test('glossaries cover every condition the model reports', () => {
  for (const [code, table] of Object.entries(CONDITION_NAMES)) assert.deepEqual(Object.keys(table).sort(), [...CONDITIONS].sort(), code);
});

test('local condition names always keep the English name', () => {
  assert.equal(conditionName('Rust', 'hi'), 'रतुआ (रस्ट) (Rust)');
  assert.equal(conditionName('Rust', 'ta'), 'Rust');
  assert.equal(conditionName('Unknown Thing', 'hi'), 'Unknown Thing');
});

test('confidence becomes coarse bands only', () => {
  assert.equal(sureness(0.9), 'high');
  assert.equal(sureness(0.7), 'medium');
  assert.equal(sureness(0.3), 'low');
  assert.equal(sureness(null), null);
});

test('traffic light states', () => {
  const problem = farmerView({ status: 'completed', condition: 'Turcicum Leaf Blight', confidence: 0.834, health_status: 'unhealthy', analysis_id: 'a1' }, 'en');
  assert.equal(problem.state, 'problem');
  assert.equal(problem.title, 'Problem found: Turcicum Leaf Blight');
  assert.equal(problem.sureness, 'AI is somewhat sure');
  assert.equal(problem.canTreat, true);
  assert.equal(problem.steps.length, 3);
  const low = farmerView({ status: 'completed', condition: 'Rust', confidence: 0.4, analysis_id: 'a1' }, 'en');
  assert.equal(low.steps.length, 4);
  assert.equal(farmerView({ status: 'completed', health_status: 'healthy', health_confidence: 0.95 }, 'en').state, 'healthy');
  assert.equal(farmerView({ status: 'completed', abstained: true, health_status: 'unhealthy' }, 'en').state, 'unhealthy');
  assert.equal(farmerView({ status: 'completed', abstained: true, health_status: 'uncertain' }, 'en').canTreat, false);
  assert.equal(farmerView({ status: 'running' }, 'en'), null);
});

test('Hindi result uses the local name and is marked as a draft', () => {
  const view = farmerView({ status: 'completed', condition: 'Turcicum Leaf Blight', confidence: 0.9, analysis_id: 'a1' }, 'hi');
  assert.match(view.title, /टर्सिकम पत्ती झुलसा \(Turcicum Leaf Blight\)/);
  assert.equal(view.draft, true);
  assert.equal(farmerView({ status: 'completed', condition: 'Rust', confidence: 0.9 }, 'en').draft, false);
});

test('WhatsApp link carries only the plain result text', () => {
  const view = farmerView({ status: 'completed', condition: 'Rust', confidence: 0.9, analysis_id: 'secret-id' }, 'en');
  const url = whatsappUrl(view, 'en');
  assert.ok(url.startsWith('https://wa.me/?text='));
  assert.ok(!decodeURIComponent(url).includes('secret-id'));
  assert.equal(ft('fr_listen', {}, 'xx'), 'Listen');
});
