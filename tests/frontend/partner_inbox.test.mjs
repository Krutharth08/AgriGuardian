import test from 'node:test';
import assert from 'node:assert/strict';

const inbox = await import('../../frontend/drone/inbox-logic.js');
const { droneEnglish, droneHindi } = await import('../../frontend/drone/strings.js');

const orders = [
  { id: 'a', status: 'SPRAY_PLAN_APPROVED', created_at: '2026-12-10T10:00:00Z', allowed_actions: ['load'] },
  { id: 'b', status: 'OPERATOR_ASSIGNED', created_at: '2026-12-11T10:00:00Z', allowed_actions: [] },
  { id: 'c', status: 'CLOSED', created_at: '2026-12-09T10:00:00Z', allowed_actions: [] },
  { id: 'd', status: 'CANCELLED', created_at: '2026-12-08T10:00:00Z', allowed_actions: [] },
  { id: 'e', status: 'OPERATOR_ASSIGNED', created_at: '2026-12-12T10:00:00Z', allowed_actions: ['generate_spray'] },
];

test('store inbox: load waits on the shop, the rest is in progress / done / cancelled', () => {
  const buckets = inbox.orderBuckets(orders, 'store');
  assert.deepEqual(buckets.action.map(o => o.id), ['a']);
  assert.deepEqual(buckets.progress.map(o => o.id), ['e', 'b']); // newest first
  assert.deepEqual(buckets.done.map(o => o.id), ['c']);
  assert.deepEqual(buckets.cancelled.map(o => o.id), ['d']);
  assert.deepEqual(inbox.inboxCounts([{ offer_id: 'x' }], orders, 'store'), { requests: 1, action: 1, progress: 2, done: 1 });
});

test('operator inbox uses the operator actions', () => {
  assert.deepEqual(inbox.orderBuckets(orders, 'operator').action.map(o => o.id), ['e']);
});

test('countdown and new offers', () => {
  const now = Date.parse('2026-12-12T10:00:00Z');
  assert.equal(inbox.secondsLeft('2026-12-12T10:05:30Z', now), 330);
  assert.equal(inbox.secondsLeft('2026-12-12T09:00:00Z', now), 0);
  assert.equal(inbox.secondsLeft(null, now), null);
  assert.equal(inbox.countdownText(330), '5:30');
  assert.equal(inbox.countdownText(7), '0:07');
  assert.deepEqual(inbox.newOfferIds(['o1'], [{ offer_id: 'o1' }, { offer_id: 'o2' }]), ['o2']);
});

test('stock search groups by crop and matches pests', () => {
  const products = [
    { product_key: 'p1', crop: 'Maize', active_ingredient: 'Mancozeb', formulation: '75% WP', target_condition: 'Turcicum Leaf Blight' },
    { product_key: 'p2', crop: 'Wheat', active_ingredient: 'Propiconazole', formulation: '25% EC', target_condition: 'Yellow Rust' },
    { product_key: 'p3', crop: 'Maize', active_ingredient: 'Emamectin benzoate', formulation: '5% SG', target_condition: 'Fall Armyworm' },
  ];
  assert.deepEqual(inbox.groupProducts(products).map(g => [g.crop, g.items.length]), [['Maize', 2], ['Wheat', 1]]);
  assert.deepEqual(inbox.groupProducts(products, 'armyworm').map(g => g.items.map(p => p.product_key)), [['p3']]);
  assert.deepEqual(inbox.groupProducts(products, 'zzz'), []);
});

test('inbox strings exist in English and Hindi', () => {
  for (const key of Object.keys(droneEnglish).filter(k => k.startsWith('inbox_'))) assert.ok(droneHindi[key], key);
});
