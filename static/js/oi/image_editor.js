// Image editor (templates/oi/bits/image_editor.html): finds the cover in the
// chosen scan or photo, lets the user move its four corners and turn it, and
// puts the trimmed JPEG in the upload card's file input. The image work is
// window.CoverTrim of static/js/oi/cover_trim.js. Corners are kept in pixels
// of the oriented original, clockwise from its top left.
/**
 * Wires the editor dialog to the upload card that asks for it.
 * @param {HTMLDialogElement} dialog the element with id image_editor
 */
function setupImageEditor(dialog) {
  'use strict';

  // Without these the page stays as it is: the preview opens in a new tab.
  const engine = window.CoverTrim;
  if (!dialog.showModal || !engine || !window.PointerEvent) {
    return;
  }
  // Some browsers have DataTransfer but cannot build one.
  try {
    new DataTransfer();
  } catch (error) {
    return;
  }
  const button = document.querySelector('[data-editor-title]');
  const card = button && button.closest('[data-image-upload]');
  const scanInput = card && card.querySelector('input[type=file]');
  if (!scanInput) {
    return;
  }

  // The formats the engine decodes; the others upload as they are.
  const TYPES = ['image/jpeg', 'image/png', 'image/webp', 'image/bmp'];
  const HANDLE_RADIUS = 9;
  const LOUPE = 128;
  const ZOOM = 3;
  const HINT = 'Drag the corners onto the cover\'s corners; Apply uploads ' +
               'the result.';

  /** Returns the dialog's elements with the data-editor value. */
  function parts(name) {
    return dialog.querySelectorAll('[data-editor="' + name + '"]');
  }

  const status = parts('status')[0];
  const view = parts('view')[0];
  const cage = parts('cage')[0];
  const image = parts('image')[0];
  const mask = parts('mask')[0];
  const quads = parts('quad');
  const handles = parts('handle');
  const loupe = parts('loupe')[0];
  const crosses = parts('cross');
  const result = parts('result')[0];
  const applyButton = parts('apply')[0];
  const keepButton = parts('keep')[0];
  const detectButton = parts('detect')[0];

  // The image now in the editor; a new file replaces it whole.
  let state = null;
  // Set while this script itself changes the file input.
  let applying = false;
  // A file the browser kept, e.g. after going back, is only edited once
  // the user opens the editor.
  const kept = scanInput.files[0] || null;

  button.title = button.dataset.editorTitle;
  button.setAttribute('aria-label', button.dataset.editorTitle);
  view.style.touchAction = 'none';

  /** Tells whether two files are the same choice of the user. */
  function sameFile(a, b) {
    return Boolean(a && b) && a.name === b.name && a.size === b.size &&
           a.type === b.type && a.lastModified === b.lastModified;
  }

  /** Puts the file in the scan input and lets the card show it. */
  function setFile(file) {
    const transfer = new DataTransfer();
    transfer.items.add(file);
    scanInput.files = transfer.files;
    applying = true;
    try {
      scanInput.dispatchEvent(new Event('change'));
    } finally {
      applying = false;
    }
  }

  /**
   * Gives up on the current image: the message stays in the dialog and
   * the file in the input is left as it is.
   */
  function fail(text, error) {
    console.error('Image editor:', error);
    state.failed = text;
    state.rendering = false;
    status.textContent = text;
    keepButton.disabled = false;
    layout();
  }

  /**
   * Frees the decoded image of the editor, if it holds one; the stage lets
   * go of its preview first, so that nothing asks for a revoked URL.
   */
  function release() {
    image.removeAttribute('href');
    result.width = 0; // the result's pixels too
    if (state && state.loaded) {
      engine.release(state.loaded);
      state.loaded = null;
    }
  }

  /** Frees the current image, and starts on the file if one is given. */
  function choose(file, autoOpen) {
    release();
    state = null;
    if (file) {
      state = {original: file, edited: null, autoOpen: autoOpen, turns: 0,
               active: null};
      decode(state);
    }
  }

  /** Decodes the image of `current` and finds the cover in it. */
  async function decode(current) {
    current.pending = true;
    let result;
    try {
      result = await engine.load(current.original);
    } catch (error) {
      current.pending = false;
      if (state === current) {
        fail('This browser cannot read the image; it uploads as it is.',
             error);
      }
      return;
    }
    current.pending = false;
    // A replaced file, or a closed dialog that will not open by itself.
    if (state !== current || (!current.autoOpen && !dialog.open)) {
      engine.release(result);
      return;
    }
    detected(result);
  }

  /** Returns the largest distance of a corner from the image's corner. */
  function distanceFromFrame() {
    const w = state.width;
    const h = state.height;
    const frame = [[0, 0], [w, 0], [w, h], [0, h]];
    return Math.max.apply(null, state.corners.map(function (p, k) {
      return Math.hypot(p[0] - frame[k][0], p[1] - frame[k][1]);
    }));
  }

  /**
   * Shows the detection and, if a cover was found inside a larger image
   * and the user is not typing, opens the editor by itself. Corners the
   * user already moved stay when the image is decoded again.
   */
  function detected(result) {
    state.loaded = result;
    state.width = result.width;
    state.height = result.height;
    state.found = result.found;
    state.foundCorners = result.corners.map(function (p) {
      return p.slice();
    });
    state.corners = state.corners || state.foundCorners;
    image.setAttribute('width', state.width);
    image.setAttribute('height', state.height);
    if (dialog.open) {
      open();
      return;
    }
    const typing = document.activeElement.matches(
      'input:not([type=file]), select, textarea');
    // The cover differs from the whole image by more than 1% of the short
    // side: worth showing without being asked.
    if (state.autoOpen && result.found && !typing &&
        distanceFromFrame() > 0.01 * Math.min(state.width, state.height)) {
      open();
    } else {
      // Not shown now: free the decoded image; open() decodes it again.
      release();
    }
  }

  /**
   * Draws the cover as Apply makes it, trimmed and turned, in the result
   * pane: at most the pane's size and never above the source's pixels.
   */
  function showResult() {
    const pane = result.parentElement;
    const preview = engine.preview(state.loaded, state.corners, state.turns,
                                   {width: pane.clientWidth,
                                    height: pane.clientHeight});
    result.width = preview.width;
    result.height = preview.height;
    result.getContext('2d').putImageData(preview, 0, 0);
  }

  /** Sizes the stage for the image and redraws it and the result. */
  function layout() {
    const ready = Boolean(state.loaded) && !state.failed;
    view.classList.toggle('hidden', !ready);
    result.classList.toggle('hidden', !ready);
    applyButton.disabled = !ready || Boolean(state.rendering);
    ['detect', 'left', 'right'].forEach(function (name) {
      parts(name)[0].disabled = !ready;
    });
    if (!ready) {
      loupe.classList.add('hidden');
      return;
    }
    // A margin, so that handles on the image's corners show whole.
    const margin = 0.04 * Math.max(state.width, state.height);
    view.setAttribute('viewBox', [-margin, -margin, state.width + 2 * margin,
                                  state.height + 2 * margin].join(' '));
    draw();
    showResult();
  }

  /** Returns how many screen pixels one image pixel takes. */
  function scale() {
    const ctm = cage.getScreenCTM();
    return ctm ? Math.hypot(ctm.a, ctm.b) : 1;
  }

  /** Draws the mask, the outline, the handles and the loupe. */
  function draw() {
    const points = state.corners.join(' ');
    mask.setAttribute('d', 'M0,0H' + state.width + 'V' + state.height +
                      'H0Z M' + state.corners.join(' L') + 'Z');
    quads.forEach(function (quad) {
      quad.setAttribute('points', points);
    });
    handles.forEach(function (handle, k) {
      handle.setAttribute('cx', state.corners[k][0]);
      handle.setAttribute('cy', state.corners[k][1]);
      handle.setAttribute('r', HANDLE_RADIUS / scale());
    });
    const active = handles[state.active];
    if (active && (state.dragging || active === document.activeElement)) {
      showLoupe();
    } else {
      loupe.classList.add('hidden');
    }
  }

  /** Shows the loupe beside the active corner, on the side away from the
   * cover, so that the finger or the pointer does not hide it. */
  function showLoupe() {
    const corner = state.corners[state.active];
    const at = {x: corner[0], y: corner[1]};
    const half = LOUPE / ZOOM / scale() / 2;
    loupe.setAttribute('viewBox', [at.x - half, at.y - half, 2 * half,
                                   2 * half].join(' '));
    [[-half, 0, half, 0], [0, -half, 0, half]].forEach(function (d, k) {
      crosses[k].setAttribute('x1', at.x + d[0]);
      crosses[k].setAttribute('y1', at.y + d[1]);
      crosses[k].setAttribute('x2', at.x + d[2]);
      crosses[k].setAttribute('y2', at.y + d[3]);
    });
    const stage = view.parentElement.getBoundingClientRect();
    const screen = toScreen(corner);
    const centre = toScreen(state.corners.reduce(function (sum, p) {
      return [sum[0] + p[0] / 4, sum[1] + p[1] / 4];
    }, [0, 0]));
    const gap = 16;
    const left = screen.x < centre.x ? screen.x - gap - LOUPE : screen.x + gap;
    const top = screen.y < centre.y ? screen.y - gap - LOUPE : screen.y + gap;
    loupe.style.left = Math.min(Math.max(left - stage.left, 0),
                                stage.width - LOUPE) + 'px';
    loupe.style.top = Math.min(Math.max(top - stage.top, 0),
                               stage.height - LOUPE) + 'px';
    loupe.classList.remove('hidden');
  }

  /** Converts a point of the image to the screen. */
  function toScreen(point) {
    return new DOMPoint(point[0], point[1])
      .matrixTransform(cage.getScreenCTM());
  }

  /** Converts a point of the screen to the image. */
  function toImage(x, y) {
    const point = new DOMPoint(x, y)
      .matrixTransform(cage.getScreenCTM().inverse());
    return [point.x, point.y];
  }

  /**
   * Moves one corner, kept inside the image; a move that would make the
   * shape non-convex, which a flat cover cannot take, is ignored.
   */
  function moveCorner(k, point) {
    if (state.rendering) {
      return; // Apply has read the corners: the cage stays as they are
    }
    const corners = state.corners.slice();
    corners[k] = [Math.min(Math.max(point[0], 0), state.width),
                  Math.min(Math.max(point[1], 0), state.height)];
    const turns = corners.map(function (b, j) {
      const a = corners[(j + 3) % 4];
      const c = corners[(j + 1) % 4];
      return Math.sign((b[0] - a[0]) * (c[1] - b[1]) -
                       (b[1] - a[1]) * (c[0] - b[0]));
    });
    if (Math.abs(turns[0] + turns[1] + turns[2] + turns[3]) === 4) {
      state.corners = corners;
      draw();
    }
  }

  /** Opens the dialog on the original image, with its last corners and
   * turns; also refreshes it when the detection arrives. */
  function open() {
    if (!state) {
      choose(scanInput.files[0], false);
    }
    state.autoOpen = false;
    if (!state.loaded && !state.pending && !state.failed) {
      decode(state);
    }
    if (!dialog.open) {
      dialog.classList.remove('hidden');
      dialog.classList.add(dialog.dataset.shown);
      dialog.showModal();
    }
    // The preview goes on the stage only while the dialog shows it.
    if (state.loaded && !state.failed) {
      image.setAttribute('href', state.loaded.previewUrl);
    }
    keepButton.disabled = false;
    status.textContent = state.failed ||
      (state.loaded ? HINT : 'Finding the cover...');
    // The stage has its size only once the dialog shows.
    layout();
    if (state.loaded && !state.failed) {
      applyButton.focus();
    }
  }

  /** Puts the original back if an edited file is in the input; closes. */
  function keepOriginal() {
    if (state.edited) {
      state.edited = null;
      setFile(state.original);
    }
    dialog.close();
  }

  /** Trims and turns the image, then puts the JPEG in the input. */
  async function apply() {
    const current = state;
    // Nothing to trim or turn: the original, not re-encoded.
    if (current.turns === 0 && distanceFromFrame() < 1) {
      keepOriginal();
      return;
    }
    // A token of this click: Esc, then Apply again, starts another one.
    const token = {};
    current.rendering = token;
    applyButton.disabled = true;
    keepButton.disabled = true;
    // The result stays as it is uploaded.
    ['detect', 'left', 'right'].forEach(function (name) {
      parts(name)[0].disabled = true;
    });
    status.textContent = 'Trimming...';
    /** Tells whether the user still waits for this result. */
    function wanted() {
      return state === current && current.rendering === token;
    }
    let blob;
    try {
      blob = await engine.render(current.loaded, current.corners,
                                 current.turns, {
        onProgress: function (fraction) {
          if (wanted()) {
            status.textContent =
              'Trimming... ' + Math.round(fraction * 100) + '%';
          }
        },
      });
    } catch (error) {
      if (wanted()) {
        fail('The image could not be trimmed; the file is unchanged.', error);
      }
      return;
    }
    // Esc or a new file while trimming: the result is not wanted any more.
    if (!wanted()) {
      return;
    }
    const stem = current.original.name.replace(/\.[^.]*$/, '');
    const edited = new File([blob], stem + '.jpg', {type: 'image/jpeg'});
    try {
      setFile(edited);
    } catch (error) {
      fail('The trimmed image could not be put in the form; the file is ' +
           'unchanged.', error);
      return;
    }
    current.rendering = false;
    current.edited = edited;
    dialog.close();
  }

  // A new file chosen or dropped in the card: find the cover in it.
  scanInput.addEventListener('change', function () {
    const file = scanInput.files[0];
    // Empty when a picker is cancelled; the card then puts its file back.
    if (applying || !file || (state && sameFile(file, state.edited)) ||
        (!state && sameFile(file, kept))) {
      return;
    }
    if (state && sameFile(file, state.original)) {
      state.edited = null;
    } else {
      choose(TYPES.includes(file.type) ? file : null, true);
    }
  });

  // The preview button opens the editor instead of a new tab.
  card.addEventListener('imageupload:open', function (event) {
    const file = scanInput.files[0];
    if (file && TYPES.includes(file.type)) {
      event.preventDefault();
      open();
    }
  });

  dialog.addEventListener('close', function () {
    dialog.classList.add('hidden');
    dialog.classList.remove(dialog.dataset.shown);
    loupe.classList.add('hidden');
    // Esc while trimming: the result is not wanted any more.
    state.rendering = false;
    state.dragging = false;
    // The decoded image is freed; opening again decodes the file again.
    release();
  });

  applyButton.addEventListener('click', apply);
  keepButton.addEventListener('click', keepOriginal);
  // Auto trim: back to the detected corners, keeping the turns.
  detectButton.addEventListener('click', function () {
    if (state.found) {
      state.corners = state.foundCorners;
      status.textContent = HINT;
      draw();
      showResult();
    } else {
      status.textContent = 'No edge found: move the corners by hand.';
    }
  });
  // Rotate right is a quarter turn clockwise, left three of them.
  [['left', 3], ['right', 1]].forEach(function (pair) {
    parts(pair[0])[0].addEventListener('click', function () {
      state.turns = (state.turns + pair[1]) % 4;
      showResult();
    });
  });
  window.addEventListener('resize', function () {
    if (dialog.open) {
      layout();
    }
  });

  handles.forEach(function (handle, k) {
    handle.addEventListener('pointerdown', function (event) {
      event.preventDefault();
      handle.setPointerCapture(event.pointerId);
      handle.focus();
      state.dragging = true;
    });
    handle.addEventListener('pointermove', function (event) {
      if (state.dragging && state.active === k) {
        moveCorner(k, toImage(event.clientX, event.clientY));
      }
    });
    ['pointerup', 'pointercancel'].forEach(function (type) {
      handle.addEventListener(type, function () {
        if (state.dragging) {
          state.dragging = false;
          draw();
          showResult();
        }
      });
    });
    handle.addEventListener('focus', function () {
      state.active = k;
      draw();
    });
    handle.addEventListener('blur', function () {
      loupe.classList.add('hidden');
    });
    // Arrows move the corner by one screen pixel, ten with Shift.
    handle.addEventListener('keydown', function (event) {
      const step = {ArrowLeft: [-1, 0], ArrowRight: [1, 0],
                    ArrowUp: [0, -1], ArrowDown: [0, 1]}[event.key];
      if (step) {
        event.preventDefault();
        const size = event.shiftKey ? 10 : 1;
        const at = toScreen(state.corners[k]);
        moveCorner(k, toImage(at.x + step[0] * size, at.y + step[1] * size));
        showResult();
      }
    });
  });
}

// Wire the editor once the page is parsed.
document.addEventListener('DOMContentLoaded', function () {
  const dialog = document.getElementById('image_editor');
  if (dialog) {
    setupImageEditor(dialog);
  }
});
