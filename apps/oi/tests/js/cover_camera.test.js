// Tests of the camera of the cover upload page, static/js/oi/cover_camera.js,
// from the decision of 2026-12-12 (quality and trim chosen by the user in
// the card's Image Output group; the camera reads the same fields when it
// encodes on Use Photo). The real static/js/oi/image_upload.js is loaded
// with it, as the page loads them, on a small document that does what the
// browser does (camera, canvas, file field):
// node --test apps/oi/tests/js/cover_camera.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '../../../../static/js/oi');

/** An element: classes, listeners, focus; fields are added to it. */
function element(fields) {
  const classes = new Set();
  const listeners = {};
  return Object.assign({
    dataset: {},
    value: '',
    classList: {
      add: (name) => classes.add(name),
      remove: (name) => classes.delete(name),
      contains: (name) => classes.has(name),
      toggle: (name, on) => (on ? classes.add(name) : classes.delete(name)),
    },
    addEventListener(type, listener) {
      (listeners[type] = listeners[type] || []).push(listener);
    },
    dispatchEvent(event) {
      (listeners[event.type] || []).forEach((listener) => listener(event));
      return true;
    },
    click() {
      this.dispatchEvent({type: 'click'});
    },
    focus() {},
  }, fields);
}

/** The DataTransfer of the browser: the files added to it. */
class FakeDataTransfer {
  constructor() {
    this.files = [];
    this.items = {add: (file) => this.files.push(file)};
  }
}

/**
 * The cover upload page with a camera: the camera button, the file field in
 * its card with the Image Output group set to quality and trim, and the
 * modal of templates/oi/bits/cover_camera.html. Loads image_upload.js and
 * cover_camera.js in it and runs their DOMContentLoaded listeners.
 * @param {string} quality the value of Quality
 * @param {string} trim the value of Trim Edges
 * @param {string[]} kinds the kinds of device the browser lists
 */
function page(quality, trim, kinds) {
  const encoded = [];
  // The size of each canvas when it was encoded.
  const sizes = [];
  const changes = [];
  const fields = {
    quality: element({value: quality}),
    trim: element({value: trim}),
    settings: element(),
  };
  fields.settings.classList.add('hidden');
  const card = element({
    querySelector(selector) {
      const name = /^\[data-upload=(\w+)\]$/.exec(selector);
      return name ? fields[name[1]] || null : null;
    },
  });
  const input = element({
    id: 'id_scan',
    files: [],
    closest: (selector) => (selector === '[data-image-upload]' ? card :
                            null),
  });
  input.addEventListener('change', (event) => changes.push(event));
  const button = element({dataset: {cameraFor: 'id_scan'}});
  button.classList.add('hidden');

  // The modal: the buttons and steps of cover_camera.html.
  const buttons = ['take', 'use', 'retake', 'cancel'].map(
    (name) => element({dataset: {camera: name}, tagName: 'BUTTON'}));
  const steps = ['starting', 'denied', 'failed'].map(
    (when) => element({dataset: {when}}));
  buttons.slice(0, 3).forEach((node, index) => {
    node.dataset.when = ['live', 'taken', 'taken'][index];
  });
  const video = element({
    videoWidth: 64,
    videoHeight: 48,
    play: () => Promise.resolve(),
    pause() {},
  });
  const modal = element({
    querySelector(selector) {
      if (selector === 'video') {
        return video;
      }
      return buttons.find((node) => selector === 'button[data-camera=' +
                          node.dataset.camera + ']') || null;
    },
    querySelectorAll(selector) {
      if (selector === '[data-when]') {
        return steps.concat(buttons).filter((node) => node.dataset.when);
      }
      const name = /^\[data-camera=(\w+)\]$/.exec(selector);
      return buttons.filter((node) => name && node.dataset.camera ===
                            name[1]);
    },
    remove() {
      this.removed = true;
    },
  });
  const template = {content: {firstElementChild: {cloneNode: () => modal}}};

  const loaded = [];
  const document = {
    body: {appendChild() {}},
    getElementById: (id) => ({id_scan: input, cover_camera: template})[id] ||
                            null,
    createElement: () => ({
      getContext: () => ({drawImage() {}}),
      toBlob(callback, type, share) {
        encoded.push({type, quality: share});
        sizes.push([this.width, this.height]);
        callback(new Blob(['photo'], {type}));
      },
    }),
    querySelectorAll: (selector) => (selector === '[data-camera-for]' ?
                                     [button] : []),
    addEventListener(type, listener) {
      if (type === 'DOMContentLoaded') {
        loaded.push(listener);
      }
    },
  };
  const navigator = {mediaDevices: {
    getUserMedia: () => Promise.resolve({getTracks: () => []}),
    enumerateDevices: () => Promise.resolve(kinds.map((kind) => ({kind}))),
  }};
  const context = {
    document, navigator, console, Blob, File, Event, Date, Promise,
    DataTransfer: FakeDataTransfer,
  };
  context.window = Object.assign(context, {addEventListener() {}});
  vm.createContext(context);
  for (const name of ['image_upload.js', 'cover_camera.js']) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, name), 'utf8'),
                    context, {filename: name});
  }
  // image_upload.js wires only [data-image-upload] cards: none listed here,
  // the card's own setup is tested in image_upload.test.js.
  loaded.forEach((listener) => listener());
  const tap = (name) => buttons.find(
    (node) => node.dataset.camera === name).click();
  return {context, input, button, fields, encoded, sizes, changes, tap};
}

