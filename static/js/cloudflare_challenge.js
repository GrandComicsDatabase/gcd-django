/*
 * Detect Cloudflare Challenge Pages returned to jQuery and htmx calls.
 *
 * A Challenge Page contains HTML instead of the JSON expected by
 * autocomplete controls.  oi/bits/cloudflare_notice.html provides a
 * translated notice that this script reveals when verification is
 * required.
 */
(function(window, document, $) {
  'use strict';

  // This template can be included more than once on a page.
  if (!$ || window.gcdCloudflareChallengeHandlerInstalled) {
    return;
  }
  window.gcdCloudflareChallengeHandlerInstalled = true;

  function showChallengeNotice() {
    // An open window covers the notice of the page and has its own after it.
    const notice = [...document.querySelectorAll(
      '.cloudflare_challenge_notice')].pop();
    if (!notice) {
      return;
    }

    const verifyLink = notice.querySelector('a');
    if (!verifyLink) {
      return;
    }
    notice.classList.remove('hidden');
  }

  function checkForChallenge(xhr) {
    if (!xhr || typeof xhr.getResponseHeader !== 'function') {
      return;
    }
    // Cloudflare sets this header on every Challenge Page response.
    const mitigation = xhr.getResponseHeader('cf-mitigated');
    if (mitigation && mitigation.toLowerCase() === 'challenge') {
      showChallengeNotice();
    }
  }

  $(document).ajaxComplete((event, xhr) => checkForChallenge(xhr));
  document.addEventListener('htmx:afterRequest',
    event => checkForChallenge(event.detail.xhr));
})(window, document, window.jQuery);
