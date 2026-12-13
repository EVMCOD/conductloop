// The clicks of the shell (index.html), attached here and not in the page.
//
// They used to be inline handlers (onclick="openPalette()"). An inline
// handler only runs if the policy of the page allows 'unsafe-inline' in
// script-src, and the strict one does not: a listener attached from a file
// of the same origin is enough, and the page keeps working under the
// strict policy.
(function () {
  'use strict';

  // The functions live in app.js, which is loaded before this file.
  function shellCall(name) {
    const fn = window[name];
    if (typeof fn === 'function') fn.apply(null, Array.prototype.slice.call(arguments, 1));
  }

  function onShell(selector, type, handler) {
    const el = document.querySelector(selector);
    if (el) el.addEventListener(type, handler);
  }

  // The command palette.
  onShell('#palette-btn', 'click', function () { shellCall('openPalette'); });

  // The quick capture: the overlay closes when the click lands on the
  // overlay itself, not on the box inside it.
  const overlay = document.getElementById('qc');
  if (overlay) {
    overlay.addEventListener('click', function (e) {
      if (e.target === overlay) shellCall('closeQuickCapture');
    });
  }

  // Its three tabs.
  document.querySelectorAll('.qc-tab').forEach(function (tab) {
    tab.addEventListener('click', function () { shellCall('qcSwitchTab', tab.dataset.tab); });
  });

  // Enter adds, Escape closes.
  const qcInput = document.getElementById('qc-input');
  if (qcInput) {
    qcInput.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') shellCall('qcSubmit');
      else if (e.key === 'Escape') shellCall('closeQuickCapture');
    });
  }

  // The buttons of the modal.
  onShell('#qc-cancel', 'click', function () { shellCall('closeQuickCapture'); });
  onShell('#qc-add', 'click', function () { shellCall('qcSubmit'); });

  // The help panel closes with its own button.
  onShell('#help-close', 'click', function () {
    const help = document.getElementById('help');
    if (help) help.classList.add('hidden');
  });
})();
