// Entry point for the farm planning screens (weather alerts, crop records, season estimate).
// app.js calls setupFarm() after sign-in, setFarmRecords() whenever the workspace reloads, and
// showFarmRoute() on every navigation. Routes: #weather-alerts, #crop-cycle/<fieldId>/<cycleId>.
import { FarmApi } from './api-farm.js';
import { cropRecordForm } from './crop-form.js';
import { renderCropCycleRoute } from './cycle.js';
import { renderAlertToggle, renderFieldWeather, renderWeatherAlertsRoute, renderWeatherCard } from './weather.js';
import { DroneApi } from '../drone/api-drone.js';
import { createPushControl } from '../drone/push.js';
import { el, message, t } from '../drone/dom.js';

export const FARM_VIEWS = new Set(['weather-alerts', 'crop-cycle']);
export const FARM_ROUTE_LABELS = { 'weather-alerts': 'navWeatherAlerts', 'crop-cycle': 'navCropCycle' };

let ctx = null;
let records = [];
let pending = null;

async function render(view, params) {
  const section = document.querySelector(`[data-view="${view}"]`);
  if (!section) return;
  // A fresh container per render, so a slower earlier render never overwrites a newer one.
  const target = el('div', { class: 'drone-page farm-page' });
  section.replaceChildren(target);
  try {
    if (view === 'weather-alerts') await renderWeatherAlertsRoute(target, ctx);
    else if (view === 'crop-cycle') await renderCropCycleRoute(target, ctx, params);
  } catch (error) {
    target.replaceChildren(message(t('section_failed', { reason: error.message })));
  }
}

/** Called by app.js after the profile is loaded. */
export function setupFarm({ api, profile, notify }) {
  ctx = { api, profile, notify, farm: new FarmApi(api), getRecords: () => records };
  // Reuse the existing Web Push opt-in (same subscription and storage key as the drone screens).
  ctx.drone = new DroneApi(api);
  ctx.renderPushControl = createPushControl(ctx);
  if (pending) { const { view, params } = pending; pending = null; render(view, params); }
}

/** Called by app.js with [{ farm, fields: [{ ...field, cropCycles }] }] (active records only). */
export function setFarmRecords(next) {
  const wasEmpty = !records.length;
  records = Array.isArray(next) ? next : [];
  // REVIEW Q-05: opening /#weather-alerts directly (the Web Push target) rendered before the workspace
  // loaded and kept saying "Add a field". Re-render once when the first records arrive.
  if (wasEmpty && records.length && ctx && typeof location !== 'undefined' && location.hash.startsWith('#weather-alerts')) render('weather-alerts', []);
}

/** Called by app.js on every navigation. Other views are ignored. */
export function showFarmRoute(view, params = []) {
  if (!FARM_VIEWS.has(view)) return;
  if (!ctx) { pending = { view, params }; return; }
  render(view, params);
}

/** Overview weather card; returns the slot element to place in the overview page. */
export function weatherCardSlot(currentRecords) {
  const slot = el('div', { class: 'farm-weather-slot-outer' });
  if (!ctx) return slot;
  renderWeatherCard(slot, ctx, currentRecords).catch(error => slot.replaceChildren(message(t('weather_unavailable_reason', { reason: error.message }), 'warn')));
  return slot;
}

/** Forecast + alerts for one field, for the Farms & fields page. */
export function fieldWeatherSlot(farm, field) {
  const slot = el('div', { class: 'farm-weather-slot-outer' }, el('p', { class: 'drone-loading', text: t('weather_loading') }));
  if (!ctx) { slot.replaceChildren(message(t('weather_unavailable'), 'warn')); return slot; }
  renderFieldWeather(slot, ctx, farm, field).catch(error => slot.replaceChildren(message(t('weather_unavailable_reason', { reason: error.message }), 'warn')));
  return slot;
}

/** Weather alert on/off toggle for the profile/settings dialog. */
export function weatherSettingsSlot() {
  const slot = el('div', { class: 'farm-settings' }, el('h3', { text: t('weather_settings_title') }));
  const inner = el('div');
  slot.append(inner);
  if (ctx) renderAlertToggle(inner, ctx);
  return slot;
}

/** Crop cycle create form for the Farms & fields page (app.js keeps the catalog empty/unavailable states). */
export function createCropCycleForm({ field, crops, onCreated }) {
  return cropRecordForm({
    crops, field, heading: t('crop_record_new', { field: field.name }),
    onSubmit: async body => { await ctx.farm.createCropCycle(field.id, body); await onCreated?.(); },
  });
}

/** Link to a crop cycle page. */
export function cropCycleLink(field, cycle) {
  return el('a', { class: 'button button-secondary farm-cycle-link', text: t('crop_record_open'), attrs: { href: `#crop-cycle/${encodeURIComponent(field.id)}/${encodeURIComponent(cycle.id)}` } });
}

/** Decorate a notification row in the bell when it is a weather alert. */
export function decorateNotification(row, item) {
  if (item?.notification_type !== 'weather_alert') return;
  row.classList.add('farm-notification');
  row.prepend(el('span', { class: 'farm-severity farm-severity-warning', text: t('notification_weather_tag') }));
  row.append(el('a', { class: 'text-button', text: t('notification_weather_open'), attrs: { href: '#weather-alerts' }, on: { click: () => row.closest('dialog')?.close() } }));
}
