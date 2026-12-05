// Sends someone who has just installed the app to the setup wizard, once.
//
// "Just installed" is decided by the server (GET /api/onboarding/state: nothing
// indexed, no key, no folder chosen, and the page not already finished or
// skipped), so an upgrade never lands here — and neither does somebody who
// has already connected an AI. Any failure leaves the dashboard as it is.
// Only runs on the dashboard itself.
//
// The wizard is three steps and can be opened again from Settings.
(function () {
  'use strict';
  var p = window.location.pathname;
  if (p !== '/' && p !== '/index.html') return;
  // The state of the onboarding, asked once. The answer is checked before it
  // is used, and a body that is not JSON is not a crash: the probe is a
  // comfort, not a promise to the person.
  async function onboardingState() {
    try {
      var r = await fetch('/api/onboarding/state', { headers: { 'Accept': 'application/json' } });
      if (!r.ok) return null;
      try { return await r.json(); } catch (e) { return null; }
    } catch (e) {
      // The server is not there: the dashboard stays as it is.
      return null;
    }
  }

  onboardingState().then(function (s) {
    if (s && s.fresh === true) window.location.replace('/wizard');
  });
})();
