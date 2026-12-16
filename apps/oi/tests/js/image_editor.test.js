// Tests of the image editor of the cover pages, static/js/oi/image_editor.js,
// with the real static/js/oi/cover_trim.js and static/js/oi/image_upload.js
// loaded as the page loads them, on a small document that does what the
// browser does (dialog focus, events, canvases, decoding):
// node --test apps/oi/tests/js/image_editor.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '../../../../static/js/oi');

// The errors the browser would report: a listener that throws does not
// stop the code that dispatched the event.
const pageErrors = [];
// The pixels each decoded file has, by file.
const pictures = new Map();
// What each canvas.toBlob of the browser was asked for.
const encoded = [];

/** Image of width x height with colour(x, y) -> [r, g, b] per pixel. */
function image(width, height, colour) {
  const data = new Uint8ClampedArray(width * height * 4);
  for (let y = 0, o = 0; y < height; y++) {
    for (let x = 0; x < width; x++, o += 4) {
      data.set([...colour(x + 0.5, y + 0.5), 255], o);
    }
  }
  return {width, height, data};
}

/** Cover art: colour waves that change at every pixel. */
function art(x, y) {
  return [128 + 100 * Math.sin(x / 8) * Math.cos(y / 10),
          128 + 100 * Math.sin((x + y) / 14),
          128 + 100 * Math.cos(x / 10 - y / 8)];
}

/** An element: classes, attributes, listeners, focus. */
function element(fields) {
  const classes = new Set();
  const attributes = {};
  const listeners = {};
  const node = Object.assign({
    style: {},
    dataset: {},
    disabled: false,
    textContent: '',
    value: '',
    classList: {
      add: (name) => classes.add(name),
      remove: (name) => classes.delete(name),
      contains: (name) => classes.has(name),
      toggle: (name, on) => (on ? classes.add(name) : classes.delete(name)),
    },
    setAttribute(name, value) {
      attributes[name] = String(value);
    },
    getAttribute: (name) => (name in attributes ? attributes[name] : null),
    removeAttribute(name) {
      delete attributes[name];
    },
    addEventListener(type, listener) {
      (listeners[type] = listeners[type] || []).push(listener);
    },
    dispatchEvent(event) {
      for (const listener of listeners[event.type] || []) {
        try {
          listener.call(node, event);
        } catch (error) {
          pageErrors.push(error);
        }
      }
      return !event.defaultPrevented;
    },
    focus() {
      const before = document.activeElement;
      if (before === node) {
        return;
      }
      document.activeElement = node;
      if (before) {
        before.dispatchEvent(new Event('blur'));
      }
      node.dispatchEvent(new Event('focus'));
    },
  }, fields);
  return node;
}

/** A canvas that draws from the decoded picture as the browser would. */
function canvas() {
  let source = null;
  let box = null;
  const node = {width: 0, height: 0};
  const context = {
    fillRect() {},
    drawImage(picture, ...args) {
      source = picture;
      box = args.slice(0, 4);
    },
    getImageData(x, y, w, h) {
      const data = new Uint8ClampedArray(w * h * 4);
      for (let v = 0; v < h; v++) {
        const from = ((box[1] + v) * source.width + box[0]) * 4;
        data.set(source.data.subarray(from, from + w * 4), v * w * 4);
      }
      return {width: w, height: h, data};
    },
    createImageData: (w, h) =>
      ({width: w, height: h, data: new Uint8ClampedArray(w * h * 4)}),
    putImageData() {},
  };
  node.getContext = () => context;
  node.toBlob = function (done, type, quality) {
    encoded.push({type, quality, width: node.width, height: node.height});
    done(new Blob(['encoded'], {type}));
  };
  return node;
}

// The browser's globals the three scripts use.
global.window = {
  PointerEvent: function PointerEvent() {},
  devicePixelRatio: 2,
  addEventListener() {},
  localStorage: null,
};
global.document = {
  activeElement: null,
  addEventListener() {},
  querySelector: () => null,
  createElement: () => canvas(),
};
global.DataTransfer = class {
  /** The browser's DataTransfer: files added to it. */
  constructor() {
    this.files = [];
    this.items = {add: (file) => this.files.push(file)};
  }
};
global.DOMPoint = class {
  /** A point; matrixTransform applies a 2D matrix. */
  constructor(x, y) {
    Object.assign(this, {x, y});
  }

  matrixTransform(m) {
    return new DOMPoint(m.a * this.x + m.c * this.y + m.e,
                        m.b * this.x + m.d * this.y + m.f);
  }
};
global.ImageData = function (width, height) {
  Object.assign(this, {width, height,
                       data: new Uint8ClampedArray(width * height * 4)});
};
global.createImageBitmap = async (file) =>
  Object.assign({close() {}}, pictures.get(file));

