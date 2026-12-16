// Tests of the output settings of static/js/oi/image_upload.js: Quality
// and Trim Edges chosen by the user and remembered in the browser, with
// defaults Lossless and 0 px, so that the upload loses and cuts nothing
// unless asked:
// node --test apps/oi/tests/js/image_upload.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert');

// The script wires its cards on DOMContentLoaded; outside a browser the
// listener is only taken, never called.
global.document = global.document || {addEventListener() {}};
const U = require('../../../../static/js/oi/image_upload.js');

const QUALITY = 'gcd.cover.quality';
const TRIM = 'gcd.cover.trim';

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

/** Runs body with console.warn recorded; returns the warnings. */
function warnings(body) {
  const saved = console.warn, seen = [];
  console.warn = (...args) => seen.push(args);
  try {
    body();
  } finally {
    console.warn = saved;
  }
  return seen;
}

/** Fails on an assertion, not a TypeError, while name is not exported. */
function exported(name) {
  assert.strictEqual(typeof U[name], 'function',
                     `image_upload.js exports ${name}`);
  return U[name];
}

// Proves the five choices of Quality and what reaches the encoder:
// Lossless is PNG with no quality, the others JPEG at their share.
test('coverOutput: Lossless is PNG, the percentages JPEG', () => {
  const coverOutput = exported('coverOutput');
  assert.deepStrictEqual(coverOutput('lossless'),
                         {type: 'image/png', quality: undefined,
                          extension: '.png'});
  for (const [value, quality] of [['95', 0.95], ['90', 0.9], ['80', 0.8],
                                  ['70', 0.7]]) {
    assert.deepStrictEqual(coverOutput(value),
                           {type: 'image/jpeg', quality, extension: '.jpg'},
                           value);
  }
  // Only a code error gives another value: no silent fallback.
  assert.throws(() => coverOutput('100'));
});

// Proves Trim Edges is read as whole pixels from 0 to 100.
test('trimPixels: whole pixels, 0 to 100, 0 when not a number', () => {
  const trimPixels = exported('trimPixels');
  for (const [text, pixels] of [['', 0], ['abc', 0], ['3.6', 4], ['-2', 0],
                                ['250', 100], ['7', 7]]) {
    assert.strictEqual(trimPixels(text), pixels, `'${text}'`);
  }
});

// Proves the remembered choice: defaults Lossless and 0 when nothing is
// stored, the stored values otherwise.
test('readSettings: defaults on an empty storage, else the stored', () => {
  const readSettings = exported('readSettings');
  assert.deepStrictEqual(readSettings(storage()),
                         {quality: 'lossless', trim: 0});
  assert.deepStrictEqual(readSettings(storage({[QUALITY]: '80',
                                               [TRIM]: '3'})),
                         {quality: '80', trim: 3});
});

// Proves a stored value outside the allowed ones is said, removed and
// replaced by the default.
test('readSettings: a value not allowed is removed with a warning', () => {
  const readSettings = exported('readSettings');
  for (const key of [QUALITY, TRIM]) {
    const store = storage({[key]: 'x'});
    let settings;
    const seen = warnings(() => {
      settings = readSettings(store);
    });
    assert.deepStrictEqual(settings, {quality: 'lossless', trim: 0}, key);
    assert.strictEqual(store.map.has(key), false, key);
    assert.ok(seen.length >= 1, `console.warn for ${key}`);
  }
});

// Proves the page works without memory where the storage throws
// (storage disabled, private mode): defaults and a warning.
test('readSettings: a storage that throws gives the defaults', () => {
  const readSettings = exported('readSettings');
  const broken = {
    getItem() {
      throw new Error('storage disabled');
    },
    setItem() {
      throw new Error('storage disabled');
    },
    removeItem() {
      throw new Error('storage disabled');
    },
  };
  let settings;
  const seen = warnings(() => {
    settings = readSettings(broken);
  });
  assert.deepStrictEqual(settings, {quality: 'lossless', trim: 0});
  assert.ok(seen.length >= 1, 'console.warn');
});

// Proves the reset: choosing Lossless and 0 removes both keys; another
// choice is stored as text.
test('saveSettings: defaults remove the keys, others are stored', () => {
  const saveSettings = exported('saveSettings');
  const store = storage({[QUALITY]: '80', [TRIM]: '3'});
  saveSettings(store, {quality: 'lossless', trim: 0});
  assert.deepStrictEqual([...store.map.keys()], []);

  saveSettings(store, {quality: '70', trim: 5});
  assert.strictEqual(store.getItem(QUALITY), '70');
  assert.strictEqual(store.getItem(TRIM), '5');
});

// Proves the stored Trim Edges keeps the bound of the field: 100 is
// read, 101 is removed with a warning and gives the default.
test('readSettings: a stored trim above 100 is removed', () => {
  const readSettings = exported('readSettings');
  assert.deepStrictEqual(readSettings(storage({[TRIM]: '100'})),
                         {quality: 'lossless', trim: 100});
  const store = storage({[TRIM]: '101'});
  let settings;
  const seen = warnings(() => {
    settings = readSettings(store);
  });
  assert.deepStrictEqual(settings, {quality: 'lossless', trim: 0});
  assert.strictEqual(store.map.has(TRIM), false);
  assert.ok(seen.length >= 1, 'console.warn');
});

// Proves the stored Trim Edges is whole pixels written as the field
// writes them: a fraction, a sign or a unit is removed with a warning.
test('readSettings: a stored trim that is not whole pixels is removed',
     () => {
  const readSettings = exported('readSettings');
  for (const text of ['1.5', '-3', '+3', '3px', ' 3']) {
    const store = storage({[TRIM]: text});
    let settings;
    const seen = warnings(() => {
      settings = readSettings(store);
    });
    assert.deepStrictEqual(settings, {quality: 'lossless', trim: 0}, text);
    assert.strictEqual(store.map.has(TRIM), false, text);
    assert.ok(seen.length >= 1, `console.warn for ${text}`);
  }
});

/** A card whose Image Output fields hold quality and trim. */
function card(quality, trim) {
  const fields = {'[data-upload=quality]': {value: quality},
                  '[data-upload=trim]': {value: trim}};
  return {querySelector: (selector) => fields[selector]};
}

// Proves what the editor is given is what the card's fields say now:
// Quality as coverOutput reads it, Trim Edges as trimPixels reads it.
test('uploadSettings: the fields of the card, as the encoder reads them',
     () => {
       const uploadSettings = exported('uploadSettings');
       assert.deepStrictEqual(uploadSettings(card('lossless', '0')),
                              {type: 'image/png', quality: undefined,
                               extension: '.png', trim: 0});
       assert.deepStrictEqual(uploadSettings(card('90', '3.6')),
                              {type: 'image/jpeg', quality: 0.9,
                               extension: '.jpg', trim: 4});
       assert.deepStrictEqual(uploadSettings(card('70', '250')).trim, 100);
     });
