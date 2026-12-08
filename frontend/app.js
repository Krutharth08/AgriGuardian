import { ApiClient, SIGNED_OUT_EVENT, summarizeReadiness } from './api.js?v=drone1';
import { languages, translations } from './i18n.js';
import { DRONE_ROUTE_LABELS, setupDrone, showDroneRoute } from './drone/index.js';
import { farmerResultCard } from './farmer/result.js';
import { WORKFLOW_ROUTE_LABELS, decorateWorkflowNotification, setupWorkflows, showWorkflowRoute, workflowCardsSlot } from './workflows/index.js';
import { FARM_ROUTE_LABELS, createCropCycleForm, cropCycleLink, decorateNotification, fieldWeatherSlot, setFarmRecords, setupFarm, showFarmRoute, weatherCardSlot, weatherSettingsSlot } from './farm/index.js';

const api = new ApiClient();
const views = new Map([...document.querySelectorAll('[data-view]')].map(el => [el.dataset.view, el]));
const navItems = [...document.querySelectorAll('[data-page]')];
const crumb = document.querySelector('#crumb');
const toast = document.querySelector('#toast');
const publicViews = new Set(['landing', 'login']);
const recordViews = ['overview', 'farms', 'health', 'recommendations', 'memory', 'reports', 'guide'];
const AUTH_NOTICE_KEY = 'agriguardian.auth.notice';
const CHEMICAL_SAFETY_TEXT = 'Chemical use can harm people, animals, beneficial insects, and crops. Follow the locally approved product label, wear required protective equipment, observe re-entry and pre-harvest intervals, and consult a qualified agronomist.';
let toastTimer;
let selectedFollowupAnalysis = null;
let showArchived = false;
let reloadingToLogin = false;
const routeLabels = { overview:'navOverview', farms:'navFarms', health:'navHealth', analysis:'navAnalysis', recommendations:'navRecommendations', memory:'navMemory', reports:'navReports', ...DRONE_ROUTE_LABELS, ...FARM_ROUTE_LABELS, ...WORKFLOW_ROUTE_LABELS };
let currentRole = null;
let requestedAdmin = false;

/** Attach a listener only when the element exists, so a re-rendered page can never abort this module. */
function on(selector, eventName, handler) {
  const node = document.querySelector(selector);
  if (node) node.addEventListener(eventName, handler);
  return node;
}

function notify(message) {
  toast.textContent = message;
  toast.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove('show'), 2600);
}

function navigate(view) {
  // Routes may carry parameters after the view name, e.g. #orders/<id> (drone screens).
  const [base, ...params] = String(view || '').split('/').map(part => { try { return decodeURIComponent(part); } catch { return ''; } });
  const requested = views.has(base) ? base : 'landing';
  const target = requested === 'admin' && currentRole !== 'admin' ? 'overview' : publicViews.has(requested) || api.getSession()?.access_token ? requested : 'login';
  for (const [name, node] of views) node.classList.toggle('active-page', name === target);
  navItems.forEach(item => item.classList.toggle('active', item.dataset.page === target));
  document.body.classList.toggle('auth-view', target === 'landing' || target === 'login');
  if (target === 'landing') document.querySelector('.landing-page .landing-links')?.prepend(languageControl);
  else if (target === 'login') document.querySelector('.login-page .landing-top')?.insertBefore(languageControl, document.querySelector('.login-page .back-home'));
  else document.querySelector('.top-actions')?.insertBefore(languageControl, document.querySelector('.auth-signin'));
  const routeLabel = routeLabels[target];
  crumb.textContent = routeLabel ? translations[languageSelect.value]?.[routeLabel] || target : target === 'guide' ? 'Field guide' : target;
  const routeParams = target === requested ? params.filter(Boolean) : [];
  history.replaceState(null, '', `${location.pathname}${location.search}#${[target, ...routeParams].map(encodeURIComponent).join('/')}`);
  document.querySelector('#sidebar')?.classList.remove('open');
  window.scrollTo({ top: 0, behavior: 'smooth' });
  showDroneRoute(target, routeParams);
  showFarmRoute(target, routeParams);
  showWorkflowRoute(target, routeParams);
}

/** Full reload to the login view so no previous user's DOM, data, or signed-in chrome survives. */
function reloadToLogin(message) {
  if (reloadingToLogin) return;
  reloadingToLogin = true;
  try {
    if (message) sessionStorage.setItem(AUTH_NOTICE_KEY, message);
    else sessionStorage.removeItem(AUTH_NOTICE_KEY);
  } catch { /* storage may be unavailable; the reload still resets the UI */ }
  history.replaceState(null, '', `${location.pathname}${location.search}#login`);
  location.reload();
}

window.addEventListener(SIGNED_OUT_EVENT, () => {
  currentRole = null;
  reloadToLogin('Your session expired. Please sign in again.');
});

document.addEventListener('click', event => {
  const go = event.target.closest('[data-go]');
  if (go) navigate(go.dataset.go);
  const link = event.target.closest('[data-page]');
  if (link) { event.preventDefault(); navigate(link.dataset.page); }
});
window.addEventListener('hashchange', () => navigate(location.hash.slice(1)));
const savedLanguage = localStorage.getItem('agriguardian.language') || 'en';
const languageSelect = document.querySelector('#languageSelect');
const languageControl = languageSelect.closest('.language-control');
for (const language of languages) {
  const option = document.createElement('option');
  option.value = language.code;
  option.textContent = `${language.native} · ${language.english}`;
  languageSelect.append(option);
}

function applyLanguage(code) {
  const language = translations[code] ? code : 'en';
  const labels = translations[language];
  document.documentElement.lang = language;
  document.documentElement.dir = ['ur', 'sd', 'ks'].includes(language) ? 'rtl' : 'ltr';
  languageSelect.setAttribute('aria-label', labels.languageLabel || 'Language');
  document.querySelectorAll('[data-i18n]').forEach(node => {
    const text = labels[node.dataset.i18n];
    if (text) node.textContent = text;
  });
  document.querySelectorAll('[data-i18n-placeholder]').forEach(node => {
    const text = labels[node.dataset.i18nPlaceholder];
    if (text) node.placeholder = text;
  });
  const currentPage = document.querySelector('.page.active-page')?.dataset.view;
  if (routeLabels[currentPage]) crumb.textContent = labels[routeLabels[currentPage]] || currentPage;
  languageSelect.value = language;
  localStorage.setItem('agriguardian.language', language);
}

languageSelect.addEventListener('change', () => {
  applyLanguage(languageSelect.value);
  const current = document.querySelector('.page.active-page')?.dataset.view || 'landing';
  navigate(location.hash.slice(1).split('/')[0] === current ? location.hash.slice(1) : current);
});
applyLanguage(savedLanguage);

on('#loginForm', 'submit', event => {
  event.preventDefault();
  authenticateByEmail();
});
let authMode = 'signin';
function setAuthMode(mode) {
  authMode = mode;
  const signingUp = mode === 'signup';
  document.querySelector('#authTitle').textContent = signingUp ? 'Create your account' : 'Sign in to your workspace';
  document.querySelector('#authSubtitle').textContent = signingUp ? 'Your farms and field records will be saved to your account.' : 'Continue to your farms and field insights.';
  document.querySelector('#loginNameBlock').hidden = !signingUp;
  document.querySelector('#loginName').required = signingUp;
  document.querySelector('#emailAuthSubmit').textContent = signingUp ? 'Create account' : 'Sign in';
  document.querySelector('#authModeToggle').textContent = signingUp ? 'Already have an account? Sign in' : 'Create an account';
  document.querySelector('#loginMessage').hidden = true;
}

function showAuthMessage(message, isError = false) {
  const node = document.querySelector('#loginMessage');
  if (!node) return;
  node.textContent = message;
  node.dataset.state = isError ? 'error' : 'success';
  node.hidden = false;
}

async function authenticateByEmail() {
  const button = document.querySelector('#emailAuthSubmit');
  button.disabled = true;
  try {
    const email = document.querySelector('#loginEmail').value.trim();
    const password = document.querySelector('#loginPassword').value;
    let session;
    if (authMode === 'signup') {
      const result = await api.signUp(email, password, document.querySelector('#loginName').value.trim());
      if (!result.access_token) {
        showAuthMessage('Check your email to confirm the account, then sign in.');
        return;
      }
      session = result;
    } else session = await api.signIn(email, password);
    if (session?.access_token) {
      navigate('overview');
      await initialize({ freshSignIn: true });
    }
  } catch (error) { showAuthMessage(error.message, true); }
  finally { button.disabled = false; }
}

on('#authModeToggle', 'click', () => setAuthMode(authMode === 'signin' ? 'signup' : 'signin'));
on('#landingCreateAccount', 'click', () => { setAuthMode('signup'); navigate('login'); });
on('#googleSignIn', 'click', async () => {
  try { await api.signInWithGoogle(); }
  catch (error) { showAuthMessage(error.message, true); }
});
on('#sendPhoneCode', 'click', async () => {
  const phone = document.querySelector('#loginPhone').value.trim();
  if (!phone) return showAuthMessage('Enter a phone number including its country code.', true);
  try {
    await api.sendPhoneCode(phone);
    document.querySelector('#phoneCodeBlock').hidden = false;
    showAuthMessage('Verification code sent.');
  } catch (error) { showAuthMessage(error.message, true); }
});
on('#verifyPhoneCode', 'click', async () => {
  const phone = document.querySelector('#loginPhone').value.trim();
  const code = document.querySelector('#phoneCode').value.trim();
  if (!code) return showAuthMessage('Enter the SMS verification code.', true);
  try {
    await api.verifyPhoneCode(phone, code);
    navigate('overview');
    await initialize({ freshSignIn: true });
  } catch (error) { showAuthMessage(error.message, true); }
});
on('.auth-signin', 'click', async event => {
  if (!event.currentTarget.dataset.authenticated) return;
  event.preventDefault();
  try { await api.signOut(); }
  catch { /* signOut always clears the local session */ }
  finally { currentRole = null; api.clearSession(); reloadToLogin(); }
});
on('.icon-button', 'click', openNotifications);
on('#menuToggle', 'click', () => document.querySelector('#sidebar')?.classList.toggle('open'));

