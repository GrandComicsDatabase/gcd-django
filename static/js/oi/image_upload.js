// Image upload card (templates/oi/bits/image_upload_card.html): preview of
// the selected or dropped image, with its dimensions and, where the card
// sets a minimum size, a warning below it. On the cover pages its Image
// Output group (Quality, Trim Edges) says what the image editor uploads;
// the choice is kept in the browser's localStorage, never sent.

// The values of Quality, the default first; and the localStorage keys.
const COVER_QUALITIES = ['lossless', '95', '90', '80', '70'];
const COVER_KEYS = {quality: 'gcd.cover.quality', trim: 'gcd.cover.trim'};
const COVER_DEFAULTS = {quality: 'lossless', trim: 0};

/**
 * Returns how the editor encodes the image for a value of Quality:
 * Lossless is PNG, the only lossless format every browser writes; the
 * percentages are JPEG at that quality.
 * @param {string} value one of COVER_QUALITIES
 * @returns {{type: string, quality: (number|undefined), extension: string}}
 */
function coverOutput(value) {
  'use strict';
  if (value === 'lossless') {
    return {type: 'image/png', quality: undefined, extension: '.png'};
  }
  if (!COVER_QUALITIES.includes(value)) {
    throw new Error('image_upload: no Quality ' + value);
  }
  return {type: 'image/jpeg', quality: Number(value) / 100,
          extension: '.jpg'};
}

/**
 * Returns the text of Trim Edges as whole pixels from 0 to 100; 0 when
 * it is not a number.
 * @param {string} text
 * @returns {number}
 */
function trimPixels(text) {
  'use strict';
  const pixels = Math.round(Number(text));
  return Number.isFinite(pixels) ? Math.min(100, Math.max(0, pixels)) : 0;
}

/**
 * Returns the remembered {quality, trim}, the defaults where nothing is
 * kept. A kept value that is not allowed is removed, with a warning; a
 * storage that cannot be read gives the defaults, with a warning.
 * @param {Storage} storage the browser's localStorage
 * @returns {{quality: string, trim: number}}
 */
function readSettings(storage) {
  'use strict';
  const settings = Object.assign({}, COVER_DEFAULTS);
  try {
    const quality = storage.getItem(COVER_KEYS.quality);
    const trim = storage.getItem(COVER_KEYS.trim);
    if (COVER_QUALITIES.includes(quality)) {
      settings.quality = quality;
    } else if (quality !== null) {
      console.warn('Image upload: Quality not allowed, removed:', quality);
      storage.removeItem(COVER_KEYS.quality);
    }
    if (/^\d+$/.test(trim) && Number(trim) <= 100) {
      settings.trim = Number(trim);
    } else if (trim !== null) {
      console.warn('Image upload: Trim Edges not allowed, removed:', trim);
      storage.removeItem(COVER_KEYS.trim);
    }
  } catch (error) {
    console.warn('Image upload: the output settings are not kept:', error);
    return Object.assign({}, COVER_DEFAULTS);
  }
  return settings;
}

/**
 * Keeps a value that is not the default and removes the key of a default
 * one, so that choosing Lossless and 0 leaves nothing in the storage.
 * Only the keys given are written: another cover page open at the same
 * time keeps the choice it made in the other field.
 * @param {Storage} storage the browser's localStorage
 * @param {{quality: (string|undefined), trim: (number|undefined)}} settings
 *   the fields that changed
 */
function saveSettings(storage, settings) {
  'use strict';
  try {
    Object.keys(settings).forEach(function (name) {
      if (settings[name] === COVER_DEFAULTS[name]) {
        storage.removeItem(COVER_KEYS[name]);
      } else {
        storage.setItem(COVER_KEYS[name], String(settings[name]));
      }
    });
  } catch (error) {
    console.warn('Image upload: the output settings are not kept:', error);
  }
}

/**
 * Returns what an Image Output group asks of an encoder now: the type,
 * quality and extension of coverOutput and the trim in pixels.
 * @param {HTMLElement} group the element with data-upload=settings; on
 *   the cover pages it is in the editor dialog of
 *   templates/oi/bits/image_editor.html, read by its Trim and by Use Photo
 *   of static/js/oi/cover_camera.js
 * @returns {{type: string, quality: (number|undefined), extension: string,
 *            trim: number}}
 */
