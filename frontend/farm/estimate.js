// "Season estimate" panel for one crop cycle (SPEC §3-4, BACKEND_NOTES §3).
// Every number shown comes from the API; the only derived values are kg -> quintal conversions and formatting.
import { BASE_DISCLAIMER_KEYS, canRecordHarvest, estimateView, formatINR, formatIndianNumber, formatKgWithQuintal, formatMeasure, safeHttpsUrl, severityKey } from './logic.js';
import { button, el, formatDateTime, loading, message, sourceLink, t } from '../drone/dom.js';

function rangeTable(headings, rows) {
  const table = el('table', { class: 'farm-range' });
  table.append(el('thead', {}, el('tr', {}, el('th', { text: '' }), ...headings.map(text => el('th', { attrs: { scope: 'col' }, text })))));
  const body = el('tbody');
  for (const [label, values, className] of rows) body.append(el('tr', { class: className || '' }, el('th', { attrs: { scope: 'row' }, text: label }), ...values.map((text, index) => el('td', { text, attrs: { 'data-label': headings[index] } }))));
  table.append(body);
  return table;
}

const RANGE_HEADINGS = () => [t('estimate_low'), t('estimate_typical'), t('estimate_high')];
const triple = (range, format) => [format(range.low), format(range.typical), format(range.high)];

const text = value => (typeof value === 'string' && value.trim() ? value : null);

/** Unit notes from the API (REVIEW Q-01/Q-06/Q-07): rice milled-to-paddy conversion, cotton lint, basmati MSP note. */
export function unitNotesView(payload) {
  const y = payload && typeof payload.yield === 'object' && payload.yield ? payload.yield : {};
  const c = y.conversion && typeof y.conversion === 'object' ? y.conversion : null;
  const factor = c ? Number(c.factor) : NaN;
  const conversion = c && text(c.from) && text(c.to) && Number.isFinite(factor) && factor > 0 && factor <= 1
    ? { from: c.from, to: c.to, factor, percent: Math.round(factor * 1000) / 10, basis: text(c.basis), sourceUrl: safeHttpsUrl(c.source), sourceTitle: text(c.source_title) }
    : null;
  const msp = payload && payload.price && typeof payload.price.msp === 'object' && payload.price.msp ? payload.price.msp : {};
  const income = payload && typeof payload.income === 'object' && payload.income ? payload.income : {};
  return { conversion, officialLint: y.official_product === 'lint', varietyNote: text(msp.variety_note), incomeUnitMismatch: income.reason === 'unit_mismatch' };
}

function yieldSection(view, notes = unitNotesView(null)) {
  const section = el('section', { class: 'farm-estimate-block' }, el('h3', { text: t('estimate_yield') }));
  if (!view.yield) {
    section.append(message(view.yieldMessage || t('estimate_no_yield'), 'info'));
    return section;
  }
  const y = view.yield;
  if (view.yieldMessage) section.append(message(view.yieldMessage, 'info'));
  section.append(rangeTable(RANGE_HEADINGS(), [[t('estimate_yield'), triple(y, formatKgWithQuintal), 'farm-range-main']]));
  const facts = el('ul', { class: 'farm-facts' });
  const add = text => { if (text) facts.append(el('li', { text })); };
  if (view.area) add(t(`estimate_area_basis_${view.area.basis}`, { area: formatMeasure(view.area.ha, 2) }));
  if (y.perHa) add(t('estimate_per_ha', { low: formatIndianNumber(y.perHa.low), typical: formatIndianNumber(y.perHa.typical), high: formatIndianNumber(y.perHa.high) }));
  const seasons = view.pastYield?.seasons ?? '–';
  if (y.basis !== 'your_past_yield') add(t('estimate_basis_official'));
  else add(y.officialPerHa ? t('estimate_basis_past', { seasons }) : t('estimate_basis_past_only', { seasons }));
  if (y.basis === 'your_past_yield' && y.officialPerHa) add(t('estimate_official_per_ha', { low: formatIndianNumber(y.officialPerHa.low), typical: formatIndianNumber(y.officialPerHa.typical), high: formatIndianNumber(y.officialPerHa.high) }));
  add(t('estimate_level', { level: y.levelKey ? t(y.levelKey) : y.basis === 'your_past_yield' ? t('level_own_history') : y.level || t('level_unknown') }));
  if (y.statistic) add(t('estimate_statistic', { statistic: y.statistic }));
  if (y.years) add(t('estimate_years', { years: y.years }));
  if (y.referenceSeason) add(t('estimate_reference_season', { season: y.referenceSeason }));
  section.append(facts);
  if (notes.conversion) {
    const conv = notes.conversion;
    const block = el('div', { class: 'farm-conversion', attrs: { role: 'note' } },
      el('p', { text: t('estimate_conversion', { from: conv.from, to: conv.to, percent: formatMeasure(conv.percent, 1), factor: String(conv.factor) }) }));
    if (conv.basis) block.append(el('small', { text: t('estimate_conversion_basis', { basis: conv.basis }) }));
    if (conv.sourceUrl) block.append(el('p', { class: 'farm-source' }, el('b', { text: `${t('estimate_source')}: ` }), sourceLink(conv.sourceTitle || conv.sourceUrl, conv.sourceUrl)));
    section.append(block);
  }
  if (notes.officialLint) section.append(el('p', { class: 'drone-hint', text: t('estimate_official_lint') }));
  if (y.source || y.sourceUrl) section.append(el('p', { class: 'farm-source' }, el('b', { text: `${t('estimate_source')}: ` }), sourceLink(y.source || y.sourceUrl, y.sourceUrl)));
  return section;
}

