// Farmer-friendly analysis result: traffic light, plain words in the chosen language, "what to do now",
// and big action buttons (listen, call Kisan Call Centre, WhatsApp, treatment). The technical model output
// stays available under "Details for experts". DOM text is always set with textContent.
import { CONDITION_NAMES, FARMER_STRINGS, FARMER_TRANSLATION_REVIEWED, SPEECH_LANG } from './strings.js';

export const KISAN_CALL_CENTRE = '18001801551';

export function currentLanguage() {
  return (typeof document !== 'undefined' && document.documentElement.lang) || 'en';
}

export function ft(key, params = {}, language = currentLanguage()) {
  const table = FARMER_STRINGS[language] || FARMER_STRINGS.en;
  const template = table[key] ?? FARMER_STRINGS.en[key] ?? key;
  return template.replace(/\{(\w+)\}/g, (_, name) => (params[name] ?? ''));
}

/** "टर्सिकम पत्ती झुलसा (Turcicum Leaf Blight)" or the English name when no local name exists. */
export function conditionName(condition, language = currentLanguage()) {
  if (!condition) return '';
  const local = CONDITION_NAMES[language]?.[condition];
  return local ? `${local} (${condition})` : condition;
}

/** Plain-language confidence band. Only coarse bands are shown to farmers, whatever model produced the score. */
export function sureness(confidence) {
  if (typeof confidence !== 'number' || !Number.isFinite(confidence)) return null;
  if (confidence >= 0.85) return 'high';
  if (confidence >= 0.6) return 'medium';
  return 'low';
}

/** Decide what the farmer sees for an analysis payload. Pure; used by the UI and tests. */
export function farmerView(payload, language = currentLanguage()) {
  const completed = String(payload?.status || '').toLowerCase() === 'completed';
  if (!completed) return null;
  let state;
  if (payload.condition && !payload.abstained) state = 'problem';
  else if (payload.health_status === 'healthy' && !payload.abstained) state = 'healthy';
  else if (payload.health_status === 'unhealthy') state = 'unhealthy';
  else state = 'unsure';
  const name = conditionName(payload.condition, language);
  const band = state === 'problem' ? sureness(payload.confidence) : state === 'healthy' ? sureness(payload.health_confidence) : null;
  const titleKey = { problem: 'fr_problem_title', healthy: 'fr_healthy_title', unhealthy: 'fr_unhealthy_title', unsure: 'fr_unsure_title' }[state];
  const bodyKey = { problem: 'fr_problem_body', healthy: 'fr_healthy_body', unhealthy: 'fr_unhealthy_body', unsure: 'fr_unsure_body' }[state];
  const steps = {
    problem: ['fr_step_check', 'fr_step_treat', 'fr_step_followup'],
    healthy: ['fr_step_healthy_watch'],
    unhealthy: ['fr_step_retake', 'fr_step_check', 'fr_step_expert'],
    unsure: ['fr_step_retake', 'fr_step_expert'],
  }[state];
  // A low-confidence "problem" also suggests calling an expert.
  if (state === 'problem' && band === 'low') steps.splice(1, 0, 'fr_step_expert');
  return {
    state,
    tone: { problem: 'warn', healthy: 'ok', unhealthy: 'warn', unsure: 'muted' }[state],
    icon: { problem: '🟠', healthy: '🟢', unhealthy: '🟠', unsure: '⚪' }[state],
    title: ft(titleKey, { name }, language),
    body: ft(bodyKey, { name }, language),
    sureness: band ? ft(`fr_sure_${band}`, {}, language) : null,
    steps: steps.map(key => ft(key, {}, language)),
    canTreat: state === 'problem' && Boolean(payload.analysis_id),
    draft: isDraftLanguage(language),
  };
}

export function whatsappUrl(view, language = currentLanguage()) {
  const text = ft('fr_share_text', { title: view.title, body: view.body }, language);
  return `https://wa.me/?text=${encodeURIComponent(text)}`;
}

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text != null) element.textContent = text;
  return element;
}

function speak(text, language, button) {
  const synth = window.speechSynthesis;
  if (!synth) return false;
  if (synth.speaking) { synth.cancel(); button.textContent = `🔊 ${ft('fr_listen')}`; return true; }
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = SPEECH_LANG[language] || 'en-IN';
  const voice = synth.getVoices().find(item => item.lang?.toLowerCase().startsWith(utterance.lang.slice(0, 2).toLowerCase()));
  if (voice) utterance.voice = voice;
  utterance.rate = 0.9;
  utterance.onend = () => { button.textContent = `🔊 ${ft('fr_listen')}`; };
  button.textContent = `⏹ ${ft('fr_stop')}`;
  synth.speak(utterance);
  return true;
}

/** True when the language shows auto-translated farmer text that no expert has checked yet. */
export function isDraftLanguage(language = currentLanguage()) {
  return !FARMER_TRANSLATION_REVIEWED[language] && Boolean(FARMER_STRINGS[language]);
}

/**
 * The farmer card. `details` is the list of technical nodes, shown collapsed under "Details for experts".
 * `note` (optional) is a short plain-language line about the AI, e.g. whether its sureness is calibrated.
 */
export function farmerResultCard(payload, details = [], { note = null, language = currentLanguage() } = {}) {
  const view = farmerView(payload, language);
  if (!view) return null;
  const card = node('section', `farmer-result farmer-result-${view.tone}`);
  const head = node('div', 'farmer-result-head');
  head.append(node('span', 'farmer-result-icon', view.icon), node('h3', 'farmer-result-title', view.title));
  card.append(head, node('p', 'farmer-result-body', view.body));
  if (view.sureness) card.append(node('p', 'farmer-result-sureness', view.sureness));
  card.append(node('h4', 'farmer-result-steps-title', ft('fr_steps_title', {}, language)));
  const steps = node('ol', 'farmer-result-steps');
  view.steps.forEach(step => steps.append(node('li', '', step)));
  card.append(steps);
  const actions = node('div', 'farmer-actions');
  if (view.canTreat) {
    const treat = node('a', 'button button-primary farmer-action', `🧪 ${ft('fr_treat', {}, language)}`);
    treat.href = `#treatment/${encodeURIComponent(payload.analysis_id)}`;
    actions.append(treat);
  }
  if (typeof window !== 'undefined' && window.speechSynthesis) {
    const listen = node('button', 'button button-secondary farmer-action', `🔊 ${ft('fr_listen', {}, language)}`);
    listen.type = 'button';
    const spoken = [view.title, view.body, view.sureness, ft('fr_steps_title', {}, language), ...view.steps].filter(Boolean).join('. ');
    listen.addEventListener('click', () => speak(spoken, language, listen));
    actions.append(listen);
  }
  const call = node('a', 'button button-secondary farmer-action', `📞 ${ft('fr_call', {}, language)}`);
  call.href = `tel:${KISAN_CALL_CENTRE}`;
  const share = node('a', 'button button-secondary farmer-action', `💬 ${ft('fr_share', {}, language)}`);
  share.href = whatsappUrl(view, language);
  share.target = '_blank';
  share.rel = 'noopener noreferrer';
  actions.append(call, share);
  card.append(actions);
  if (note) card.append(node('p', 'farmer-result-note', note));
  if (view.draft) card.append(node('p', 'farmer-draft-note', ft('fr_draft_note', {}, language)));
  if (details.length) {
    const more = node('details', 'farmer-details');
    more.append(node('summary', '', ft('fr_details', {}, language)), ...details);
    card.append(more);
  }
  return card;
}