/** Lets the promises of the page settle. */
function settle() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/** Opens the camera, takes a photo and uses it. */
async function takeAndUse(current) {
  current.button.click();
  await settle();
  current.tap('take');
  current.tap('use');
  await settle();
}

// Proves that Use Photo encodes as the card's Quality says at that moment:
// Lossless (the default) is a PNG with no quality, not the old JPEG at 70%.
test('Use Photo: Lossless gives cover-photo.png', async () => {
  const current = page('lossless', '0', ['videoinput']);

  await takeAndUse(current);

  assert.deepStrictEqual(current.encoded,
                         [{type: 'image/png', quality: undefined}]);
  assert.strictEqual(current.input.files.length, 1);
  assert.strictEqual(current.input.files[0].name, 'cover-photo.png');
  assert.strictEqual(current.input.files[0].type, 'image/png');
  assert.strictEqual(current.changes.length, 1);
  assert.strictEqual(current.changes[0].bubbles, true);
});

// Proves that a JPEG choice reaches the encoder with its own share and
// gives a .jpg, for each of the percentages.
test('Use Photo: a JPEG choice gives cover-photo.jpg', async () => {
  for (const [value, share] of [['95', 0.95], ['80', 0.8], ['70', 0.7]]) {
    const current = page(value, '0', ['videoinput']);

    await takeAndUse(current);

    assert.deepStrictEqual(current.encoded,
                           [{type: 'image/jpeg', quality: share}], value);
    assert.strictEqual(current.input.files[0].name, 'cover-photo.jpg');
    assert.strictEqual(current.input.files[0].type, 'image/jpeg');
  }
});

// Proves that the field is read when Use Photo is pressed, not when the
// page or the modal is opened.
test('Use Photo: reads Quality at the moment it encodes', async () => {
  const current = page('lossless', '0', ['videoinput']);
  current.button.click();
  await settle();
  current.tap('take');

  current.fields.quality.value = '90';
  current.tap('use');
  await settle();

  assert.deepStrictEqual(current.encoded,
                         [{type: 'image/jpeg', quality: 0.9}]);
});

// Proves the decision's point that Trim Edges does not cut the raw camera
// frame: the photo is encoded whole, whatever the trim; the editor cuts it.
test('Use Photo: Trim Edges does not cut the camera frame', async () => {
  const current = page('lossless', '7', ['videoinput']);

  await takeAndUse(current);

  assert.strictEqual(current.encoded.length, 1);
  // The canvas keeps the video's whole 64 x 48 frame.
  assert.deepStrictEqual(current.sizes, [[64, 48]]);
  assert.strictEqual(current.input.files[0].name, 'cover-photo.png');
});

// Proves that where the browser lists a camera, the camera shows the card's
// Image Output group along with its button, since Use Photo reads it.
test('setupCoverCamera: a camera shows the Image Output group', async () => {
  const current = page('lossless', '0', ['audioinput', 'videoinput']);
  await settle();

  assert.strictEqual(current.button.classList.contains('hidden'), false);
  assert.strictEqual(current.fields.settings.classList.contains('hidden'),
                     false);
});

// Proves that without a camera the group is left as it is: the camera does
// not show it, and does not hide it if the image editor showed it.
test('setupCoverCamera: no camera leaves the group as it is', async () => {
  const hidden = page('lossless', '0', ['audioinput']);
  await settle();
  assert.strictEqual(hidden.button.classList.contains('hidden'), true);
  assert.strictEqual(hidden.fields.settings.classList.contains('hidden'),
                     true);

  const shown = page('lossless', '0', ['audioinput']);
  shown.fields.settings.classList.remove('hidden');
  await settle();
  assert.strictEqual(shown.fields.settings.classList.contains('hidden'),
                     false);
});

// Proves handOverPhoto names and types the file as the output says.
test('handOverPhoto: the file is named and typed as the output', () => {
  const current = page('lossless', '0', []);
  const {handOverPhoto, coverOutput} = current.context;
  const blob = new Blob(['photo']);

  handOverPhoto(current.input, blob, coverOutput('lossless'));
  assert.strictEqual(current.input.files[0].name, 'cover-photo.png');
  assert.strictEqual(current.input.files[0].type, 'image/png');

  handOverPhoto(current.input, blob, coverOutput('70'));
  assert.strictEqual(current.input.files[0].name, 'cover-photo.jpg');
  assert.strictEqual(current.input.files[0].type, 'image/jpeg');
  assert.strictEqual(current.changes.length, 2);
});
