// Minimal DOM stand-in for rendering the farm screens under node --test (no jsdom dependency).
// Supports what frontend/drone/dom.js and frontend/farm/*.js use. innerHTML is deliberately absent:
// any attempt to parse HTML would throw, which doubles as an injection-sink check.

class FakeNode {
  constructor(tagName, nodeType = 1) {
    this.nodeType = nodeType;
    this.tagName = tagName ? tagName.toUpperCase() : undefined;
    this.childNodes = [];
    this.attributes = {};
    this.listeners = {};
    this.parentNode = null;
    this.className = '';
    this.data = '';
    this.value = '';
  }
  _adopt(node) {
    const child = node instanceof FakeNode ? node : new FakeText(String(node));
    if (child.parentNode) child.remove();
    child.parentNode = this;
    return child;
  }
  append(...nodes) { for (const node of nodes) this.childNodes.push(this._adopt(node)); }
  prepend(...nodes) { this.childNodes.unshift(...nodes.map(node => this._adopt(node))); }
  replaceChildren(...nodes) { for (const child of this.childNodes) child.parentNode = null; this.childNodes = []; this.append(...nodes); }
  remove() { if (this.parentNode) { const list = this.parentNode.childNodes; list.splice(list.indexOf(this), 1); this.parentNode = null; } }
  replaceWith(node) { const parent = this.parentNode; if (!parent) return; const index = parent.childNodes.indexOf(this); const child = parent._adopt(node); parent.childNodes.splice(parent.childNodes.indexOf(child) === -1 ? index : index, 1, child); this.parentNode = null; }
  add(option) { this.append(option); }
  get children() { return this.childNodes.filter(node => node.nodeType === 1); }
  get textContent() { return this.nodeType === 3 ? this.data : this.childNodes.map(node => node.textContent).join(''); }
  set textContent(value) { this.replaceChildren(); if (value !== '') this.append(new FakeText(String(value))); }
  set innerHTML(_value) { throw new Error('innerHTML is not allowed'); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return name in this.attributes ? this.attributes[name] : null; }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener(event, handler) { (this.listeners[event] ||= []).push(handler); }
  dispatch(event) { for (const handler of this.listeners[event] || []) handler({ preventDefault() {}, target: this, currentTarget: this }); }
  get classList() {
    const node = this;
    const list = () => node.className.split(/\s+/).filter(Boolean);
    return { add: name => { if (!list().includes(name)) node.className = [...list(), name].join(' '); }, contains: name => list().includes(name), remove: name => { node.className = list().filter(item => item !== name).join(' '); } };
  }
  get options() { return this.children.filter(node => node.tagName === 'OPTION'); }
  get elements() { return this.all().filter(node => ['INPUT', 'SELECT', 'TEXTAREA'].includes(node.tagName)); }
  all() { const out = []; const walk = node => { for (const child of node.children) { out.push(child); walk(child); } }; walk(this); return out; }
  matches(selector) {
    const match = /^\[([\w-]+)(?:="([^"]*)")?\]$/.exec(selector);
    if (match) { const value = match[1] === 'name' ? this.name ?? this.attributes.name : this.attributes[match[1]]; return match[2] === undefined ? value !== undefined : value === match[2]; }
    if (selector.startsWith('.')) return this.classList.contains(selector.slice(1));
    return this.tagName === selector.toUpperCase();
  }
  querySelector(selector) { return this.all().find(node => node.matches(selector)) || null; }
  querySelectorAll(selector) { return this.all().filter(node => node.matches(selector)); }
  closest(selector) { let node = this; while (node) { if (node.nodeType === 1 && node.matches(selector)) return node; node = node.parentNode; } return null; }
  focus() {}
  scrollIntoView() {}
  get type() { return this.attributes.type || (this.tagName === 'SELECT' ? 'select-one' : this.tagName === 'TEXTAREA' ? 'textarea' : 'text'); }
  get name() { return this.attributes.name; }
  set name(value) { this.attributes.name = value; }
}

class FakeText extends FakeNode {
  constructor(data) { super(undefined, 3); this.data = data; }
}

export function installFakeDom(lang = 'en') {
  const documentElement = new FakeNode('html');
  documentElement.lang = lang;
  globalThis.Node = FakeNode;
  globalThis.document = {
    documentElement,
    createElement: tag => new FakeNode(tag),
    createTextNode: text => new FakeText(text),
    querySelector: () => null,
  };
  globalThis.Option = function Option(text = '', value = '') { const node = new FakeNode('option'); node.textContent = text; node.value = value; return node; };
  globalThis.CSS = { escape: value => String(value) };
  globalThis.window = globalThis.window || { confirm: () => true };
  return { FakeNode };
}

/** All element nodes in a tree with the given tag name. */
export function findAll(root, tag) { return root.all().filter(node => node.tagName === tag.toUpperCase()); }

/** Wait until pending promise callbacks (renderers awaiting stubs) have run. */
export const flush = () => new Promise(resolve => setTimeout(resolve, 0));
