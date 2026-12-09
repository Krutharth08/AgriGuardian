// Weather card (overview), weather alerts page (#weather-alerts) and the alert on/off setting.
// Server text (alert rule, advice, field names) is only ever set with textContent via el().
import { alertCodeKey, alertValueText, forecastView, formatMeasure, istToday, severityKey, sortAlerts, topSeverity, validateFieldPoint, weatherCodeInfo } from './logic.js';
import { useMyLocationButton } from './gps.js';
import { button, el, formatDateTime, inputField, lang, loading, message, pageHead, panel, readForm, showErrors, sourceLink, t } from '../drone/dom.js';

const OVERVIEW_FIELD_LIMIT = 3;

function dayLabel(iso, coverageHours = null) {
  // MET Norway has no past hours, so "today" may only cover the rest of the day.
  if (iso === istToday()) return coverageHours !== null && coverageHours < 20 ? t('weather_rest_of_today') : t('weather_today');
  const date = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString(lang(), { weekday: 'short', day: 'numeric', month: 'short' });
}

function severityText(severity) {
  return t(severityKey(severity) || 'severity_unknown');
}

function alertName(alert) {
  const key = alertCodeKey(alert?.code);
  return key ? t(key) : String(alert?.title || alert?.code || t('severity_unknown'));
}

/** One alert, highlighted by severity, with rule, forecast value, advice and an optional dismiss button. */
export function alertCard(alert, ctx, { onDismissed, showField = true, dismissible = true } = {}) {
  const severity = severityKey(alert.severity) ? String(alert.severity).toLowerCase() : 'unknown';
  const card = el('article', { class: `farm-alert farm-alert-${severity}`, attrs: { role: severity === 'extreme' || severity === 'severe' ? 'alert' : null } });
  const head = el('div', { class: 'farm-alert-head' },
    el('span', { class: `farm-severity farm-severity-${severity}`, text: severityText(alert.severity) }),
    el('b', { text: alertName(alert) }),
    alert.forecast_date ? el('span', { class: 'farm-alert-day', text: t('alert_for_day', { date: dayLabel(alert.forecast_date) }) }) : null);
  card.append(head);
  if (showField && (alert.field_name || alert.farm_name)) card.append(el('small', { text: [alert.farm_name, alert.field_name].filter(Boolean).join(' · ') }));
  card.append(el('p', { class: 'farm-alert-facts' },
    el('span', { text: t('alert_value', { value: alertValueText(alert) }) }),
    alert.rule ? el('span', { text: t('alert_rule', { rule: alert.rule }) }) : null));
  if (alert.advice) card.append(el('div', { class: 'farm-alert-advice' }, el('b', { text: t('alert_advice') }), el('p', { text: alert.advice })));
  if (alert.dismissed_at) card.append(el('small', { text: t('alert_dismissed_on', { when: formatDateTime(alert.dismissed_at) }) }));
  else if (dismissible && alert.id) {
    const status = el('span', { attrs: { 'aria-live': 'polite' } });
    const dismiss = button(t('alert_dismiss'), async () => {
      dismiss.disabled = true;
      try {
        await ctx.farm.dismissAlert(alert.id);
        ctx.notify(t('alert_dismissed'));
        card.remove();
        onDismissed?.(alert);
      } catch (error) {
        status.replaceChildren(message(t('alert_dismiss_failed', { reason: error.message })));
        dismiss.disabled = false;
      }
    });
    card.append(el('div', { class: 'farm-alert-actions' }, dismiss, status));
  }
  return card;
}

