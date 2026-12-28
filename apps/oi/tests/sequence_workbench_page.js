/* A stand-in for a browser, used by the Python tests of
   static/js/sequence_workbench.js: it runs the script on the issue
   change page as Django rendered it, with no browser installed.

   Read from stdin, as JSON:
   - page: the rendered page as a tree, each element as {tag, attrs,
     children} and each text as a string (see the Python test);
   - fragments: the trees of the HTML strings the script puts into a
     template (the row_html of the server), by their text;
   - replies: what the server answers, by address: {status, body};
     with wait: true the answer comes only at the step "answer"; a
     list of them answers the requests to that address in order;
   - steps: what the user does, in order: {type: "type", selector,
     value} types value into a field (input, then change, then the
     field loses the focus); {type: "edit", selector, value} types
     value into a field and stays there (input only); {type: "leave"}
     leaves the field that has the focus (change if its value is not
     the one it had at the focus, then the focus goes); {type: "key",
     key, ctrlKey} presses a key in the field that has the focus;
     {type: "answer"} gives the answers that wait; {type: "click",
     selector} clicks; {type: "submit", selector} sends a form as a
     browser does, from the button of selector (its submitter, which
     may stand outside the form and name it with form=) or from the
     form itself;
   - report: the selectors whose value is printed at the end.
   Printed on stdout, as JSON: rows, the [data-row] ids of the first
   table with the value of their [data-sequence] field, in the order
   of the table; values, the value of each selector of report; error,
   the text of the page's error line; requests, the addresses and
   bodies the script sent; left, each form that left the page, with
   its action, its method, the name and value of each control it
   sends (as a browser does: the submitter among the buttons, checked
   boxes only) and sent, the number of requests sent before it left;
   followed, each link that left the page, with its href and sent, the
   number of requests sent before it left.

   Run as: node sequence_workbench_page.js <path of the script>. */
'use strict';
const fs = require('fs');
const vm = require('vm');

const input = JSON.parse(fs.readFileSync(0, 'utf8'));

// dataset key (addSequence) to attribute name (data-add-sequence)
const attributeOf = key =>
  'data-' + key.replace(/[A-Z]/g, c => '-' + c.toLowerCase());

/* The parts of one simple selector such as a[href] or
   [data-field="type"]: tag, id, classes and attribute tests. */
function compound(text) {
  const parts = {tag: null, id: null, classes: [], attrs: []};
  const token = new RegExp('([a-z][a-z0-9]*)|#([\\w-]+)|\\.([\\w-]+)'
    + '|\\[([\\w-]+)(?:([\\^$*]?=)"([^"]*)")?\\]', 'gy');
  let found;
  while (token.lastIndex < text.length) {
    found = token.exec(text);
    if (!found) throw new Error('selector not understood: ' + text);
    if (found[1]) parts.tag = found[1];
    else if (found[2]) parts.id = found[2];
    else if (found[3]) parts.classes.push(found[3]);
    else parts.attrs.push({name: found[4], op: found[5], value: found[6]});
  }
  return parts;
}

// Whether element matches the simple selector parts.
function matchesCompound(element, parts) {
  if (parts.tag && element.localName !== parts.tag) return false;
  if (parts.id && element.getAttribute('id') !== parts.id) return false;
  if (parts.classes.some(c => !element.classList.contains(c))) {
    return false;
  }
  return parts.attrs.every(({name, op, value}) => {
    const actual = element.getAttribute(name);
    if (actual === null) return false;
    if (!op) return true;
    if (op === '=') return actual === value;
    if (op === '^=') return actual.startsWith(value);
    if (op === '$=') return actual.endsWith(value);
    return actual.includes(value);
  });
}

/* Whether element matches a selector list such as "a, [data-row]",
   with descendant selectors such as "[data-field="type"] option". */
function matchesSelector(element, selector) {
  return selector.split(',').some(one => {
    const chain = one.trim().split(/\s+/).map(compound);
    if (!matchesCompound(element, chain[chain.length - 1])) return false;
    let place = element.parentNode;
    for (let i = chain.length - 2; i >= 0; i--) {
      while (place instanceof Element && !matchesCompound(place, chain[i])) {
        place = place.parentNode;
      }
      if (!(place instanceof Element)) return false;
      place = place.parentNode;
    }
    return true;
  });
}

