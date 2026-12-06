// Crop cycle create/edit form with the crop record fields (SPEC §2, BACKEND_NOTES §2).
// Client validation mirrors the backend; the server remains authoritative and its errors are shown as text.
import { CYCLE_STATUSES, IRRIGATION_VALUES, changedFields, formatMeasure, validateCropRecord } from './logic.js';
import { el, inputField, message, readForm, selectField, showErrors, t } from '../drone/dom.js';

function numberInput(label, name, value, hint, { min = 0, step = 'any' } = {}) {
  return inputField(label, { type: 'number', name, value, min, step, inputmode: 'decimal', hint });
}

function textInput(label, name, value, hint, maxlength) {
  return inputField(label, { name, value, maxlength, hint });
}

/** Area error text needs the field area, which showErrors() cannot interpolate; patch it afterwards. */
function showRecordErrors(form, errors, fieldAreaHa) {
  const ok = showErrors(form, errors);
  if (errors.sown_area_ha === 'err_area_exceeds_field') {
    const node = form.querySelector('[data-error-for="sown_area_ha"]');
    if (node) node.textContent = t('err_area_exceeds_field', { area: formatMeasure(fieldAreaHa, 2) });
  }
  if (!ok) {
    // Open the optional section when an error is inside it, so the focused input is visible.
    const first = form.querySelector(`[name="${CSS.escape(Object.keys(errors)[0])}"]`);
    const details = first?.closest('details');
    if (details) { details.open = true; first.focus(); }
  }
  return ok;
}

/**
 * Build the crop record form.
 * options: { crops: catalog list, field: { id, name, area_hectares }, record: existing cycle or null,
 *            heading, submitLabel, onSubmit: async payload => void, openOptional: boolean }
 */
