// Photo of the cover with the device's camera, on the cover upload page
// (templates/oi/bits/cover_camera.html): the button opens the camera's live
// view in a modal; the photo taken goes into the file field as a file the
// user chose, so the upload card shows and sends it as such. The photo is
// encoded as the Quality of the card's Image Output group says when Use
// Photo is pressed (uploadSettings of static/js/oi/image_upload.js); Trim
// Edges is left to the image editor, since the frame is a whole photo.

/**
 * Puts the photo in the file field, as if the user had chosen it, and tells
 * the scripts of the page that the field changed.
 * @param {HTMLInputElement} input the file field
 * @param {Blob} blob the photo
 * @param {{type: string, extension: string}} output how it was encoded,
 *     from uploadSettings
 */
function handOverPhoto(input, blob, output) {
  'use strict';
  const transfer = new DataTransfer();
  transfer.items.add(new File([blob], 'cover-photo' + output.extension,
                              {type: output.type, lastModified: Date.now()}));
  input.files = transfer.files;
  input.dispatchEvent(new Event('change', {bubbles: true}));
}

/**
 * Wires the camera button of the upload page.
 * @param {HTMLButtonElement} button the button with data-camera-for
 */
function setupCoverCamera(button) {
  'use strict';
  const input = document.getElementById(button.dataset.cameraFor);
  const template = document.getElementById('cover_camera');
  const media = navigator.mediaDevices;
  // The card's Image Output group, whose Quality Use Photo reads.
  const card = input && input.closest('[data-image-upload]');
  const settings = card && card.querySelector('[data-upload=settings]');
  if (!input || !template || !media || !media.getUserMedia ||
      !window.DataTransfer || !settings ||
      typeof uploadSettings !== 'function') {
    return;
  }
  // The open modal and its camera.
  let modal = null;
  let stream = null;

  /**
   * Shows the elements of the modal whose data-when is the step and hides
   * the others; the steps: starting, live, taken, saving, denied, failed.
   * @param {string} name
   */
  function step(name) {
    modal.querySelectorAll('[data-when]').forEach((element) => {
      element.classList.toggle('hidden', element.dataset.when !== name);
    });
  }

  /** Stops the camera and closes the modal; the field keeps its file. */
  function close() {
    if (stream) {
      stream.getTracks().forEach((track) => track.stop());
      stream = null;
    }
    if (modal) {
      modal.remove();
      modal = null;
      button.focus();
    }
  }

  /** Opens the modal and starts the camera, the back one on a phone. */
  async function open() {
    const current = template.content.firstElementChild.cloneNode(true);
    const video = current.querySelector('video');
    const canvas = document.createElement('canvas');
    const on = (name, listener) => current.querySelectorAll(
      '[data-camera=' + name + ']').forEach((element) => {
      element.addEventListener('click', listener);
    });
    on('cancel', close);
    on('take', () => {
      // The paused video shows the frame the photo is made of.
      video.pause();
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;
      canvas.getContext('2d').drawImage(video, 0, 0);
      step('taken');
    });
    on('retake', () => {
      video.play();
      step('live');
    });
    on('use', () => {
      const output = uploadSettings(card);
      step('saving');
      canvas.toBlob((blob) => {
        if (modal === current && blob) {
          handOverPhoto(input, blob, output);
          close();
        } else if (modal === current) {
          console.error('Cover camera: the photo could not be encoded as',
                        output.type);
          step('failed');
        }
      }, output.type, output.quality);
    });
    modal = current;
    document.body.appendChild(modal);
    modal.querySelector('button[data-camera=cancel]').focus();
    try {
      const opened = await media.getUserMedia({video: {
        facingMode: {ideal: 'environment'},
        width: {ideal: 3840}, height: {ideal: 2160}}});
      if (modal !== current) {
        // Closed while the camera was starting.
        opened.getTracks().forEach((track) => track.stop());
        return;
      }
      stream = opened;
      video.srcObject = stream;
      await video.play();
      step('live');
    } catch (error) {
      if (modal === current) {
        step(error.name === 'NotAllowedError' ? 'denied' : 'failed');
      }
    }
  }

  button.addEventListener('click', () => modal || open());
  document.addEventListener('keydown', (event) => {
    if (modal && event.key === 'Escape') {
      close();
    }
  });
  // The camera is let go when the page is left.
  window.addEventListener('pagehide', close);
  // Shown only where the browser lists a camera; else it stays hidden. The
  // Image Output group comes with it; without a camera it is left as the
  // image editor set it.
  media.enumerateDevices().then((devices) => {
    const camera = devices.some((device) => device.kind === 'videoinput');
    button.classList.toggle('hidden', !camera);
    if (camera) {
      settings.classList.remove('hidden');
    }
  }, () => button.classList.add('hidden'));
}

// Wire the camera buttons once the page is parsed.
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('[data-camera-for]').forEach(setupCoverCamera);
});