class Element {
  constructor(tag, attrs = {}) {
    this.localName = tag;
    this.tagName = tag.toUpperCase();
    this.attributes = new Map(Object.entries(attrs));
    this.childNodes = [];
    this.parentNode = null;
    this.listeners = [];
    const self = this;
    this.dataset = new Proxy({}, {
      get: (_, key) => (typeof key === 'string'
        && self.hasAttribute(attributeOf(key))
        ? self.getAttribute(attributeOf(key)) : undefined),
      set: (_, key, value) => {
        self.setAttribute(attributeOf(key), String(value));
        return true;
      },
      has: (_, key) => self.hasAttribute(attributeOf(key)),
      deleteProperty: (_, key) => {
        self.removeAttribute(attributeOf(key));
        return true;
      },
    });
    this.classList = {
      list: () => (self.getAttribute('class') || '').split(/\s+/)
        .filter(Boolean),
      contains: name => self.classList.list().includes(name),
      add: (...names) => self.setAttribute('class', [...new Set(
        [...self.classList.list(), ...names])].join(' ')),
      remove: (...names) => self.setAttribute('class', self.classList
        .list().filter(name => !names.includes(name)).join(' ')),
      toggle: (name, force) => {
        const on = force === undefined ? !self.classList.contains(name)
          : !!force;
        if (on) self.classList.add(name); else self.classList.remove(name);
        return on;
      },
    };
  }

  getAttribute(name) {
    return this.attributes.has(name) ? this.attributes.get(name) : null;
  }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  hasAttribute(name) { return this.attributes.has(name); }
  removeAttribute(name) { this.attributes.delete(name); }
  toggleAttribute(name, force) {
    const on = force === undefined ? !this.hasAttribute(name) : !!force;
    if (on) this.setAttribute(name, ''); else this.removeAttribute(name);
    return on;
  }

  get id() { return this.getAttribute('id') || ''; }
  set id(value) { this.setAttribute('id', value); }
  get name() { return this.getAttribute('name') || ''; }
  set name(value) { this.setAttribute('name', value); }
  get className() { return this.getAttribute('class') || ''; }
  set className(value) { this.setAttribute('class', value); }
  get type() {
    const type = this.getAttribute('type');
    if (type !== null) return type;
    return this.localName === 'button' ? 'submit'
      : this.localName === 'input' ? 'text' : '';
  }
  set type(value) { this.setAttribute('type', value); }
  get href() { return this.getAttribute('href') || ''; }
  get action() { return this.getAttribute('action') || ''; }
  get origin() { return 'http://testserver'; }
  get disabled() {
    return this._disabled ?? this.hasAttribute('disabled');
  }
  set disabled(value) { this._disabled = !!value; }
  get hidden() { return this._hidden ?? this.hasAttribute('hidden'); }
  set hidden(value) { this._hidden = !!value; }
  get checked() { return this._checked ?? this.hasAttribute('checked'); }
  set checked(value) { this._checked = !!value; }
  get value() {
    if (this._value !== undefined) return this._value;
    if (this.localName === 'select') {
      const options = this.querySelectorAll('option');
      const chosen = options.find(o => o.hasAttribute('selected'))
        || options[0];
      return chosen ? chosen.value : '';
    }
    if (this.localName === 'textarea') return this.textContent;
    if (this.localName === 'option' && !this.hasAttribute('value')) {
      return this.textContent;
    }
    return this.getAttribute('value') ?? '';
  }
  set value(value) { this._value = String(value); }
  get form() {
    const id = this.getAttribute('form');
    return id ? document.getElementById(id) : this.closest('form');
  }

  get children() {
    return this.childNodes.filter(node => node instanceof Element);
  }
  get firstElementChild() { return this.children[0] || null; }
  get parentElement() {
    return this.parentNode instanceof Element ? this.parentNode : null;
  }
  sibling(step) {
    if (!this.parentNode) return null;
    const siblings = this.parentNode.children;
    return siblings[siblings.indexOf(this) + step] || null;
  }
  get nextElementSibling() { return this.sibling(1); }
  get previousElementSibling() { return this.sibling(-1); }

  get textContent() {
    return this.childNodes.map(node => (typeof node === 'string'
      ? node : node.textContent)).join('');
  }
  set textContent(text) {
    this.childNodes.forEach(node => {
      if (node instanceof Element) node.parentNode = null;
    });
    this.childNodes = text === '' ? [] : [String(text)];
  }
  set innerHTML(html) {
    if (!(html in input.fragments)) {
      throw new Error('no tree given for the HTML ' + html.slice(0, 60));
    }
    this.replaceChildren(...input.fragments[html].map(build));
  }
  // The content of a template: its children, under a fragment.
  get content() {
    const fragment = new Element('#fragment');
    fragment.append(...this.childNodes);
    return fragment;
  }