function makeNode(tag, text = '', className = '') {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function makeButton(text, className = 'button button-secondary') {
  const button = makeNode('button', text, className);
  button.type = 'button';
  return button;
}

function shortId(id) { return String(id || '').slice(0, 8) || 'unknown'; }
function percent(value) { return `${(Number(value || 0) * 100).toFixed(1)}%`; }
function errorText(result) { return result?.reason?.message || 'Unavailable'; }

function renderPageState(viewName, heading, message, actionLabel, actionView) {
  const section = views.get(viewName);
  if (!section) return;
  section.replaceChildren();
  const panel = makeNode('article', '', 'panel product-empty-state');
  panel.append(makeNode('h1', heading), makeNode('p', message));
  if (actionLabel && actionView) {
    const action = makeButton(actionLabel, 'button button-primary');
    action.addEventListener('click', () => actionView === 'overview' ? initialize() : navigate(actionView));
    panel.append(action);
  }
  section.append(panel);
}

/** Render one section; a rendering error only affects that section. */
function safeRender(viewName, heading, render) {
  try { render(); }
  catch (error) { renderPageState(viewName, heading, `This section could not be displayed: ${error.message}`); }
}

function renderWorkspaceOverview(records, analysesResult) {
  const section = views.get('overview');
  section.replaceChildren();
  const header = makeNode('div', '', 'subpage-head');
  const title = makeNode('div');
  title.append(makeNode('h1', 'Farm overview'), makeNode('p', 'Live totals from the farms, fields, and crop cycles in your account.'));
  header.append(title);
  const create = makeButton('Create a farm', 'button button-primary');
  create.addEventListener('click', () => navigate('farms'));
  header.append(create);
  section.append(header);
  // The one thing most farmers come for: a big, obvious way to check a crop with the camera.
  const check = makeNode('a', '', 'farmer-check-cta');
  check.href = '#analysis';
  check.append(makeNode('span', '📷', 'farmer-check-icon'), makeNode('span', ''));
  const labels = translations[document.documentElement.lang] || translations.en;
  check.lastChild.append(makeNode('b', labels.fr_cta_title), makeNode('small', labels.fr_cta_body));
  section.append(check);
  const fields = records.flatMap(record => record.fields);
  const cycles = fields.flatMap(field => field.cropCycles);
  const metrics = makeNode('div', '', 'farm-summary-cards');
  const analysesOk = analysesResult.status === 'fulfilled';
  const cards = [
    ['Farms', records.length], ['Fields', fields.length],
    ['Active crop cycles', cycles.filter(cycle => String(cycle.status || '').toLowerCase() === 'active').length],
    ['AI analyses', analysesOk ? analysesResult.value.length : null],
  ];
  for (const [label, value] of cards) {
    const card = makeNode('article', '', 'summary-card');
    card.append(makeNode('small', label.toUpperCase()), makeNode('strong', value == null ? '–' : String(value)), makeNode('span', value == null ? 'Unavailable right now' : value ? 'From your saved records' : 'No data yet'));
    metrics.append(card);
  }
  section.append(metrics);
  if (fields.length) section.append(workflowCardsSlot(), weatherCardSlot(records));
  if (!records.length) {
    const empty = makeNode('article', '', 'panel product-empty-state');
    empty.append(makeNode('h2', 'No farms yet'), makeNode('p', 'Create your first farm to start adding fields and crop cycles.'));
    section.append(empty);
    return;
  }
  const list = makeNode('article', '', 'panel farms-list');
  list.append(makeNode('h2', 'Your farms and fields'));
  for (const record of records) {
    const item = makeNode('div', '', 'farm-row');
    item.append(makeNode('div', record.farm.name, 'farm-row-main'));
    item.append(makeNode('span', [record.farm.village, record.farm.district, record.farm.state].filter(Boolean).join(', ')));
    item.append(makeNode('span', record.fieldsError ? 'Fields unavailable' : `${record.fields.length} ${record.fields.length === 1 ? 'field' : 'fields'}`));
    list.append(item);
  }
  section.append(list);
}

function setFollowup(analysis) {
  selectedFollowupAnalysis = analysis ? analysis.id : null;
  const indicator = document.querySelector('#followupIndicator');
  if (!indicator) return;
  indicator.hidden = !analysis;
  const text = document.querySelector('#followupIndicatorText');
  if (text) text.textContent = analysis ? `Follow-up to analysis ${shortId(analysis.id)}` : '';
}
on('#cancelFollowup', 'click', () => { setFollowup(null); notify('Follow-up cancelled.'); });

/** Open image analysis as a follow-up to an earlier analysis (used by the follow-up workflow card). */
function startFollowupFromWorkflow(item) {
  if (item.field_id) { const fieldSelect = document.querySelector('#analysisField'); if (fieldSelect) { fieldSelect.value = item.field_id; fieldSelect.dispatchEvent(new Event('change')); } }
  const cycleSelect = document.querySelector('#analysisCropCycle');
  if (item.crop_cycle_id && cycleSelect) { cycleSelect.value = item.crop_cycle_id; cycleSelect.dispatchEvent(new Event('change')); }
  setFollowup({ id: item.analysis_id });
  navigate('analysis');
  notify('Take a new photo of the same plants; it will be compared with the earlier result.');
}

function analysisTitle(item) {
  const status = String(item.status || '').toLowerCase();
  if (status === 'failed') return 'Analysis failed';
  if (status !== 'completed') return `Analysis ${item.status || 'status unknown'}`;
  if (item.abstained) return 'The model abstained: no condition is reported.';
  if (item.disease_name) return item.disease_name;
  if (item.health_status === 'healthy' && !item.condition_classifier_used) return 'No condition classification run; image passed the Health Gate.';
  return 'No confident condition identified.';
}

function renderAnalysisHistory(analysesResult, feedbackResult) {
  const section = views.get('health');
  section.replaceChildren();
  section.append(makeNode('h1', 'Crop health and AI analyses'), makeNode('p', 'Saved model outputs from your account. Confidence is uncalibrated and needs agronomic review.'));
  if (analysesResult.status !== 'fulfilled') {
    section.append(makeNode('article', `Analysis history unavailable: ${errorText(analysesResult)}`, 'panel product-empty-state'));
    return;
  }
  const analyses = analysesResult.value;
  const feedbackFor = new Set(feedbackResult.status === 'fulfilled' ? feedbackResult.value.map(item => item.analysis_id) : []);
  if (!analyses.length) {
    section.append(makeNode('article', 'No analyses yet. Run the model on a crop image to create your first saved result.', 'panel product-empty-state'));
    return;
  }
  for (const item of analyses) {
    const status = String(item.status || '').toLowerCase();
    const card = makeNode('article', '', 'panel live-farm-card');
    const heading = makeNode('h2', analysisTitle(item));
    if (item.abstained) { heading.append(' '); heading.append(makeNode('span', 'Abstained', 'priority-tag')); }
    card.append(heading);
    if (status === 'failed') card.append(makeNode('p', `Reason: ${item.failure_reason || 'No failure reason was recorded.'}`, 'form-message'));
    card.append(makeNode('p', `Health Gate: ${item.health_status || 'unknown'} · ${item.crop_name || 'Crop not linked'}`));
    if (item.health_status === 'uncertain') card.append(makeNode('p', 'The Health Gate was not confident about this image.'));
    if (item.disease_name && item.confidence != null && !item.abstained) card.append(makeNode('p', `Raw confidence: ${percent(item.confidence)}`));
    const predictions = item.top_predictions || [];
    if (predictions.length) {
      card.append(makeNode('h4', 'Top model scores (uncalibrated, not a diagnosis)'));
      const list = makeNode('ol');
      for (const prediction of predictions) list.append(makeNode('li', `${prediction.condition}: ${percent(prediction.confidence)}`));
      card.append(list);
    }
    const cropText = cropCheckText(item.crop_check);
    if (cropText) card.append(makeNode('p', cropText, item.crop_check.matches === false ? 'form-message' : ''));
    if (item.notes) card.append(makeNode('p', `Notes: ${item.notes}`));
    card.append(makeNode('small', `${item.model_name || 'Unknown model'} · ${item.model_version || 'unknown version'} · ${item.device || 'device not recorded'} · ${item.inference_ms == null ? 'latency not recorded' : `${Number(item.inference_ms).toFixed(1)} ms`} · ${new Date(item.created_at).toLocaleString()} · ID ${shortId(item.id)}`));
    if (item.previous_analysis_id) {
      const prior = analyses.find(previous => previous.id === item.previous_analysis_id);
      const before = prior ? `${prior.health_status || 'unknown'}${prior.disease_name ? ` · ${prior.disease_name}` : ''}` : 'Previous result unavailable';
      const after = `${item.health_status || 'unknown'}${item.disease_name ? ` · ${item.disease_name}` : ''}`;
      card.append(makeNode('p', `Follow-up comparison · Before: ${before} → After: ${after}`));
    }
    if (status === 'completed') {
      const actions = makeNode('div', '', 'dialog-actions');
      const followup = makeButton('Upload follow-up image');
      followup.addEventListener('click', () => {
        if (item.field_id) { const fieldSelect = document.querySelector('#analysisField'); fieldSelect.value = item.field_id; fieldSelect.dispatchEvent(new Event('change')); }
        const cycleSelect = document.querySelector('#analysisCropCycle');
        if (item.crop_cycle_id && cycleSelect) { cycleSelect.value = item.crop_cycle_id; cycleSelect.dispatchEvent(new Event('change')); }
        setFollowup(item);
        navigate('analysis'); notify('Follow-up linked to the selected analysis.');
      });
      actions.append(followup);
      if (!item.abstained && item.disease_name) { const treatment = makeNode('a', 'Treatment options', 'button button-secondary'); treatment.href = `#treatment/${encodeURIComponent(item.id)}`; actions.append(treatment); }
      const feedbackSlot = makeNode('div');
      if (feedbackFor.has(item.id)) actions.append(makeNode('small', 'Feedback submitted'));
      else {
        const feedbackButton = makeButton('Give feedback');
        feedbackButton.addEventListener('click', () => { feedbackButton.remove(); renderFeedbackForm(feedbackSlot, item.id); });
        actions.append(feedbackButton);
      }
      card.append(actions, feedbackSlot);
    }
    section.append(card);
  }
}

function renderFarmMemory(memoryResult, actionsResult, outcomesResult, records, profile) {
  const section = views.get('memory');
  section.replaceChildren(makeNode('h1', 'Farm memory'), makeNode('p', 'Timeline events are derived from crop cycles and AI analyses saved in your account.'));
  const form = makeNode('form', '', 'panel live-create-form');
  form.append(makeNode('h2', 'Record an action'));
  const typeLabel = makeNode('label', 'Action type'); const type = document.createElement('select'); type.name = 'action_type'; type.required = true;
  for (const value of ['Irrigation', 'Inspection', 'Weeding', 'Fertilization', 'Agronomist visit', 'Treatment']) type.add(new Option(value, value));
  type.add(new Option('Chemical application', 'Chemical application')); typeLabel.append(type);
  const safety = makeNode('p', CHEMICAL_SAFETY_TEXT, 'safety-note'); safety.setAttribute('role', 'note');
  const updateSafety = () => { safety.hidden = !['Chemical application', 'Treatment'].includes(type.value); };
  type.addEventListener('change', updateSafety); updateSafety();
  const descriptionLabel = makeNode('label', 'Description'); const description = document.createElement('input'); description.name = 'description'; description.required = true; description.maxLength = 5000; descriptionLabel.append(description);
  const fieldLabel = makeNode('label', 'Field'); const field = document.createElement('select'); field.name = 'field_id'; field.add(new Option('Farm-wide', ''));
  for (const record of records) for (const item of record.fields) field.add(new Option(`${record.farm.name} · ${item.name}`, item.id)); fieldLabel.append(field);
  const dateLabel = makeNode('label', 'Date'); const date = document.createElement('input'); date.type = 'date'; date.name = 'action_date'; date.required = true; date.value = new Date().toISOString().slice(0, 10); dateLabel.append(date);
  const responsibleLabel = makeNode('label', 'Responsible person'); const responsible = document.createElement('input'); responsible.name = 'responsible_person'; responsible.maxLength = 150; responsibleLabel.append(responsible);
  const statusLabel = makeNode('label', 'Status'); const actionStatus = document.createElement('select'); actionStatus.name = 'status';
  for (const value of ['PLANNED', 'IN_PROGRESS', 'COMPLETED', 'CANCELLED']) actionStatus.add(new Option(value.replaceAll('_', ' '), value)); statusLabel.append(actionStatus);
  const notesLabel = makeNode('label', 'Notes'); const actionNotes = document.createElement('textarea'); actionNotes.name = 'notes'; actionNotes.maxLength = 5000; notesLabel.append(actionNotes);
  const save = makeNode('button', 'Save action', 'button button-primary'); save.type = 'submit'; const message = makeNode('p', '', 'form-message');
  form.append(typeLabel, safety, descriptionLabel, fieldLabel, dateLabel, responsibleLabel, statusLabel, notesLabel, save, message);
  form.addEventListener('submit', async event => {
    event.preventDefault(); save.disabled = true;
    try {
      await api.createAction({ action_type: type.value, description: description.value, field_id: field.value || null, action_date: date.value, responsible_person: responsible.value || null, status: actionStatus.value, notes: actionNotes.value || null });
      await loadWorkspace(profile);
    } catch (error) { message.textContent = error.message; }
    finally { save.disabled = false; }
  });
  section.append(form);
  if (actionsResult.status !== 'fulfilled') {
    section.append(makeNode('article', `Recorded actions unavailable: ${errorText(actionsResult)}`, 'panel product-empty-state'));
  } else if (actionsResult.value.length) {
    const actions = actionsResult.value;
    const outcomes = outcomesResult.status === 'fulfilled' ? outcomesResult.value : null;
    const actionPanel = makeNode('article', '', 'panel live-farm-card'); actionPanel.append(makeNode('h2', 'Recorded actions'));
    if (!outcomes) actionPanel.append(makeNode('p', `Action outcomes unavailable: ${errorText(outcomesResult)}`, 'form-message'));
    for (const action of actions) {
      const row = makeNode('div', '', 'farm-action-row');
      const copy = makeNode('div'); copy.append(makeNode('b', `${action.action_type} · ${action.status.replaceAll('_', ' ')}`), makeNode('p', `${action.action_date} · ${action.description}`));
      if (action.safety_note) copy.append(makeNode('p', action.safety_note, 'safety-note'));
      const state = document.createElement('select'); state.setAttribute('aria-label', `Status for ${action.action_type}`);
      for (const value of ['PLANNED', 'IN_PROGRESS', 'COMPLETED', 'CANCELLED']) state.add(new Option(value.replaceAll('_', ' '), value)); state.value = action.status;
      state.addEventListener('change', async () => { state.disabled = true; try { await api.updateAction(action.id, { status: state.value }); await loadWorkspace(profile); } catch (error) { notify(error.message); state.value = action.status; state.disabled = false; } });
      row.append(copy, state); actionPanel.append(row);
      if (!outcomes) continue;
      const outcome = outcomes.find(item => item.action_id === action.id);
      if (outcome) {
        actionPanel.append(makeNode('p', `Outcome · ${outcome.outcome_date}: ${outcome.outcome}${outcome.notes ? ` · ${outcome.notes}` : ''}`));
      } else {
        const outcomeForm = makeNode('form', '', 'live-create-form outcome-form');
        outcomeForm.append(makeNode('h4', 'Record action outcome'));
        const outcomeDateLabel = makeNode('label', 'Outcome date'); const outcomeDate = document.createElement('input'); outcomeDate.type = 'date'; outcomeDate.name = 'outcome_date'; outcomeDate.required = true; outcomeDate.value = new Date().toISOString().slice(0, 10); outcomeDateLabel.append(outcomeDate);
        const outcomeLabel = makeNode('label', 'Observed outcome'); const outcomeText = document.createElement('input'); outcomeText.name = 'outcome'; outcomeText.required = true; outcomeText.maxLength = 5000; outcomeLabel.append(outcomeText);
        const outcomeNotesLabel = makeNode('label', 'Notes'); const outcomeNotes = document.createElement('input'); outcomeNotes.name = 'notes'; outcomeNotes.maxLength = 5000; outcomeNotesLabel.append(outcomeNotes);
        const saveOutcome = makeNode('button', 'Save outcome', 'button button-secondary'); saveOutcome.type = 'submit'; const outcomeMessage = makeNode('p', '', 'form-message');
        outcomeForm.append(outcomeDateLabel, outcomeLabel, outcomeNotesLabel, saveOutcome, outcomeMessage);
        outcomeForm.addEventListener('submit', async event => {
          event.preventDefault(); saveOutcome.disabled = true;
          try { await api.createOutcome({ action_id: action.id, outcome_date: outcomeDate.value, outcome: outcomeText.value, notes: outcomeNotes.value || null }); await loadWorkspace(profile); }
          catch (error) { outcomeMessage.textContent = error.message; saveOutcome.disabled = false; }
        });
        actionPanel.append(outcomeForm);
      }
    }
    section.append(actionPanel);
  }
  if (memoryResult.status !== 'fulfilled') {
    section.append(makeNode('article', `Farm timeline unavailable: ${errorText(memoryResult)}`, 'panel product-empty-state'));
    return;
  }
  const events = memoryResult.value;
  if (!events.length) { section.append(makeNode('article', 'No farm events have been recorded yet.', 'panel product-empty-state')); return; }
  const list = makeNode('article', '', 'panel timeline-panel');
  list.append(makeNode('h2', 'Recent activity'));
  for (const event of events) {
    const row = makeNode('article', '', 'farm-memory-event');
    row.append(makeNode('time', new Date(event.created_at).toLocaleString()), makeNode('div', event.title), makeNode('p', event.description));
    list.append(row);
  }
  section.append(list);
}

function renderReports(records, analysesResult) {
  const section = views.get('reports');
  section.replaceChildren(makeNode('h1', 'Farm reports'), makeNode('p', 'Export the farm and analysis records currently stored in your account.'));
  const count = records.reduce((sum, record) => sum + record.fields.length, 0);
  const analysesOk = analysesResult.status === 'fulfilled';
  const panel = makeNode('article', '', 'panel product-empty-state');
  panel.append(makeNode('h2', 'Account data export'), makeNode('p', `${records.length} ${records.length === 1 ? 'farm' : 'farms'} · ${count} ${count === 1 ? 'field' : 'fields'} · ${analysesOk ? `${analysesResult.value.length} analyses` : 'analyses unavailable'}`));
  if (!analysesOk) panel.append(makeNode('p', `The export will not include analyses: ${errorText(analysesResult)}`, 'form-message'));
  const download = makeButton('Download JSON report', 'button button-primary');
  download.addEventListener('click', () => {
    const report = { generated_at: new Date().toISOString(), farms: records.map(({ farm, fields }) => ({ ...farm, fields })), analyses: analysesOk ? analysesResult.value : null };
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' }));
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = `agriguardian-report-${new Date().toISOString().slice(0, 10)}.json`; anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  });
  panel.append(download); section.append(panel);
}

function renderRiskAndRecommendations(records, recommendationsResult, risks) {
  const section = views.get('recommendations');
  section.replaceChildren(makeNode('h1', 'Risk and recommendations'), makeNode('p', 'Risk assessment uses saved field observations and reports when evidence is insufficient. Recommendations are limited to evidence-backed field checks.'));
  const riskPanel = makeNode('article', '', 'panel live-farm-card'); riskPanel.append(makeNode('h2', 'Field risk assessments'));
  const fields = records.flatMap(record => record.fields.map(field => ({ field, farm: record.farm })));
  if (!fields.length) riskPanel.append(makeNode('p', 'No data yet. Add a farm and field to assess.'));
  for (const { field, farm } of fields) {
    const risk = risks.get(field.id);
    const row = makeNode('div', '', 'farm-memory-event');
    row.append(makeNode('b', `${farm.name} · ${field.name}`), makeNode('div', risk?.value?.message || 'Risk information unavailable'));
    if (risk?.error) row.append(makeNode('small', risk.error));
    riskPanel.append(row);
  }
  section.append(riskPanel);
  const recPanel = makeNode('article', '', 'panel live-farm-card'); recPanel.append(makeNode('h2', 'Evidence-backed recommendations'));
  if (recommendationsResult.status !== 'fulfilled') {
    recPanel.append(makeNode('p', `Recommendations unavailable: ${errorText(recommendationsResult)}`, 'form-message'));
    section.append(recPanel);
    return;
  }
  const recommendations = recommendationsResult.value;
  if (!recommendations.length) recPanel.append(makeNode('p', 'No recommendations are available from saved observations.'));
  for (const item of recommendations) {
    const card = makeNode('div', '', 'recommendation-evidence');
    card.append(makeNode('h3', item.title), makeNode('p', item.description), makeNode('small', `Priority: ${item.priority} · ${new Date(item.created_at).toLocaleString()}`));
    for (const evidence of item.evidence || []) card.append(makeNode('small', `Evidence: analysis ${evidence.analysis_id} · ${evidence.health_status}${evidence.condition ? ` · ${evidence.condition}` : ''}`));
    recPanel.append(card);
  }
  section.append(recPanel);
}

function readinessErrorSummary(error) {
  const detail = error?.detail;
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    return [summarizeReadiness(detail), detail.database_error].filter(Boolean).join(' · ');
  }
  return `Not ready · ${error?.message || 'readiness unavailable'}`;
}