for (const name of ['cover_trim.js', 'image_upload.js', 'image_editor.js']) {
  vm.runInThisContext(fs.readFileSync(path.join(STATIC, name), 'utf8'),
                      {filename: name});
}

/** A localStorage of the browser, kept in a Map, with the given items. */
function storage(items) {
  const map = new Map(Object.entries(items || {}));
  return {
    map,
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: (key) => map.delete(key),
  };
}

/**
 * The cover page: the upload card with its Image Output group and the
 * editor dialog, wired by the page's scripts. The dialog does the
 * browser's focusing steps: showModal focuses Trim (autofocus) if it can
 * take focus, else the first element that can, in the template's order;
 * close puts the focus back where it was. stored: the items of the
 * localStorage when the page loads.
 */
function coverPage(stored) {
  pageErrors.length = 0;
  encoded.length = 0;
  document.activeElement = null;
  window.localStorage = storage(stored);
  const quality = element({value: 'lossless'});
  const trim = element({value: '0'});
  const settings = element({
    querySelector: (s) => ({'[data-upload=quality]': quality,
                            '[data-upload=trim]': trim})[s],
  });
  const scanInput = element({files: []});
  // The Image Output group is in the dialog, not in the card (the user,
  // 2026-12-16: "metti Quality e Trim Edges dentro la finestra Trim the
  // cover").
  const card = element({
    querySelector: (s) => ({'input[type=file]': scanInput})[s] || null,
  });
  const hint = element();
  const button = element({
    title: 'Open',
    closest: () => card,
    querySelector: () => hint,
  });
  button.dataset.editorTitle = 'Trim or rotate the image';
  document.querySelector = (s) =>
    (s === '[data-editor-title]' ? button : null);

  const ctm = {a: 1, b: 0, c: 0, d: 1, e: 0, f: 0};
  ctm.inverse = () => ctm;
  const stage = element({
    getBoundingClientRect: () => ({left: 0, top: 0, width: 800,
                                   height: 800}),
  });
  const parts = {
    status: [element()],
    view: [element({parentElement: stage})],
    cage: [element({getScreenCTM: () => ctm})],
    image: [element()],
    mask: [element()],
    quad: [element(), element()],
    handle: [element(), element(), element(), element()],
    loupe: [element()],
    cross: [element(), element()],
    result: [element(Object.assign(canvas(), {
      parentElement: {clientWidth: 800, clientHeight: 800},
    }))],
    left: [element()],
    right: [element()],
    exit: [element()],
    apply: [element()],
  };
  const dialog = element({
    open: false,
    querySelectorAll: (s) => parts[/data-editor="(\w+)"/.exec(s)[1]],
    querySelector: (s) => ({'[data-upload=settings]': settings,
                            '[data-upload=quality]': quality,
                            '[data-upload=trim]': trim})[s] || null,
  });
  dialog.dataset.shown = 'flex';
  let opener = null;
  const shown = (node) => !node.classList.contains('hidden');
  dialog.showModal = function () {
    dialog.open = true;
    opener = document.activeElement;
    const view = parts.view[0];
    const order = parts.apply.concat(
      shown(view) ? parts.handle : [], parts.left, parts.right, parts.exit,
      parts.apply);
    const first = order.find((node) => !node.disabled);
    if (first) {
      first.focus();
    }
  };
  dialog.close = function () {
    if (dialog.open) {
      dialog.open = false;
      dialog.dispatchEvent(new Event('close'));
      if (opener) {
        opener.focus();
      } else {
        document.activeElement = null;
      }
    }
  };
  setupImageEditor(dialog);
  const page = {card, scanInput, quality, trim, settings, dialog,
                part: (name) => parts[name][0]};
  return page;
}

/** A file of the user, decoded by the browser as picture. */
function file(name, picture) {
  const chosen = new File(['scan'], name, {type: 'image/png'});
  pictures.set(chosen, picture);
  return chosen;
}

