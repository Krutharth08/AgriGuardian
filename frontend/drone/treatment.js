// Treatment recommendation for one analysis (§E.2) and the farmer's approval that creates an order (§C.1 step 3).
import { doseRangeText, isVerifiedEntry, KVK_MESSAGE, OPERATOR_DOSE_SENTENCE, perAcreDoseText, perTankDoseText, registrationRows, treatmentView, validateOrderApproval } from './logic.js';
import { badge, checkbox, definitionList, el, inputField, loading, message, pageHead, panel, readForm, shortId, showErrors, sourceLink, t } from './dom.js';

function sourcesList(sources) {
  const list = el('ul', { class: 'drone-sources' });
  for (const source of Array.isArray(sources) ? sources : []) {
    const label = [source.publisher, source.title].filter(Boolean).join(' — ') || source.url;
    list.append(el('li', {}, sourceLink(label, source.url), el('small', { text: [source.publisher_type, source.section, source.accessed_on ? t('treatment_accessed', { date: source.accessed_on }) : null].filter(Boolean).join(' · ') })));
  }
  if (!list.children.length) list.append(el('li', { text: t('treatment_no_sources') }));
  return el('div', {}, el('h4', { text: t('treatment_sources') }), list);
}

function approvalForm(ctx, lookup, entry) {
  const form = el('form', { class: 'live-create-form drone-form drone-approval', attrs: { novalidate: true } });
  form.append(el('h3', { text: t('approve_treatment_title') }));
  const ackAi = checkbox(t('ack_ai_observation'), 'ack_ai_observation');
  const ackDose = checkbox(t('ack_label_dose'), 'ack_label_dose');
  const radius = inputField(t('order_search_radius'), { type: 'number', name: 'search_radius_km', min: 1, max: 100, step: 1, value: 25, required: true, hint: t('order_search_radius_hint') });
  const submit = el('button', { class: 'button button-primary', text: t('approve_treatment_button'), attrs: { type: 'submit' } });
  const status = el('div', { class: 'drone-wide' });
  form.append(ackAi.wrapper, ackDose.wrapper, radius.wrapper, el('p', { class: 'drone-hint drone-wide', text: t('approve_treatment_note') }), submit, status);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const values = readForm(form);
    if (!showErrors(form, validateOrderApproval(values).errors)) return;
    if (!window.confirm(t('approve_treatment_confirm', { product: entry.active_ingredient || entry.product_key }))) return;
    submit.disabled = true; status.replaceChildren(message(t('approve_treatment_sending'), 'info'));
    try {
      const order = await ctx.drone.createOrder({ analysis_id: lookup.analysis_id, product_key: entry.product_key, ack_ai_observation: true, ack_label_dose: true, search_radius_km: Number(values.search_radius_km) });
      ctx.notify(t('approve_treatment_done'));
      location.hash = `#orders/${encodeURIComponent(order.id)}`;
    } catch (error) {
      const code = error.detail && typeof error.detail === 'object' ? error.detail.code : null;
      const known = { field_boundary_required: 'order_err_boundary', open_order_exists: 'order_err_open', not_approved_for_drone: 'order_err_not_drone' };
      status.replaceChildren(message(known[code] ? `${t(known[code])} ${error.message}` : error.message));
      submit.disabled = false;
    }
  });
  return form;
}

function chemicalCard(ctx, lookup, entry, orderable) {
  const dose = doseRangeText(entry.label_dose);
  const registration = registrationRows(entry);
  const card = el('article', { class: 'drone-card' },
    el('h3', { text: [lookup.crop_unknown ? entry.crop : null, entry.active_ingredient, entry.formulation].filter(Boolean).join(' · ') || entry.product_key }),
    el('div', { class: 'drone-status-line' }, isVerifiedEntry(entry) ? badge(t('treatment_verified_badge'), 'ok') : badge(t('treatment_unverified_badge'), 'warn'), entry.approved_for_drone ? badge(t('treatment_drone_approved'), 'ok') : badge(t('treatment_not_drone_approved'), 'muted')),
    definitionList([
      // Only the registration details the KB has; an empty "Not provided" row looks broken (QA Q5).
      [t('treatment_trade_name'), registration.tradeName ?? undefined],
      [t('treatment_cibrc'), registration.cibrc ?? undefined],
      [t('treatment_label_dose'), dose || t('treatment_dose_missing')],
      [t('treatment_dose_per_acre'), dose ? perAcreDoseText(entry.label_dose) ?? undefined : undefined],
      [t('treatment_dose_per_tank'), dose ? perTankDoseText(entry.label_dose) ?? undefined : undefined],
      [t('treatment_phi'), entry.phi_days != null ? t('treatment_phi_days', { days: entry.phi_days }) : undefined],
    ]),
    registration.missing ? el('p', { class: 'drone-hint', text: t('treatment_registration_missing') }) : null,
    dose && (perAcreDoseText(entry.label_dose) || perTankDoseText(entry.label_dose)) ? el('small', { class: 'drone-hint', text: t('treatment_dose_converted_note') }) : null,
    el('p', { class: 'safety-note', text: OPERATOR_DOSE_SENTENCE, attrs: { role: 'note' } }));
  if (entry.approved_for_drone && entry.drone_approval) {
    card.append(el('div', { class: 'drone-quote' }, el('h4', { text: t('treatment_drone_evidence') }), el('blockquote', { text: entry.drone_approval.evidence || t('value_not_provided') }), sourceLink(entry.drone_approval.publisher_type ? t('treatment_drone_evidence_source', { publisher: entry.drone_approval.publisher_type }) : entry.drone_approval.source_url, entry.drone_approval.source_url)));
  }
  card.append(sourcesList(entry.sources));
  if (orderable.includes(entry)) {
    const holder = el('div');
    const open = el('button', { class: 'button button-primary', text: t('approve_treatment_open'), attrs: { type: 'button' } });
    open.addEventListener('click', () => { open.remove(); holder.replaceChildren(approvalForm(ctx, lookup, entry)); });
    card.append(open, holder);
  } else if (!entry.approved_for_drone) card.append(el('p', { class: 'drone-hint', text: t('treatment_not_orderable') }));
  return card;
}

