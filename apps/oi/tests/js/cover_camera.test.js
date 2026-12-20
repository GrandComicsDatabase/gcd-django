// Tests of the camera of the cover upload page, static/js/oi/cover_camera.js,
// from the decisions of 2026-12-12 (Use Photo encodes with the Quality the
// user chose in the Image Output group) and 2026-12-16 (that group lives
// only in the "Trim the cover" dialog, #image_editor, and the camera leaves
// its hidden state alone). The real static/js/oi/image_upload.js is loaded
// with it, as the page loads them, on a small document that does what the
// browser does (camera, canvas, file field; an error in a listener is
// reported, not thrown to the caller):
// node --test apps/oi/tests/js/cover_camera.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '../../../../static/js/oi');

// The errors the page reported: those thrown in its listeners and in its
// callbacks of the device list, as a browser's console would show them.
const reported = [];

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
      (listeners[event.type] || []).forEach((listener) => {
        try {
          listener(event);
        } catch (error) {
          reported.push(error);
        }
      });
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
 * its card (with no Image Output group of its own), the "Trim the cover"
 * dialog #image_editor holding the page's one Image Output group set to
 * quality and trim and hidden as the dialog is, and the modal of
 * templates/oi/bits/cover_camera.html. Loads image_upload.js and
 * cover_camera.js in it and runs their DOMContentLoaded listeners.
 * @param {string} quality the value of Quality
 * @param {string} trim the value of Trim Edges
 * @param {string[]} kinds the kinds of device the browser lists
 * @param {function(): Promise} play what video.play() of each modal gives;
 *     by default it starts at once
 */
