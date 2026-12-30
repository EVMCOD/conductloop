// mobile.js — the script of the mobile companion (/mobile).
//
// The page is the cockpit of a phone that paired with this machine: it asks
// the machine for one snapshot (GET /api/mobile/overview) and paints it.
//
// The token of the phone, when it has one, travels in the fragment of the
// address (#token=...), never in the query: a fragment is not sent to the
// server, so the token does not end up in the log of the server. The script
// keeps it and sends it as the Bearer token of every call it makes — the
// browser cannot send a header with a page, so the script does it.
(function () {
  "use strict";

  var TOKEN_KEY = "cl_mobile_token";

  // The words of the page: they come from the dictionary of the app (the
  // loader of the words, /i18n.js) and this is the way to ask for them.
  function tr(key) {
    return (window._i18n && window._i18n.t) ? window._i18n.t(key) : key;
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  // ── the token of the phone ───────────────────────────────────────────────

  function tokenFromAddress() {
    var hash = window.location.hash || "";
    var fromHash = /token=([^&]+)/.exec(hash);
    if (fromHash) {
      try { return decodeURIComponent(fromHash[1]); } catch (e) { return fromHash[1]; }
    }
    var fromQuery = /[?&]token=([^&]+)/.exec(window.location.search || "");
    if (fromQuery) {
      try { return decodeURIComponent(fromQuery[1]); } catch (e) { return fromQuery[1]; }
    }
    return "";
  }

  function storedToken() {
    try { return window.sessionStorage.getItem(TOKEN_KEY) || ""; } catch (e) { return ""; }
  }

  function rememberToken(token) {
    if (!token) return;
    try { window.sessionStorage.setItem(TOKEN_KEY, token); } catch (e) { /* storage off */ }
  }

  var TOKEN = storedToken() || tokenFromAddress();
  rememberToken(TOKEN);
  if (TOKEN && window.location.hash) {
    // The token leaves the address as soon as it is read: it stays in the
    // memory of the page, not in the history of the browser.
    try {
      window.history.replaceState(null, "", window.location.pathname);
    } catch (e) { /* an old browser: the token stays in the address */ }
  }

  // Every call of the page carries the token of the phone.
  if (TOKEN && !window.__clMobileAuth) {
    window.__clMobileAuth = true;
    var realFetch = window.fetch.bind(window);
    window.fetch = function (input, init) {
      init = init || {};
      var url = typeof input === "string" ? input : (input && input.url) || "";
      var isApi = url.indexOf("/api/") === 0 || url.indexOf("api/") === 0;
      if (!isApi) return realFetch(input, init);
      var headers = init.headers;
      if (typeof Headers !== "undefined" && headers instanceof Headers) {
        var withHeaders = new Headers(headers);
        withHeaders.set("Authorization", "Bearer " + TOKEN);
        init.headers = withHeaders;
      } else if (headers && typeof headers === "object" && !Array.isArray(headers)) {
        var plain = {};
        for (var key in headers) {
          if (Object.prototype.hasOwnProperty.call(headers, key)) plain[key] = headers[key];
        }
        plain.Authorization = "Bearer " + TOKEN;
        init.headers = plain;
      } else {
        init.headers = { Authorization: "Bearer " + TOKEN };
      }
      return realFetch(input, init);
    };
  }

  // ── the calls ────────────────────────────────────────────────────────────

  function api(path, options) {
    options = options || {};
    var headers = options.headers || {};
    headers["Content-Type"] = "application/json";
    options.headers = headers;
    return fetch(path, options).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok) {
          var error = new Error((data && (data.error || data.message)) || ("HTTP " + response.status));
          error.status = response.status;
          throw error;
        }
        return data;
      });
    });
  }

  // ── the state of the page ────────────────────────────────────────────────

  var state = { overview: null, filter: "all", query: "" };

  var STATUS_WORDS = {
    created: "mobile.status_created",
    provisioning: "mobile.status_provisioning",
    idle: "mobile.status_idle",
    running: "mobile.status_running",
    waiting_human: "mobile.status_waiting",
    paused: "mobile.status_paused",
    stalled: "mobile.status_stalled",
    closing: "mobile.status_closing",
    closed: "mobile.status_closed",
    failed: "mobile.status_failed"
  };

  var RUN_WORDS = {
    queued: "mobile.run_queued",
    running: "mobile.run_running",
    completed: "mobile.run_completed",
    failed: "mobile.run_failed"
  };

  function statusWord(status) {
    var key = STATUS_WORDS[status];
    return key ? tr(key) : String(status || "");
  }

  function runWord(status) {
    var key = RUN_WORDS[status];
    return key ? tr(key) : String(status || "");
  }

  function when(moment) {
    if (!moment) return "";
    try {
      return new Date(Number(moment) * 1000).toLocaleString();
    } catch (e) {
      return String(moment);
    }
  }

  // ── the painting ─────────────────────────────────────────────────────────

  function say(message, kind) {
    var alert = document.getElementById("alert");
    if (!alert) return;
    if (!message) {
      alert.hidden = true;
      alert.textContent = "";
      return;
    }
    alert.hidden = false;
    alert.textContent = message;
    alert.className = "alert" + (kind ? " " + kind : "");
  }

  function paintStats() {
    var box = document.getElementById("stats");
    if (!box) return;
    clear(box);
    var overview = state.overview || {};
    var sessions = overview.active_sessions || {};
    var connectors = overview.connector_health || {};
    var captures = overview.recent_captures || {};
    var runs = (overview.recent_taskflows || {}).runs || [];
    var counters = [
      { value: (sessions.count || 0), label: tr("mobile.stat_sessions") },
      { value: runs.length, label: tr("mobile.stat_runs") },
      { value: (connectors.healthy || 0), label: tr("mobile.stat_connectors") },
      { value: (captures.count || 0), label: tr("mobile.stat_captures") }
    ];
    counters.forEach(function (counter) {
      var stat = el("div", "stat");
      stat.appendChild(el("div", "stat-value", counter.value));
      stat.appendChild(el("div", "stat-label", counter.label));
      box.appendChild(stat);
    });
  }

  function paintSessions() {
    var list = document.getElementById("sessions");
    if (!list) return;
    clear(list);
    var block = (state.overview && state.overview.active_sessions) || {};
    if (block.ok === false) {
      list.appendChild(el("li", "empty", tr("mobile.sessions_unavailable")));
      return;
    }
    var items = block.items || [];
    var query = state.query.toLowerCase();
    var shown = items.filter(function (item) {
      if (state.filter !== "all" && item.status !== state.filter) return false;
      if (!query) return true;
      return String(item.name || "").toLowerCase().indexOf(query) >= 0;
    });
    if (!shown.length) {
      list.appendChild(el("li", "empty", items.length
        ? tr("mobile.sessions_none")
        : tr("mobile.sessions_empty")));
      return;
    }
    shown.forEach(function (item) {
      var row = el("li", "list-row");
      var top = el("div", "mob-top");
      top.appendChild(el("span", "mob-name", item.name || tr("mobile.unnamed")));
      var status = item.status || "";
      var pill = el("span", "pill", statusWord(status));
      if (status === "running") pill.className = "pill ok";
      else if (status === "waiting_human") pill.className = "pill warn";
      else if (status === "failed") pill.className = "pill bad";
      top.appendChild(pill);
      row.appendChild(top);
      var meta = [];
      if (item.model) meta.push(item.model);
      if (item.branch) meta.push(item.branch);
      if (item.updated_at) meta.push(when(item.updated_at));
      if (meta.length) row.appendChild(el("p", "mob-meta", meta.join(" · ")));
      list.appendChild(row);
    });
  }

  function paintTemplates() {
    var box = document.getElementById("templates");
    if (!box) return;
    clear(box);
    var block = (state.overview && state.overview.recent_taskflows) || {};
    if (block.ok === false) {
      box.appendChild(el("p", "empty", tr("mobile.taskflows_unavailable")));
      return;
    }
    var templates = block.templates || [];
    if (!templates.length) {
      box.appendChild(el("p", "empty", tr("mobile.taskflows_empty")));
      return;
    }
    templates.forEach(function (template) {
      var button = el("button", "btn", template.name || template.id);
      button.type = "button";
      button.setAttribute("data-template", template.id);
      button.addEventListener("click", function () { launch(template); });
      box.appendChild(button);
    });
    var note = document.getElementById("launch-note");
    var caller = (state.overview && state.overview.caller) || {};
    if (note) note.hidden = caller.local !== false;
  }

  function paintRuns() {
    var list = document.getElementById("runs");
    if (!list) return;
    clear(list);
    var block = (state.overview && state.overview.recent_taskflows) || {};
    var runs = block.runs || [];
    if (!runs.length) {
      list.appendChild(el("li", "empty", tr("mobile.runs_empty")));
      return;
    }
    runs.forEach(function (run) {
      var row = el("li", "list-row");
      var top = el("div", "mob-top");
      top.appendChild(el("span", "mob-name", run.template_id || tr("mobile.unnamed")));
      top.appendChild(el("span", "pill", runWord(run.status)));
      row.appendChild(top);
      if (run.created_at) row.appendChild(el("p", "mob-meta", when(run.created_at)));
      list.appendChild(row);
    });
  }

  function paintConnectors() {
    var box = document.getElementById("connectors");
    if (!box) return;
    clear(box);
    var block = (state.overview && state.overview.connector_health) || {};
    if (block.ok === false) {
      box.appendChild(el("span", "pill bad", tr("mobile.connectors_unavailable")));
      return;
    }
    var pills = [
      { text: tr("mobile.connectors_healthy") + ": " + (block.healthy || 0), kind: "ok" },
      { text: tr("mobile.connectors_auth") + ": " + (block.auth_errors || 0),
        kind: (block.auth_errors || 0) ? "bad" : "" },
      { text: tr("mobile.connectors_errors") + ": " + (block.errors || 0),
        kind: (block.errors || 0) ? "warn" : "" }
    ];
    pills.forEach(function (pill) {
      box.appendChild(el("span", "pill " + pill.kind, pill.text));
    });
    (block.connectors || []).forEach(function (connector) {
      var kind = connector.status === "ok" ? "ok"
        : (connector.status === "auth_error" ? "bad" : "warn");
      box.appendChild(el("span", "pill " + kind, connector.slug || ""));
    });
  }

  function paintCaptures() {
    var list = document.getElementById("captures");
    if (!list) return;
    clear(list);
    var block = (state.overview && state.overview.recent_captures) || {};
    if (block.ok === false) {
      list.appendChild(el("li", "empty", tr("mobile.captures_unavailable")));
      return;
    }
    var items = block.items || [];
    if (!items.length) {
      list.appendChild(el("li", "empty", tr("mobile.captures_empty")));
      return;
    }
    items.forEach(function (item) {
      var row = el("li", "list-row");
      var top = el("div", "mob-top");
      top.appendChild(el("span", "mob-name", item.kind || tr("mobile.capture_kind")));
      top.appendChild(el("span", "pill", when(item.created_at)));
      row.appendChild(top);
      row.appendChild(el("p", "mob-text", item.content || ""));
      list.appendChild(row);
    });
  }

  function paintWho() {
    var who = document.getElementById("who");
    if (!who) return;
    var caller = (state.overview && state.overview.caller) || {};
    who.textContent = caller.name || tr("mobile.who");
  }

  function paint() {
    paintWho();
    paintStats();
    paintSessions();
    paintTemplates();
    paintRuns();
    paintConnectors();
    paintCaptures();
  }

  // ── the actions ──────────────────────────────────────────────────────────

  function load() {
    return api("/api/mobile/overview").then(function (data) {
      state.overview = data;
      say("");
      paint();
    }).catch(function (error) {
      if (error && error.status === 401) {
        say(tr("mobile.unauthorized"), "");
        return;
      }
      say(tr("mobile.could_not_load"), "");
    });
  }

  function launch(template) {
    say("");
    api("/api/taskflows/run", {
      method: "POST",
      body: JSON.stringify({ template_id: template.id })
    }).then(function (data) {
      say(tr("mobile.taskflow_launched"), "ok");
      return load();
    }).catch(function (error) {
      if (error && error.status === 403) {
        say(tr("mobile.launch_local_only"), "");
        return;
      }
      say(tr("mobile.taskflow_failed"), "");
    });
  }

  function sendCapture(event) {
    if (event) event.preventDefault();
    var input = document.getElementById("capture-input");
    var note = document.getElementById("capture-note");
    var content = input ? input.value.trim() : "";
    if (!content) {
      if (note) {
        note.className = "note";
        note.textContent = tr("mobile.capture_empty");
      }
      return;
    }
    api("/api/capture", {
      method: "POST",
      body: JSON.stringify({ content: content, kind: "note", source: "mobile" })
    }).then(function () {
      if (input) input.value = "";
      if (note) {
        note.className = "note ok";
        note.textContent = tr("mobile.capture_sent");
      }
      return load();
    }).catch(function () {
      if (note) {
        note.className = "note";
        note.textContent = tr("mobile.capture_failed");
      }
    });
  }

  function applyFilter(value) {
    state.filter = value;
    var pills = document.querySelectorAll("#filters .filter");
    Array.prototype.forEach.call(pills, function (pill) {
      pill.setAttribute("aria-pressed", pill.getAttribute("data-filter") === value ? "true" : "false");
    });
    paintSessions();
  }

  // ── the wiring ───────────────────────────────────────────────────────────

  function whenWords() {
    var words = window._i18n;
    if (words && words.ready) return words.ready().then(start, start);
    return start();
  }

  function start() {
    var refresh = document.getElementById("refresh");
    if (refresh) refresh.addEventListener("click", function () { load(); });
    var form = document.getElementById("capture-form");
    if (form) form.addEventListener("submit", sendCapture);
    var search = document.getElementById("session-search");
    if (search) {
      search.addEventListener("input", function () {
        state.query = search.value || "";
        paintSessions();
      });
    }
    var pills = document.querySelectorAll("#filters .filter");
    Array.prototype.forEach.call(pills, function (pill) {
      pill.addEventListener("click", function () {
        applyFilter(pill.getAttribute("data-filter") || "all");
      });
    });
    load();
    if (window._i18n && window._i18n.onLocaleChange) {
      window._i18n.onLocaleChange(function () { paint(); });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", whenWords);
  } else {
    whenWords();
  }
})();
