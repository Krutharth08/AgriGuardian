// Printable farm report (Reports page → "Print / Save as PDF"). Built only from the account's own records.
// reportModel() is pure (unit-tested); renderPrintableReport() builds DOM with textContent only, so farm,
// field and crop names can never inject markup.
import { conditionName, farmerView, ft } from './result.js';
import { recordToPayload } from './screens.js';

function dateText(iso, language) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  try { return date.toLocaleDateString(language === 'en' ? 'en-IN' : `${language}-IN`, { day: 'numeric', month: 'short', year: 'numeric' }); }
  catch { return date.toISOString().slice(0, 10); }
}

/** Plain data for the report: farms → fields, and one row per saved crop check (newest first). */
export function reportModel(records, analyses, { language = 'en', now = new Date() } = {}) {
  const fieldNames = new Map();
  const farms = (records || []).map(({ farm, fields }) => ({
    name: farm.name,
    place: [farm.village, farm.district, farm.state].filter(Boolean).join(', '),
    fields: (fields || []).map(field => {
      fieldNames.set(field.id, `${farm.name} · ${field.name}`);
      const area = Number(field.area_hectares);
      return {
        name: field.name,
        area: Number.isFinite(area) ? `${area.toFixed(2)} ha (${(area * 2.471).toFixed(2)} ${ft('rp_acres', {}, language)})` : '',
        cycles: (field.cropCycles || []).map(cycle => [cycle.crop_name || cycle.crop?.name, cycle.status].filter(Boolean).join(' · ')).filter(Boolean),
      };
    }),
  }));
  const checks = [...(analyses || [])]
    .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))
    .map(item => {
      const view = farmerView(recordToPayload(item), language);
      return {
        date: dateText(item.created_at, language),
        field: fieldNames.get(item.field_id) || ft('rp_no_field', {}, language),
        crop: item.crop_name || '',
        result: view ? view.title : ft('rp_not_finished', {}, language),
        sureness: view?.sureness || '',
        condition: item.disease_name && !item.abstained ? conditionName(item.disease_name, language) : '',
      };
    });
  return { generated: dateText(now.toISOString(), language), farms, checks };
}

function node(tag, text = '', className = '') {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  return element;
}

/** Fills `container` with the printable report and returns it. */
export function renderPrintableReport(container, model, language = 'en') {
  const t = key => ft(key, {}, language);
  container.replaceChildren();
  container.append(node('h1', t('rp_title')), node('p', `${t('rp_generated')}: ${model.generated}`, 'print-muted'));
  container.append(node('h2', t('rp_farms')));
  if (!model.farms.length) container.append(node('p', t('rp_none')));
  for (const farm of model.farms) {
    const block = node('section', '', 'print-farm');
    block.append(node('h3', farm.name), farm.place ? node('p', farm.place, 'print-muted') : '');
    const list = node('ul');
    for (const field of farm.fields) list.append(node('li', [field.name, field.area, field.cycles.join(', ')].filter(Boolean).join(' — ')));
    if (!farm.fields.length) list.append(node('li', t('rp_no_fields')));
    block.append(list); container.append(block);
  }
  container.append(node('h2', t('rp_checks')));
  if (!model.checks.length) container.append(node('p', t('rp_none')));
  else {
    const table = node('table', '', 'print-table');
    const head = node('tr');
    for (const key of ['rp_col_date', 'rp_col_field', 'rp_col_crop', 'rp_col_result', 'rp_col_sureness']) head.append(node('th', t(key)));
    table.append(head);
    for (const row of model.checks) {
      const tr = node('tr');
      for (const value of [row.date, row.field, row.crop, row.result, row.sureness]) tr.append(node('td', value));
      table.append(tr);
    }
    container.append(table);
  }
  container.append(node('p', t('rp_disclaimer'), 'print-note'));
  return container;
}
