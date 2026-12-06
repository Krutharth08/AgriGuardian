// Shared pieces for store and operator dashboards: verification status, location picking and offer cards.
import { minutesLeft } from './logic.js';
import { badge, definitionList, el, formatDateTime, inputField, message, panel, t } from './dom.js';
import { createLocationPicker } from './missions-map.js';

/** Accept {lat, lon}, {latitude, longitude} or a GeoJSON Point. Returns {lat, lon} or null. */
export function readPoint(value) {
  if (!value || typeof value !== 'object') return null;
  if (value.type === 'Point' && Array.isArray(value.coordinates)) return { lat: Number(value.coordinates[1]), lon: Number(value.coordinates[0]) };
  const lat = Number(value.lat ?? value.latitude);
  const lon = Number(value.lon ?? value.lng ?? value.longitude);
  return Number.isFinite(lat) && Number.isFinite(lon) ? { lat, lon } : null;
}

export function verificationTone(status, suspendedAt) {
  if (suspendedAt) return 'bad';
  return status === 'VERIFIED' ? 'ok' : status === 'REJECTED' ? 'bad' : 'warn';
}

export function verificationPanel(profile, kind) {
  const status = profile.verification_status || 'PENDING';
  const label = profile.suspended_at ? t('verification_SUSPENDED') : ['PENDING', 'VERIFIED', 'REJECTED'].includes(status) ? t(`verification_${status}`) : status;
  const help = profile.suspended_at ? t('verification_help_suspended') : t(`verification_help_${status === 'VERIFIED' ? 'verified' : status === 'REJECTED' ? 'rejected' : 'pending'}_${kind}`);
  return panel(t('verification_title'),
    el('div', { class: 'drone-status-line' }, badge(label, verificationTone(status, profile.suspended_at))),
    el('p', { text: help }),
    profile.verification_note ? el('p', { class: 'drone-hint', text: t('verification_note', { note: profile.verification_note }) }) : null,
    profile.verified_at ? el('small', { class: 'drone-hint', text: t('verification_at', { when: formatDateTime(profile.verified_at) }) }) : null);
}

/**
 * Latitude/longitude inputs plus a map picker. The returned wrapper spans the form;
 * read() gives {lat, lon} (numbers or NaN).
 */
export function locationField(label, name, initial) {
  const point = readPoint(initial);
  const lat = inputField(t('location_lat'), { type: 'number', name: `${name}_lat`, step: 'any', min: -90, max: 90, value: point?.lat ?? '', inputmode: 'decimal' });
  const lon = inputField(t('location_lon'), { type: 'number', name: `${name}_lon`, step: 'any', min: -180, max: 180, value: point?.lon ?? '', inputmode: 'decimal' });
  const mapHolder = el('div');
  const error = el('small', { class: 'drone-field-error', attrs: { 'data-error-for': name, 'aria-live': 'polite' } });
  const locate = el('button', { class: 'button button-secondary', text: t('location_use_mine'), attrs: { type: 'button' } });
  const wrapper = el('fieldset', { class: 'drone-wide drone-location' }, el('legend', { text: label }), el('p', { class: 'drone-hint', text: t('location_help') }), mapHolder, el('div', { class: 'drone-inline' }, lat.wrapper, lon.wrapper, locate), error);
  let picker = null;
  // Leaflet needs the element in the document; create the map on the next frame.
  requestAnimationFrame(() => {
    picker = createLocationPicker(mapHolder, { lat: point?.lat ?? null, lon: point?.lon ?? null, onChange: value => { lat.input.value = value.lat; lon.input.value = value.lon; } });
  });
  const sync = () => picker?.set(Number(lat.input.value), Number(lon.input.value));
  lat.input.addEventListener('change', sync); lon.input.addEventListener('change', sync);
  locate.addEventListener('click', () => {
    if (!navigator.geolocation) { error.textContent = t('location_unsupported'); return; }
    locate.disabled = true;
    navigator.geolocation.getCurrentPosition(position => {
      lat.input.value = Math.round(position.coords.latitude * 1e6) / 1e6;
      lon.input.value = Math.round(position.coords.longitude * 1e6) / 1e6;
      sync(); locate.disabled = false;
    }, () => { error.textContent = t('location_denied'); locate.disabled = false; }, { enableHighAccuracy: true, timeout: 15000 });
  });
  return { wrapper, read: () => ({ lat: lat.input.value === '' ? NaN : Number(lat.input.value), lon: lon.input.value === '' ? NaN : Number(lon.input.value) }) };
}

/** One offer, showing only what §E.4/§I.3 allow before acceptance. actions: nodes appended at the end. */
export function offerCard(offer, ...actions) {
  const product = offer.product || {};
  const quantity = offer.estimated_quantity;
  const left = minutesLeft(offer.expires_at);
  return el('article', { class: 'drone-card' },
    el('h3', { text: [product.active_ingredient, product.formulation].filter(Boolean).join(' · ') || product.product_key || t('offer_product_unknown') }),
    definitionList([
      [t('offer_district'), offer.district ?? null],
      [t('offer_distance'), typeof offer.distance_km === 'number' ? t('offer_distance_km', { km: Math.round(offer.distance_km) }) : null],
      [t('offer_area'), typeof offer.field_area_ha === 'number' ? `${offer.field_area_ha.toFixed(2)} ha` : null],
      [t('offer_quantity'), quantity ? (quantity.value != null ? `${quantity.value} ${quantity.unit || ''}${quantity.basis ? ` (${quantity.basis})` : ''}` : null) : undefined],
      [t('offer_expires'), offer.expires_at ? `${formatDateTime(offer.expires_at)}${left != null ? ` · ${t('offer_minutes_left', { minutes: left })}` : ''}` : null],
    ]),
    el('p', { class: 'drone-hint', text: t('offer_redaction_note') }),
    el('div', { class: 'dialog-actions' }, ...actions));
}

export function offerError(error) {
  const code = error?.detail && typeof error.detail === 'object' ? error.detail.code : null;
  if (code === 'offer_expired') return message(t('offer_expired'), 'warn');
  if (code === 'profile_not_verified') return message(t('offer_not_verified'), 'warn');
  return message(error.message);
}