function describeModel(model) {
  const runtime = model.runtime_ready ? 'runtime ready' : `runtime not ready${model.runtime_error ? ` (${model.runtime_error})` : ''}`;
  return [model.display_name || model.model_key, model.status, model.version, model.artifact_present ? 'artifact present' : 'artifact missing', runtime, model.device].filter(Boolean).join(' · ');
}

async function renderAdminDashboard() {
  const target = document.querySelector('#adminContent');
  if (!target) return;
  target.replaceChildren(makeNode('p', 'Loading admin data…'));
  try {
    const [models, monitoring, training, reviews, audit] = await Promise.all([
      api.getAdminModels(), api.getAdminMonitoring(), api.getAdminTraining(), api.getAdminReviews(), api.getAdminAudit(),
    ]);
    let readinessLine;
    try { readinessLine = summarizeReadiness(await api.readiness()); }
    catch (error) { readinessLine = readinessErrorSummary(error); }
    target.replaceChildren();
    const registry = makeNode('article', '', 'panel live-farm-card'); registry.append(makeNode('h2', 'Model registry'));
    for (const model of models) {
      registry.append(makeNode('p', describeModel(model)));
      if (model.metadata?.blocked_reason) registry.append(makeNode('small', `Blocked: ${model.metadata.blocked_reason}`));
      const evaluation = model.offline_evaluation;
      if (evaluation) {
        const scores = [evaluation.test_accuracy != null ? `test accuracy ${percent(evaluation.test_accuracy)}` : null, evaluation.test_macro_f1 != null ? `macro-F1 ${Number(evaluation.test_macro_f1).toFixed(3)}` : null].filter(Boolean).join(' · ');
        registry.append(makeNode('small', `Offline evaluation${evaluation.source ? ` (${evaluation.source})` : ''}: ${scores || 'no scores recorded'} · confidence ${evaluation.confidence_calibrated ? 'calibrated' : 'not calibrated'}${evaluation.note ? ` · ${evaluation.note}` : ''}`));
      } else registry.append(makeNode('small', 'No offline evaluation recorded.'));
    }
    const usage = monitoring.production_usage;
    const metrics = makeNode('article', '', 'panel live-farm-card'); metrics.append(makeNode('h2', 'Production monitoring'));
    metrics.append(makeNode('p', `${usage.analysis_requests} requests · ${usage.completed} completed · ${usage.failed} failed · ${usage.abstentions} abstentions`));
    metrics.append(makeNode('p', `Average inference latency: ${usage.average_latency_ms == null ? 'unavailable' : `${usage.average_latency_ms} ms`}`));
    metrics.append(makeNode('p', `${monitoring.feedback.verified_labels} verified labels · ${monitoring.verified_performance_message}`));
    metrics.append(makeNode('p', `Background jobs: ${Object.entries(monitoring.jobs || {}).map(([state, count]) => `${state} ${count}`).join(' · ') || 'No jobs yet.'}`));
    metrics.append(makeNode('p', `Health Gate: ${monitoring.model_health.health_gate} · Condition Classifier: ${monitoring.model_health.condition_classifier} · Device: ${monitoring.model_health.device}`));
    metrics.append(makeNode('p', monitoring.drift.message));
    const status = makeNode('article', '', 'panel live-farm-card'); status.append(makeNode('h2', 'System health'), makeNode('p', readinessLine));
    const jobs = makeNode('article', '', 'panel live-farm-card'); jobs.append(makeNode('h2', 'Training jobs'), makeNode('p', training.message));
    const auditPanel = makeNode('article', '', 'panel live-farm-card'); auditPanel.append(makeNode('h2', `Audit log (${audit.length} latest records)`));
    if (!audit.length) auditPanel.append(makeNode('p', 'No audit events have been recorded.'));
    for (const entry of audit.slice(0, 50)) auditPanel.append(makeNode('p', `${new Date(entry.created_at).toLocaleString()} · ${entry.event_type} · ${entry.resource_type}${entry.resource_id ? ` · ${entry.resource_id}` : ''}`));
    const reviewPanel = makeNode('article', '', 'panel live-farm-card'); reviewPanel.append(makeNode('h2', `Unreviewed feedback (${reviews.length})`));
    if (!reviews.length) reviewPanel.append(makeNode('p', 'No feedback is waiting for review.'));
    for (const item of reviews) {
      const form = makeNode('form', '', 'live-create-form'); form.append(makeNode('p', `Analysis ${item.analysis_id} · ${item.verdict} · expected condition: ${item.expected_condition || 'not provided'} · expected crop: ${item.expected_crop || 'not provided'} · ${item.notes || ''}`));
      const photo = document.createElement('img'); photo.alt = 'Photo the farmer analysed'; photo.className = 'analysis-result-image'; form.append(photo);
      api.feedbackImageUrl(item.id).then(url => { photo.src = url; }).catch(() => { photo.replaceWith(makeNode('p', 'Photo unavailable.')); });
      const decision = document.createElement('select'); decision.name = 'decision';
      for (const value of ['CONFIRMED', 'CORRECTED', 'REJECTED']) decision.add(new Option(value, value));
      const verified = document.createElement('input'); verified.name = 'verified_condition'; verified.placeholder = 'Verified condition';
      const verifiedCrop = cropInput('verified_crop', 'Verified crop'); verifiedCrop.value = item.expected_crop || '';
      const notes = document.createElement('input'); notes.name = 'review_notes'; notes.placeholder = 'Review notes';
      const submit = makeNode('button', 'Save review', 'button button-secondary'); submit.type = 'submit';
      const message = makeNode('p', '', 'form-message'); form.append(decision, verified, verifiedCrop, notes, submit, message);
      form.addEventListener('submit', async event => {
        event.preventDefault(); submit.disabled = true;
        try { await api.reviewFeedback(item.id, { decision: decision.value, verified_condition: verified.value || null, verified_crop: verifiedCrop.value.trim() || null, review_notes: notes.value || null }); await renderAdminDashboard(); }
        catch (error) { message.textContent = error.message; submit.disabled = false; }
      });
      reviewPanel.append(form);
    }
    target.append(registry, metrics, reviewPanel, jobs, auditPanel, status);
  } catch (error) { target.replaceChildren(makeNode('p', `Admin data unavailable: ${error.message}`, 'form-message')); }
}