function dayCell(day) {
  const info = weatherCodeInfo(day.code);
  const label = t(info.key);
  const flagged = topSeverity(day.flags);
  return el('li', { class: `farm-day${flagged ? ` farm-day-${flagged}` : ''}` },
    el('b', { class: 'farm-day-name', text: dayLabel(day.date, day.coverageHours) }),
    el('span', { class: 'farm-day-icon', text: info.icon, attrs: { role: 'img', 'aria-label': label, title: label } }),
    el('small', { class: 'farm-day-label', text: label }),
    el('span', { class: 'farm-day-rain', attrs: { title: t('weather_rain') } },
      t('weather_rain_mm', { value: formatMeasure(day.rain) }),
      day.rainChance !== null ? el('small', { text: ` · ${t('weather_rain_chance', { value: formatMeasure(day.rainChance, 0) })}` }) : null),
    el('span', { class: 'farm-day-temp', attrs: { title: t('weather_temp') }, text: t('weather_temp_c', { max: formatMeasure(day.tmax), min: formatMeasure(day.tmin) }) }),
    day.gust === null ? null : el('span', { class: 'farm-day-gust', attrs: { title: t('weather_gust') }, text: `${t('weather_gust')}: ${t('weather_gust_kmh', { value: formatMeasure(day.gust, 0) })}` }),
    ...day.flags.map(flag => el('span', { class: `farm-flag farm-severity-${severityKey(flag.severity) ? String(flag.severity).toLowerCase() : 'unknown'}`, text: `${alertName(flag)} · ${alertValueText(flag)}` })));
}