  detach() {
    if (this.parentNode) {
      const siblings = this.parentNode.childNodes;
      siblings.splice(siblings.indexOf(this), 1);
      this.parentNode = null;
    }
  }
  insertBefore(node, before) {
    if (node.localName === '#fragment') {
      node.childNodes.slice().forEach(child => this.insertBefore(child,
                                                                  before));
      return node;
    }
    if (node instanceof Element) node.detach();
    const at = before ? this.childNodes.indexOf(before) : -1;
    this.childNodes.splice(at < 0 ? this.childNodes.length : at, 0, node);
    if (node instanceof Element) node.parentNode = this;
    return node;
  }
  append(...nodes) {
    nodes.forEach(node => this.insertBefore(
      typeof node === 'string' || node instanceof Element ? node
        : String(node), null));
  }
  appendChild(node) { return this.insertBefore(node, null); }
  replaceChildren(...nodes) {
    this.textContent = '';
    this.append(...nodes);
  }
  remove() { this.detach(); }
  replaceWith(node) {
    const parent = this.parentNode;
    const next = this.nextSibling();
    this.detach();
    parent.insertBefore(node, next);
  }
  nextSibling() {
    const siblings = this.parentNode.childNodes;
    return siblings[siblings.indexOf(this) + 1] || null;
  }

  descendants() {
    return this.children.flatMap(child => [child, ...child.descendants()]);
  }
  querySelectorAll(selector) {
    return this.descendants().filter(e => matchesSelector(e, selector));
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
  matches(selector) { return matchesSelector(this, selector); }
  closest(selector) {
    let place = this;
    while (place instanceof Element && place.localName !== '#page') {
      if (place.matches(selector)) return place;
      place = place.parentNode;
    }
    return null;
  }

  addEventListener(type, listener, options) {
    const capture = options === true || !!(options && options.capture);
    this.listeners.push({type, listener, capture});
  }
  removeEventListener(type, listener) {
    this.listeners = this.listeners.filter(
      entry => entry.type !== type || entry.listener !== listener);
  }
  // focused: the value at the focus, which the step "leave" compares.
  focus() { document.activeElement = this; this.focused = this.value; }
  blur() {
    if (document.activeElement === this) document.activeElement = null;
  }
  checkValidity() { return true; }
  reportValidity() { return true; }
  // As in a browser: a new submit event, with this submitter.
  requestSubmit(submitter = null) { submitForm(this, submitter); }
  getBoundingClientRect() { return {top: 0, left: 0, width: 0, height: 0}; }
  scrollIntoView() {}
  get offsetHeight() { return 0; }
}

// The element of a tree node from Python (a string stays text).
function build(node) {
  if (typeof node === 'string') return node;
  const element = new Element(node.tag, node.attrs);
  element.append(...node.children.map(build));
  return element;
}

const page = new Element('#page');
page.append(...input.page.map(build));
const requests = [];
const left = [];
const followed = [];

// Whether element is a button: it is sent only as the submitter.
const isButton = element => element.localName === 'button'
  || (element.localName === 'input'
      && ['submit', 'image', 'button', 'reset'].includes(element.type));

/* The name and value of each control that form sends, in the order of
   the page, as a browser builds them: controls with a name, not
   disabled, of the form (inside it or naming it with form=); among
   the buttons only the submitter; check boxes and radios if checked.
   */
function formValues(form, submitter) {
  return page.descendants()
    .filter(e => ['input', 'select', 'textarea', 'button']
      .includes(e.localName))
    .filter(e => e.name && !e.disabled && e.form === form)
    .filter(e => !isButton(e) || e === submitter)
    .filter(e => !['checkbox', 'radio'].includes(e.type) || e.checked)
    .map(e => [e.name, e.value]);
}

/* Sends form as a browser does: a submit event on the form, with its
   submitter; if no listener prevents it, the form leaves the page,
   recorded in left. */
function submitForm(form, submitter) {
  const event = dispatch(form, 'submit', {submitter});
  if (!event.defaultPrevented) {
    left.push({action: form.action,
               method: (form.getAttribute('method') || 'GET')
                 .toUpperCase(),
               values: formValues(form, submitter),
               sent: requests.length});
  }
}
const documentListeners = [];
const storage = new Map();
globalThis.document = {
  activeElement: null,
  visibilityState: 'visible',
  getElementById: id => page.querySelector('#' + id),
  querySelector: selector => page.querySelector(selector),
  querySelectorAll: selector => page.querySelectorAll(selector),
  createElement: tag => new Element(tag),
  addEventListener: (type, listener, options) => documentListeners.push({
    type, listener,
    capture: options === true || !!(options && options.capture)}),
};
globalThis.location = {
  origin: 'http://testserver',
  assign: href => followed.push({href, sent: requests.length})};
globalThis.window = {
  addEventListener() {}, scrollX: 0, scrollY: 0, scrollTo() {},
  location: globalThis.location, open: () => null};
globalThis.localStorage = {
  getItem: key => (storage.has(key) ? storage.get(key) : null),
  setItem: (key, value) => storage.set(key, String(value)),
  removeItem: key => storage.delete(key),
  key: index => [...storage.keys()][index] ?? null,
  get length() { return storage.size; },
};
// The requests whose answer waits for the step "answer".
const waiting = [];
globalThis.fetch = async (url, options) => {
  requests.push({url, body: options && options.body});
  const replies = input.replies[url];
  const reply = Array.isArray(replies) ? replies.shift() : replies;
  if (!reply) throw new Error('no reply given for ' + url);
  if (reply.wait) await new Promise(resolve => waiting.push(resolve));
  return {ok: reply.status < 400, status: reply.status,
          json: async () => reply.body};
};

/* Sends an event of type from target: listeners of the document that
   capture, then of target and its parents, then of the document. */
function dispatch(target, type, extra = {}) {
  const event = Object.assign({
    type, target, bubbles: true, button: 0, defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; },
    stopPropagation() { this.stopped = true; },
  }, extra);
  const path = [];
  for (let place = target; place instanceof Element;
    place = place.parentNode) path.push(place);
  const call = (entries, capture, currentTarget) => entries
    .filter(entry => entry.type === type && entry.capture === capture)
    .forEach(entry => {
      if (!event.stopped) {
        event.currentTarget = currentTarget;
        entry.listener(event);
      }
    });
  call(documentListeners, true, document);
  path.slice().reverse().forEach(e => call(e.listeners, true, e));
  path.forEach(e => call(e.listeners, false, e));
  call(documentListeners, false, document);
  return event;
}

