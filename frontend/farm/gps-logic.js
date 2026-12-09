// Pure helpers for locating a field with the phone's GPS (no DOM, no network). Unit-tested in
// tests/frontend/farm_gps.test.mjs. The phone's position is read only when the farmer taps a button;
// nothing is tracked in the background and only the saved field (point or boundary) leaves the phone.

/** Fixes worse than this (metres) are flagged: a field corner would land in the neighbour's plot. */
export const GOOD_ACCURACY_M = 15;
export const POOR_ACCURACY_M = 30;
const EARTH_RADIUS_M = 6371008.8;

export const round6 = value => Math.round(value * 1e6) / 1e6;

/** Plain-language quality of one GPS fix. */
export function accuracyLevel(metres) {
  if (!Number.isFinite(metres) || metres < 0) return 'unknown';
  if (metres <= GOOD_ACCURACY_M) return 'good';
  if (metres <= POOR_ACCURACY_M) return 'fair';
  return 'poor';
}

/** {lat, lon, accuracy} from a browser GeolocationPosition, rounded to ~0.1 m. */
export function pointFromPosition(position) {
  const coords = position?.coords || {};
  const lat = Number(coords.latitude); const lon = Number(coords.longitude);
  if (!Number.isFinite(lat) || !Number.isFinite(lon) || Math.abs(lat) > 90 || Math.abs(lon) > 180) return null;
  return { lat: round6(lat), lon: round6(lon), accuracy: Number.isFinite(coords.accuracy) ? Math.round(coords.accuracy) : null };
}

/** Great-circle distance in metres. */
export function distanceMetres(a, b) {
  const rad = Math.PI / 180;
  const dLat = (b.lat - a.lat) * rad; const dLon = (b.lon - a.lon) * rad;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dLon / 2) ** 2;
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
}

/** Adds a corner unless it is within `minGapM` of the previous corner (a double tap or GPS jitter). */
export function addCorner(corners, point, minGapM = 3) {
  if (!point) return corners;
  const previous = corners[corners.length - 1];
  if (previous && distanceMetres(previous, point) < minGapM) return corners;
  return [...corners, point];
}

/** Area of the walked polygon in hectares (spherical excess on a local equal-area projection). */
export function polygonAreaHectares(corners) {
  if (!Array.isArray(corners) || corners.length < 3) return 0;
  const rad = Math.PI / 180;
  const lat0 = corners.reduce((sum, p) => sum + p.lat, 0) / corners.length;
  const xy = corners.map(p => [p.lon * rad * EARTH_RADIUS_M * Math.cos(lat0 * rad), p.lat * rad * EARTH_RADIUS_M]);
  let twice = 0;
  for (let i = 0; i < xy.length; i += 1) {
    const [x1, y1] = xy[i]; const [x2, y2] = xy[(i + 1) % xy.length];
    twice += x1 * y2 - x2 * y1;
  }
  return Math.abs(twice) / 2 / 10000;
}

/** Text for the boundary box: one "longitude, latitude" line per corner (the format parseBoundary reads). */
export function boundaryText(corners) {
  return corners.map(p => `${round6(p.lon)}, ${round6(p.lat)}`).join('\n');
}

/** Worst accuracy among the corners, or null when none reported one. */
export function worstAccuracy(corners) {
  const values = corners.map(p => p.accuracy).filter(Number.isFinite);
  return values.length ? Math.max(...values) : null;
}

/** Plain-language message for a GeolocationPositionError code. */
export function geolocationErrorKey(error) {
  if (!error) return 'gps_error_unknown';
  if (error.code === 1) return 'gps_error_denied';
  if (error.code === 2) return 'gps_error_unavailable';
  if (error.code === 3) return 'gps_error_timeout';
  return 'gps_error_unknown';
}
