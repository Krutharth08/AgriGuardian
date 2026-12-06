// Crop cycle page: #crop-cycle/<fieldId>/<cycleId>. Details, season estimate and the edit form.
import { cropRecordForm } from './crop-form.js';
import { renderEstimatePanel } from './estimate.js';
import { formatINR, formatKgWithQuintal, formatMeasure } from './logic.js';
import { definitionList, el, loading, message, pageHead, panel, t } from '../drone/dom.js';

function details(cycle) {
  const optional = value => (value === null || value === undefined || value === '' ? null : value);
  return definitionList([
    [t('crop_record_crop'), cycle.crop_name],
    [t('crop_record_stage'), optional(cycle.growth_stage) && String(cycle.growth_stage).replaceAll('_', ' ')],
    [t('crop_record_season'), cycle.season],
    [t('crop_record_variety'), optional(cycle.variety)],
    [t('crop_record_status'), t(`status_${cycle.status}`)],
    [t('crop_record_sowing'), optional(cycle.sowing_date)],
    [t('crop_record_expected_harvest'), optional(cycle.expected_harvest_date)],
    [t('crop_record_actual_harvest'), optional(cycle.actual_harvest_date)],
    [t('sown_area_ha'), optional(cycle.sown_area_ha) === null ? null : formatMeasure(cycle.sown_area_ha, 2)],
    [t('seed_quantity_kg'), optional(cycle.seed_quantity_kg) === null ? null : formatMeasure(cycle.seed_quantity_kg, 2)],
    [t('seed_source'), optional(cycle.seed_source)],
    [t('seed_cost_inr'), optional(cycle.seed_cost_inr) === null ? null : formatINR(cycle.seed_cost_inr)],
    [t('irrigation'), optional(cycle.irrigation) && t(`irrigation_${cycle.irrigation}`)],
    [t('previous_crop'), optional(cycle.previous_crop)],
    [t('input_costs_inr'), optional(cycle.input_costs_inr) === null ? null : formatINR(cycle.input_costs_inr)],
    [t('actual_yield_kg'), optional(cycle.actual_yield_kg) === null ? null : formatKgWithQuintal(cycle.actual_yield_kg)],
    [t('crop_notes'), optional(cycle.notes)],
  ]);
}

export async function renderCropCycleRoute(target, ctx, params) {
  const [fieldId, cycleId] = params;
  const back = el('a', { class: 'button button-secondary', text: t('crop_cycle_back'), attrs: { href: '#farms' } });
  if (!fieldId || !cycleId) { target.replaceChildren(pageHead(null, t('crop_record_title'), null, back), message(t('crop_cycle_not_found'))); return; }
  loading(target);
  let field; let cycle; let crops = [];
  try {
    [field, cycle] = await Promise.all([ctx.farm.field(fieldId), ctx.farm.cropCycle(fieldId, cycleId)]);
  } catch (error) {
    target.replaceChildren(pageHead(null, t('crop_record_title'), null, back), message(error.status === 404 ? t('crop_cycle_not_found') : error.message));
    return;
  }
  const [farmResult, cropsResult] = await Promise.allSettled([ctx.farm.farm(field.farm_id), ctx.farm.crops()]);
  if (cropsResult.status === 'fulfilled' && Array.isArray(cropsResult.value)) crops = cropsResult.value;
  const farmName = farmResult.status === 'fulfilled' ? farmResult.value?.name : null;

  const estimateSlot = el('div');
  const formSlot = el('div');
  const draw = () => {
    target.replaceChildren(
      pageHead(t('crop_record_title').toUpperCase(), t('crop_cycle_title', { crop: cycle.crop_name, season: cycle.season }), t('crop_cycle_subtitle', { farm: farmName || '–', field: field.name }), back),
      panel(t('crop_cycle_details'), details(cycle)),
      estimateSlot,
      formSlot);
    const form = cropRecordForm({
      crops, field, record: cycle, heading: t('crop_record_edit'),
      onSubmit: async body => {
        cycle = await ctx.farm.updateCropCycle(fieldId, cycleId, body);
        ctx.notify(t('crop_record_saved'));
        draw();
      },
    });
    formSlot.replaceChildren(panel(null, form));
    renderEstimatePanel(estimateSlot, ctx, cycle, {
      onRecordHarvest: () => {
        const fieldset = form.querySelector('[data-harvest]');
        fieldset?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        form.querySelector('[name="actual_yield_kg"]')?.focus({ preventScroll: true });
      },
    });
  };
  draw();
}
