// Dialog of templates/oi/bits/cover_corners.html on the cover upload pages:
// the uploader drags four corners onto the cover and turns the image. The
// script only writes the corners in the hidden field `corners`; trim_scan of
// apps/oi/covers.py cuts and turns the scan after the upload. Without this
// script the field stays empty and the scan is stored as it is.

/**
 * Wires the dialog to the upload card of the page.
 * @param {HTMLDialogElement} dialog
 */
function setupCoverCorners(dialog) {
  'use strict';
  const card = document.querySelector('[data-image-upload]');
  const preview = card.querySelector('[data-upload=preview]');
  const openButton = card.querySelector('[data-corners=open]');
  const note = card.querySelector('[data-corners=note]');
  const field = card.closest('form').elements.corners;
  const stage = dialog.querySelector('[data-corners=stage]');
  const picture = dialog.querySelector('[data-corners=picture]');
  const image = dialog.querySelector('image');
  const outline = dialog.querySelector('polygon');
  const handles = dialog.querySelectorAll('circle');
  const loupe = dialog.querySelector('[data-corners=loupe]');
  let corners; // pixels of the image, clockwise from its top left
  let turns; // quarter turns clockwise, 0 to 3
  let active; // the corner in the loupe

  /** Takes the image the card shows: corners on its edges, no turn. */
  function reset() {
    const w = preview.naturalWidth;
    const h = preview.naturalHeight;
    corners = [[0, 0], [w, 0], [w, h], [0, h]];
    turns = 0;
    active = 0;
    image.setAttribute('href', preview.src);
    image.setAttribute('width', w);
    image.setAttribute('height', h);
  }

  /** Writes the field, in the order of the corners of the turned cover. */
  function save(value) {
    field.value = value;
    note.classList.toggle('hidden', !value);
  }

  /** Returns how many screen pixels one pixel of the image takes. */
  function scale() {
    const matrix = picture.getScreenCTM();
    return Math.hypot(matrix.a, matrix.b);
  }

  /** Draws the turned image, the corners and the loupe. */
  function draw() {
    const w = preview.naturalWidth;
    const h = preview.naturalHeight;
    const size = turns % 2 ? [h, w] : [w, h];
    const move = [[0, 0], [h, 0], [w, h], [0, w]][turns];
    // A margin, so that a handle on the edge of the image shows whole.
    const margin = Math.max(w, h) / 25;
    stage.setAttribute('viewBox', [-margin, -margin, size[0] + 2 * margin,
                                   size[1] + 2 * margin].join(' '));
    picture.setAttribute('transform', 'translate(' + move + ') rotate(' +
                         turns * 90 + ')');
    outline.setAttribute('points', corners.join(' '));
    const pixel = 1 / scale();
    handles.forEach(function (handle, k) {
      handle.setAttribute('cx', corners[k][0]);
      handle.setAttribute('cy', corners[k][1]);
      handle.setAttribute('r', 12 * pixel);
    });
    // The loupe shows the stage around the active corner.
    const at = new DOMPoint(corners[active][0], corners[active][1])
      .matrixTransform(picture.getScreenCTM())
      .matrixTransform(stage.getScreenCTM().inverse());
    const side = 24 * pixel; // the loupe shows 24 screen pixels
    loupe.setAttribute('viewBox', [at.x - side / 2, at.y - side / 2,
                                   side, side].join(' '));
  }

  /** Moves the active corner to a point of the screen, inside the image. */
  function moveTo(x, y) {
    const point = new DOMPoint(x, y)
      .matrixTransform(picture.getScreenCTM().inverse());
    corners[active] = [
      Math.round(Math.min(Math.max(point.x, 0), preview.naturalWidth)),
      Math.round(Math.min(Math.max(point.y, 0), preview.naturalHeight))];
    draw();
  }

  // A finger on the stage moves a corner, it does not scroll the page.
  stage.addEventListener('touchmove', function (event) {
    event.preventDefault();
  }, {passive: false});
  // The corners never outlive the file they were set on.
  save('');
  card.addEventListener('newfile', function () {
    save('');
    openButton.classList.add('hidden');
  });
  preview.addEventListener('load', function () {
    reset();
    openButton.classList.remove('hidden');
  });
  openButton.addEventListener('click', function () {
    dialog.classList.replace('hidden', 'flex');
    dialog.showModal();
    draw();
  });
  window.addEventListener('resize', function () {
    if (dialog.open) {
      draw();
    }
  });
  dialog.addEventListener('close', function () {
    dialog.classList.replace('flex', 'hidden');
  });
  dialog.addEventListener('click', function (event) {
    const button = event.target.closest('button');
    if (!button) {
      return;
    }
    if (button.value === 'turn') {
      turns = (turns + 1) % 4;
      draw();
    } else if (button.value === 'trim') {
      save(corners.map(function (_, k) {
        return corners[(k + 4 - turns) % 4];
      }).join(' '));
      dialog.close();
    } else if (button.value === 'remove') {
      reset();
      save('');
      dialog.close();
    }
  });
  handles.forEach(function (handle, k) {
    handle.addEventListener('focus', function () {
      active = k;
      draw();
    });
    handle.addEventListener('pointerdown', function (event) {
      handle.setPointerCapture(event.pointerId);
      handle.focus();
    });
    handle.addEventListener('pointermove', function (event) {
      if (handle.hasPointerCapture(event.pointerId)) {
        moveTo(event.clientX, event.clientY);
      }
    });
    handle.addEventListener('keydown', function (event) {
      const step = {ArrowLeft: [-1, 0], ArrowRight: [1, 0],
                    ArrowUp: [0, -1], ArrowDown: [0, 1]}[event.key];
      if (step) {
        event.preventDefault();
        const box = handle.getBoundingClientRect();
        // One screen pixel, or one of the image where that is larger.
        const length = Math.max(1, scale());
        moveTo(box.x + box.width / 2 + step[0] * length,
               box.y + box.height / 2 + step[1] * length);
      }
    });
  });
}

document.addEventListener('DOMContentLoaded', function () {
  const dialog = document.getElementById('cover_corners');
  if (dialog) {
    setupCoverCorners(dialog);
  }
});