/** Parse "lon, lat" lines into a closed GeoJSON ring, or return an error message. */
function parseBoundary(text) {
  const pairs = text.split(/[\n;]/).map(line => line.trim()).filter(Boolean).map(line => line.split(/[ ,]+/).filter(Boolean).map(Number));
  if (pairs.some(pair => pair.length !== 2 || pair.some(number => !Number.isFinite(number)))) return { error: 'Enter one longitude, latitude pair on each boundary line.' };
  if (pairs.some(([lon, lat]) => lon < -180 || lon > 180 || lat < -90 || lat > 90)) return { error: 'Longitude must be between -180 and 180 and latitude between -90 and 90.' };
  const seen = new Set();
  const distinct = pairs.filter(([lon, lat]) => { const key = `${lon},${lat}`; if (seen.has(key)) return false; seen.add(key); return true; });
  if (distinct.length < 3) return { error: 'A field boundary needs at least three distinct points.' };
  return { boundary: { type: 'Polygon', coordinates: [[...distinct, [...distinct[0]]]] } };
}

function archiveButton(kind, item, profile) {
  const archived = Boolean(item.archived_at);
  const button = makeButton(archived ? `Restore ${kind}` : `Archive ${kind}`);
  button.addEventListener('click', async () => {
    if (!archived && !window.confirm(`Archive ${kind} "${item.name}"? Its history is kept and you can restore it from "Show archived".`)) return;
    button.disabled = true;
    try {
      if (kind === 'farm') await api.updateFarm(item.id, { archived: !archived });
      else await api.updateField(item.id, { archived: !archived });
      notify(archived ? `Restored ${kind} ${item.name}.` : `Archived ${kind} ${item.name}.`);
      await loadWorkspace(profile);
    } catch (error) { notify(error.message); button.disabled = false; }
  });
  return button;
}