/** Small form for the "no location" state: PATCH /fields/{id} with latitude/longitude. */
function fieldPointForm(ctx, fieldId, onSaved) {
  const form = el('form', { class: 'live-create-form drone-form farm-point-form', attrs: { novalidate: true } });
  const lat = inputField(t('field_latitude'), { type: 'number', name: 'latitude', min: -90, max: 90, step: 'any', inputmode: 'decimal', required: true });
  const lon = inputField(t('field_longitude'), { type: 'number', name: 'longitude', min: -180, max: 180, step: 'any', inputmode: 'decimal', required: true });
  const save = el('button', { class: 'button button-primary', text: t('weather_location_save'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide', attrs: { 'aria-live': 'polite' } });
  const locate = useMyLocationButton(point => { lat.input.value = point.lat; lon.input.value = point.lon; });
  locate.classList.add('drone-wide');
  form.append(el('b', { class: 'drone-wide', text: t('weather_set_location') }), el('p', { class: 'drone-hint drone-wide', text: t('weather_set_location_help') }), locate, lat.wrapper, lon.wrapper, save, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const { errors, payload } = validateFieldPoint(readForm(form));
    if (!showErrors(form, errors)) return;
    save.disabled = true;
    try { await ctx.farm.updateField(fieldId, payload); ctx.notify(t('weather_location_saved')); await onSaved?.(); }
    catch (error) { status.replaceChildren(message(t('weather_location_failed', { reason: error.message }))); save.disabled = false; }
  });
  return form;
}

/** Forecast + alerts for one field, from GET /weather/fields/{id}. */
export function fieldWeatherBlock(ctx, view, heading, { onDismissed, fieldId, onLocationSaved } = {}) {
  const block = el('section', { class: 'farm-weather-field' }, el('h3', { text: heading }));
  if (view.state === 'no_location') {
    block.append(message(t('weather_no_location'), 'info'));
    if (fieldId && ctx.farm?.updateField) block.append(fieldPointForm(ctx, fieldId, onLocationSaved));
  }
  else if (view.state === 'unavailable') block.append(message(view.reasonText || t('weather_unavailable'), 'warn'));
  if (view.state === 'ok') {
    if (view.alertsEnabled === false && view.days.some(day => day.flags.length)) block.append(message(t('weather_alerts_off_flags'), 'info'));
    const strip = el('ol', { class: 'farm-forecast', attrs: { 'aria-label': t('weather_title') } }, ...view.days.map(dayCell));
    block.append(strip);
    if (view.days.every(day => day.gust === null)) block.append(el('small', { class: 'farm-muted', text: t('weather_no_gusts') }));
    const sourceText = t('weather_fetched', { source: view.sourceName || view.source || t('weather_source_default'), when: formatDateTime(view.fetchedAt) });
    block.append(el('small', { class: 'farm-muted' }, view.sourceUrl ? sourceLink(sourceText, view.sourceUrl) : sourceText,
      view.locationBasis === 'boundary_centroid' ? ` · ${t('weather_location_boundary')}` : view.locationBasis === 'field_point' ? ` · ${t('weather_location_point')}` : ''));
    // Provider credit (CC BY 4.0), e.g. "Weather data from MET Norway" when the fallback provider was used.
    if (view.attribution) block.append(el('small', { class: 'farm-muted farm-attribution' }, view.licenseUrl ? sourceLink(view.attribution, view.licenseUrl) : view.attribution));
  }
  const alerts = sortAlerts(view.alerts);
  if (alerts.length) {
    const list = el('div', { class: 'farm-alert-list' }, el('h4', { text: t('weather_alerts_title') }));
    for (const alert of alerts) list.append(alertCard(alert, ctx, { showField: false, onDismissed }));
    block.append(list);
  } else if (view.state === 'ok') block.append(el('p', { class: 'farm-muted', text: t('weather_no_alerts') }));
  return block;
}

async function loadFieldView(ctx, fieldId) {
  try { return forecastView(await ctx.farm.fieldWeather(fieldId)); }
  catch (error) { return { state: 'unavailable', days: [], alerts: [], message: null, reasonText: t('weather_unavailable_reason', { reason: error.message }) }; }
}

function activeFields(records) {
  return (records || []).filter(record => !record.farm?.archived_at).flatMap(record => (record.fields || []).filter(field => !field.archived_at).map(field => ({ farm: record.farm, field })));
}

async function renderFieldBlocks(target, ctx, fields) {
  const placeholders = fields.map(({ farm, field }) => {
    const slot = el('div', { class: 'farm-weather-slot' }, el('h3', { text: t('weather_field_heading', { farm: farm.name, field: field.name }) }), el('p', { class: 'drone-loading', text: t('weather_loading') }));
    target.append(slot);
    return slot;
  });
  const draw = async (slot, { farm, field }) => {
    const view = await loadFieldView(ctx, field.id);
    const block = fieldWeatherBlock(ctx, view, t('weather_field_heading', { farm: farm.name, field: field.name }), {
      fieldId: field.id,
      onLocationSaved: () => draw(block, { farm, field }),
    });
    slot.replaceWith(block);
  };
  await Promise.all(fields.map((entry, index) => draw(placeholders[index], entry)));
}

/** Full 7-day forecast and alerts for one field (Farms & fields page). */
export async function renderFieldWeather(target, ctx, farm, field) {
  target.replaceChildren();
  await renderFieldBlocks(target, ctx, [{ farm, field }]);
}

/** Overview dashboard card. records: [{ farm, fields }] from app.js. */
export async function renderWeatherCard(target, ctx, records) {
  const fields = activeFields(records);
  const card = el('article', { class: 'panel live-farm-card farm-weather-card' });
  const openPage = el('a', { class: 'button button-secondary', text: t('weather_open_page'), attrs: { href: '#weather-alerts' } });
  card.append(el('div', { class: 'panel-heading farm-card-head' }, el('div', {}, el('h2', { text: t('weather_title') }), el('p', { class: 'farm-muted', text: t('weather_subtitle') })), openPage));
  target.replaceChildren(card);
  if (!fields.length) { card.append(el('p', { text: t('weather_no_fields') })); return; }
  const body = el('div', { class: 'farm-weather-body' });
  card.append(body);
  await renderFieldBlocks(body, ctx, fields.slice(0, OVERVIEW_FIELD_LIMIT));
  if (fields.length > OVERVIEW_FIELD_LIMIT) {
    const more = el('p', { class: 'farm-muted', text: t('weather_more_fields', { shown: OVERVIEW_FIELD_LIMIT, total: fields.length }) });
    const showAll = button(t('weather_show_all'), async () => { showAll.remove(); more.remove(); await renderFieldBlocks(body, ctx, fields.slice(OVERVIEW_FIELD_LIMIT)); });
    card.append(more, showAll);
  }
}

/** Weather alerts on/off (GET/PATCH /users/me/preferences). */
export async function renderAlertToggle(slot, ctx) {
  const status = el('p', { class: 'farm-muted', attrs: { 'aria-live': 'polite' } });
  const input = el('input', { attrs: { type: 'checkbox', name: 'weather_alerts_enabled', disabled: true } });
  slot.replaceChildren(el('label', { class: 'drone-check farm-toggle' }, input, el('span', { text: t('weather_alerts_toggle') })), status);
  let prefs;
  try { prefs = await ctx.farm.preferences(); }
  catch (error) { status.textContent = t('weather_alerts_unknown', { reason: error.message }); return; }
  const show = enabled => { input.checked = enabled; status.textContent = enabled ? t('weather_alerts_on') : t('weather_alerts_off'); };
  show(prefs?.weather_alerts_enabled !== false);
  input.disabled = false;
  input.addEventListener('change', async () => {
    const wanted = input.checked;
    input.disabled = true; status.textContent = t('weather_alerts_saving');
    try { const saved = await ctx.farm.updatePreferences({ weather_alerts_enabled: wanted }); show(saved?.weather_alerts_enabled !== false); }
    catch (error) { show(!wanted); status.textContent = t('weather_alerts_failed', { reason: error.message }); }
    finally { input.disabled = false; }
  });
}

/** #weather-alerts: settings, active alerts across fields, forecasts per field, recent history. */
export async function renderWeatherAlertsRoute(target, ctx) {
  const settingsSlot = el('div');
  const pushSlot = el('div');
  const activeSlot = el('div', { class: 'farm-alert-list' });
  const fieldsSlot = el('div', { class: 'farm-weather-body' });
  const historySlot = el('div', { class: 'farm-alert-list' });
  target.replaceChildren(
    pageHead(null, t('weather_alerts_page'), t('weather_subtitle')),
    panel(t('weather_settings_title'), settingsSlot, el('p', { class: 'drone-hint', text: t('weather_push_note') }), pushSlot),
    panel(t('weather_alerts_title'), activeSlot),
    panel(t('weather_title'), fieldsSlot),
    panel(t('weather_history_title'), historySlot));
  renderAlertToggle(settingsSlot, ctx);
  Promise.resolve(ctx.renderPushControl?.(pushSlot)).catch(() => {});
  loading(activeSlot); loading(historySlot);
  const [active, history] = await Promise.allSettled([ctx.farm.alerts({ active: true }), ctx.farm.alerts({ active: false })]);
  if (active.status === 'fulfilled') {
    const alerts = sortAlerts(active.value);
    activeSlot.replaceChildren(...(alerts.length ? alerts.map(alert => alertCard(alert, ctx)) : [el('p', { text: t('weather_no_alerts') })]));
  } else activeSlot.replaceChildren(message(t('weather_alerts_list_failed', { reason: active.reason?.message })));
  if (history.status === 'fulfilled') {
    const items = Array.isArray(history.value) ? history.value.slice(0, 50) : [];
    historySlot.replaceChildren(...(items.length ? items.map(alert => alertCard(alert, ctx, { dismissible: false })) : [el('p', { text: t('weather_history_empty') })]));
  } else historySlot.replaceChildren(message(t('weather_alerts_list_failed', { reason: history.reason?.message })));
  const fields = activeFields(ctx.getRecords?.());
  if (!fields.length) fieldsSlot.replaceChildren(el('p', { text: t('weather_no_fields') }));
  else await renderFieldBlocks(fieldsSlot, ctx, fields);
}