function uploadSettings(group) {
  'use strict';
  const quality = group.querySelector('[data-upload=quality]');
  const trim = group.querySelector('[data-upload=trim]');
  return Object.assign(coverOutput(quality.value),
                       {trim: trimPixels(trim.value)});
}

/**
 * Puts the remembered choice in the fields of the Image Output group and
 * keeps every new one; Trim Edges shows the value as it is read, and
 * Enter there confirms it, never submitting the form.
 * @param {HTMLElement} group the element with data-upload=settings
 */
function setupUploadSettings(group) {
  'use strict';
  const quality = group.querySelector('[data-upload=quality]');
  const trim = group.querySelector('[data-upload=trim]');
  let storage = null;
  try {
    storage = window.localStorage;
  } catch (error) {
    console.warn('Image upload: the output settings are not kept:', error);
  }
  if (storage) {
    const saved = readSettings(storage);
    quality.value = saved.quality;
    trim.value = saved.trim;
  }
  /** Keeps the new Quality, and only it. */
  function qualityChanged() {
    if (storage) {
      saveSettings(storage, {quality: quality.value});
    }
  }
  /** Shows Trim Edges as it is read and keeps it, and only it. */
  function trimChanged() {
    trim.value = trimPixels(trim.value);
    if (storage) {
      saveSettings(storage, {trim: Number(trim.value)});
    }
  }
  quality.addEventListener('change', qualityChanged);
  trim.addEventListener('change', trimChanged);
  // Enter only confirms the value: its default would submit the form
  // before the editor's Trim has cut the scan.
  trim.addEventListener('keydown', function (event) {
    if (event.key === 'Enter') {
      event.preventDefault();
      trimChanged();
    }
  });
}

/**
 * Wires one upload card.
 * @param {HTMLElement} card the element with data-image-upload
 */