function renderFarmManagement(records, profile, cropsResult) {
  const section = views.get('farms');
  section.replaceChildren();
  section.append(makeNode('h1', 'Farms and fields'), makeNode('p', 'Manage saved farm and field records. Changes are stored in your account.'));
  const toggleLabel = makeNode('label', '', 'archive-toggle');
  const toggle = document.createElement('input'); toggle.type = 'checkbox'; toggle.checked = showArchived;
  toggleLabel.append(toggle, ' Show archived farms and fields');
  toggle.addEventListener('change', async () => {
    showArchived = toggle.checked; toggle.disabled = true;
    try { await loadWorkspace(profile); } catch (error) { notify(error.message); toggle.disabled = false; }
  });
  section.append(toggleLabel);
  const form = makeNode('form', '', 'panel live-create-form');
  form.append(makeNode('h2', 'Create farm'));
  const inputs = [
    ['name', 'Farm name', 'text', true], ['state', 'State', 'text', true],
    ['district', 'District', 'text', true], ['village', 'Village', 'text', false],
  ];
  for (const [name, label, type, required] of inputs) {
    const wrapper = makeNode('label', label);
    const input = document.createElement('input');
    input.name = name; input.type = type; input.required = required; input.maxLength = 150;
    wrapper.append(input); form.append(wrapper);
  }
  const submit = makeNode('button', 'Save farm', 'button button-primary'); submit.type = 'submit'; form.append(submit);
  const message = makeNode('p', '', 'form-message'); form.append(message);
  form.addEventListener('submit', async event => {
    event.preventDefault(); submit.disabled = true;
    const values = Object.fromEntries(new FormData(form));
    if (!values.village) values.village = null;
    try {
      await api.createFarm({ ...values, owner_name: profile.name || profile.email || profile.phone || 'Account owner' });
      await loadWorkspace(profile);
    } catch (error) { message.textContent = error.message; }
    finally { submit.disabled = false; }
  });
  section.append(form);
  if (!records.length) { section.append(makeNode('p', showArchived ? 'No farms found, including archived farms.' : 'No farms yet. Create your first farm above.', 'product-empty-state')); return; }
  const crops = cropsResult.status === 'fulfilled' ? cropsResult.value : null;
  for (const record of records) {
    const farmArchived = Boolean(record.farm.archived_at);
    const card = makeNode('article', '', 'panel live-farm-card');
    const heading = makeNode('div', '', 'panel-heading');
    const farmDetails = makeNode('div');
    farmDetails.append(makeNode('h2', farmArchived ? `${record.farm.name} (archived)` : record.farm.name), makeNode('p', [record.farm.village, record.farm.district, record.farm.state].filter(Boolean).join(', ')));
    heading.append(farmDetails, archiveButton('farm', record.farm, profile)); card.append(heading);
    if (record.fieldsError) { card.append(makeNode('p', `Fields unavailable: ${record.fieldsError}`, 'form-message')); section.append(card); continue; }
    if (!farmArchived) {
      const addField = makeButton('Add field');
      const fieldForm = makeNode('form', '', 'live-create-form'); fieldForm.hidden = true;
      fieldForm.append(makeNode('h3', 'Add field'));
      const nameLabel = makeNode('label', 'Field name'); const nameInput = document.createElement('input'); nameInput.name = 'name'; nameInput.required = true; nameInput.maxLength = 150; nameLabel.append(nameInput);
      const areaLabel = makeNode('label', 'Area (hectares; used when no boundary is provided)'); const areaInput = document.createElement('input'); areaInput.name = 'area_hectares'; areaInput.type = 'number'; areaInput.min = '0.01'; areaInput.step = '0.01'; areaInput.required = true; areaLabel.append(areaInput);
      const soilLabel = makeNode('label', 'Soil type'); const soilInput = document.createElement('input'); soilInput.name = 'soil_type'; soilInput.maxLength = 150; soilLabel.append(soilInput);
      const boundaryLabel = makeNode('label', 'Field boundary coordinates (longitude, latitude per line)'); const boundaryInput = document.createElement('textarea'); boundaryInput.name = 'boundary_points'; boundaryInput.rows = 3; boundaryInput.placeholder = 'One "longitude, latitude" pair per line, at least three points'; boundaryLabel.append(boundaryInput);
      boundaryInput.addEventListener('input', () => { areaInput.required = !boundaryInput.value.trim(); });
      fieldForm.append(nameLabel, areaLabel, soilLabel, boundaryLabel);
      const saveField = makeNode('button', 'Save field', 'button button-primary'); saveField.type = 'submit'; fieldForm.append(saveField);
      const fieldMessage = makeNode('p', '', 'form-message'); fieldForm.append(fieldMessage);
      addField.addEventListener('click', () => { fieldForm.hidden = !fieldForm.hidden; });
      fieldForm.addEventListener('submit', async event => {
        event.preventDefault(); fieldMessage.textContent = '';
        const values = Object.fromEntries(new FormData(fieldForm));
        const coordinateText = values.boundary_points.trim(); delete values.boundary_points;
        values.name = values.name.trim();
        values.soil_type = values.soil_type?.trim() || null;
        if (coordinateText) {
          const parsed = parseBoundary(coordinateText);
          if (parsed.error) { fieldMessage.textContent = parsed.error; return; }
          values.boundary = parsed.boundary;
        }
        if (values.area_hectares) values.area_hectares = Number(values.area_hectares);
        else delete values.area_hectares;
        if (values.boundary) delete values.area_hectares;
        saveField.disabled = true;
        try {
          await api.createField({ ...values, farm_id: record.farm.id });
          await loadWorkspace(profile);
        } catch (error) { fieldMessage.textContent = error.message; }
        finally { saveField.disabled = false; }
      });
      card.append(addField, fieldForm);
    }
    if (!record.fields.length) card.append(makeNode('p', 'No fields yet.'));
    for (const field of record.fields) {
      const fieldArchived = Boolean(field.archived_at);
      const row = makeNode('div', '', 'farm-row');
      row.append(makeNode('b', fieldArchived ? `${field.name} (archived)` : field.name), makeNode('span', `${Number(field.area_hectares).toFixed(2)} ha${field.boundary ? ' (from boundary)' : ''}`), makeNode('span', field.cyclesError ? 'Crop cycles unavailable' : `${field.cropCycles.length} ${field.cropCycles.length === 1 ? 'crop cycle' : 'crop cycles'}`), archiveButton('field', field, profile));
      card.append(row);
      if (fieldArchived || farmArchived) continue;
      const serviceButton = makeButton('Show weather forecast');
      const servicePanel = makeNode('div', '', 'field-service-status panel'); servicePanel.hidden = true;
      serviceButton.addEventListener('click', async () => {
        if (!servicePanel.hidden) { servicePanel.hidden = true; serviceButton.textContent = 'Show weather forecast'; return; }
        servicePanel.hidden = false; serviceButton.textContent = 'Hide weather forecast';
        const satelliteLine = makeNode('p', 'Checking satellite service…', 'form-message');
        servicePanel.replaceChildren(fieldWeatherSlot(record.farm, field), satelliteLine);
        try {
          const satellite = await api.getFieldSatellite(field.id);
          satelliteLine.textContent = satellite.status === 'not_configured' ? 'Satellite imagery: not connected yet (no satellite provider is configured).' : (satellite.message || `Satellite status: ${satellite.status}`);
        } catch (error) { satelliteLine.textContent = `Satellite unavailable: ${error.message}`; }
      });
      card.append(serviceButton, servicePanel);
      if (field.cyclesError) card.append(makeNode('p', `Crop cycles unavailable: ${field.cyclesError}`, 'form-message'));
      const cycleForm = makeNode('form', '', 'live-create-form');
      cycleForm.append(makeNode('h4', `Add crop cycle · ${field.name}`));
      if (!crops) {
        cycleForm.append(makeNode('p', `Crop catalog unavailable: ${errorText(cropsResult)}`, 'form-message'));
        card.append(cycleForm);
      } else if (!crops.length) {
        cycleForm.append(makeNode('p', 'Crop catalog is empty — run database migrations', 'form-message'));
        card.append(cycleForm);
      } else {
        // Crop record form with seed, irrigation, cost and harvest fields (frontend/farm/crop-form.js).
        card.append(createCropCycleForm({ field, crops, onCreated: () => loadWorkspace(profile) }));
      }
      for (const cycle of field.cropCycles) {
        const cycleRow = makeNode('div', '', 'farm-row');
        cycleRow.append(makeNode('span', `${cycle.crop_name} · ${cycle.growth_stage.replaceAll('_', ' ')} · ${cycle.status}`), cropCycleLink(field, cycle));
        card.append(cycleRow);
      }
    }
    section.append(card);
  }
}

const analysisFarmSelect = document.querySelector('#analysisFarm');
const analysisFieldSelect = document.querySelector('#analysisField');
function analysisCycleSelect() {
  let select = document.querySelector('#analysisCropCycle');
  if (select) return select;
  const label = makeNode('label', 'Crop cycle');
  select = document.createElement('select'); select.id = 'analysisCropCycle';
  label.append(select);
  document.querySelector('.form-grid')?.append(label);
  select.addEventListener('change', () => {
    const fieldId = select.selectedOptions[0]?.dataset.fieldId;
    if (fieldId) { analysisFieldSelect.value = fieldId; analysisFieldSelect.dispatchEvent(new Event('change')); }
  });
  return select;
}
analysisFieldSelect?.addEventListener('change', () => {
  const farmId = analysisFieldSelect.selectedOptions[0]?.dataset.farmId;
  if (farmId) analysisFarmSelect.value = farmId;
});
analysisFarmSelect?.addEventListener('change', () => {
  const selectedFarm = analysisFieldSelect.selectedOptions[0]?.dataset.farmId;
  if (analysisFarmSelect.value && selectedFarm && selectedFarm !== analysisFarmSelect.value) analysisFieldSelect.value = '';
});

function renderAnalysisContext(records, unavailableMessage) {
  const note = document.querySelector('#analysisContextNote');
  const cycleSelect = analysisCycleSelect();
  if (!records) {
    analysisFarmSelect.replaceChildren(new Option('Farms unavailable', ''));
    analysisFieldSelect.replaceChildren(new Option('Fields unavailable', ''));
    cycleSelect.replaceChildren(new Option('Crop cycles unavailable', ''));
    if (note) { note.textContent = unavailableMessage || 'Farm records are unavailable right now.'; note.hidden = false; }
    return;
  }
  analysisFarmSelect.replaceChildren(new Option(records.length ? 'Select farm' : 'No farms yet', ''));
  const fieldCount = records.reduce((sum, record) => sum + record.fields.length, 0);
  analysisFieldSelect.replaceChildren(new Option(fieldCount ? 'Select field' : 'No fields yet', ''));
  const cycles = [];
  for (const record of records) {
    analysisFarmSelect.add(new Option(record.farm.name, record.farm.id));
    for (const field of record.fields) {
      const option = new Option(`${field.name} · ${record.farm.name}`, field.id);
      option.dataset.farmId = record.farm.id;
      analysisFieldSelect.add(option);
      for (const cycle of field.cropCycles) cycles.push({ ...cycle, field });
    }
  }
  cycleSelect.replaceChildren(new Option(cycles.length ? 'Select crop cycle' : 'No crop cycles yet', ''));
  for (const cycle of cycles) {
    const option = new Option(`${cycle.crop_name} · ${cycle.field.name}`, cycle.id);
    option.dataset.fieldId = cycle.field.id; cycleSelect.add(option);
  }
  if (note) {
    note.hidden = Boolean(fieldCount);
    note.textContent = fieldCount ? '' : records.length ? 'No fields yet. Add a field in Farms & fields before analysing an image.' : 'No farms yet. Create a farm and a field in Farms & fields before analysing an image.';
  }
}

