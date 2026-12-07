// Video analysis upload (§E.1): client pre-checks, upload progress, job polling and an honest result.
import { VIDEO_LIMITS, validateVideoDuration, validateVideoFile, videoResultView } from './logic.js';
import { el, formatDateTime, loading, message, pageHead, panel, selectField, shortId, t } from './dom.js';

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

/** Read the duration from the file's metadata in the browser; resolves NaN when the browser cannot tell. */
function readDuration(file) {
  return new Promise(resolve => {
    const url = URL.createObjectURL(file);
    const video = document.createElement('video');
    video.preload = 'metadata';
    video.muted = true;
    const done = value => { URL.revokeObjectURL(url); video.removeAttribute('src'); resolve(value); };
    video.addEventListener('loadedmetadata', () => done(Number(video.duration)), { once: true });
    video.addEventListener('error', () => done(NaN), { once: true });
    setTimeout(() => done(NaN), 8000);
    video.src = url;
  });
}

async function loadFieldChoices(api) {
  const farms = await api.getFarms();
  const fields = [];
  for (const farm of farms.filter(item => !item.archived_at)) {
    let farmFields = [];
    try { farmFields = await api.getFields(farm.id); } catch { continue; }
    for (const field of farmFields.filter(item => !item.archived_at)) {
      let cycles = [];
      try { cycles = await api.getCropCycles(field.id); } catch { /* cycles are optional */ }
      fields.push({ farm, field, cycles });
    }
  }
  return fields;
}

function renderResult(box, record) {
  const view = videoResultView(record);
  const nodes = [];
  const frames = view.frames.sampled != null ? t('video_frames', { sampled: view.frames.sampled, usable: view.frames.usable ?? '–' }) : t('video_frames_unknown');
  if (view.state === 'failed') nodes.push(message(t('video_failed', { reason: record.failure_reason || t('value_not_provided') })));
  else if (view.state === 'abstained') nodes.push(message(t('video_abstained'), 'warn'));
  else if (view.state === 'condition') nodes.push(el('p', {}, el('b', { text: `${t('video_condition')}: ` }), `${record.disease_name}${record.confidence != null ? ` · ${(Number(record.confidence) * 100).toFixed(1)}% ${t('video_raw_confidence')}` : ''}`));
  else if (view.state === 'no_condition') nodes.push(el('p', { text: record.health_status === 'healthy' ? t('video_healthy') : t('video_no_condition') }));
  else nodes.push(message(t('video_pending'), 'info'));
  if (view.state !== 'failed') {
    nodes.push(el('p', {}, el('b', { text: `${t('video_health')}: ` }), record.health_status || t('value_not_provided')));
    nodes.push(el('p', { class: 'drone-hint', text: `${frames} · ${t('video_heuristic_note')}` }));
    if (view.reason) nodes.push(el('p', { class: 'drone-hint', text: t('video_aggregation_reason', { reason: view.reason }) }));
    const predictions = Array.isArray(record.top_predictions) ? record.top_predictions : [];
    if (predictions.length) nodes.push(el('h4', { text: t('video_top_scores') }), el('ol', { class: 'prediction-list' }, ...predictions.map(item => el('li', {}, el('span', { text: item.condition }), el('b', { text: `${(Number(item.confidence) * 100).toFixed(1)}%` })))));
  }
  nodes.push(el('small', { class: 'drone-hint', text: t('video_disclaimer', { id: shortId(record.id), when: formatDateTime(record.created_at) }) }));
  if (view.canLookUpTreatment) nodes.push(el('a', { class: 'button button-primary', text: t('see_treatment'), attrs: { href: `#treatment/${encodeURIComponent(record.id)}` } }));
  box.replaceChildren(el('h2', { text: t('video_result_title') }), ...nodes);
}

async function pollJob(ctx, jobId, onState) {
  const deadline = Date.now() + 5 * 60 * 1000;
  let failures = 0;
  while (Date.now() < deadline) {
    await sleep(failures ? Math.min(1000 * 2 ** failures, 10000) : 1500);
    let job;
    try { job = await ctx.api.getJob(jobId); failures = 0; }
    catch (error) {
      if (error.status && error.status < 500 && error.status !== 429) throw error;
      failures += 1;
      if (failures > 5) return { gaveUp: true };
      continue;
    }
    onState(job.status);
    if (job.status === 'COMPLETED' || job.status === 'FAILED') return { job };
  }
  return { gaveUp: true };
}