export function cropRecordForm({ crops, field, record = null, heading, submitLabel, onSubmit, openOptional = false }) {
  const mode = record ? 'edit' : 'create';
  const fieldAreaHa = field?.area_hectares ?? null;
  const form = el('form', { class: 'live-create-form drone-form farm-crop-form', attrs: { novalidate: true } });
  if (heading) form.append(el('h4', { class: 'drone-wide', text: heading }));

  const cropChoices = [['', t('crop_record_select_crop')], ...(crops || []).map(crop => [crop.name, crop.name])];
  if (record && !cropChoices.some(([value]) => value === record.crop_name)) cropChoices.push([record.crop_name, record.crop_name]);
  const crop = selectField(t('crop_record_crop'), 'crop_name', cropChoices, record?.crop_name ?? '', { required: true });
  const stage = selectField(t('crop_record_stage'), 'growth_stage', [], null, { required: mode === 'create' });
  const updateStages = () => {
    const entry = (crops || []).find(item => item.name === crop.select.value);
    const keep = stage.select.value || record?.growth_stage || '';
    stage.select.replaceChildren(new Option(entry ? t('crop_record_select_stage') : t('crop_record_select_crop_first'), ''));
    const stages = [...(entry?.growth_stages || [])];
    if (keep && !stages.includes(keep) && entry?.name === record?.crop_name) stages.push(keep);
    for (const value of stages) stage.select.add(new Option(String(value).replaceAll('_', ' '), value));
    if (stages.includes(keep)) stage.select.value = keep;
  };
  crop.select.addEventListener('change', updateStages); updateStages();

  const season = inputField(t('crop_record_season'), { name: 'season', value: record?.season, required: true, maxlength: 50, hint: t('crop_record_season_hint') });
  const variety = textInput(t('crop_record_variety'), 'variety', record?.variety, null, 150);
  const sowing = inputField(t('crop_record_sowing'), { type: 'date', name: 'sowing_date', value: record?.sowing_date });
  const expected = inputField(t('crop_record_expected_harvest'), { type: 'date', name: 'expected_harvest_date', value: record?.expected_harvest_date });
  const status = selectField(t('crop_record_status'), 'status', CYCLE_STATUSES.map(value => [value, t(`status_${value}`)]), record?.status || 'ACTIVE');

  const areaHint = fieldAreaHa ? t('sown_area_hint_field', { area: formatMeasure(fieldAreaHa, 2) }) : t('sown_area_hint');
  const sownArea = numberInput(t('sown_area_ha'), 'sown_area_ha', record?.sown_area_ha, areaHint, { min: 0.01 });
  const seedQty = numberInput(t('seed_quantity_kg'), 'seed_quantity_kg', record?.seed_quantity_kg, t('seed_quantity_hint'));
  const seedSource = textInput(t('seed_source'), 'seed_source', record?.seed_source, t('seed_source_hint'), 120);
  const seedCost = numberInput(t('seed_cost_inr'), 'seed_cost_inr', record?.seed_cost_inr, t('seed_cost_hint'));
  const irrigation = selectField(t('irrigation'), 'irrigation', [['', t('irrigation_none')], ...IRRIGATION_VALUES.map(value => [value, t(`irrigation_${value}`)])], record?.irrigation ?? '');
  const previous = textInput(t('previous_crop'), 'previous_crop', record?.previous_crop, t('previous_crop_hint'), 100);
  const inputCosts = numberInput(t('input_costs_inr'), 'input_costs_inr', record?.input_costs_inr, t('input_costs_hint'));
  const notesInput = el('textarea', { attrs: { name: 'notes', maxlength: 2000, rows: 3 } });
  if (record?.notes) notesInput.value = record.notes;
  const notes = el('label', { class: 'drone-wide' }, el('span', { text: t('crop_notes') }), notesInput, el('small', { class: 'drone-hint', text: t('crop_notes_hint') }), el('small', { class: 'drone-field-error', attrs: { 'data-error-for': 'notes', 'aria-live': 'polite' } }));
  const optional = el('details', { class: 'drone-wide farm-details', attrs: { open: openOptional || Boolean(record && ['sown_area_ha', 'seed_quantity_kg', 'seed_source', 'seed_cost_inr', 'irrigation', 'previous_crop', 'input_costs_inr', 'notes'].some(name => record[name] !== null && record[name] !== undefined)) } },
    el('summary', { text: t('crop_record_more') }),
    el('div', { class: 'farm-form-grid' }, sownArea.wrapper, irrigation.wrapper, seedQty.wrapper, seedCost.wrapper, seedSource.wrapper, previous.wrapper, inputCosts.wrapper, notes));

  const actualHarvest = inputField(t('crop_record_actual_harvest'), { type: 'date', name: 'actual_harvest_date', value: record?.actual_harvest_date });
  const actualYield = numberInput(t('actual_yield_kg'), 'actual_yield_kg', record?.actual_yield_kg, t('actual_yield_hint'));
  const harvest = el('fieldset', { class: 'drone-wide farm-harvest', attrs: { 'data-harvest': '' } }, el('legend', { text: t('crop_record_harvest') }), el('div', { class: 'farm-form-grid' }, actualHarvest.wrapper, actualYield.wrapper));

  const submit = el('button', { class: 'button button-primary', text: submitLabel || (record ? t('crop_record_update') : t('crop_record_save')), attrs: { type: 'submit' } });
  const statusLine = el('div', { class: 'drone-wide', attrs: { 'aria-live': 'polite' } });
  form.append(crop.wrapper, stage.wrapper, season.wrapper, variety.wrapper, sowing.wrapper, expected.wrapper, status.wrapper, optional, harvest, submit, statusLine);

  form.addEventListener('submit', async event => {
    event.preventDefault();
    statusLine.replaceChildren();
    const { errors, payload } = validateCropRecord(readForm(form), { fieldAreaHa, mode });
    if (!showRecordErrors(form, errors, fieldAreaHa)) return;
    const body = record ? changedFields(payload, record) : payload;
    if (record && !Object.keys(body).length) { statusLine.replaceChildren(message(t('saved'), 'info')); return; }
    submit.disabled = true;
    try {
      await onSubmit(body);
      statusLine.replaceChildren(message(t('crop_record_saved'), 'info'));
    } catch (error) {
      statusLine.replaceChildren(message(error.message));
    } finally { submit.disabled = false; }
  });
  return form;
}