function setupImageUpload(card) {
  'use strict';

  // Only raster images are opened in a new tab: an SVG opened as a
  // same-origin document could run scripts.
  const RASTER = ['image/jpeg', 'image/png', 'image/gif', 'image/webp',
                  'image/bmp', 'image/avif'];

  const scanInput = card.querySelector('input[type=file]');
  // The element highlighted while a file is dragged over it.
  const section = card.closest('[data-dragging]') || card;
  if (!scanInput || !window.DataTransfer) {
    return;
  }
  const choose = card.querySelector('[data-upload=choose]');
  const selected = card.querySelector('[data-upload=selected]');
  const scanOpen = card.querySelector('[data-upload=open]');
  const scanPreview = card.querySelector('[data-upload=preview]');
  const scanName = card.querySelector('[data-upload=name]');
  const scanInfo = card.querySelector('[data-upload=info]');
  const scanWarning = card.querySelector('[data-upload=warning]');
  const changeButton = card.querySelector('[data-upload=change]');
  // Set only where the card has a minimum size.
  const minShortSide = Number(card.dataset.minShortSide);
  let scanUrl = null;
  let shownFile = null;
  // A card with its own Image Output group; the cover pages have theirs
  // in the editor dialog, which static/js/oi/image_editor.js wires.
  const settings = card.querySelector('[data-upload=settings]');
  if (settings) {
    setupUploadSettings(settings);
  }

  /**
   * Returns the class names listed in a data attribute of the element.
   * @param {HTMLElement} element
   * @param {string} name the attribute's key in `dataset`
   * @returns {string[]}
   */
  function classes(element, name) {
    return (element.dataset[name] || '').split(' ').filter(Boolean);
  }

  /**
   * Shows or hides the element, toggling the display classes listed in its
   * `data-shown` attribute.
   * @param {HTMLElement} element
   * @param {boolean} visible
   */
  function show(element, visible) {
    element.classList.toggle('hidden', !visible);
    classes(element, 'shown').forEach(function (className) {
      element.classList.toggle(className, visible);
    });
  }

  /**
   * Formats a file size in KB or MB.
   * @param {number} bytes
   * @returns {string}
   */
  function formatSize(bytes) {
    return bytes < 1024 * 1024 ? Math.round(bytes / 1024) + ' KB' :
           (bytes / 1024 / 1024).toFixed(1) + ' MB';
  }

  /**
   * Puts the file in the scan input, as if it had been selected.
   * @param {File} file
   */
  function setFile(file) {
    const transfer = new DataTransfer();
    transfer.items.add(file);
    scanInput.files = transfer.files;
  }

  scanInput.addEventListener('change', function () {
    // Some browsers empty the input when the picker is cancelled: the shown
    // file stays selected until another one is chosen.
    if (!scanInput.files.length && shownFile) {
      setFile(shownFile);
      return;
    }
    if (scanUrl) {
      URL.revokeObjectURL(scanUrl);
      scanUrl = null;
    }
    const file = scanInput.files[0];
    shownFile = file || null;
    show(choose, !file);
    show(selected, Boolean(file));
    if (!file) {
      return;
    }
    scanName.textContent = file.name;
    scanInfo.textContent = formatSize(file.size);
    if (scanWarning) {
      show(scanWarning, false);
    }
    const raster = RASTER.includes(file.type);
    // Files without a MIME type (e.g. an unknown extension) are previewed,
    // since an img does not run scripts, but not opened in a new tab.
    const previewed = raster || !file.type;
    show(scanOpen, previewed);
    scanOpen.disabled = !raster;
    if (!previewed) {
      return;
    }
    const url = URL.createObjectURL(file);
    scanUrl = url;
    scanPreview.onload = function () {
      const width = scanPreview.naturalWidth;
      const height = scanPreview.naturalHeight;
      scanInfo.textContent = width + ' x ' + height + ' pixels, ' +
                             formatSize(file.size);
      if (scanWarning) {
        show(scanWarning, Math.min(width, height) < minShortSide);
      }
    };
    // The browser cannot decode the image; it can still be uploaded.
    scanPreview.onerror = function () {
      if (scanUrl !== url) {
        return;
      }
      URL.revokeObjectURL(url);
      scanUrl = null;
      show(scanOpen, false);
      scanInfo.textContent = 'This browser cannot show the image; it can ' +
                             'still be uploaded (' + formatSize(file.size) +
                             ').';
    };
    scanPreview.src = url;
  });

  // Open the full-size image in a new tab, unless a listener of the
  // cancelable imageupload:open event, e.g. the image editor, takes over.
  scanOpen.addEventListener('click', function () {
    const opening = new Event('imageupload:open', {cancelable: true});
    if (scanUrl && card.dispatchEvent(opening)) {
      window.open(scanUrl, '_blank');
    }
  });

  // Open the picker; the current file is kept if none is chosen.
  changeButton.addEventListener('click', function () {
    scanInput.click();
  });

  // Highlight the card while a file is dragged over it.
  ['dragenter', 'dragover'].forEach(function (type) {
    section.addEventListener(type, function (event) {
      event.preventDefault();
      section.classList.add.apply(section.classList,
                                  classes(section, 'dragging'));
    });
  });
  ['dragleave', 'drop'].forEach(function (type) {
    section.addEventListener(type, function (event) {
      if (type === 'drop' || !section.contains(event.relatedTarget)) {
        section.classList.remove.apply(section.classList,
                                       classes(section, 'dragging'));
      }
    });
  });
  // Take a dropped file as if it had been selected; the server validates it.
  section.addEventListener('drop', function (event) {
    event.preventDefault();
    const file = event.dataTransfer.files[0];
    if (file) {
      setFile(file);
      scanInput.dispatchEvent(new Event('change'));
    }
  });

  // Restore the preview of a file the browser kept, e.g. after going back.
  if (scanInput.files.length) {
    scanInput.dispatchEvent(new Event('change'));
  }
}

// Wire the cards once the page is parsed.
document.addEventListener('DOMContentLoaded', function () {
  document.querySelectorAll('[data-image-upload]').forEach(setupImageUpload);
});

// The pure functions, for the tests of apps/oi/tests/js under Node.
if (typeof module !== 'undefined') {
  module.exports = {coverOutput, trimPixels, readSettings, saveSettings,
                    uploadSettings};
}