function nonChemicalCard(entry, cropUnknown = false) {
  return el('article', { class: 'drone-card' },
    el('h3', { text: [cropUnknown ? entry.crop : null, t('treatment_non_chemical')].filter(Boolean).join(' · ') }),
    isVerifiedEntry(entry) ? null : el('div', { class: 'drone-status-line' }, badge(t('treatment_unverified_badge'), 'warn')),
    el('ol', {}, ...(Array.isArray(entry.steps) ? entry.steps : []).map(step => el('li', { text: step }))),
    sourcesList(entry.sources));
}

/** #treatment/<analysisId> */
export async function renderTreatmentRoute(target, ctx, params) {
  const analysisId = params[0];
  const back = el('a', { class: 'button button-secondary', text: t('back_to_history'), attrs: { href: '#health' } });
  if (!analysisId) { target.replaceChildren(pageHead(t('treatment_eyebrow'), t('treatment_title'), null, back), message(t('treatment_pick_analysis'), 'info')); return; }
  loading(target);
  let lookup;
  try { lookup = await ctx.drone.treatmentLookup(analysisId); }
  catch (error) {
    target.replaceChildren(pageHead(t('treatment_eyebrow'), t('treatment_title'), null, back), message(error.status === 404 ? t('treatment_analysis_not_found') : error.message));
    return;
  }
  const view = treatmentView(lookup);
  const subtitle = [lookup.crop, lookup.condition, t('treatment_analysis_ref', { id: shortId(lookup.analysis_id || analysisId) })].filter(Boolean).join(' · ');
  const nodes = [pageHead(t('treatment_eyebrow'), t('treatment_title'), subtitle, back)];
  nodes.push(el('p', { class: 'notice-bar drone-disclaimer', text: lookup.disclaimer || t('treatment_disclaimer') }));
  if (view.state !== 'verified' && view.state !== 'sourced_unverified') {
    const reason = ['analysis_abstained', 'analysis_not_completed', 'crop_unknown', 'healthy'].includes(view.state) ? t(`treatment_state_${view.state}`) : null;
    nodes.push(panel(null, el('p', { class: 'drone-kvk', text: KVK_MESSAGE, attrs: { role: 'status' } }), reason ? el('p', { text: reason }) : null));
    target.replaceChildren(...nodes);
    return;
  }
  if (view.message) nodes.push(message(view.message, 'warn'));
  if (view.chemical.length) {
    const box = panel(t('treatment_chemical'));
    if (!view.orderable.length) box.append(message(t('treatment_none_orderable'), 'info'));
    for (const entry of view.chemical) box.append(chemicalCard(ctx, lookup, entry, view.orderable));
    nodes.push(box);
  }
  if (view.nonChemical.length) nodes.push(panel(t('treatment_non_chemical_title'), ...view.nonChemical.map(entry => nonChemicalCard(entry, view.cropUnknown))));
  const safety = Array.isArray(lookup.safety) && lookup.safety.length ? lookup.safety : [OPERATOR_DOSE_SENTENCE];
  nodes.push(panel(t('treatment_safety'), el('ul', { class: 'drone-safety' }, ...safety.map(item => el('li', { class: 'safety-note', text: item })))));
  if (lookup.kb_version) nodes.push(el('small', { class: 'drone-hint', text: t('treatment_kb_version', { version: String(lookup.kb_version).slice(0, 12) }) }));
  target.replaceChildren(...nodes);
}
