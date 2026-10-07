import { ApiClient, demoMode } from './api.js?v=live2';
import { languages, translations } from './i18n.js';

const api = new ApiClient();
const views = new Map([...document.querySelectorAll('[data-view]')].map(el => [el.dataset.view, el]));
const navItems = [...document.querySelectorAll('[data-page]')];
const crumb = document.querySelector('#crumb');
const toast = document.querySelector('#toast');
let toastTimer;
const routeLabels = { overview:'navOverview', farms:'navFarms', health:'navHealth', analysis:'navAnalysis', recommendations:'navRecommendations', memory:'navMemory', reports:'navReports' };

function notify(message) {
  toast.textContent = message;
  toast.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove('show'), 2600);
}

function navigate(view) {
  const target = views.has(view) ? view : 'landing';
  for (const [name, node] of views) node.classList.toggle('active-page', name === target);
  navItems.forEach(item => item.classList.toggle('active', item.dataset.page === target));
  document.body.classList.toggle('auth-view', target === 'landing' || target === 'login');
  if (target === 'landing') document.querySelector('.landing-page .landing-links').prepend(languageControl);
  else if (target === 'login') document.querySelector('.login-page .landing-top').insertBefore(languageControl, document.querySelector('.login-page .back-home'));
  else document.querySelector('.top-actions').insertBefore(languageControl, document.querySelector('.auth-signin'));
  const routeLabel = routeLabels[target];
  crumb.textContent = routeLabel ? translations[languageSelect.value]?.[routeLabel] || target : target === 'guide' ? 'Field guide' : target;
  history.replaceState(null, '', `${location.pathname}${location.search}#${target}`);
  document.querySelector('#sidebar').classList.remove('open');
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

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
  navigate(current);
});
applyLanguage(savedLanguage);
navigate(location.hash.slice(1) || 'landing');

document.querySelector('#loginForm').addEventListener('submit', event => {
  event.preventDefault();
  const message = document.querySelector('#loginMessage');
  message.textContent = translations[languageSelect.value].loginNotReady;
  message.hidden = false;
});
document.querySelector('#demoLogin').addEventListener('click', () => {
  document.querySelector('#loginForm').reset();
  document.querySelector('#loginMessage').hidden = true;
  navigate('overview');
});

document.querySelector('#menuToggle').addEventListener('click', () => document.querySelector('#sidebar').classList.toggle('open'));
document.querySelector('.notice-close').addEventListener('click', () => document.querySelector('.notice-bar').remove());

const imageInput = document.querySelector('#imageInput');
const dropZone = document.querySelector('#dropZone');
const preview = document.querySelector('#imagePreview');
let selectedFile = null;

function selectImage(file) {
  if (!file) return;
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) return notify('Choose a JPG, PNG or WEBP image.');
  if (file.size > 10 * 1024 * 1024) return notify('The image must be smaller than 10 MB.');
  selectedFile = file;
  preview.src = URL.createObjectURL(file);
  preview.hidden = false;
  document.querySelector('#analysisResult').hidden = true;
}

imageInput.addEventListener('change', () => selectImage(imageInput.files?.[0]));
for (const name of ['dragenter', 'dragover']) dropZone.addEventListener(name, event => { event.preventDefault(); dropZone.classList.add('dragging'); });
for (const name of ['dragleave', 'drop']) dropZone.addEventListener(name, event => { event.preventDefault(); dropZone.classList.remove('dragging'); });
dropZone.addEventListener('drop', event => selectImage(event.dataTransfer.files?.[0]));

document.querySelector('#analyzeButton').addEventListener('click', async () => {
  if (!selectedFile) return imageInput.click();
  const result = document.querySelector('#analysisResult');
  result.hidden = false;
  if (demoMode) {
    result.innerHTML = `<div class="result-title">Observation ready for review</div><p class="result-message">Demo Mode does not run a disease model. Your selected image has not been analyzed, scored, or saved. Once inference is connected, this panel will show the API result with its model version and evaluation context.</p><div class="result-file">Selected image: ${escapeHtml(selectedFile.name)} · ${escapeHtml(document.querySelector('#analysisField').value)}</div>`;
    result.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    return;
  }
  const button = document.querySelector('#analyzeButton');
  button.disabled = true;
  button.textContent = 'Uploading image…';
  result.innerHTML = '<div class="result-title">Uploading image</div><p class="result-message">Sending the selected image to the local inference service.</p>';
  try {
    button.textContent = 'Analyzing image…';
    result.innerHTML = '<div class="result-title">Analyzing image</div><p class="result-message">Running the Health Gate, then the condition model when the image is classified as unhealthy.</p>';
    const payload = await api.analyze({
      file: selectedFile,
      fieldId: document.querySelector('#analysisField').value || undefined,
      notes: document.querySelector('.notes-label textarea').value.trim(),
    });
    const predictions = (payload.top_predictions || []).map((item, index) => `<li><span>${index + 1}. ${escapeHtml(item.condition)}</span><b>${(Number(item.confidence) * 100).toFixed(1)}%</b></li>`).join('');
    const condition = payload.condition
      ? `<p><b>Condition:</b> ${escapeHtml(payload.condition)} · ${(Number(payload.confidence) * 100).toFixed(1)}% raw model confidence</p>`
      : `<p><b>Condition:</b> ${payload.health_status === 'healthy' ? 'No condition classification run; image passed the Health Gate.' : 'No condition returned. The pipeline abstained at a configured confidence threshold.'}</p>`;
    result.innerHTML = `<div class="result-title">${payload.status === 'completed' ? 'Analysis complete' : 'Analysis ' + escapeHtml(payload.status)}</div>
      <p class="result-message"><b>Health Gate:</b> ${escapeHtml(payload.health_status || 'unknown')} (${(Number(payload.health_confidence || 0) * 100).toFixed(1)}% raw confidence)</p>
      ${condition}
      ${predictions ? `<h4>Top predictions</h4><ol class="prediction-list">${predictions}</ol>` : ''}
      <div class="result-file">${escapeHtml(payload.model?.name || 'Model unavailable')} · ${escapeHtml(payload.model?.version || 'unknown')} · ${escapeHtml(payload.model?.device || 'unknown')} · ${Number(payload.inference_ms || 0).toFixed(1)} ms<br>AI observation only; confidence is uncalibrated and requires agronomic review. Analysis ID: ${escapeHtml(payload.analysis_id)}</div>`;
  } catch (error) {
    result.innerHTML = `<div class="result-title">Analysis is unavailable</div><p class="result-message">${escapeHtml(error.message)} Check model readiness and the API address. No prediction was generated.</p>`;
  } finally {
    button.disabled = false;
    button.innerHTML = 'Review observation <span>→</span>';
  }
});

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
}