async function loadWorkspace(profile) {
  const [cropsResult, analysesResult, memoryResult, actionsResult, outcomesResult, recommendationsResult, feedbackResult, farmsResult] = await Promise.allSettled([
    api.getCrops(), api.getAnalyses(), api.getFarmMemory(), api.getActions(), api.getOutcomes(), api.getRecommendations(), api.getFeedback(), api.getFarms({ includeArchived: showArchived }),
  ]);
  if (farmsResult.status !== 'fulfilled') throw farmsResult.reason;
  const allRecords = await Promise.all(farmsResult.value.map(async farm => {
    try {
      const fields = await api.getFields(farm.id, { includeArchived: showArchived });
      const withCycles = await Promise.all(fields.map(async field => {
        try { return { ...field, cropCycles: await api.getCropCycles(field.id) }; }
        catch (error) { return { ...field, cropCycles: [], cyclesError: error.message }; }
      }));
      return { farm, fields: withCycles };
    } catch (error) { return { farm, fields: [], fieldsError: error.message }; }
  }));
  // Archived farms/fields only appear in farm management; every other view uses active records.
  const records = allRecords.filter(record => !record.farm.archived_at).map(record => ({ ...record, fields: record.fields.filter(field => !field.archived_at) }));
  const activeFields = records.flatMap(record => record.fields);
  setFarmRecords(records);
  const riskResults = await Promise.allSettled(activeFields.map(field => api.getFieldRisk(field.id)));
  const risks = new Map(activeFields.map((field, index) => [field.id, riskResults[index].status === 'fulfilled' ? { value: riskResults[index].value } : { error: errorText(riskResults[index]) }]));
  document.querySelector('#farmSelectName').textContent = records.length ? `${records.length} ${records.length === 1 ? 'farm' : 'farms'}` : 'No farms yet';
  safeRender('overview', 'Farm overview', () => renderWorkspaceOverview(records, analysesResult));
  safeRender('farms', 'Farms and fields', () => renderFarmManagement(allRecords, profile, cropsResult));
  try { renderAnalysisContext(records); } catch (error) { notify(`Analysis form unavailable: ${error.message}`); }
  safeRender('health', 'Crop health', () => renderAnalysisHistory(analysesResult, feedbackResult));
  safeRender('recommendations', 'Recommendations', () => renderRiskAndRecommendations(records, recommendationsResult, risks));
  safeRender('memory', 'Farm memory', () => renderFarmMemory(memoryResult, actionsResult, outcomesResult, records, profile));
  safeRender('reports', 'Farm reports', () => renderReports(records, analysesResult));
  renderPageState('guide', 'Getting started', 'Create a farm and its fields, add a crop cycle, then submit an image for the deployed models. Weather and satellite services report unavailable until configured.', 'Manage farms', 'farms');
}

const imageInput = document.querySelector('#imageInput');
const dropZone = document.querySelector('#dropZone');
const preview = document.querySelector('#imagePreview');
const analysisResult = document.querySelector('#analysisResult');
const analyzeButton = document.querySelector('#analyzeButton');
let selectedFile = null;
let previewUrl = null;

function clearSelectedImage() {
  selectedFile = null;
  if (imageInput) imageInput.value = '';
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = null;
  preview?.removeAttribute('src');
  if (preview) preview.hidden = true;
}

// Phone cameras often produce 4-12 MB photos, but a hosted deployment (Vercel) rejects request bodies over
// 4.5 MB before they reach the API. The models only look at a 224-256 px version of the image, so the browser
// resizes large photos (longest side at most 2048 px, JPEG) to stay well under that limit before uploading.
const MAX_SOURCE_IMAGE_BYTES = 30 * 1024 * 1024;
const UPLOAD_TARGET_BYTES = Math.floor(3.5 * 1024 * 1024);
const UPLOAD_STEPS = [[2048, 0.9], [1600, 0.85], [1280, 0.8], [1024, 0.75]];

async function decodeImage(file) {
  if (typeof createImageBitmap === 'function') {
    try { return await createImageBitmap(file, { imageOrientation: 'from-image' }); } catch { /* fall back to <img> */ }
  }
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    img.decoding = 'async';
    img.src = url;
    await img.decode();
    return img;
  } finally {
    URL.revokeObjectURL(url);
  }
}

async function prepareImageForUpload(file) {
  let image;
  try { image = await decodeImage(file); } catch { return file; }
  const width = image.width || image.naturalWidth;
  const height = image.height || image.naturalHeight;
  const longEdge = Math.max(width, height);
  try {
    if (!longEdge) return file;
    if (file.size <= UPLOAD_TARGET_BYTES && longEdge <= 2048) return file;
    for (const [edge, quality] of UPLOAD_STEPS) {
      const scale = Math.min(1, edge / longEdge);
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(width * scale));
      canvas.height = Math.max(1, Math.round(height * scale));
      const context = canvas.getContext('2d');
      context.fillStyle = '#ffffff'; // transparent PNG areas become white, not black, in the JPEG
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', quality));
      if (blob && blob.size <= UPLOAD_TARGET_BYTES) {
        const name = `${String(file.name || 'crop-photo').replace(/\.[^.]+$/, '')}.jpg`;
        return new File([blob], name, { type: 'image/jpeg', lastModified: file.lastModified || Date.now() });
      }
    }
    return file;
  } finally {
    image.close?.();
  }
}

function selectImage(file) {
  if (!file) return;
  let problem = null;
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) problem = 'Choose a JPG, PNG or WEBP image.';
  else if (file.size > MAX_SOURCE_IMAGE_BYTES) problem = 'The image must be smaller than 30 MB.';
  if (problem) { clearSelectedImage(); notify(problem); return; }
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  selectedFile = file;
  previewUrl = URL.createObjectURL(file);
  preview.src = previewUrl;
  preview.hidden = false;
  if (analysisResult) analysisResult.hidden = true;
}

imageInput?.addEventListener('change', () => selectImage(imageInput.files?.[0]));
const cameraInput = document.querySelector('#cameraInput');
cameraInput?.addEventListener('change', () => selectImage(cameraInput.files?.[0]));
document.querySelector('#cameraButton')?.addEventListener('click', event => { event.preventDefault(); event.stopPropagation(); cameraInput?.click(); });
if (dropZone) {
  for (const name of ['dragenter', 'dragover']) dropZone.addEventListener(name, event => { event.preventDefault(); dropZone.classList.add('dragging'); });
  for (const name of ['dragleave', 'drop']) dropZone.addEventListener(name, event => { event.preventDefault(); dropZone.classList.remove('dragging'); });
  dropZone.addEventListener('drop', event => selectImage(event.dataTransfer.files?.[0]));
}

function setResultState(title, message) {
  analysisResult.replaceChildren(makeNode('div', title, 'result-title'), makeNode('p', message, 'result-message'));
}

function setAnalyzeButtonIdle() {
  analyzeButton.disabled = false;
  analyzeButton.replaceChildren('Review observation ', makeNode('span', '→'));
}

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const MAX_POLL_RETRIES = 5;

function isTransient(error) {
  return !error.status || error.status >= 500 || error.status === 429 || error.status === 408;
}

// Optional Crop Validator output; null means the check was not run.
function cropCheckText(check) {
  if (!check) return null;
  if (check.model_version === 'V4') {
    // v4 crop identification: name the crop only when the model is confident enough.
    const best = `${check.predicted_crop} (${percent(check.confidence)})`;
    const others = (check.top_crops || []).slice(1).map(item => `${item.crop} ${percent(item.confidence)}`).join(', ');
    let text = check.identified ? `Crop identified: ${best}.` : `Crop not identified with confidence. Best guess: ${best}${others ? `; also possible: ${others}` : ''}.`;
    if (check.matches === false) text += ` Your crop record says ${check.expected_crop}: please check that the right field or crop was selected.`;
    else if (check.matches === true) text += ` Matches your crop record (${check.expected_crop}).`;
    return text;
  }
  const seen = `Photo looks like ${check.predicted_crop} (${percent(check.confidence)} raw confidence)`;
  if (check.matches === false) return `Crop check: ${seen}, but the crop cycle is ${check.expected_crop}. Please confirm the right field or crop was selected.`;
  if (check.matches === true) return `Crop check: ${seen}, consistent with ${check.expected_crop}.`;
  return check.expected_crop ? `Crop check: not confident enough to compare with ${check.expected_crop}.` : `Crop check: ${seen}; no crop cycle was selected to compare with.`;
}

