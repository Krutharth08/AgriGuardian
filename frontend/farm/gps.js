// "Use my phone's location" and "Walk the field boundary" controls.
// The position is read only when the farmer taps a button (no background tracking); corners stay on the
// phone until the farmer saves the field. Text is set with textContent via el().
import { accuracyLevel, addCorner, boundaryText, geolocationErrorKey, pointFromPosition, polygonAreaHectares, worstAccuracy } from './gps-logic.js';
import { el, t } from '../drone/dom.js';
import { createBaseMap } from '../drone/missions-map.js';

const GPS_OPTIONS = { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 };

function readPosition() {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) { reject({ code: 0 }); return; }
    navigator.geolocation.getCurrentPosition(resolve, reject, GPS_OPTIONS);
  });
}

function accuracyText(point) {
  if (!point || point.accuracy === null) return t('gps_accuracy_unknown');
  return t(`gps_accuracy_${accuracyLevel(point.accuracy)}`, { metres: point.accuracy });
}

/** Button that fills a latitude/longitude pair from the phone. onPoint({lat, lon, accuracy}). */
export function useMyLocationButton(onPoint, { label } = {}) {
  const status = el('small', { class: 'gps-status', attrs: { 'aria-live': 'polite' } });
  const button = el('button', { class: 'button button-secondary gps-button', text: label || t('gps_use_my_location'), attrs: { type: 'button' } });
  button.addEventListener('click', async () => {
    button.disabled = true; status.textContent = t('gps_finding');
    try {
      const point = pointFromPosition(await readPosition());
      if (!point) throw { code: 2 };
      status.textContent = accuracyText(point);
      onPoint(point);
    } catch (error) { status.textContent = t(geolocationErrorKey(error)); }
    finally { button.disabled = false; }
  });
  return el('div', { class: 'gps-inline' }, button, status);
}

/**
 * Walk-the-boundary helper: the farmer stands at each corner and taps "Add this corner".
 * onChange({ text, corners, areaHa }) runs after every change so the form can update its boundary box.
 */
export function boundaryWalker(onChange) {
  let corners = [];
  let map = null; let layer = null;
  const mapHolder = el('div', { class: 'gps-map', attrs: { hidden: '' } });
  const status = el('p', { class: 'gps-status', attrs: { 'aria-live': 'polite' } });
  const summary = el('p', { class: 'gps-summary' });
  const add = el('button', { class: 'button button-primary gps-button', text: t('gps_add_corner'), attrs: { type: 'button' } });
  const undo = el('button', { class: 'button button-secondary', text: t('gps_undo'), attrs: { type: 'button', disabled: '' } });
  const clear = el('button', { class: 'button button-secondary', text: t('gps_clear'), attrs: { type: 'button', disabled: '' } });

  const redraw = () => {
    const areaHa = polygonAreaHectares(corners);
    const worst = worstAccuracy(corners);
    summary.textContent = corners.length === 0 ? t('gps_walk_empty')
      : corners.length < 3 ? t('gps_walk_need_more', { count: corners.length })
        : t('gps_walk_area', { count: corners.length, area: areaHa.toFixed(2), acres: (areaHa * 2.471).toFixed(2) });
    if (worst !== null && accuracyLevel(worst) === 'poor') summary.textContent += ` ${t('gps_walk_poor_warning')}`;
    undo.disabled = clear.disabled = corners.length === 0;
    onChange({ text: corners.length >= 3 ? boundaryText(corners) : '', corners, areaHa });
    if (!window.L) return;
    if (!map && corners.length) {
      mapHolder.hidden = false;
      map = createBaseMap(mapHolder, { center: [corners[0].lat, corners[0].lon], zoom: 17 });
    }
    if (!map) return;
    layer?.remove();
    const latlngs = corners.map(p => [p.lat, p.lon]);
    layer = window.L.layerGroup();
    (corners.length >= 3 ? window.L.polygon(latlngs, { color: '#2e7d32' }) : window.L.polyline(latlngs, { color: '#2e7d32' })).addTo(layer);
    corners.forEach((p, i) => window.L.circleMarker([p.lat, p.lon], { radius: 5, color: '#1b5e20' }).bindTooltip(String(i + 1)).addTo(layer));
    layer.addTo(map);
    if (latlngs.length) map.fitBounds(window.L.latLngBounds(latlngs).pad(0.3), { maxZoom: 19 });
  };

  add.addEventListener('click', async () => {
    add.disabled = true; status.textContent = t('gps_finding');
    try {
      const point = pointFromPosition(await readPosition());
      if (!point) throw { code: 2 };
      const before = corners.length;
      corners = addCorner(corners, point);
      status.textContent = corners.length === before ? t('gps_same_corner') : `${t('gps_corner_added', { number: corners.length })} ${accuracyText(point)}`;
      redraw();
    } catch (error) { status.textContent = t(geolocationErrorKey(error)); }
    finally { add.disabled = false; }
  });
  undo.addEventListener('click', () => { corners = corners.slice(0, -1); status.textContent = ''; redraw(); });
  clear.addEventListener('click', () => { corners = []; status.textContent = ''; redraw(); });

  const wrapper = el('fieldset', { class: 'gps-walker' },
    el('legend', { text: t('gps_walk_title') }),
    el('p', { class: 'drone-hint', text: t('gps_walk_help') }),
    el('div', { class: 'gps-actions' }, add, undo, clear),
    status, summary, mapHolder);
  redraw();
  return wrapper;
}