function pastSection(view) {
  const past = view.pastYield;
  if (!past || !past.records.length) return null;
  const section = el('section', { class: 'farm-estimate-block' }, el('h3', { text: t('estimate_past_title') }));
  if (past.medianKgPerHa !== null) section.append(el('p', { text: t('estimate_past_median', { value: formatIndianNumber(past.medianKgPerHa) }) }));
  const list = el('ul', { class: 'farm-facts' });
  for (const record of past.records) list.append(el('li', { text: t('estimate_past_row', { season: record.season || '–', kg: formatKgWithQuintal(record.actualKg), area: formatMeasure(record.areaHa, 2), perha: formatIndianNumber(record.kgPerHa) }) }));
  section.append(list);
  return section;
}

function mspLines(msp, varietyNote = null) {
  const nodes = [el('p', { text: t('estimate_msp', { price: formatINR(msp.price) }) })];
  if (varietyNote) nodes.push(message(varietyNote, 'info'));
  if (msp.season) nodes.push(el('small', { text: t('estimate_msp_season', { season: msp.season }) }));
  if (msp.officialCrop) nodes.push(el('small', { text: t('estimate_msp_crop', { crop: msp.officialCrop }) }));
  if (msp.announcedOn) nodes.push(el('small', { text: t('estimate_msp_announced', { date: msp.announcedOn }) }));
  nodes.push(el('p', { class: 'drone-hint', text: msp.note || t('estimate_msp_note') }));
  if (msp.source || msp.sourceUrl) nodes.push(el('p', { class: 'farm-source' }, el('b', { text: `${t('estimate_source')}: ` }), sourceLink(msp.source || msp.sourceUrl, msp.sourceUrl)));
  return nodes;
}

function priceSection(view, notes = unitNotesView(null)) {
  const section = el('section', { class: 'farm-estimate-block' }, el('h3', { text: t('estimate_price') }));
  const price = view.price;
  if (!price) {
    section.append(el('p', { class: 'farm-no-data', text: t('estimate_no_price') }), el('p', { class: 'drone-hint', text: view.priceMessage || t('estimate_no_price_detail') }));
    return section;
  }
  if (view.priceMessage) section.append(message(view.priceMessage, 'info'));
  if (price.basis === 'mandi') {
    section.append(el('p', { class: 'farm-price', text: t('estimate_modal_price', { price: formatINR(price.price) }) }));
    if (price.min !== null && price.max !== null) section.append(el('small', { text: t('estimate_price_range', { min: formatINR(price.min), max: formatINR(price.max) }) }));
    if (price.scope === 'district' || price.scope === 'state') section.append(el('p', { class: 'drone-hint', text: t(`estimate_scope_${price.scope}`) }));
    if (price.dateFrom || price.dateTo) section.append(el('p', { class: 'drone-hint', text: t('estimate_price_dates', { from: price.dateFrom || '–', to: price.dateTo || '–' }) }));
    if (price.markets.length) {
      const list = el('ul', { class: 'farm-facts' });
      for (const market of price.markets) list.append(el('li', { text: t('estimate_mandi_row', { market: market.market || '–', district: [market.district, market.state].filter(Boolean).join(', ') || '–', date: market.date || '–', price: formatINR(market.modal) }) }));
      section.append(el('h4', { text: t('estimate_mandis') }), list);
    }
    if (price.source || price.sourceUrl) section.append(el('p', { class: 'farm-source' }, el('b', { text: `${t('estimate_source')}: ` }), sourceLink(price.source || price.sourceUrl, price.sourceUrl), price.fetchedAt ? ` · ${t('estimate_price_fetched', { when: formatDateTime(price.fetchedAt) })}` : ''));
    if (price.msp) section.append(el('div', { class: 'farm-msp' }, el('h4', { text: t('estimate_msp_separate') }), ...mspLines(price.msp, notes.varietyNote)));
  } else {
    section.append(message(t('estimate_msp_fallback'), 'info'));
    if (price.msp) section.append(...mspLines(price.msp, notes.varietyNote));
    else section.append(el('p', { class: 'farm-price', text: t('estimate_msp', { price: formatINR(price.price) }) }), el('p', { class: 'drone-hint', text: t('estimate_msp_note') }));
  }
  return section;
}