function renderAnalysisPayload(payload) {
  const completed = String(payload.status || '').toLowerCase() === 'completed';
  const nodes = [makeNode('div', completed ? 'Analysis complete' : `Analysis ${payload.status || 'status unknown'}`, 'result-title')];
  if (previewUrl) {
    const submittedImage = document.createElement('img'); submittedImage.src = previewUrl; submittedImage.alt = 'Image submitted for this AI analysis'; submittedImage.className = 'analysis-result-image';
    nodes.push(submittedImage);
  }
  const gate = makeNode('p', '', 'result-message');
  gate.append(makeNode('b', 'Health Gate: '), `${payload.health_status || 'unknown'} (${percent(payload.health_confidence)} raw confidence)`);
  nodes.push(gate);
  if (payload.health_status === 'uncertain') nodes.push(makeNode('p', 'The Health Gate was not confident whether this crop looks healthy or unhealthy.'));
  const condition = makeNode('p');
  condition.append(makeNode('b', 'Condition: '));
  if (payload.abstained) condition.append('The model abstained: confidence was below the configured threshold, so no condition is reported.');
  else if (payload.condition) condition.append(`${payload.condition} · ${percent(payload.confidence)} raw model confidence`);
  else if (!payload.condition_classifier_used) condition.append(payload.health_status === 'healthy' ? 'No condition classification run; image passed the Health Gate.' : 'The condition model was not run for this image.');
  else condition.append('No condition was returned.');
  nodes.push(condition);
  const predictions = payload.top_predictions || [];
  if (predictions.length) {
    const list = makeNode('ol', '', 'prediction-list');
    predictions.forEach(item => { const row = makeNode('li'); row.append(makeNode('span', item.condition), makeNode('b', percent(item.confidence))); list.append(row); });
    nodes.push(makeNode('h4', 'Top model scores (uncalibrated, not a diagnosis)'), list);
  }
  const cropText = cropCheckText(payload.crop_check);
  if (cropText) nodes.push(makeNode('p', cropText, payload.crop_check.matches === false ? 'form-message' : ''));
  const model = payload.model || {};
  const latency = payload.inference_ms != null ? `${Number(payload.inference_ms).toFixed(1)} ms` : 'latency not recorded';
  const footer = makeNode('div', '', 'result-file');
  footer.append(`${model.name || payload.model_name || 'Model unavailable'} · ${model.version || payload.model_version || 'unknown'} · ${model.device || payload.device || 'unknown'} · ${latency}`, document.createElement('br'),
    `AI observation only, not a confirmed diagnosis. Confidence is uncalibrated and requires agronomic review. Analysis ID: ${payload.analysis_id || 'unknown'}`);
  nodes.push(footer);
  // Farmers see a plain-language card first; the technical model output moves under "Details for experts".
  const headCount = previewUrl ? 2 : 1;
  const farmerCard = completed ? farmerResultCard(payload, nodes.slice(headCount)) : null;
  if (farmerCard) {
    analysisResult.replaceChildren(...nodes.slice(0, headCount), farmerCard);
  } else {
    analysisResult.replaceChildren(...nodes);
    if (completed && payload.analysis_id && !payload.abstained && payload.condition) { const treatment = makeNode('a', 'See treatment options', 'button button-primary'); treatment.href = `#treatment/${encodeURIComponent(payload.analysis_id)}`; analysisResult.append(treatment); }
  }
  if (completed && payload.analysis_id) renderFeedbackForm(analysisResult, payload.analysis_id);
}

async function refreshAfterAnalysis() {
  try { await loadWorkspace(await api.getProfile()); } catch (error) { notify(`Saved result; refresh failed: ${error.message}`); }
}

analyzeButton?.addEventListener('click', async () => {
  if (!selectedFile) return imageInput.click();
  analysisResult.hidden = false;
  analyzeButton.disabled = true;
  analyzeButton.textContent = 'Uploading image…';
  setResultState('Uploading image', 'Sending the selected image to the AgriGuardian API…');
  let payload;
  try {
    analyzeButton.textContent = 'Preparing image…';
    const uploadFile = await prepareImageForUpload(selectedFile);
    if (uploadFile.size > UPLOAD_TARGET_BYTES + 512 * 1024) {
      throw new Error(`This image is ${(uploadFile.size / (1024 * 1024)).toFixed(1)} MB and could not be made smaller in this browser. Please use a smaller photo (under 4 MB).`);
    }
    analyzeButton.textContent = 'Uploading image…';
    payload = await api.analyze({
      file: uploadFile,
      fieldId: analysisFieldSelect.value || undefined,
      cropCycleId: document.querySelector('#analysisCropCycle')?.value || undefined,
      previousAnalysisId: selectedFollowupAnalysis || undefined,
      notes: document.querySelector('.notes-label textarea').value.trim(),
    });
    // The upload succeeded: clear the notes so they are not reused for the next photo.
    const notesBox = document.querySelector('.notes-label textarea');
    if (notesBox) notesBox.value = '';
  } catch (error) {
    setResultState('Upload failed', `${error.message} Check your internet connection and try again.`);
    setAnalyzeButtonIdle();
    return;
  }
  try {
    analyzeButton.textContent = 'Analyzing image…';
    const deadline = Date.now() + 120000;
    let jobStatus = payload.status;
    let failures = 0;
    let gaveUp = false;
    let lastError = null;
    while (jobStatus === 'QUEUED' || jobStatus === 'RUNNING') {
      setResultState(jobStatus === 'QUEUED' ? 'Analysis queued' : 'Analyzing image',
        jobStatus === 'QUEUED' ? 'Your image is safely stored. Waiting for an inference worker…' : 'The Health Gate and condition model are processing this image…');
      if (Date.now() >= deadline) { gaveUp = true; break; }
      await sleep(failures ? Math.min(700 * 2 ** failures, 8000) : 700);
      let job;
      try { job = await api.getJob(payload.job_id); failures = 0; }
      catch (error) {
        if (!isTransient(error)) throw error;
        failures += 1; lastError = error;
        if (failures > MAX_POLL_RETRIES) { gaveUp = true; break; }
        continue;
      }
      jobStatus = job.status;
      if (jobStatus === 'FAILED') {
        setResultState('Analysis failed', `${job.error || 'The inference job failed on the server.'} No result was saved for this image.`);
        await refreshAfterAnalysis();
        return;
      }
      if (jobStatus === 'COMPLETED') payload = job.result;
    }
    if (gaveUp) {
      setResultState('Analysis may still be running', `Analysis job ${shortId(payload.job_id)} may still be running on the server${lastError ? ` (last status check failed: ${lastError.message})` : ''}. Check Crop health history for its result.`);
      const open = makeButton('Open analysis history'); open.dataset.go = 'health';
      analysisResult.append(open);
      await refreshAfterAnalysis();
      return;
    }
    renderAnalysisPayload(payload);
    setFollowup(null);
    await refreshAfterAnalysis();
  } catch (error) {
    setResultState('Could not check the analysis', `${error.message} The job may still be running on the server; check Crop health history for its status.`);
  } finally {
    setAnalyzeButtonIdle();
  }
});

const CROP_NAMES = ['Rice', 'Wheat', 'Maize', 'Sorghum', 'Pearl millet', 'Barley', 'Cotton', 'Sugarcane', 'Chickpea', 'Pigeon pea',
  'Green gram', 'Black gram', 'Cowpea', 'Lentil', 'Pea', 'Soybean', 'Groundnut', 'Mustard', 'Sesame', 'Sunflower', 'Tomato', 'Potato',
  'Brinjal', 'Chilli', 'Okra', 'Onion', 'Garlic', 'Bitter gourd', 'Bottle gourd', 'Pumpkin', 'Cucumber', 'Ridge gourd', 'Spinach',
  'Radish', 'Carrot', 'Coriander', 'Fenugreek', 'Banana', 'Mango', 'Papaya', 'Guava', 'Pomegranate', 'Citrus', 'Grape', 'Coconut',
  'Cashew', 'Tea', 'Coffee', 'Turmeric', 'Ginger', 'Black pepper', 'Cassava', 'Sweet potato', 'Jackfruit', 'Pineapple', 'Colocasia'];

function cropInput(name, placeholder) {
  const input = document.createElement('input'); input.name = name; input.maxLength = 100; input.placeholder = placeholder;
  let list = document.getElementById('cropNameList');
  if (!list) {
    list = document.createElement('datalist'); list.id = 'cropNameList';
    for (const crop of CROP_NAMES) list.append(new Option(crop, crop));
    document.body.append(list);
  }
  input.setAttribute('list', 'cropNameList');
  return input;
}

function renderFeedbackForm(container, analysisId) {
  const form = makeNode('form', '', 'analysis-feedback live-create-form');
  form.append(makeNode('h3', 'Was this useful?'));
  const verdictLabel = makeNode('label', 'Your assessment');
  const verdict = document.createElement('select'); verdict.name = 'verdict'; verdict.required = true;
  verdict.add(new Option('Choose an answer', ''));
  for (const [label, value] of [['Correct', 'CORRECT'], ['Incorrect', 'INCORRECT'], ['Not sure', 'NOT_SURE']]) verdict.add(new Option(label, value));
  verdictLabel.append(verdict); form.append(verdictLabel);
  const expectedLabel = makeNode('label', 'Expected condition');
  const expected = document.createElement('input'); expected.name = 'expected_condition'; expected.maxLength = 150; expected.required = false;
  expectedLabel.append(expected); expectedLabel.hidden = true; form.append(expectedLabel);
  const cropLabel = makeNode('label', 'Which crop is in the photo? (optional)');
  const crop = cropInput('expected_crop', 'For example Rice, Tomato, Chilli');
  cropLabel.append(crop); form.append(cropLabel);
  const consentLabel = makeNode('label', '', 'checkbox-label');
  const consent = document.createElement('input'); consent.type = 'checkbox'; consent.name = 'training_consent';
  consentLabel.append(consent, ' I agree that this photo and my answer may be used, after expert review, to train and improve the AgriGuardian AI.');
  form.append(consentLabel);
  const notesLabel = makeNode('label', 'Notes (optional)');
  const notes = document.createElement('textarea'); notes.name = 'notes'; notes.maxLength = 5000; notes.rows = 2;
  notesLabel.append(notes); form.append(notesLabel);
  const submit = makeNode('button', 'Submit feedback', 'button button-secondary'); submit.type = 'submit'; form.append(submit);
  const message = makeNode('p', '', 'form-message'); form.append(message);
  verdict.addEventListener('change', () => { expectedLabel.hidden = verdict.value !== 'INCORRECT'; });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (verdict.value === 'INCORRECT' && !expected.value.trim() && !crop.value.trim()) { message.textContent = 'Tell us the right condition or the right crop.'; return; }
    submit.disabled = true;
    try {
      await api.submitFeedback({ analysis_id: analysisId, verdict: verdict.value, expected_condition: expected.value.trim() || null, expected_crop: crop.value.trim() || null, training_consent: consent.checked, notes: notes.value.trim() || null });
      form.replaceChildren(makeNode('h3', 'Thank you for your feedback'), makeNode('p', consent.checked ? 'Your answer is saved for expert review. Reviewed answers are used to retrain the AI, so it gets better over time.' : 'Your answer is saved for expert review. Your photo will not be used for training.'));
    } catch (error) {
      if (error.status === 409) form.replaceChildren(makeNode('h3', 'Feedback already submitted'), makeNode('p', `Feedback was not accepted for this analysis: ${error.message}`));
      else { message.textContent = error.message; submit.disabled = false; }
    }
  });
  container.append(form);
}