document.querySelector('#farmPicker').addEventListener('click', async () => {
  if (demoMode) return notify('Demo workspace · sample data is shown');
  try {
    const farms = await api.getFarms();
    notify(farms.length ? `${farms.length} farms connected` : 'No farms yet. Add one from Farms & fields.');
  } catch (error) { notify(error.message); }
});
document.querySelector('.icon-button').addEventListener('click', () => notify('You’re all caught up.'));
document.querySelector('.map-expand').addEventListener('click', () => notify('Illustrative field map · GPS boundaries are not connected.'));
document.querySelector('.more-button').addEventListener('click', () => notify('Weather data is illustrative until a provider is connected.'));
document.querySelector('.profile').addEventListener('click', () => notify('Demo profile · account settings are not connected.'));

document.querySelector('#addFieldButton').addEventListener('click', () => notify('Field creation form will use POST /api/v1/fields when the live API is connected.'));
for (const selector of ['#fieldFilter', '#healthRange', '#recFilter', '#memoryFilter']) {
  document.querySelector(selector)?.addEventListener('click', () => notify('Filter controls will use live API data after connection.'));
}
document.querySelector('#downloadReport').addEventListener('click', () => {
  const report = ['AgriGuardian · Sharma Farms · Illustrative demo snapshot','Generated 05 October 2026','All figures below are sample values and are not verified farm or model data.','Total area: 42.8 ha | Sample crop health index: 86/100 | Sample fields: 6 | Sample active crop cycles: 4','Connect the live farms, fields, observation and reporting APIs to generate a verified report.'].join('\n');
  const url = URL.createObjectURL(new Blob([report], { type: 'text/plain' }));
  const anchor = Object.assign(document.createElement('a'), { href: url, download: 'agriguardian-demo-field-brief.txt' });
  anchor.click();
  URL.revokeObjectURL(url);
  notify('Demo snapshot downloaded.');
});

async function initialize() {
  if (demoMode) return;
  document.querySelectorAll('.demo-pill').forEach((badge) => { badge.innerHTML = '<i></i> LIVE AI'; });
  document.querySelector('.upload-disclaimer').textContent = 'Live mode sends this image to the local Health Gate and, when needed, the condition classifier. Confidence is uncalibrated; this AI observation is not a diagnosis or treatment recommendation.';
  document.querySelector('#modelStatusText').textContent = 'Checking API, database, and model readiness…';
  try {
    const readiness = await api.readiness();
    document.querySelector('#modelStatusText').textContent = `API ${readiness.api} · DB ${readiness.database} · Health Gate ${readiness.models.health_gate} · Condition model ${readiness.models.condition_classifier} · ${readiness.device}`;
  } catch (error) {
    document.querySelector('#modelStatusText').textContent = `Not ready · ${error.message}`;
  }
  try {
    const farms = await api.getFarms();
    document.querySelector('#farmSelectName').textContent = farms.length ? `${farms.length} farms connected` : 'No farms yet';
    const farmSelect = document.querySelector('#analysisFarm');
    const fieldSelect = document.querySelector('#analysisField');
    farmSelect.replaceChildren(new Option('All connected farms', ''));
    fieldSelect.replaceChildren(new Option('No field selected', ''));
    for (const farm of farms) {
      farmSelect.add(new Option(farm.name, farm.id));
      const fields = await api.getFields(farm.id);
      for (const field of fields) {
        const option = new Option(`${field.name} · ${farm.name}`, field.id);
        option.dataset.farmId = farm.id;
        fieldSelect.add(option);
      }
    }
    fieldSelect.addEventListener('change', () => {
      const farmId = fieldSelect.selectedOptions[0]?.dataset.farmId;
      if (farmId) farmSelect.value = farmId;
    });
    farmSelect.addEventListener('change', () => {
      for (const option of fieldSelect.options) {
        if (!option.value) { option.hidden = false; continue; }
        option.hidden = Boolean(farmSelect.value && option.dataset.farmId !== farmSelect.value);
      }
      if (fieldSelect.selectedOptions[0]?.hidden) fieldSelect.value = '';
    });
  } catch (error) { notify(`Live API unavailable: ${error.message}`); }
}
initialize();
