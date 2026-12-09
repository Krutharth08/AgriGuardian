import test from 'node:test';
import assert from 'node:assert/strict';

const gps = await import('../../frontend/farm/gps-logic.js');
const { farmEnglish, farmHindi } = await import('../../frontend/farm/strings.js');

test('accuracy levels', () => {
  assert.equal(gps.accuracyLevel(5), 'good');
  assert.equal(gps.accuracyLevel(15), 'good');
  assert.equal(gps.accuracyLevel(25), 'fair');
  assert.equal(gps.accuracyLevel(80), 'poor');
  assert.equal(gps.accuracyLevel(undefined), 'unknown');
});

test('pointFromPosition rounds and rejects bad input', () => {
  assert.deepEqual(gps.pointFromPosition({ coords: { latitude: 22.5600001234, longitude: 72.9512345678, accuracy: 7.6 } }),
    { lat: 22.56, lon: 72.951235, accuracy: 8 });
  assert.equal(gps.pointFromPosition({ coords: { latitude: 120, longitude: 10 } }), null);
  assert.equal(gps.pointFromPosition(null), null);
});

test('addCorner ignores a double tap at the same spot', () => {
  const a = { lat: 22.56, lon: 72.95, accuracy: 5 };
  const sameSpot = { lat: 22.560005, lon: 72.95, accuracy: 5 }; // ~0.6 m away
  const next = { lat: 22.561, lon: 72.95, accuracy: 5 }; // ~111 m away
  let corners = gps.addCorner([], a);
  corners = gps.addCorner(corners, sameSpot);
  assert.equal(corners.length, 1);
  corners = gps.addCorner(corners, next);
  assert.equal(corners.length, 2);
});

test('area of a ~100 m x 100 m square is ~1 ha and the text matches parseBoundary format', () => {
  const dLat = 100 / 111195; // metres per degree of latitude
  const dLon = 100 / (111195 * Math.cos(22.56 * Math.PI / 180));
  const square = [
    { lat: 22.56, lon: 72.95 }, { lat: 22.56, lon: 72.95 + dLon },
    { lat: 22.56 + dLat, lon: 72.95 + dLon }, { lat: 22.56 + dLat, lon: 72.95 },
  ];
  const ha = gps.polygonAreaHectares(square);
  assert.ok(Math.abs(ha - 1) < 0.01, `area ${ha}`);
  const lines = gps.boundaryText(square).split('\n');
  assert.equal(lines.length, 4);
  assert.match(lines[0], /^72\.95, 22\.56$/); // longitude first
  assert.equal(gps.polygonAreaHectares(square.slice(0, 2)), 0);
});

test('worst accuracy and error messages', () => {
  assert.equal(gps.worstAccuracy([{ accuracy: 4 }, { accuracy: 35 }, {}]), 35);
  assert.equal(gps.worstAccuracy([{}]), null);
  assert.equal(gps.geolocationErrorKey({ code: 1 }), 'gps_error_denied');
  assert.equal(gps.geolocationErrorKey({ code: 3 }), 'gps_error_timeout');
});

test('every GPS string has English and Hindi', () => {
  const keys = Object.keys(farmEnglish).filter(key => key.startsWith('gps_'));
  assert.ok(keys.length >= 20);
  for (const key of keys) assert.ok(farmHindi[key], `missing Hindi for ${key}`);
  assert.equal(farmHindi.gps_add_corner, '📍 यह कोना जोड़ें');
});