on('#farmPicker', 'click', async () => {
  try {
    const farms = await api.getFarms();
    notify(farms.length ? `${farms.length} farms connected` : 'No farms yet. Add one from Farms & fields.');
  } catch (error) { notify(error.message); }
});
on('.profile', 'click', openProfileEditor);

function initials(profile) { return (profile.name || profile.email || profile.phone || 'A').slice(0, 2).toUpperCase(); }

async function openProfileEditor() {
  if (!api.getSession()?.access_token) { navigate('login'); return; }
  try {
    const profile = await api.getProfile();
    const dialog = document.createElement('dialog');
    dialog.className = 'profile-dialog';
    const form = makeNode('form', '', 'live-create-form');
    form.method = 'dialog';
    form.append(makeNode('h2', 'Your profile'));
    const nameLabel = makeNode('label', 'Name');
    const name = document.createElement('input'); name.name = 'name'; name.maxLength = 150; name.value = profile.name || ''; nameLabel.append(name);
    const locationLabel = makeNode('label', 'Location');
    const locationField = document.createElement('input'); locationField.name = 'location'; locationField.maxLength = 255; locationField.value = profile.location || ''; locationLabel.append(locationField);
    const languageLabel = makeNode('label', 'Language');
    const language = document.createElement('select'); language.name = 'language';
    for (const option of languages) language.add(new Option(`${option.native} · ${option.english}`, option.code));
    language.value = profile.language || 'en'; languageLabel.append(language);
    form.append(nameLabel, locationLabel, languageLabel, makeNode('p', profile.email || profile.phone || '', 'profile-identity'), weatherSettingsSlot());
    const actions = makeNode('div', '', 'dialog-actions');
    const close = makeButton('Cancel'); close.addEventListener('click', () => dialog.close());
    const save = makeNode('button', 'Save profile', 'button button-primary'); save.type = 'submit';
    actions.append(close, save); form.append(actions);
    form.addEventListener('submit', async event => {
      event.preventDefault(); save.disabled = true;
      try {
        const updated = await api.updateProfile({ name: name.value || null, location: locationField.value || null, language: language.value });
        applyLanguage(updated.language);
        document.querySelector('.profile b').textContent = updated.name || updated.email || updated.phone || 'Account';
        document.querySelector('.profile-avatar').textContent = initials(updated);
        dialog.close();
      } catch (error) { form.append(makeNode('p', error.message, 'form-message')); }
      finally { save.disabled = false; }
    });
    dialog.append(form); document.body.append(dialog); dialog.showModal();
    dialog.addEventListener('close', () => dialog.remove(), { once: true });
  } catch (error) { notify(`Profile unavailable: ${error.message}`); }
}

async function refreshNotificationDot() {
  const dot = document.querySelector('#notificationDot');
  if (!dot) return;
  try {
    const notifications = await api.getNotifications();
    dot.hidden = !notifications.some(item => !item.read_at);
  } catch { dot.hidden = true; }
}

async function openNotifications() {
  if (!api.getSession()?.access_token) { navigate('login'); return; }
  try {
    const notifications = await api.getNotifications();
    const dialog = document.createElement('dialog'); dialog.className = 'profile-dialog';
    const panel = makeNode('section', '', 'live-create-form');
    panel.append(makeNode('h2', 'Notifications'));
    const close = makeButton('Close'); close.addEventListener('click', () => dialog.close()); panel.append(close);
    if (!notifications.length) panel.append(makeNode('p', 'No notifications yet.'));
    for (const item of notifications) {
      const row = makeNode('article', '', 'notification-row');
      row.append(makeNode('b', item.title), makeNode('p', item.message), makeNode('small', new Date(item.created_at).toLocaleString()));
      decorateNotification(row, item);
      decorateWorkflowNotification(row, item);
      if (!item.read_at) {
        const mark = makeButton('Mark as read');
        mark.addEventListener('click', async () => { try { await api.markNotificationRead(item.id); row.remove(); refreshNotificationDot(); } catch (error) { notify(error.message); } });
        row.append(mark);
      }
      panel.append(row);
    }
    dialog.append(panel); document.body.append(dialog); dialog.showModal(); dialog.addEventListener('close', () => dialog.remove(), { once: true });
  } catch (error) { notify(`Notifications unavailable: ${error.message}`); }
}

function setStatusDot(dot, state) {
  if (dot) dot.style.background = state === 'ready' ? '#5a8b57' : state === 'checking' ? '#d1a346' : '#c97e62';
}

/** Drive every connection indicator from the actual readiness result. */
async function checkReadiness() {
  const text = document.querySelector('#modelStatusText');
  const pill = document.querySelector('#connectionStatus');
  const pillText = document.querySelector('#connectionStatusText');
  const set = (state, label, detail) => {
    if (text) text.textContent = detail;
    if (pill) { pill.hidden = false; pill.dataset.state = state; pill.title = detail; }
    if (pillText) pillText.textContent = label;
    setStatusDot(pill?.querySelector('i'), state);
    setStatusDot(document.querySelector('.model-status .offline-dot'), state);
  };
  set('checking', 'Checking service', 'Checking API, database, and model readiness…');
  try {
    const readiness = await api.readiness();
    const ready = readiness.status === 'ready';
    set(ready ? 'ready' : 'degraded', ready ? 'Service ready' : 'Service not ready', summarizeReadiness(readiness));
  } catch (error) {
    set('degraded', 'Service not ready', readinessErrorSummary(error));
  }
}

function setAuthenticatedChrome(profile) {
  const signIn = document.querySelector('.auth-signin');
  signIn.textContent = 'Sign out';
  signIn.removeAttribute('data-go');
  signIn.removeAttribute('data-i18n');
  signIn.dataset.authenticated = 'true';
  document.querySelector('.profile b').textContent = profile.name || profile.email || profile.phone || 'Account';
  document.querySelector('.profile small').textContent = profile.role || 'Signed in';
  document.querySelector('.profile-avatar').textContent = initials(profile);
  document.querySelector('.workspace-copy b').textContent = profile.name || profile.email || 'My workspace';
  document.querySelector('.workspace-copy small').textContent = 'Personal workspace';
  const disclaimer = document.querySelector('.upload-disclaimer');
  if (disclaimer) disclaimer.textContent = 'This image is sent to the Health Gate and, when needed, the condition classifier. Confidence is uncalibrated; this AI observation is not a diagnosis or treatment recommendation.';
}

async function initialize({ freshSignIn = false } = {}) {
  if (!api.getSession()?.access_token) { navigate('login'); return; }
  // Audit the session start once per sign-in; failures never block the UI.
  if (freshSignIn) api.recordSessionStart().catch(() => {});
  for (const view of recordViews) renderPageState(view, 'Loading your records', 'Loading saved information from your account…');
  let profile;
  try {
    profile = await api.getProfile();
  } catch (error) {
    if (!api.getSession()?.access_token) {
      // A rejected session triggers the signed-out event, which reloads to the login view.
      navigate('login'); showAuthMessage('Your session expired. Please sign in again.', true);
      return;
    }
    for (const view of recordViews) {
      renderPageState(view, 'Could not load your records', error.message, view === 'overview' ? 'Try again' : undefined, view === 'overview' ? 'overview' : undefined);
    }
    renderAnalysisContext(null, `Farm records are unavailable: ${error.message}`);
    document.querySelector('#farmSelectName').textContent = 'Unavailable';
    notify(`Workspace unavailable: ${error.message}`);
    checkReadiness();
    return;
  }
  setAuthenticatedChrome(profile);
  currentRole = profile.role;
  document.querySelector('#adminNav').hidden = currentRole !== 'admin';
  setupDrone({ api, profile, notify, signedOutEvent: SIGNED_OUT_EVENT }).catch(error => notify(`Drone spraying screens unavailable: ${error.message}`));
  try { setupFarm({ api, profile, notify }); } catch (error) { notify(`Weather and crop planning screens unavailable: ${error.message}`); }
  try { setupWorkflows({ api, profile, notify, startFollowup: startFollowupFromWorkflow }); } catch (error) { notify(`Workflow screens unavailable: ${error.message}`); }
  const currentView = document.querySelector('.page.active-page')?.dataset.view;
  if (currentView === 'landing' || currentView === 'login') navigate('overview');
  if (requestedAdmin && currentRole === 'admin') { requestedAdmin = false; navigate('admin'); }
  checkReadiness();
  refreshNotificationDot();
  try { await loadWorkspace(profile); }
  catch (error) {
    if (!api.getSession()?.access_token) return;
    for (const view of recordViews) {
      renderPageState(view, 'Could not load your farms', error.message, view === 'overview' ? 'Try again' : undefined, view === 'overview' ? 'overview' : undefined);
    }
    renderAnalysisContext(null, `Farm records are unavailable: ${error.message}`);
    document.querySelector('#farmSelectName').textContent = 'Unavailable';
    notify(`Workspace unavailable: ${error.message}`);
  }
  if (currentRole === 'admin') await renderAdminDashboard();
}

async function boot() {
  // Consume the OAuth callback (?code= or #access_token=) BEFORE the first navigate(),
  // because navigate() rewrites the hash and would destroy the token fragment.
  let freshSignIn = false;
  const fragment = new URLSearchParams(location.hash.slice(1));
  if (fragment.has('error_description')) {
    navigate('login'); showAuthMessage(fragment.get('error_description'), true);
    return;
  }
  try { freshSignIn = await api.consumeOAuthCallback(); }
  catch (error) { navigate('login'); showAuthMessage(error.message, true); return; }
  let notice = null;
  try { notice = sessionStorage.getItem(AUTH_NOTICE_KEY); sessionStorage.removeItem(AUTH_NOTICE_KEY); } catch { /* ignore */ }
  const requested = location.hash.slice(1);
  if (!api.getSession()?.access_token) {
    navigate(notice ? 'login' : requested || 'landing');
    if (notice) showAuthMessage(notice, true);
    return;
  }
  requestedAdmin = requested === 'admin';
  const requestedView = requested.split('/')[0];
  navigate(views.has(requestedView) && !publicViews.has(requestedView) ? requested : 'overview');
  await initialize({ freshSignIn });
}
boot();