function incomeSection(view, notes = unitNotesView(null)) {
  const section = el('section', { class: 'farm-estimate-block' }, el('h3', { text: t('estimate_income') }));
  const income = view.income;
  if (!income) {
    if (notes.incomeUnitMismatch) section.append(message(view.incomeMessage || t('estimate_income_unit_mismatch'), 'info'));
    else section.append(el('p', { class: 'drone-hint', text: view.incomeMessage || t('estimate_income_none') }));
    return section;
  }
  const rows = [[t('estimate_income'), triple(income.gross, formatINR), 'farm-range-main']];
  if (income.atMsp) rows.push([t('estimate_income_msp'), triple(income.atMsp, formatINR)]);
  if (income.net) rows.push([t('estimate_net'), triple(income.net, formatINR), 'farm-range-net']);
  section.append(rangeTable(RANGE_HEADINGS(), rows));
  if (income.net) {
    if (income.costsTotal !== null) section.append(el('small', { text: t('estimate_net_costs', { costs: formatINR(income.costsTotal) }) }));
    if ([income.net.low, income.net.typical, income.net.high].some(value => value !== null && value < 0)) section.append(el('p', { class: 'drone-hint', text: t('estimate_net_negative') }));
  } else section.append(el('p', { class: 'drone-hint', text: t('estimate_net_hint') }));
  if (income.message) section.append(el('p', { class: 'drone-hint', text: income.message }));
  return section;
}

function risksSection(view) {
  const section = el('section', { class: 'farm-estimate-block' }, el('h3', { text: t('estimate_risks') }));
  if (!view.risks.length) { section.append(el('p', { class: 'farm-muted', text: t('estimate_no_risks') })); return section; }
  const list = el('ul', { class: 'farm-risks' });
  for (const risk of view.risks) {
    const tone = severityKey(risk.severity) ? String(risk.severity).toLowerCase() : 'unknown';
    list.append(el('li', { class: `farm-risk farm-risk-${tone}` }, el('span', { text: risk.text })));
  }
  section.append(list);
  return section;
}

function disclaimersSection(view) {
  const items = view.disclaimers.length ? view.disclaimers : BASE_DISCLAIMER_KEYS.map(key => t(key));
  const unique = [...new Set(items)];
  return el('section', { class: 'farm-estimate-block farm-disclaimers', attrs: { role: 'note' } }, el('h3', { text: t('estimate_disclaimers') }), el('ul', {}, ...unique.map(text => el('li', { text }))));
}

/** Render the panel into target. cycle is the crop cycle record; onRecordHarvest opens the harvest inputs. */
export async function renderEstimatePanel(target, ctx, cycle, { onRecordHarvest } = {}) {
  const panelNode = el('article', { class: 'panel live-farm-card farm-estimate' });
  panelNode.append(el('h2', { text: t('estimate_title') }), el('p', { class: 'farm-muted', text: t('estimate_subtitle') }));
  const body = el('div', { class: 'farm-estimate-body' });
  panelNode.append(body);
  target.replaceChildren(panelNode);
  loading(body, t('estimate_loading'));
  let payload;
  try { payload = await ctx.farm.estimate(cycle.id); }
  catch (error) {
    body.replaceChildren(message(t('estimate_failed', { reason: error.message })), button(t('estimate_retry'), () => renderEstimatePanel(target, ctx, cycle, { onRecordHarvest })),
      disclaimersSection({ disclaimers: [] }));
    return;
  }
  const view = estimateView(payload);
  if (view.state === 'error') {
    body.replaceChildren(message(t('estimate_failed', { reason: t('value_not_provided') })), disclaimersSection(view));
    return;
  }
  const notes = unitNotesView(payload);
  body.replaceChildren(...[yieldSection(view, notes), pastSection(view), priceSection(view, notes), incomeSection(view, notes), risksSection(view), disclaimersSection(view)].filter(Boolean));
  if (cycle.actual_yield_kg !== null && cycle.actual_yield_kg !== undefined) body.append(message(t('estimate_actual', { value: formatKgWithQuintal(cycle.actual_yield_kg) }), 'info'));
  if (canRecordHarvest(cycle) && onRecordHarvest) {
    body.append(el('div', { class: 'farm-harvest-action' }, el('p', { class: 'drone-hint', text: t('estimate_record_harvest_help') }), button(t('estimate_record_harvest'), onRecordHarvest, 'button button-primary')));
  }
}