// Lets the promises of the script's handlers run to their end.
async function settle() {
  for (let i = 0; i < 50; i++) await new Promise(r => setImmediate(r));
}

// The one element of selector; an error names it if there is none.
function one(selector) {
  const element = page.querySelector(selector);
  if (!element) throw new Error('nothing on the page for ' + selector);
  return element;
}

(async () => {
  vm.runInThisContext(fs.readFileSync(process.argv[2], 'utf8'));
  await settle();
  for (const step of input.steps) {
    const focused = document.activeElement;
    if (step.type === 'leave') {
      if (focused && focused.value !== focused.focused) {
        dispatch(focused, 'change');
      }
      if (focused) focused.blur();
      await settle();
      continue;
    }
    if (step.type === 'key') {
      dispatch(focused || page, 'keydown',
               {key: step.key, ctrlKey: !!step.ctrlKey});
      await settle();
      continue;
    }
    if (step.type === 'answer') {
      waiting.splice(0).forEach(resolve => resolve());
      await settle();
      continue;
    }
    const element = one(step.selector);
    if (step.type === 'edit') {
      element.focus();
      element.value = step.value;
      dispatch(element, 'input');
    } else if (step.type === 'type') {
      element.focus();
      element.value = step.value;
      dispatch(element, 'input');
      dispatch(element, 'change');
      element.blur();
    } else if (step.type === 'click') {
      const event = dispatch(element, 'click');
      const link = element.closest('a[href]');
      if (link && !event.defaultPrevented) location.assign(link.href);
    } else if (step.type === 'submit') {
      const form = element.localName === 'form' ? element : element.form;
      if (!form) throw new Error('no form for ' + step.selector);
      submitForm(form, element === form ? null : element);
    } else {
      throw new Error('step not understood: ' + step.type);
    }
    await settle();
  }
  const body = one('tbody');
  console.log(JSON.stringify({
    rows: body.children.filter(row => row.hasAttribute('data-row'))
      .map(row => [Number(row.dataset.row),
                   row.querySelector('[data-sequence]').value]),
    values: Object.fromEntries((input.report || []).map(
      selector => [selector, one(selector).value])),
    error: (page.querySelector('[data-error]') || {}).textContent || '',
    requests,
    left,
    followed,
  }));
})().catch(error => {
  console.error(error.stack || String(error));
  process.exit(1);
});
