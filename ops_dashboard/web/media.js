// media.js — the script of media.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const state = { presets: [], caps: [], keyframe: null, timer: null, status: null,
                  providers: [], capabilities: {}, providerChoice: {}, usage: {} };
  // Same wording the server sends when /api/media/animate is called with no
  // prompt, so the button and the API default never disagree.
  const ANIMATE_DEFAULT = "Slow, natural camera push-in. Gentle ambient motion in the scene, "
    + "soft shifting light. Keep the subject unchanged, no text, no artifacts.";

  // The language is the person's choice: the words of this page live in its
  // own dictionary and the page paints them when they arrive. These two keep
  // their English form as the fallback for a page without i18n.js.
  const EN = { turn_on: "Turn on", turn_off: "Turn off" };
  const tr = (key, vars) => {
    if (window._i18n && window._i18n.t) return window._i18n.t(key, vars);
    const k = key.indexOf("media.") === 0 ? key.slice(6) : key;
    return EN[k] || key;
  };
  // A word of the shared dictionary, with the English text as the fallback.
  const trShared = (key, fallback) => {
    const v = window._i18n && window._i18n.t ? window._i18n.t(key) : '';
    return v && v !== key ? v : fallback;
  };
  // The buttons of the dialog speak the language of the person.
  const _confirmLabels = () => ({
    confirm: trShared('common.confirm', 'Confirm'),
    cancel: trShared('common.cancel', 'Cancel'),
  });

  // ── toast ──────────────────────────────────────────────────────────────
  let toastTimer = null;
  function toast(message, kind) {
    const el = $("toast");
    el.textContent = message;
    el.className = "cl-toast" + (kind ? " cl-toast--" + kind : "");
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 5200);
  }

  async function api(path, body, method) {
    // csrf.js patches fetch once and adds X-CSRF-Token to every /api/ write,
    // so this only decides the verb and the payload.
    const verb = method || (body === undefined ? "GET" : "POST");
    const opts = body === undefined
      ? { method: verb }
      : { method: verb, headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body) };
    const res = await fetch(path, opts);
    const text = await res.text();
    let data;
    try { data = text ? JSON.parse(text) : {}; }
    catch { throw new Error("the server did not answer with JSON"); }
    if (!res.ok || data.ok === false) throw new Error(data.message || data.error || res.statusText);
    return data;
  }

  function busy(button, on, label) {
    button.disabled = on;
    if (on) { button.dataset.label = button.textContent; button.textContent = "\u25cf " + (label || tr("media.working")); }
    else if (button.dataset.label) button.textContent = button.dataset.label;
  }

  // ── boot ───────────────────────────────────────────────────────────────
  async function boot() {
    let status;
    try { status = await api("/api/media/status"); }
    catch (e) { $("engineLine").textContent = tr("media.engine_unavailable", {msg: e.message}); $("enginePill").textContent = tr("media.offline");
                $("enginePill").className = "cl-pill cl-pill--danger"; return; }

    state.status = status;
    state.presets = status.image_presets || [];
    state.caps = status.video_capabilities || [];
    await loadProviders();

    $("engineLine").textContent = status.engine
      + (status.ffmpeg ? " · " + tr("media.ffmpeg_ready") : " · " + tr("media.ffmpeg_missing"));
    $("enginePill").textContent = status.available ? tr("media.engine_ready") : tr("media.cli_not_found");
    $("enginePill").className = "cl-pill " + (status.available ? "cl-pill--ok" : "cl-pill--danger");

    fill($("imgRatio"), status.aspect_ratios);
    fill($("imgRes"), status.image_resolutions);
    fill($("varyRatio"), status.aspect_ratios);
    fill($("vidRatio"), ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"]);

    $("presetBar").textContent = "";
    state.presets.forEach((p) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = p.label;
      b.title = p.hint;
      b.onclick = () => {
        $("imgPrompt").value = p.prompt.replace("{subject}", $("imgSubject").value.trim() || "{subject}");
        $("imgRatio").value = p.aspect_ratio;
        $("presetHint").textContent = tr("media.preset_from", {label: p.label, hint: p.hint});
        [...$("presetBar").children].forEach((c) => c.classList.remove("active"));
      };
      $("presetBar").appendChild(b);
    });

    fillModels(status);
    setKeyframe(null);          // so "Clear" starts hidden, as it should
    fillProjects();
    await refresh();
    startPolling();
  }

  function fill(select, values) {
    select.textContent = "";
    (values || []).forEach((v) => {
      const o = document.createElement("option");
      o.value = o.textContent = v;
      select.appendChild(o);
    });
  }

  // ── providers ───────────────────────────────────────────────────────────
  // The product asks for a capability and the provider does the work. The
  // page only chooses between the ones that are switched on, and shows what
  // each of them can do.
  async function loadProviders() {
    let data;
    try { data = await api("/api/media/providers"); }
    catch (e) { return; }
    state.providers = data.providers || [];
    state.capabilities = data.capabilities || {};
    state.usage = data.usage || {};
    fillProviderSelects();
    renderProviders();
  }

  function providerFor(capability) {
    return state.providers.filter((p) => (p.capabilities || []).includes(capability));
  }

  function fillProviderSelects() {
    [["imgProvider", "image"], ["varyProvider", "image"], ["vidProvider", "video"]]
      .forEach(([id, capability]) => {
        const sel = $(id);
        if (!sel) return;
        const current = sel.value;
        sel.textContent = "";
        const usable = providerFor(capability).filter((p) => p.enabled);
        usable.forEach((p) => {
          const o = document.createElement("option");
          o.value = p.key;
          o.textContent = p.label + (p.kind === "local" ? " · " + tr("media.local") : "");
          sel.appendChild(o);
        });
        if (!usable.length) {
          const o = document.createElement("option");
          o.value = "";
          o.textContent = tr("media.none_enabled");
          sel.appendChild(o);
        }
        if (current && usable.some((p) => p.key === current)) sel.value = current;
        sel.onchange = () => {
          state.providerChoice[capability] = sel.value;
          providerHint();
        };
        state.providerChoice[capability] = sel.value;
      });
    providerHint();
  }

  function providerHint() {
    const hint = $("imgProviderHint");
    const sel = $("imgProvider");
    if (!hint || !sel) return;
    const p = state.providers.find((x) => x.key === sel.value);
    hint.textContent = p ? (p.doc || "") : "";
  }

  function renderProviders() {
    const list = $("providerList");
    if (!list) return;
    list.textContent = "";
    state.providers.forEach((p) => {
      const card = el("div", "provider");

      const head = el("div", "provider__head");
      head.appendChild(el("span", "provider__name", p.label));
      head.appendChild(el("span", "cl-pill" + (p.kind === "local" ? " cl-pill--ok" : ""),
                          p.kind === "local" ? tr("media.local") : tr("media.remote")));
      card.appendChild(head);

      if (p.doc) card.appendChild(el("p", "provider__doc", p.doc));
      card.appendChild(el("p", "provider__caps", tr("media.does", {caps: (p.capabilities || []).join(", ")})));

      if (p.healthy === false) {
        card.appendChild(el("p", "provider__health provider__health--bad", p.detail || tr("media.not_reachable")));
      } else if (p.healthy === true) {
        card.appendChild(el("p", "provider__health", p.detail || tr("media.provider_ready")));
      }

      const used = (state.usage || {})[p.key];
      if (used) {
        const cap = (p.default_config || {}).daily_cap;
        const capText = cap ? tr("media.cap", {n: cap}) : "";
        card.appendChild(el("p", "provider__health",
          (used.calls === 1 ? tr("media.today_calls_one", {n: used.calls}) : tr("media.today_calls_many", {n: used.calls})) +
          (used.errors ? (" · " + tr("media.today_failed", {n: used.errors})) : "") + capText));
      }

      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "cl-btn " + (p.enabled ? "cl-btn--ghost" : "cl-btn--primary");
      toggle.textContent = p.enabled ? tr("media.turn_off") : tr("media.turn_on");
      toggle.onclick = async () => {
        busy(toggle, true, tr("media.working"));
        try {
          await api("/api/media/providers/" + encodeURIComponent(p.key),
                    { enabled: !p.enabled }, p.enabled ? "DELETE" : "POST");
          toast(p.enabled ? tr("media.turned_off", {label: p.label}) : tr("media.turned_on", {label: p.label}), "ok");
          await loadProviders();
        } catch (e) { toast(e.message, "error"); busy(toggle, false); }
      };
      const row = el("div", "row row--tight");
      row.appendChild(toggle);
      card.appendChild(row);

      const fields = (p.config_fields || []).slice();
      // Every provider gets the same brake: a cap on how many calls it may
      // make in a day. Zero means no cap.
      fields.push({ key: "daily_cap", label: tr("media.daily_cap_label"),
                    type: "text", placeholder: "0",
                    help: tr("media.daily_cap_help") });
      if (fields.length) {        const form = el("div", "provider__fields");
        if (p.effective_base_url) {
          // Where the work really goes, which is not always what is stored
          // here: a provider can inherit the server from the product.
          form.appendChild(el("p", "provider__health",
            tr("media.work_goes_to", {url: p.effective_base_url})));
        }
        fields.forEach((f) => {
          const field = el("div", "field");
          const label = document.createElement("label");
          label.className = "cl-label";
          label.textContent = f.label;
          const input = document.createElement("input");
          input.type = f.type === "password" ? "password" : "text";
          input.placeholder = f.placeholder || "";
          // A secret is never sent back, so the field starts empty: leaving
          // it empty keeps the stored key.
          input.value = f.secret ? "" : ((p.default_config || {})[f.key] || "");
          input.dataset.key = f.key;
          field.appendChild(label);
          field.appendChild(input);
          if (f.help) field.appendChild(el("p", "hint", f.help));
          form.appendChild(field);
        });
        const save = document.createElement("button");
        save.type = "button";
        save.className = "cl-btn cl-btn--block";
        save.textContent = tr("media.save_provider", {label: p.label});
        save.onclick = async () => {
          const config = {};
          form.querySelectorAll("input").forEach((i) => {
            // The cap is always sent, even empty: clearing it means "no
            // cap". A secret left empty keeps the one that is stored.
            if (i.value || i.dataset.key === "daily_cap") {
              config[i.dataset.key] = i.dataset.key === "daily_cap"
                ? (i.value || "0") : i.value;
            }
          });
          busy(save, true, tr("media.saving"));
          try {
            await api("/api/media/providers/" + encodeURIComponent(p.key),
                      { config, enabled: true });
            toast(tr("media.saved_provider", {label: p.label}), "ok");
            await loadProviders();
          } catch (e) { toast(e.message, "error"); busy(save, false); }
        };
        form.appendChild(save);
        card.appendChild(form);
      }
      list.appendChild(card);
    });
  }

  // ── video model capabilities drive the form ────────────────────────────
  function currentCap() {
    return state.caps.find((c) => c.model === $("vidModel").value) || state.caps[0];
  }

  function fillModels(status) {
    const sel = $("vidModel");
    sel.textContent = "";
    state.caps.forEach((c) => {
      const o = document.createElement("option");
      o.value = c.model;
      const tags = [];
      if (c.default) tags.push(tr("media.quality"));
      if (c.fast) tags.push(tr("media.fast"));
      if (!c.native_audio) tags.push(tr("media.silent"));
      o.textContent = c.model + (tags.length ? "  (" + tags.join(", ") + ")" : "");
      sel.appendChild(o);
    });
    sel.onchange = () => {
      const c = currentCap();
      fill($("vidDur"), c.durations);
      onDurationChange();
      // The engine follows the keyframe's aspect; a ratio there is meaningless.
      const locked = !!state.keyframe || !c.accepts_ratio;
      $("vidRatio").disabled = locked;
      $("vidRatio").title = locked ? tr("media.keyframe_aspect") : "";
      $("audioNote").textContent = c.native_audio
        ? tr("media.model_sound")
        : tr("media.model_silent");
      $("audioNote").className = "note" + (c.native_audio ? "" : " note--warn");
    };
    if (sel.options.length) sel.onchange();
  }

  function onDurationChange() {
    const c = currentCap();
    if (!c) return;
    const dur = parseInt($("vidDur").value || "6", 10);
    const allowed = c.resolutions_by_duration[String(dur)] || c.resolutions;
    fill($("vidRes"), allowed);
    const saved = $("vidRes").dataset.saved;
    if (saved && allowed.includes(saved)) $("vidRes").value = saved;
  }

  $("vidDur").addEventListener("change", onDurationChange);

  function fillProjects() {
    fetch("/api/projects").then((r) => r.json()).then((d) => {
      // The endpoint answers with a bare list; older payloads wrapped it.
      const rows = Array.isArray(d) ? d : (d.projects || d.rows || []);
      if (!rows.length) return;
      const sel = $("filterProject");
      const current = sel.value;
      sel.textContent = "";
      const all = document.createElement("option");
      all.value = ""; all.textContent = tr("media.all_projects");
      sel.appendChild(all);
      rows.forEach((p) => {
        const o = document.createElement("option");
        o.value = p.key || p.project_key || p.name;
        o.textContent = p.name || o.value;
        sel.appendChild(o);
      });
      sel.value = current;
    }).catch(() => {});
  }

  // ── tabs ───────────────────────────────────────────────────────────────
  const TABS = [["tab-image", "pane-image"], ["tab-vary", "pane-vary"],
                ["tab-video", "pane-video"], ["tab-providers", "pane-providers"]];
  TABS.forEach(([tab, pane]) => {
    $(tab).onclick = () => {
      TABS.forEach(([t, p]) => {
        $(t).setAttribute("aria-selected", String(t === tab));
        $(p).hidden = (p !== pane);
      });
    };
  });

  // ── keyframe ───────────────────────────────────────────────────────────
  function setKeyframe(asset) {
    state.keyframe = asset;
    const box = $("keyframeBox");
    if (!asset) {
      $("kfImg").hidden = true; $("kfClear").hidden = true;
      $("kfInfo").textContent = tr("media.no_keyframe");
      return;
    }
    $("kfImg").src = asset.url; $("kfImg").hidden = false; $("kfClear").hidden = false;
    $("kfInfo").textContent = tr("media.from_asset", {id: asset.id});
    const cap = currentCap();
    if (cap && !cap.keyframe_modes.length) {
      $("vidWarn").textContent = tr("media.cannot_start_from_image", {model: cap.model});
    } else {
      $("vidWarn").textContent = "";
    }
  }
  $("kfClear").onclick = () => setKeyframe(null);

  // ── actions ────────────────────────────────────────────────────────────
  $("btnImage").onclick = async () => {
    const button = $("btnImage");
    const preset = [...$("presetBar").children].find((c) => c.dataset.picked);
    const payload = {
      prompt: $("imgPrompt").value.trim(),
      background: $("imgBg").value || undefined,
      aspect_ratio: $("imgRatio").value,
      resolution: $("imgRes").value,
      n: parseInt($("imgN").value, 10),
      provider: $("imgProvider").value || undefined,
    };
    busy(button, true, tr("media.generating"));
    try {
      const res = await api("/api/media/image", payload);
      toast(tr("media.saved_images", {n: res.meta.saved || 1}), "ok");
      await refresh();
    } catch (e) { toast(e.message, "error"); }
    finally { busy(button, false); }
  };

  $("btnVary").onclick = async () => {
    const button = $("btnVary");
    const id = $("varyId").value.trim();
    if (!id) { toast(tr("media.pick_image_first"), "error"); return; }
    busy(button, true, tr("media.generating"));
    try {
      const res = await api("/api/media/vary", {
        asset_id: Number(id), prompt: $("varyPrompt").value.trim() || undefined,
        aspect_ratio: $("varyRatio").value, n: parseInt($("varyN").value, 10),
        provider: $("varyProvider").value || undefined,
      });
      toast(tr("media.saved_variations", {n: res.meta.saved || 1}), "ok");
      await refresh();
    } catch (e) { toast(e.message, "error"); }
    finally { busy(button, false); }
  };

  $("btnVideo").onclick = async () => {
    const button = $("btnVideo");
    const payload = {
      prompt: $("vidPrompt").value.trim(),
      model: $("vidModel").value,
      duration: parseInt($("vidDur").value || "6", 10),
      resolution: $("vidRes").value,
      image_asset_id: state.keyframe ? state.keyframe.id : undefined,
      provider: $("vidProvider").value || undefined,
    };
    if (!$("vidRatio").disabled) payload.ratio = $("vidRatio").value;
    busy(button, true, tr("media.queueing"));
    try {
      const res = await api("/api/media/video", payload);
      toast(res.fell_back
        ? tr("media.queued_fallback", {model: res.model})
        : tr("media.queued_on", {model: res.model}), "ok");
      await refresh();
    } catch (e) { toast(e.message, "error"); }
    finally { busy(button, false); }
  };

  // ── library ────────────────────────────────────────────────────────────
  // Built with DOM nodes rather than innerHTML: a prompt, a file name or a
  // model name is user-authored text, and this page renders whatever the
  // library happens to hold.
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  async function refresh() {
    const params = new URLSearchParams();
    if ($("filterKind").value) params.set("kind", $("filterKind").value);
    if ($("filterProject").value) params.set("project_key", $("filterProject").value);
    try {
      const data = await api("/api/media/assets?" + params.toString());
      renderGallery(data.rows || []);
      renderJobs(data.jobs || []);
    } catch (e) { /* the toast already carries engine problems */ }
  }

  function renderGallery(rows) {
    const box = $("gallery");
    box.textContent = "";
    if (!rows.length) { box.appendChild(el("p", "cl-empty", tr("media.nothing_generated"))); return; }
    rows.forEach((a) => {
      const tile = el("div", "tile");
      const frame = el("div", "frame");
      if (a.kind === "video") {
        const v = el("video");
        v.src = a.url; v.muted = true; v.loop = true; v.playsInline = true;
        frame.appendChild(v);
      } else if (a.kind === "audio") {
        frame.appendChild(el("span", "cl-empty", "audio"));
      } else {
        const img = el("img");
        img.src = a.url; img.alt = a.prompt || tr("media.generated_image_alt"); img.loading = "lazy";
        frame.appendChild(img);
      }
      tile.appendChild(frame);

      const meta = el("div", "meta");
      const prompt = el("div", "prompt", a.prompt || "");
      prompt.title = a.prompt || "";
      meta.appendChild(prompt);
      const when = a.created_at ? new Date(a.created_at * 1000).toLocaleString() : "";
      meta.appendChild(el("div", "hint", a.model ? when + " \u00b7 " + a.model : when));
      tile.appendChild(meta);

      const drop = el("button", "cl-btn cl-btn--ghost tile-drop", "\u2715");
      drop.type = "button";
      drop.title = tr("media.delete_asset_title");
      drop.setAttribute("aria-label", tr("media.delete_asset_label", {id: a.id}));
      drop.onclick = () => removeAsset(a);
      tile.querySelector(".frame").appendChild(drop);

      if (a.kind === "image") {
        const acts = el("div", "acts");
        const vary = el("button", "cl-btn", tr("media.vary"));
        vary.type = "button";
        vary.onclick = () => {
          $("varyId").value = a.id;
          $("tab-vary").click();
          $("varyPrompt").focus();
        };
        const animate = el("button", "cl-btn", tr("media.animate"));
        animate.type = "button";
        animate.onclick = () => {
          setKeyframe(a);
          $("tab-video").click();
          if (!$("vidPrompt").value.trim()) $("vidPrompt").value = ANIMATE_DEFAULT;
          $("vidPrompt").focus();
        };
        acts.appendChild(vary);
        acts.appendChild(animate);
        tile.appendChild(acts);
      }
      box.appendChild(tile);
    });
  }

  async function removeAsset(asset) {
    if (!await confirmAction(tr("media.delete_confirm") + "\n\n"
      + (asset.prompt || "").slice(0, 120), _confirmLabels())) return;
    try {
      await api("/api/media/assets/" + asset.id, undefined, "DELETE");
      toast(tr("media.deleted"), "ok");
      await refresh();
    } catch (e) { toast(e.message, "error"); }
  }

  function renderJobs(jobs) {
    const box = $("jobs");
    box.textContent = "";
    const live = jobs.filter((j) => j.status === "queued" || j.status === "running");
    if (!live.length) { box.appendChild(el("p", "cl-empty", tr("media.nothing_queued"))); return; }
    live.forEach((j) => {
      const row = el("div", "job");
      row.appendChild(el("span", "spin"));
      const p = el("span", "p", j.prompt || "");
      p.title = j.prompt || "";
      row.appendChild(p);
      row.appendChild(el("span", "m", (j.model || "") + " \u00b7 " + j.status));
      box.appendChild(row);
    });
  }

  function startPolling() {
    if (state.timer) clearInterval(state.timer);
    state.timer = setInterval(async () => {
      const data = await api("/api/media/assets");
      renderJobs(data.jobs || []);
      const settled = (data.jobs || []).some((j) => j.status === "succeeded");
      if (settled) await refresh();
    }, 6000);
  }

  $("filterKind").onchange = refresh;
  $("filterProject").onchange = refresh;
  // Keep a preset-picked subject in sync with the editable prompt.
  $("imgSubject").addEventListener("input", () => {
    const value = $("imgSubject").value.trim();
    if (!value) return;
    const current = $("imgPrompt").value;
    if (current.includes("{subject}") || !current) $("imgPrompt").value = current.replace("{subject}", value);
  });

  // The words of the page, painted again when the language changes.
  function paintWords() {
    const status = state.status;
    if (status) {
      $("engineLine").textContent = status.engine
        + (status.ffmpeg ? " · " + tr("media.ffmpeg_ready") : " · " + tr("media.ffmpeg_missing"));
      $("enginePill").textContent = status.available ? tr("media.engine_ready") : tr("media.cli_not_found");
    }
    fillProviderSelects();
    renderProviders();
    refresh();
  }

  // The words arrive over the network: the page paints when they are here.
  function start() {
    boot();
    if (window._i18n && window._i18n.onLocaleChange) {
      window._i18n.onLocaleChange(function () { paintWords(); });
    }
  }
  // The words arrive over the network: the page paints when they are here.
  // i18n.js is deferred, so it has run by the time the document is ready.
  function whenWords(){
    var w = window._i18n;
    if(w && w.ready) return w.ready().then(start, start);
    return start();
  }
  if(document.readyState === 'loading') document.addEventListener('DOMContentLoaded', whenWords);
  else whenWords();
})();