/** #video */
export async function renderVideoRoute(target, ctx, params) {
  const analysisId = params[0];
  const head = pageHead(t('video_eyebrow'), t('video_title'), t('video_subtitle'));
  if (analysisId) {
    const box = panel(null);
    target.replaceChildren(head, box);
    loading(box);
    try { renderResult(box, await ctx.drone.getVideoAnalysis(analysisId)); }
    catch (error) { box.replaceChildren(message(error.status === 404 ? t('video_not_found') : error.message)); }
    return;
  }
  // A hosted deployment (Vercel) rejects request bodies over 4.5 MB, so config.js lowers the video limit there.
  const configuredMb = Number(window.AGRIGUARDIAN_CONFIG?.maxVideoUploadMB);
  const maxBytes = Math.min(VIDEO_LIMITS.maxBytes, Number.isFinite(configuredMb) && configuredMb > 0 ? configuredMb * 1024 * 1024 : VIDEO_LIMITS.maxBytes);
  const maxMb = Math.round((maxBytes / (1024 * 1024)) * 10) / 10;
  const form = el('form', { class: 'panel live-create-form drone-form', attrs: { novalidate: true } });
  const fileInput = el('input', { attrs: { type: 'file', name: 'video', accept: 'video/mp4,video/quicktime,video/webm,.mp4,.mov,.webm' } });
  const fileInfo = el('small', { class: 'drone-hint', text: t('video_limits', { mb: maxMb, min: VIDEO_LIMITS.minSeconds, max: VIDEO_LIMITS.maxSeconds }) });
  const fileError = el('small', { class: 'drone-field-error', attrs: { 'aria-live': 'polite' } });
  const field = selectField(t('video_field'), 'field_id', [['', t('loading')]], '');
  const cycle = selectField(t('video_crop_cycle'), 'crop_cycle_id', [['', t('video_crop_cycle_none')]], '');
  const notes = el('textarea', { attrs: { name: 'notes', maxlength: 5000, rows: 2 } });
  const progress = el('progress', { attrs: { max: 100, value: 0, hidden: true, 'aria-label': t('video_progress') } });
  const status = el('div', { class: 'drone-wide', attrs: { 'aria-live': 'polite' } });
  const submit = el('button', { class: 'button button-primary', text: t('video_submit'), attrs: { type: 'submit' } });
  form.append(el('h2', { text: t('video_add') }),
    el('label', { class: 'drone-wide' }, el('span', { text: t('video_file') }), fileInput, fileInfo, fileError),
    field.wrapper, cycle.wrapper,
    el('label', { class: 'drone-wide' }, el('span', { text: t('video_notes') }), notes),
    el('p', { class: 'drone-hint drone-wide', text: t('video_field_hint') }),
    el('p', { class: 'drone-hint drone-wide', text: t('video_privacy') }),
    submit, el('div', { class: 'drone-wide' }, progress), status);
  const resultBox = el('article', { class: 'panel result-panel drone-panel', attrs: { hidden: true } });
  target.replaceChildren(head, form, resultBox);

  let choices = [];
  try { choices = await loadFieldChoices(ctx.api); }
  catch (error) { status.replaceChildren(message(t('video_fields_unavailable', { reason: error.message }))); }
  field.select.replaceChildren(new Option(choices.length ? t('video_field_choose') : t('video_field_none'), ''));
  for (const { farm, field: item } of choices) field.select.add(new Option(`${item.name} · ${farm.name}`, item.id));
  const updateCycles = () => {
    const entry = choices.find(choice => choice.field.id === field.select.value);
    cycle.select.replaceChildren(new Option(t('video_crop_cycle_none'), ''));
    for (const item of entry?.cycles || []) cycle.select.add(new Option(`${item.crop_name} · ${item.season || ''} · ${item.status || ''}`, item.id));
  };
  field.select.addEventListener('change', updateCycles);

  let duration = NaN;
  fileInput.addEventListener('change', async () => {
    fileError.textContent = ''; duration = NaN;
    const file = fileInput.files?.[0];
    const problem = validateVideoFile(file, maxBytes);
    if (problem) { fileError.textContent = t(problem, { mb: maxMb }); return; }
    fileInfo.textContent = t('video_checking');
    duration = await readDuration(file);
    const check = validateVideoDuration(duration);
    fileInfo.textContent = Number.isFinite(duration) ? t('video_selected', { name: file.name, mb: (file.size / (1024 * 1024)).toFixed(1), seconds: duration.toFixed(1) }) : t('video_selected_unknown', { name: file.name, mb: (file.size / (1024 * 1024)).toFixed(1) });
    if (check.error) fileError.textContent = t(check.error);
    else if (check.warning) fileError.textContent = t(check.warning);
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    const file = fileInput.files?.[0];
    const problem = validateVideoFile(file, maxBytes) || validateVideoDuration(duration).error;
    if (problem) { fileError.textContent = t(problem, { mb: maxMb }); fileInput.focus(); return; }
    submit.disabled = true; progress.hidden = false; progress.value = 0;
    status.replaceChildren(message(t('video_uploading'), 'info'));
    let queued;
    try {
      queued = await ctx.drone.uploadVideo({ file, fieldId: field.select.value || undefined, cropCycleId: cycle.select.value || undefined, notes: notes.value.trim() || undefined, onProgress: fraction => { progress.value = Math.round(fraction * 100); } });
    } catch (error) {
      status.replaceChildren(message(t('video_upload_failed', { reason: error.message })));
      submit.disabled = false; progress.hidden = true;
      return;
    }
    progress.value = 100;
    status.replaceChildren(message(t('video_queued'), 'info'));
    try {
      const outcome = await pollJob(ctx, queued.job_id, state => status.replaceChildren(message(state === 'RUNNING' ? t('video_running') : t('video_queued'), 'info')));
      if (outcome.gaveUp) {
        status.replaceChildren(message(t('video_still_running'), 'warn'), el('a', { class: 'button button-secondary', text: t('video_open_result'), attrs: { href: `#video/${encodeURIComponent(queued.analysis_id)}` } }));
        return;
      }
      status.replaceChildren();
      resultBox.hidden = false;
      try { renderResult(resultBox, await ctx.drone.getVideoAnalysis(queued.analysis_id)); }
      catch (error) { resultBox.replaceChildren(message(outcome.job.status === 'FAILED' ? t('video_failed', { reason: outcome.job.error || error.message }) : error.message)); }
    } catch (error) {
      status.replaceChildren(message(t('video_check_failed', { reason: error.message })));
    } finally { submit.disabled = false; progress.hidden = true; }
  });
}
