// Light, dark or system, on every page.
//
// The app follows the system until the person picks another appearance.
// There are three doors — light, dark and system — and the choice is kept
// in localStorage as 'cl_theme' and written on <html> as
// data-theme="light" | "dark" | "system", which theme.css reads.
//
// The body.dark / body.light classes stay in step with it (chat.css and the
// older pages read those), so a page looks the same whichever door the
// person came in by, and a page that only knows the classes keeps its
// colours.
//
// Load it as the first thing inside <body> so the page never flashes the
// other appearance.
(function () {
  'use strict';
  var KEY = 'cl_theme';          // the door the person chose
  var LEGACY_KEY = 'ops-theme';  // before the three doors: light or dark
  var CHOICES = ['light', 'dark', 'system'];
  var media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  var choice = 'system';
  var watchers = [];

  function stored() {
    try {
      var v = localStorage.getItem(KEY);
      if (CHOICES.indexOf(v) !== -1) return v;
    } catch (e) { /* storage off */ }
    return null;
  }

  // The choice of a person who used the app before the three doors: it is
  // still their choice, so it is kept.
  function legacy() {
    try {
      var v = localStorage.getItem(LEGACY_KEY);
      if (v === 'light' || v === 'dark') return v;
    } catch (e) { /* storage off */ }
    return null;
  }

  function remember(v) {
    try { localStorage.setItem(KEY, v); } catch (e) { /* storage off */ }
  }

  function systemIsDark() {
    return !!(media && media.matches);
  }

  // What is on screen right now: the door the person chose, or the system
  // when the door is "system".
  function effective() {
    if (choice === 'light') return 'light';
    if (choice === 'dark') return 'dark';
    return systemIsDark() ? 'dark' : 'light';
  }

  function paint() {
    var root = document.documentElement;
    if (root) root.setAttribute('data-theme', choice);
    var body = document.body;
    if (body) {
      var look = effective();
      body.classList.toggle('dark', look === 'dark');
      body.classList.toggle('light', look === 'light');
    }
  }

  function announce() {
    watchers.forEach(function (fn) {
      try { fn(choice); } catch (e) { /* one watcher does not stop the others */ }
    });
  }

  // Pick one of the three doors: it is written down, put on the page and
  // told to whoever shows the appearance (the button in the nav).
  function set(value) {
    choice = CHOICES.indexOf(value) === -1 ? 'system' : value;
    remember(choice);
    paint();
    announce();
    return choice;
  }

  // The next door: light → dark → system → light.
  function cycle() {
    var i = CHOICES.indexOf(choice);
    if (i === -1) i = 0;
    return set(CHOICES[(i + 1) % CHOICES.length]);
  }

  // The old two-door switch (⌘J): it flips between light and dark and
  // leaves "system" behind.
  function toggle() {
    return set(effective() === 'dark' ? 'light' : 'dark');
  }

  function isDark() {
    return effective() === 'dark';
  }

  function get() {
    return choice;
  }

  // Whoever shows the appearance asks to be told when it changes.
  function onChange(fn) {
    watchers.push(fn);
    return function () {
      var i = watchers.indexOf(fn);
      if (i !== -1) watchers.splice(i, 1);
    };
  }

  // The system changed its mind while the app was open: in "system" the
  // page follows it (the CSS follows it too; the classes have to keep up).
  function systemChanged() {
    if (choice !== 'system') return;
    paint();
    announce();
  }

  if (media) {
    if (media.addEventListener) media.addEventListener('change', systemChanged);
    else if (media.addListener) media.addListener(systemChanged);
  }

  var kept = stored();
  if (kept) {
    choice = kept;
  } else {
    var old = legacy();
    choice = old || 'system';
    if (old) remember(choice);
  }
  paint();

  window.clAppearance = {
    get: get,
    set: set,
    cycle: cycle,
    toggle: toggle,
    isDark: isDark,
    effective: effective,
    onChange: onChange
  };
})();