function page(quality, trim, kinds, play = () => Promise.resolve()) {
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
  // The group finds its own Quality and Trim Edges.
  fields.settings.querySelector = (selector) => {
    const name = /^\[data-upload=(quality|trim)\]$/.exec(selector);
    return name ? fields[name[1]] : null;
  };
  const dialog = element({
    id: 'image_editor',
    querySelector: (selector) => (selector === '[data-upload=settings]' ?
                                  fields.settings : null),
  });
  // The card holds the file field, not the group.
  const card = element({querySelector: () => null});
  const input = element({
    id: 'id_scan',
    files: [],
    closest: (selector) => (selector === '[data-image-upload]' ? card :
                            null),
  });
  input.addEventListener('change', (event) => changes.push(event));
  const button = element({dataset: {cameraFor: 'id_scan'}});
  button.classList.add('hidden');

  // The modals opened, the last one on top.
  const modals = [];
  let buttons = [];

  /**
   * A new modal of cover_camera.html, as each open clones the template:
   * its buttons and steps, only "starting" shown.
   * @return {Object} the modal
   */
  function cloneModal() {
    const own = ['take', 'use', 'retake', 'cancel'].map(
      (name) => element({dataset: {camera: name}, tagName: 'BUTTON'}));
    const steps = ['starting', 'denied', 'failed'].map(
      (when) => element({dataset: {when}}));
    own.slice(0, 3).forEach((node, index) => {
      node.dataset.when = ['live', 'taken', 'taken'][index];
    });
    steps.concat(own).forEach((node) => {
      if (node.dataset.when && node.dataset.when !== 'starting') {
        node.classList.add('hidden');
      }
    });
    const video = element({
      videoWidth: 64,
      videoHeight: 48,
      play,
      pause() {},
    });
    const modal = element({
      steps: steps.concat(own),
      querySelector(selector) {
        if (selector === 'video') {
          return video;
        }
        return own.find((node) => selector === 'button[data-camera=' +
                        node.dataset.camera + ']') || null;
      },
      querySelectorAll(selector) {
        if (selector === '[data-when]') {
          return steps.concat(own).filter((node) => node.dataset.when);
        }
        const name = /^\[data-camera=(\w+)\]$/.exec(selector);
        return own.filter((node) => name && node.dataset.camera ===
                          name[1]);
      },
      remove() {
        this.removed = true;
      },
    });
    modals.push(modal);
    buttons = own;
    return modal;
  }
  const template = {content: {firstElementChild: {cloneNode: cloneModal}}};

  const loaded = [];
  const document = {
    body: {appendChild() {}},
    getElementById: (id) => ({id_scan: input, cover_camera: template,
                              image_editor: dialog})[id] || null,
    // The group is in the document once, inside the dialog.
    querySelector: (selector) => ([
      '[data-upload=settings]', '#image_editor [data-upload=settings]',
      'dialog [data-upload=settings]'].includes(selector) ?
      fields.settings : null),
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
    // The list comes later, as the browser's promise does; an error in the
    // callback is reported, as the console shows a failed promise.
    enumerateDevices: () => ({
      then(listed) {
        setTimeout(() => {
          try {
            listed(kinds.map((kind) => ({kind})));
          } catch (error) {
            reported.push(error);
          }
        }, 0);
      },
    }),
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
  reported.length = 0;
  return {context, input, button, fields, encoded, sizes, changes, tap,
          modals};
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

// Proves that Use Photo encodes as the dialog's Quality says at that moment:
// Lossless (the default) is a PNG with no quality, not the old JPEG at 70%.
test('Use Photo: Lossless gives cover-photo.png', async () => {
  const current = page('lossless', '0', ['videoinput']);

  await takeAndUse(current);

  assert.deepStrictEqual(reported, []);
  assert.deepStrictEqual(current.encoded,
                         [{type: 'image/png', quality: undefined}]);
  assert.strictEqual(current.input.files.length, 1);
  assert.strictEqual(current.input.files[0].name, 'cover-photo.png');
  assert.strictEqual(current.input.files[0].type, 'image/png');
  assert.strictEqual(current.changes.length, 1);
  assert.strictEqual(current.changes[0].bubbles, true);
});

// Proves that a JPEG choice of the dialog reaches the encoder with its own
// share and gives a .jpg, for each of the percentages.
test('Use Photo: a JPEG choice gives cover-photo.jpg', async () => {
  for (const [value, share] of [['95', 0.95], ['80', 0.8], ['70', 0.7]]) {
    const current = page(value, '0', ['videoinput']);

    await takeAndUse(current);

    assert.deepStrictEqual(reported, [], value);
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

// Proves that where the browser lists a camera, its button shows and the
// Image Output group stays as the dialog keeps it: it is shown with the
// "Trim the cover" dialog, not by the camera.
test('setupCoverCamera: a camera shows its button only', async () => {
  const current = page('lossless', '0', ['audioinput', 'videoinput']);
  await settle();

  assert.deepStrictEqual(reported, []);
  assert.strictEqual(current.button.classList.contains('hidden'), false);
  assert.strictEqual(current.fields.settings.classList.contains('hidden'),
                     true);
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

/**
 * The steps a modal shows: the data-when of its elements not hidden.
 * @param {Object} modal a modal of the page
 * @return {string[]}
 */
function shownSteps(modal) {
  return modal.steps.filter((node) => node.dataset.when &&
                            !node.classList.contains('hidden'))
    .map((node) => node.dataset.when);
}

// Proves that a camera which starts to play only after Cancel does not
// change the next modal: its video.play() ends while the second modal still
// waits for its own camera, and the second modal keeps "Starting the
// camera...", with no Take Photo and no camera behind it.
test('open: a late play() of a closed modal leaves the next one', async () => {
  let firstPlays;
  const plays = [new Promise((resolve) => {
    firstPlays = resolve;
  }), new Promise(() => {})];
  const current = page('lossless', '0', ['videoinput'], () => plays.shift());
  current.button.click();
  await settle();
  current.tap('cancel');
  current.button.click();
  await settle();

  firstPlays();
  await settle();

  assert.deepStrictEqual(reported, []);
  assert.strictEqual(current.modals.length, 2);
  assert.deepStrictEqual(shownSteps(current.modals[1]), ['starting']);
});
