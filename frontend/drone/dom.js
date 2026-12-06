// Small DOM helpers for the drone screens. Server text is only ever set with textContent.
import { translations } from '../i18n.js';

export function lang() {
  const code = document.documentElement.lang || 'en';
  return translations[code] ? code : 'en';
}

/** Translate a key with {name} placeholders. Falls back to English, then to the key itself. */
export function t(key, vars) {
  const table = translations[lang()] || translations.en;
  let text = table[key] ?? translations.en[key] ?? key;
  if (vars) text = text.replace(/\{(\w+)\}/g, (match, name) => (vars[name] === undefined || vars[name] === null ? match : String(vars[name])));
  return text;
}

/** el('div', { class, text, attrs, on }, ...children). Children are nodes or strings (as text). */
export function el(tag, options = {}, ...children) {
  const node = document.createElement(tag);
  if (options.class) node.className = options.class;
  if (options.text !== undefined && options.text !== null) node.textContent = String(options.text);
  for (const [name, value] of Object.entries(options.attrs || {})) {
    if (value === false || value === null || value === undefined) continue;
    if (name === 'hidden' || name === 'disabled' || name === 'required' || name === 'checked' || name === 'multiple') node[name] = Boolean(value);
    else node.setAttribute(name, value === true ? '' : String(value));
  }
  for (const [event, handler] of Object.entries(options.on || {})) node.addEventListener(event, handler);
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function button(label, handler, className = 'button button-secondary') {
  return el('button', { class: className, text: label, attrs: { type: 'button' }, on: handler ? { click: handler } : {} });
}

/** A labelled input. options: type, name, value, required, min, max, step, maxlength, placeholder, accept. */
export function inputField(label, options = {}) {
  const input = el('input', { attrs: { type: options.type || 'text', name: options.name, required: options.required, min: options.min, max: options.max, step: options.step, maxlength: options.maxlength, placeholder: options.placeholder, accept: options.accept, inputmode: options.inputmode, autocomplete: options.autocomplete || 'off', multiple: options.multiple } });
  if (options.value !== undefined && options.value !== null) input.value = String(options.value);
  const wrapper = el('label', { class: options.wide ? 'drone-wide' : '' }, el('span', { text: label }), input);
  if (options.hint) wrapper.append(el('small', { class: 'drone-hint', text: options.hint }));
  wrapper.append(el('small', { class: 'drone-field-error', attrs: { 'data-error-for': options.name, 'aria-live': 'polite' } }));
  return { wrapper, input };
}

export function selectField(label, name, choices, value, { required = false, wide = false } = {}) {
  const select = el('select', { attrs: { name, required } });
  for (const [optionValue, optionLabel] of choices) select.add(new Option(optionLabel, optionValue));
  if (value !== undefined && value !== null) select.value = String(value);
  const wrapper = el('label', { class: wide ? 'drone-wide' : '' }, el('span', { text: label }), select, el('small', { class: 'drone-field-error', attrs: { 'data-error-for': name, 'aria-live': 'polite' } }));
  return { wrapper, select };
}

export function checkbox(label, name, checked = false) {
  const input = el('input', { attrs: { type: 'checkbox', name, checked } });
  const wrapper = el('label', { class: 'drone-check drone-wide' }, input, el('span', { text: label }), el('small', { class: 'drone-field-error', attrs: { 'data-error-for': name, 'aria-live': 'polite' } }));
  return { wrapper, input };
}

/** Show validation error keys next to their fields; returns true when there were none. */
export function showErrors(form, errors) {
  form.querySelectorAll('[data-error-for]').forEach(node => { node.textContent = ''; });
  for (const [name, key] of Object.entries(errors || {})) {
    const node = form.querySelector(`[data-error-for="${CSS.escape(name)}"]`);
    if (node) node.textContent = t(key);
  }
  const first = Object.keys(errors || {})[0];
  if (first) form.querySelector(`[name="${CSS.escape(first)}"]`)?.focus();
  return !first;
}

export function message(text, tone = 'error') {
  return el('p', { class: `form-message drone-message drone-${tone}`, text, attrs: { role: tone === 'error' ? 'alert' : 'status' } });
}

export function panel(title, ...children) {
  return el('article', { class: 'panel live-farm-card drone-panel' }, title ? el('h2', { text: title }) : null, ...children);
}

export function pageHead(eyebrow, title, subtitle, ...actions) {
  return el('div', { class: 'subpage-head drone-head' },
    el('div', {}, eyebrow ? el('div', { class: 'eyebrow' }, el('span', { class: 'eyebrow-line' }), eyebrow) : null, el('h1', { text: title }), subtitle ? el('p', { class: 'subheading', text: subtitle }) : null),
    actions.length ? el('div', { class: 'drone-head-actions' }, ...actions) : null);
}

export function badge(text, tone = 'muted') {
  return el('span', { class: `drone-badge drone-badge-${tone}`, text });
}

export function definitionList(rows) {
  const list = el('dl', { class: 'drone-dl' });
  for (const [term, value] of rows) {
    if (value === undefined) continue;
    list.append(el('dt', { text: term }), el('dd', { text: value === null || value === '' ? t('value_not_provided') : value }));
  }
  return list;
}

export function formatDateTime(iso) {
  if (!iso) return t('value_not_provided');
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? String(iso) : date.toLocaleString(lang());
}

export function shortId(id) { return String(id || '').slice(0, 8) || '–'; }

export function loading(target, text = t('loading')) {
  target.replaceChildren(el('p', { class: 'drone-loading', text, attrs: { role: 'status' } }));
}

export function confirmDialog(text) {
  return window.confirm(text);
}

/** Read a <form> into a plain object (strings), plus checkbox booleans. */
export function readForm(form) {
  const values = {};
  for (const element of form.elements) {
    if (!element.name) continue;
    if (element.type === 'checkbox') values[element.name] = element.checked;
    else if (element.type === 'file') values[element.name] = element.files?.[0] || null;
    else values[element.name] = element.value;
  }
  return values;
}

export function emptyToNull(value) {
  const text = typeof value === 'string' ? value.trim() : value;
  return text === '' || text === undefined ? null : text;
}

export function numberOrNull(value) {
  return value === '' || value === null || value === undefined ? null : Number(value);
}

/** An external source link. Non-https URLs are shown as plain text and never linked. */
export function sourceLink(text, url) {
  let safe = null;
  try { const parsed = new URL(url); if (parsed.protocol === 'https:') safe = parsed.href; } catch { /* not a URL */ }
  if (!safe) return el('span', { text: text || url || t('value_not_provided') });
  return el('a', { text: text || safe, attrs: { href: safe, target: '_blank', rel: 'noopener noreferrer nofollow' } });
}
