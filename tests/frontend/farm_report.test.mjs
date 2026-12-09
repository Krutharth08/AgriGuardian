import test from 'node:test';
import assert from 'node:assert/strict';

const { reportModel } = await import('../../frontend/farmer/report.js');

const records = [{
  farm: { name: '<script>alert(1)</script> Farm', village: 'Karamsad', district: 'Anand', state: 'Gujarat' },
  fields: [{ id: 'f1', name: 'North plot', area_hectares: 3.42, cropCycles: [{ crop_name: 'Maize', status: 'ACTIVE' }] }],
}];
const analyses = [
  { id: 'a1', field_id: 'f1', crop_name: 'Maize', created_at: '2026-12-07T10:00:00Z', status: 'completed', disease_name: 'Turcicum Leaf Blight', confidence: 0.834, abstained: false, health_status: 'unhealthy', model_version: 'V4' },
  { id: 'a2', field_id: 'zz', crop_name: 'Maize', created_at: '2026-12-08T10:00:00Z', status: 'completed', disease_name: null, abstained: true, health_status: 'unhealthy', model_version: 'V4' },
];

test('report model lists farms, fields with acres and checks newest first', () => {
  const model = reportModel(records, analyses, { language: 'en', now: new Date('2026-12-09T05:00:00Z') });
  assert.equal(model.farms[0].name, '<script>alert(1)</script> Farm'); // kept as text; rendered with textContent
  assert.equal(model.farms[0].place, 'Karamsad, Anand, Gujarat');
  assert.match(model.farms[0].fields[0].area, /^3\.42 ha \(8\.45 acres\)$/);
  assert.deepEqual(model.farms[0].fields[0].cycles, ['Maize · ACTIVE']);
  assert.equal(model.checks.length, 2);
  assert.equal(model.checks[0].field, 'Field not linked');
  assert.equal(model.checks[1].field, '<script>alert(1)</script> Farm · North plot');
  assert.match(model.checks[1].result, /Turcicum Leaf Blight/);
});

test('report model in Hindi', () => {
  const model = reportModel(records, analyses, { language: 'hi' });
  assert.match(model.farms[0].fields[0].area, /एकड़/);
  assert.equal(model.checks[0].field, 'प्लॉट जुड़ा नहीं');
});