/** Waits until done() is true; fails after 10 s. */
async function until(done, what) {
  for (let n = 0; n < 1000 && !done(); n++) {
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  assert.ok(done(), 'waited for ' + what);
}

/** Chooses chosen in the card, as the picker does. */
function choose(page, chosen) {
  page.scanInput.files = [chosen];
  page.scanInput.dispatchEvent(new Event('change'));
}

/** Clicks the card's preview button; waits until the editor is ready. */
async function openEditor(page) {
  page.card.dispatchEvent(new Event('imageupload:open', {cancelable: true}));
  const status = page.part('status');
  await until(() => /Drag the corners|larger than/.test(status.textContent),
              'the editor ready');
}

/** Sets a field of the Image Output group as the user does. */
function setField(field, value) {
  field.value = value;
  field.dispatchEvent(new Event('change'));
}

/** Clicks Trim; waits until the dialog closes. */
async function clickTrim(page) {
  page.part('apply').dispatchEvent(new Event('click'));
  await until(() => !page.dialog.open, 'the dialog closed');
}

// Proves the editor opens on a second file after Trim on a first one
// with no page error. Trim leaves its button disabled; on the next
// showModal the browser then focuses a corner handle, whose focus
// listener ran before the second file's corners were found (S743 F5).
test('editor: a second file after Trim opens with no page error',
     async () => {
       const page = coverPage();
       setField(page.trim, '2');
       choose(page, file('first.png', image(64, 80, art)));
       await openEditor(page);
       await clickTrim(page);
       assert.deepStrictEqual(pageErrors, [], 'after Trim');

       choose(page, file('second.png', image(48, 60, art)));
       await openEditor(page);
       assert.deepStrictEqual(pageErrors.map(String), []);
     });

// The Image Output group (decision of 2026-12-12): what Quality and Trim
// Edges make of the file Trim puts in the card (S743 F1).

/** The file now in the card's input: name, type and the same object. */
function chosenFile(page) {
  const [now] = page.scanInput.files;
  return {name: now.name, type: now.type, file: now};
}

// Proves the group is shown once the editor is wired, with the
// remembered choice in its fields, and that a new choice is kept, Trim
// Edges as it is read.
test('settings: shown, filled from storage, every change kept', () => {
  const page = coverPage({'gcd.cover.quality': '80', 'gcd.cover.trim': '3'});
  assert.strictEqual(page.settings.classList.contains('hidden'), false);
  assert.deepStrictEqual([page.quality.value, String(page.trim.value)],
                         ['80', '3']);
  const kept = window.localStorage.map;
  setField(page.quality, '95');
  assert.strictEqual(kept.get('gcd.cover.quality'), '95');
  setField(page.trim, '250');
  assert.strictEqual(String(page.trim.value), '100');
  assert.strictEqual(kept.get('gcd.cover.trim'), '100');
  assert.deepStrictEqual(pageErrors, []);
});

/** A key pressed in field; true when the browser's default runs. */
function press(field, key) {
  return field.dispatchEvent(
    Object.assign(new Event('keydown', {cancelable: true}), {key}));
}

// Proves Enter in Trim Edges only confirms the value: its default, the
// form's submit with the scan not yet trimmed, is prevented, and the
// value is shown as it is read and kept. Other keys keep their default.
test('settings: Enter in Trim Edges does not submit the form', () => {
  const page = coverPage();
  page.trim.value = '3.6';
  assert.strictEqual(press(page.trim, '5'), true, 'a digit is typed');
  assert.strictEqual(press(page.trim, 'Enter'), false, 'the form submits');
  assert.strictEqual(String(page.trim.value), '4');
  assert.strictEqual(window.localStorage.map.get('gcd.cover.trim'), '4');
  assert.deepStrictEqual(pageErrors, []);
});

// Proves Trim keeps the chosen file, not encoded again, when there is
// nothing to do: the whole frame, no turn, Trim Edges 0.
test('editor: the whole frame with Trim Edges 0 keeps the file', async () => {
  const page = coverPage();
  const scan = file('cover.png', image(64, 80, art));
  choose(page, scan);
  await openEditor(page);
  await clickTrim(page);
  assert.strictEqual(chosenFile(page).file, scan);
  assert.deepStrictEqual(encoded, []);
  assert.deepStrictEqual(pageErrors, []);
});

// Proves Trim Edges alone is something to do: the whole frame with 5 px
// gives a PNG (Lossless) 5 px smaller on each side, named .png.
test('editor: Trim Edges alone gives a Lossless PNG less 5 px a side',
     async () => {
       const page = coverPage();
       setField(page.trim, '5');
       choose(page, file('cover.jpeg', image(64, 80, art)));
       await openEditor(page);
       await clickTrim(page);
       assert.deepStrictEqual(encoded, [{type: 'image/png',
                                         quality: undefined,
                                         width: 54, height: 70}]);
       const {name, type} = chosenFile(page);
       assert.deepStrictEqual([name, type], ['cover.png', 'image/png']);
       assert.deepStrictEqual(pageErrors, []);
     });

// Proves JPEG 80% reaches the encoder as image/jpeg at 0.8, with Trim
// Edges 3, and the file is named .jpg with the JPEG type.
test('editor: JPEG 80% and Trim Edges 3 give a .jpg at 0.8', async () => {
  const page = coverPage();
  setField(page.quality, '80');
  setField(page.trim, '3');
  choose(page, file('cover.png', image(64, 80, art)));
  await openEditor(page);
  await clickTrim(page);
  assert.deepStrictEqual(encoded, [{type: 'image/jpeg', quality: 0.8,
                                    width: 58, height: 74}]);
  const {name, type} = chosenFile(page);
  assert.deepStrictEqual([name, type], ['cover.jpg', 'image/jpeg']);
  assert.deepStrictEqual(pageErrors, []);
});

// Proves the Result pane shows the trimmed cover: 64 x 80 less 20 px a
// side is 24 x 40, drawn at half size where a canvas pixel takes two
// screen pixels (devicePixelRatio 2).
test('editor: the Result pane has the trimmed size', async () => {
  const page = coverPage();
  setField(page.trim, '20');
  choose(page, file('cover.png', image(64, 80, art)));
  await openEditor(page);
  const result = page.part('result');
  assert.deepStrictEqual([result.width, result.height], [12, 20]);
  assert.strictEqual(result.classList.contains('hidden'), false);
  assert.deepStrictEqual(pageErrors, []);
});

// Proves a Trim Edges the cover cannot hold is said, Trim is disabled
// and the Result pane hidden: 2 x 32 is the 64 px width.
test('editor: a Trim Edges larger than the cover disables Trim',
     async () => {
       const page = coverPage();
       setField(page.trim, '32');
       choose(page, file('cover.png', image(64, 80, art)));
       await openEditor(page);
       assert.strictEqual(page.part('status').textContent,
                          'Trim Edges is larger than the cover; lower it.');
       assert.strictEqual(page.part('apply').disabled, true);
       assert.strictEqual(page.part('result').classList.contains('hidden'),
                          true);
       assert.deepStrictEqual(pageErrors, []);
     });

// Proves Trim Edges changed in the open dialog redraws the Result pane
// at once: 2 x 32 is the 64 px width, then 20 px a side gives 24 x 40
// at half size (devicePixelRatio 2).
test('editor: Trim Edges changed in the dialog redraws the Result',
     async () => {
       const page = coverPage();
       choose(page, file('cover.png', image(64, 80, art)));
       await openEditor(page);
       setField(page.trim, '32');
       assert.strictEqual(page.part('apply').disabled, true);
       assert.strictEqual(page.part('result').classList.contains('hidden'),
                          true);
       setField(page.trim, '20');
       const result = page.part('result');
       assert.strictEqual(page.part('apply').disabled, false);
       assert.deepStrictEqual([result.width, result.height], [12, 20]);
       assert.deepStrictEqual(pageErrors, []);
     });

// Proves Trim does nothing while a corner is dragged, as from the
// keyboard during the drag: Result still shows the corners before the
// drag, so the file would differ from it. Once the drag ends, Trim works.
test('editor: Trim during a corner drag keeps the file', async () => {
  const page = coverPage();
  const scan = file('cover.png', image(64, 80, art));
  choose(page, scan);
  await openEditor(page);
  const handle = page.part('handle');
  handle.setPointerCapture = () => {};
  const at = [Number(handle.getAttribute('cx')),
              Number(handle.getAttribute('cy'))];
  const pointer = (type) => Object.assign(new Event(type, {cancelable: true}),
                                          {pointerId: 1, clientX: at[0] + 6,
                                           clientY: at[1] + 6});
  handle.dispatchEvent(pointer('pointerdown'));
  handle.dispatchEvent(pointer('pointermove'));
  assert.strictEqual(Number(handle.getAttribute('cx')), at[0] + 6);
  page.part('apply').dispatchEvent(new Event('click'));
  assert.strictEqual(page.dialog.open, true);
  assert.strictEqual(page.part('apply').disabled, false);
  assert.strictEqual(chosenFile(page).file, scan);
  handle.dispatchEvent(pointer('pointerup'));
  await clickTrim(page);
  assert.strictEqual(encoded.length, 1);
  assert.deepStrictEqual(pageErrors, []);
});

// Proves the user's request of 2026-12-16: a corner clicked with the mouse
// then moves with the arrow keys, with no Tab first, and the loupe shows
// while it moves, so the corner can be centred in it; the dialog's hint
// says so.
test('editor: a clicked corner moves with the arrows, loupe shown',
     async () => {
       const page = coverPage();
       choose(page, file('cover.png', image(64, 80, art)));
       await openEditor(page);
       assert.match(page.part('status').textContent, /arrow keys/);
       const handles = page.dialog.querySelectorAll('[data-editor="handle"]');
       const handle = handles[2];
       handle.setPointerCapture = () => {};
       const at = [Number(handle.getAttribute('cx')),
                   Number(handle.getAttribute('cy'))];
       const pointer = (type) => Object.assign(
         new Event(type, {cancelable: true}),
         {pointerId: 1, clientX: at[0], clientY: at[1]});
       handle.dispatchEvent(pointer('pointerdown'));
       handle.dispatchEvent(pointer('pointerup'));
       const loupe = page.part('loupe');
       loupe.classList.add('hidden');

       handle.dispatchEvent(Object.assign(
         new Event('keydown', {cancelable: true}), {key: 'ArrowLeft'}));
       handle.dispatchEvent(Object.assign(
         new Event('keydown', {cancelable: true}),
         {key: 'ArrowUp', shiftKey: true}));

       assert.strictEqual(document.activeElement, handle);
       assert.strictEqual(Number(handle.getAttribute('cx')), at[0] - 1);
       assert.strictEqual(Number(handle.getAttribute('cy')), at[1] - 10);
       assert.strictEqual(loupe.classList.contains('hidden'), false);
       assert.deepStrictEqual(pageErrors, []);
     });

/**
 * The upload card as the page wires it on load, by setupImageUpload:
 * its file input, preview parts and Image Output group. stored: the
 * items of the localStorage when the page loads.
 */
function uploadCard(stored) {
  pageErrors.length = 0;
  // The browser's DataTransfer, which the card needs to take a file.
  window.DataTransfer = DataTransfer;
  window.localStorage = storage(stored);
  const quality = element({value: 'lossless'});
  const trim = element({value: '0'});
  const settings = element({
    querySelector: (s) => ({'[data-upload=quality]': quality,
                            '[data-upload=trim]': trim})[s],
  });
  const parts = {
    'input[type=file]': element({files: []}),
    '[data-upload=choose]': element(),
    '[data-upload=selected]': element(),
    '[data-upload=open]': element(),
    '[data-upload=preview]': element(),
    '[data-upload=name]': element(),
    '[data-upload=info]': element(),
    '[data-upload=change]': element(),
    '[data-upload=settings]': settings,
  };
  const card = element({
    closest: () => null,
    querySelector: (s) => parts[s] || null,
  });
  setupImageUpload(card);
  return {card, quality, trim};
}

// Proves the page's own wiring of the card fills Quality and Trim Edges
// from the storage and keeps a new choice: setupImageUpload sets up the
// Image Output group of the card it wires.
test('card: wiring the upload card fills and keeps the output settings',
     () => {
       const page = uploadCard({'gcd.cover.quality': '80',
                                'gcd.cover.trim': '3'});
       assert.deepStrictEqual([page.quality.value, String(page.trim.value)],
                              ['80', '3']);
       setField(page.quality, '95');
       assert.strictEqual(window.localStorage.map.get('gcd.cover.quality'),
                          '95');
       assert.deepStrictEqual(pageErrors, []);
     });
