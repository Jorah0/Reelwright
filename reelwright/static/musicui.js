/* Music tab (#/music): the song list and the music maker (arrangement, drum grid / piano roll, mixer, AI assist,
   export to the media library). Sound comes from music.js (RWMusic); routes_music.py stores songs and keeps every value
   in range. Loaded after app.js: uses its view, api, esc, fmt, toast, fail, confirmBox, $ / $$ and routes. */
"use strict";

function MusicPage(sid) {
  const R = RWMusic, NAMEW = 110; // the arrangement's track-name column (px)
  let BW = 26; // px per bar: the arrangement fills its card (renderArr)
  const M = { song: null, srv: null, track: null, pattern: null, item: -1, len: 2, cur: { r: 0, s: 0 }, loop: false,
    hist: RWUndo.History(100, 1000), ai: null, asking: false, askText: "", scope: "song",
    lib: null, bufs: {}, bad: new Set(), // sample tracks: library sounds by id, their decoded audio, ones that failed
    autoOpen: new Map(), // track id -> the setting its open automation lane shows
    lbar: 0 }; // the arrangement's keyboard cursor (bar) on a focused lane
  let ctx = null, eng = null, saveT = null, keys = new Set(), keyH = null, listening = false, dead = false;
  const url = () => `/api/music/songs/${encodeURIComponent(sid)}`;
  const trk = () => M.song.tracks.find((t) => t.id === M.track);
  const pat = () => trk()?.patterns[M.pattern];
  const noteName = (p) => R.KEYS[p % 12] + (Math.floor(p / 12) - 1);
  const loading = `<div class="page"><div class="empty"><span class="spin"></span></div></div>`;

  this.mount = async () => {
    if (!sid) return listPage();
    view.innerHTML = loading;
    try { M.song = await api(url()); } catch (e) {
      if (e.status !== 404) throw e;
      view.innerHTML = `<div class="page"><div class="card empty"><b>Song not found</b><a href="#/music">Back to your songs</a></div></div>`;
      return;
    }
    M.srv = structuredClone(M.song);
    fixSel();
    layout();
    keyH = (e) => {
      if ($("#modal-root").innerHTML) return;
      const typing = e.target.closest("input, textarea, select, [contenteditable]");
      const z = (e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase();
      if (!typing && (z === "z" || z === "y")) { e.preventDefault(); undoRedo(z === "y" || e.shiftKey); return; }
      if (typing || z) return;
      if (e.code === "Space") { // play / stop, except on a button reached by keyboard: Space presses it
        if (!e.target.closest("button, a, summary")?.matches(":focus-visible")) { e.preventDefault(); togglePlay(); }
      }
      else if (e.target.closest(".mu-grid")) gridKey(e);
      else if (e.target.classList.contains("mu-lane") && ["ArrowLeft", "ArrowRight", "Enter"].includes(e.key)) laneKey(e);
      else if (e.target.closest(".mu-apt, .mu-alane")) autoKey(e);
      else if ((e.key === "Delete" || e.key === "Backspace") && M.item >= 0) { e.preventDefault(); removeItem(); }
    };
    document.addEventListener("keydown", keyH);
  };
  this.destroy = () => {
    dead = true;
    if (keyH) document.removeEventListener("keydown", keyH);
    view.oninput = null;
    if (keys.size) flush(); // an edit still on its debounce is saved, not lost
    eng?.stop();
    ctx?.close();
  };

  // ----- song list -----
  async function listPage() {
    view.innerHTML = loading;
    const [songs, tpls, bps, rules] = await Promise.all([api("/api/music/songs"), api("/api/music/templates"),
      api("/api/bumpers"), api("/api/bumpers/rules")]);
    if (dead) return;
    view.innerHTML = `<div class="page"><h1>Music</h1>
      <p class="sub">Make your own beats and songs for your shorts. Every sound is made in the app; an export goes to the media library as your own music, ready for any clip.</p>
      <div class="card stack"><b>Start a song</b><div class="row wrap gap-s">
        ${tpls.map((t) => `<button class="btn sm" data-new="${esc(t.id)}" title="${esc(t.description)}">${esc(t.name)} <span class="dim">${esc(t.bpm)} BPM</span></button>`).join("")}
        <button class="btn sm" data-new="">Blank song</button></div></div>
      <h2 class="mu-h2">Your songs</h2>
      ${songs.length ? `<div class="stack mu-list">${songs.map((s) => `<div class="card row mu-song">
          <a class="grow" href="#/music/${esc(s.id)}"><b>${esc(s.name)}</b><div class="dim">${esc(s.bpm)} BPM · ${esc(s.bars)} bars</div></a>
          <button class="btn sm" data-dup="${esc(s.id)}" aria-label="Duplicate ${esc(s.name)}" title="Duplicate">⧉</button>
          <button class="btn sm danger" data-del="${esc(s.id)}" aria-label="Delete ${esc(s.name)}" title="Delete">🗑</button></div>`).join("")}</div>`
        : `<div class="card empty mu-list"><b>No songs yet</b>Pick a style above to start from a ready-made beat, or start blank.</div>`}
      ${bumperSection(bps, rules)}</div>`;
    view.onchange = (e) => {
      if (!e.target.dataset.rule) return;
      const body = { by_type: {} };
      $$("select[data-rule]", view).forEach((s) => {
        if (s.dataset.type) (body.by_type[s.dataset.type] ||= {})[s.dataset.rule] = s.value;
        else body[s.dataset.rule] = s.value || null;
      });
      api("/api/bumpers/rules", { method: "PUT", body }).then(() => toast("Saved.")).catch(fail);
    };
    view.onclick = async (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      if (b.dataset.bnew || b.dataset.bedit) return bumperModal(b.dataset.bnew || bps.find((x) => x.id === b.dataset.bedit)?.kind, bps.find((x) => x.id === b.dataset.bedit));
      if (b.dataset.bprev) {
        const name = bps.find((x) => x.id === b.dataset.bprev)?.name || "";
        return modal(`<h2>Preview</h2><p class="dim" role="status"><span class="spin"></span> Rendering the preview…</p>
          <video src="/api/bumpers/${encodeURIComponent(b.dataset.bprev)}/preview" controls autoplay class="bp-video" hidden aria-label="Preview of ${esc(name)}"></video>
          <div class="foot"><button class="btn" data-close>Close</button></div>`, (m) => {
          const v = $("video", m), st = $("[role=status]", m);
          v.onloadeddata = () => { st.hidden = true; v.hidden = false; };
          v.onerror = () => { st.className = "mu-missing"; st.textContent = "Couldn't make the preview: check its picture, video or sound, then try again."; };
        });
      }
      b.disabled = true;
      try {
        if (b.dataset.bdel) {
          if (!await confirmBox("Delete this intro/outro?", "Clips that picked it get the automatic one from now on.")) return (b.disabled = false);
          await api(`/api/bumpers/${encodeURIComponent(b.dataset.bdel)}`, { method: "DELETE" });
          return await listPage();
        }
        if (b.dataset.new !== undefined) {
          const s = await api("/api/music/songs", { body: { template: b.dataset.new || null } });
          location.hash = `#/music/${s.id}`;
          return;
        }
        if (b.dataset.dup) await api(`/api/music/songs/${encodeURIComponent(b.dataset.dup)}/duplicate`, { body: {} });
        if (b.dataset.del) {
          if (!await confirmBox("Delete this song?", "Its exports stay in the media library and in any clip that uses them.")) return (b.disabled = false);
          await api(`/api/music/songs/${encodeURIComponent(b.dataset.del)}`, { method: "DELETE" });
        }
        await listPage();
      } catch (err) { fail(err); b.disabled = false; }
    };
  }

  // ----- intros & outros (bumpers): joined to a short when it renders -----
  const KIND = { intro: "Intro", outro: "Outro" }, LIM = { intro: [0.5, 1.5, 1.0], outro: [0.5, 5, 2.5] };
  function bumperSection(bps, rules) {
    const opts = (k, v, extra) => extra + bps.filter((b) => b.kind === k).map((b) =>
      `<option value="${esc(b.id)}" ${v === b.id ? "selected" : ""}>${esc(b.name)}</option>`).join("");
    const rule = (k, v, type) => `<select data-rule="${k}" ${type ? `data-type="${esc(type)}" aria-label="${esc(rules.types[type])} ${k}"` : `id="bp-def-${k}"`}>${type
      ? opts(k, v, `<option value="default" ${v === "default" ? "selected" : ""}>Default ${k}</option><option value="none" ${v === "none" ? "selected" : ""}>No ${k}</option>`)
      : opts(k, v, `<option value="">None</option>`)}</select>`;
    return `<h2 class="mu-h2">Intros &amp; outros</h2>
      <p class="sub">Joined to your shorts when they render, so the posted video has them. Outros are on by default; intros cost Shorts viewers, so keep one short or show it over the clip's first second.</p>
      <div class="row wrap gap-s"><button class="btn sm" data-bnew="intro">New intro</button><button class="btn sm" data-bnew="outro">New outro</button></div>
      ${bps.length ? `<div class="stack bp-list">${bps.map((b) => `<div class="card row bp-card"><span class="grow"><b>${esc(b.name)}</b>
          <div class="dim">${KIND[b.kind]} · ${esc(b.d)} s · ${b.kind === "intro" && b.mode === "overlay" ? "over the clip's start" : b.kind === "intro" ? "before the clip" : "after the clip"}</div></span>
          <button class="btn sm" data-bprev="${esc(b.id)}" aria-label="Preview ${esc(b.name)}" title="Preview">▶</button>
          <button class="btn sm" data-bedit="${esc(b.id)}">Edit</button>
          <button class="btn sm danger" data-bdel="${esc(b.id)}" aria-label="Delete ${esc(b.name)}" title="Delete">🗑</button></div>`).join("")}</div>
        <div class="card stack"><b>Which clips get them</b>
          <div class="row wrap gap-s"><label class="field">Default intro ${rule("intro", rules.intro)}</label><label class="field">Default outro ${rule("outro", rules.outro)}</label></div>
          <details><summary>By category</summary><div class="stack bp-types">${Object.entries(rules.types).map(([t, label]) => `<div class="row wrap gap-s">
            <span class="grow">${esc(label)}</span>${rule("intro", rules.by_type[t]?.intro || "default", t)}${rule("outro", rules.by_type[t]?.outro || "default", t)}</div>`).join("")}</div></details>
          <span class="dim">A clip can also pick its own in the Editor (Edit › Audio). Changes apply to the next render.</span></div>`
        : `<div class="card empty bp-list"><b>No intros or outros yet</b>Make an outro (a card with "Thanks for watching", your logo, or a sting from your music) and every short ends with it.</div>`}`;
  }

  async function bumperModal(kind, b) {
    const all = await api("/api/assets"), own = (a) => a.source?.provider === "reelwright-music";
    const pics = all.filter((a) => ["image", "video", "gif"].includes(a.kind));
    const sounds = all.filter((a) => a.kind === "sound").sort((x, y) => own(y) - own(x));
    const v = b?.visual || { color: "#111827", text: kind === "outro" ? "Thanks for watching" : "" }, [lo, hi, dft] = LIM[kind];
    modal(`<h2>${b ? "Edit" : "New"} ${kind}</h2><div class="stack">
      <label class="field">Name<input type="text" id="bp-name" maxlength="60" value="${esc(b?.name || KIND[kind])}"></label>
      <label class="field">Look<select id="bp-look"><option value="">Colour card with text</option>${pics.map((a) =>
        `<option value="${esc(a.id)}" ${v.asset_id === a.id ? "selected" : ""}>${esc(a.name)} (${esc(a.kind)})</option>`).join("")}</select></label>
      <div id="bp-cardf" class="row wrap gap-s"><label class="field">Colour<input type="color" id="bp-color" value="${esc(v.color || "#111827")}"></label>
        <label class="field grow">Text<input type="text" id="bp-text" maxlength="60" value="${esc(v.text || "")}"></label></div>
      <label class="field">Length: <span id="bp-dv">${esc(b?.d ?? dft)} s</span><input type="range" id="bp-d" min="${lo}" max="${hi}" step="0.1" value="${esc(b?.d ?? dft)}"></label>
      ${kind === "intro" ? `<p class="muted">Intros cost Shorts viewers: keep it short, or show it over the clip's first second.</p>
        <div class="row wrap gap-s" role="radiogroup" aria-label="Show the intro"><label><input type="radio" name="bp-mode" value="segment" ${b?.mode !== "overlay" ? "checked" : ""}> Before the clip</label>
        <label><input type="radio" name="bp-mode" value="overlay" ${b?.mode === "overlay" ? "checked" : ""}> Over the clip's start</label></div>` : ""}
      <label class="field">Sound<select id="bp-sound"><option value="">None</option>${sounds.map((a) =>
        `<option value="${esc(a.id)}" ${b?.sound_asset_id === a.id ? "selected" : ""}>${esc(a.name)}${own(a) ? " (your music)" : ""}</option>`).join("")}</select></label>
      </div><div class="foot"><button class="btn" data-close>Cancel</button><button class="btn primary" id="bp-save">Save</button></div>`, (m, close) => {
      const look = $("#bp-look", m), cardf = $("#bp-cardf", m), d = $("#bp-d", m);
      const sync = () => (cardf.hidden = !!look.value);
      look.onchange = sync;
      sync();
      d.oninput = () => ($("#bp-dv", m).textContent = `${(+d.value).toFixed(1)} s`);
      $("#bp-save", m).onclick = async (ev) => {
        ev.target.disabled = true;
        const body = { name: $("#bp-name", m).value, d: +d.value, sound_asset_id: $("#bp-sound", m).value || null,
          visual: look.value ? { asset_id: look.value } : { color: $("#bp-color", m).value, text: $("#bp-text", m).value },
          mode: m.querySelector("input[name=bp-mode]:checked")?.value || "segment" };
        try {
          if (b) await api(`/api/bumpers/${encodeURIComponent(b.id)}`, { method: "PATCH", body });
          else await api("/api/bumpers", { body: { ...body, kind } });
          close();
          await listPage();
        } catch (err) { fail(err); ev.target.disabled = false; }
      };
    });
  }

  // ----- saving & undo: a PATCH carries whole top-level keys of the song (tracks, arrangement, ...) -----
  function edit(changed, delay = 600) {
    changed.forEach((k) => keys.add(k));
    eng?.load(M.song);
    clearTimeout(saveT);
    saveT = setTimeout(flush, delay);
  }
  let saving = Promise.resolve();
  function flush() { // one save at a time: each starts from the reply of the one before (M.srv, undo)
    clearTimeout(saveT);
    return (saving = saving.then(save).catch(fail)); // never left rejected: the next save still runs
  }
  async function save() {
    if (!keys.size) return;
    const body = Object.fromEntries([...keys].map((k) => [k, structuredClone(M.song[k])]));
    keys = new Set();
    const undo = RWUndo.inverse(body, M.srv);
    try {
      M.srv = await api(url(), { method: "PATCH", body });
      if (undo) M.hist.push(sid, undo, body);
    } catch (err) {
      fail(err);
      if (dead) return;
      M.song = await api(url()).catch(() => M.song);
      M.srv = structuredClone(M.song);
      fixSel(); eng?.load(M.song); renderAll();
    }
  }
  function undoRedo(redo) { // in the save chain, one request at a time; an edit made while it is on the wire is replaced by its reply
    clearTimeout(saveT);
    return (saving = saving.then(save).then(async () => {
      const body = redo ? M.hist.redo(sid) : M.hist.undo(sid);
      if (!body) return toast(redo ? "Nothing to redo." : "Nothing to undo.");
      M.song = await api(url(), { method: "PATCH", body });
      M.srv = structuredClone(M.song);
      if (dead) return; // left the page while it waited
      fixSel(); eng?.load(M.song); renderAll();
    }).catch(fail));
  }

  function fixSel() {
    const s = M.song;
    if (!s.tracks.some((t) => t.id === M.track)) M.track = s.tracks[0]?.id ?? null;
    const t = trk();
    if (!t || !t.patterns[M.pattern]) M.pattern = t ? Object.keys(t.patterns)[0] ?? null : null;
    if (M.item >= s.arrangement.length) M.item = -1;
  }
  function selTrack(id, pid) {
    M.track = id;
    M.pattern = pid ?? null;
    fixSel();
    M.cur = { r: 0, s: 0 };
    renderArr(); renderEd(); renderMix();
  }

  // ----- audio -----
  function audio() {
    if (!eng) {
      ctx = new AudioContext();
      eng = R.Engine(ctx);
      for (const [id, b] of Object.entries(M.bufs)) eng.setBuffer(id, b);
      eng.load(M.song);
      eng.onStep(drawHead);
    }
    return eng;
  }
  function setPlayBtn() {
    const b = $("#mu-play"), on = !!eng?.playing();
    if (!b) return;
    b.textContent = on ? "■" : "▶";
    b.setAttribute("aria-label", on ? "Stop" : "Play");
  }
  function togglePlay() {
    const e = audio();
    if (e.playing()) { e.stop(); if (listening) stopListen(); drawHead(null); }
    else e.play(0);
    setPlayBtn();
  }
  function loopRange() {
    const a = M.song.arrangement[M.item];
    return a ? [a.bar, a.bar + a.bars] : [0, Math.max(1, Math.ceil(R.songSeconds(M.song) / R.barSeconds(M.song.bpm)))];
  }
  function drawHead(step) {
    if (dead) return;
    const h = $(".mu-playhead");
    $$(".mu-cell.play").forEach((c) => c.classList.remove("play"));
    if (step == null) { if (h) h.hidden = true; setPlayBtn(); return; }
    if (h) { h.hidden = false; h.style.left = `${NAMEW + (step / R.STEPS) * BW}px`; }
    const p = pat();
    if (p) $$(`.mu-grid .mu-cell[data-s="${step % p.steps}"]`).forEach((c) => c.classList.add("play"));
  }
  function stopListen() {
    listening = false;
    eng?.stop();
    eng?.load(M.song);
    drawHead(null);
    renderAi();
  }

  // ----- sample tracks: library sounds, decoded here and handed to the engine by asset id -----
  // ponytail: mirrors music.guess_bpm (a loop's tempo from its length); only prefills a field the creator can change
  const guessBpm = (sec) => {
    const f = [1, 2, 4, 8, 16, 32].map((b) => (b * 240) / sec).filter((x) => x >= 70 && x <= 180);
    return f.length ? Math.round(f.reduce((a, b) => (Math.abs(b - 120) < Math.abs(a - 120) ? b : a)) * 10) / 10 : 0;
  };
  async function library(fresh = false) {
    if (!M.lib || fresh) M.lib = Object.fromEntries((await api("/api/assets")).filter((a) => a.kind === "sound").map((a) => [a.id, a]));
    return M.lib;
  }
  async function decode(a) {
    if (M.bufs[a.id]) return M.bufs[a.id];
    const r = await fetch(`/assets/${encodeURI(a.file)}`);
    if (!r.ok) throw new Error(`Couldn't load “${a.name}”.`);
    const buf = await new OfflineAudioContext(2, 1, 48000).decodeAudioData(await r.arrayBuffer());
    M.bufs[a.id] = buf;
    eng?.setBuffer(a.id, buf);
    return buf;
  }
  async function loadSamples() {
    const ids = M.song.tracks.filter((t) => t.kind === "sample").flatMap((t) => [t.asset_id, t.stretch?.asset_id]).filter(Boolean);
    const first = !M.lib;
    if (!ids.length) return;
    try { await library(); } catch (err) { return fail(err); }
    const todo = ids.filter((id) => M.lib[id] && !M.bufs[id] && !M.bad.has(id));
    await Promise.all(todo.map((id) => decode(M.lib[id]).catch(() => M.bad.add(id))));
    if ((first || todo.length) && !dead) renderMix();
  }
  function chop(buf, mode, bpm) {
    if (mode === "transients") return R.onsets(buf.getChannelData(0), buf.sampleRate);
    return mode === "whole" ? [0] : R.evenSlices(buf.duration, ((mode === "bar" ? 4 : 1) * 60) / bpm);
  }
  // The new track's first pattern: every slice once, where it falls in the source, as long as the gap to the next.
  function firstPattern(slices, seconds, bpm) {
    const steps = Math.min(256, Math.max(1, Math.ceil(seconds / R.barSeconds(bpm) - 1e-6)) * R.STEPS);
    const at = slices.map((x) => Math.round(x / R.stepSeconds(bpm))), notes = [];
    at.forEach((s, i) => { if (s < steps && s !== at[i - 1]) notes.push({ s, p: i, l: Math.max(1, Math.min(steps, at[i + 1] ?? steps) - s), v: 0.8 }); });
    return { steps, notes };
  }
  async function sampleModal(t) {
    let lib;
    try { lib = await library(!t); } catch (err) { return fail(err); }
    if (dead) return; // left the page while the library loaded
    const own = (a) => a.source?.provider === "reelwright-music", guess = (a) => a?.music?.bpm || guessBpm(a?.duration);
    const sounds = Object.values(lib).sort((x, y) => own(y) - own(x));
    if (!t && !sounds.length) return toast("Add a sound to the media library first (Library), then make a sample track from it.", "err");
    const label = t ? "Re-chop" : "Add track";
    modal(`<h2>${t ? "Re-chop" : "New sample track"}</h2><div class="stack">
      ${t ? `<p>${esc(lib[t.asset_id]?.name || "")}</p>` : `<label class="field">Sound<select id="smp-asset">${sounds.map((a) =>
        `<option value="${esc(a.id)}">${esc(a.name)}${own(a) ? " (your music)" : ""} · ${esc(fmt(a.duration))}</option>`).join("")}</select></label>`}
      <label class="field">Its tempo in BPM (0 if it isn't a loop)<input type="number" id="smp-bpm" min="0" max="240" step="0.1" value="${esc(t ? t.src_bpm : guess(sounds[0]))}"></label>
      <label class="field">Chop into<select id="smp-chop">${[["beat", "Beats"], ["bar", "Bars"], ["transients", "Hits (where it gets louder)"], ["whole", "One slice (the whole sound)"]]
        .map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select></label>
      <p class="muted">It plays in time with the song. If that makes it sound higher or lower, use “Keep pitch” in the mixer.</p>
      </div><div class="foot"><button class="btn" data-close>Cancel</button><button class="btn primary" id="smp-add">${label}</button></div>`, (m, close) => {
      const sel = $("#smp-asset", m), bpm = $("#smp-bpm", m);
      if (sel) sel.onchange = () => (bpm.value = guess(lib[sel.value]));
      $("#smp-add", m).onclick = async (ev) => {
        const b = ev.target;
        b.disabled = true; b.innerHTML = `<span class="spin"></span> Chopping…`;
        try {
          const a = lib[t ? t.asset_id : sel.value], v = Math.round(Number(bpm.value) * 10) / 10, src = v >= 40 && v <= 240 ? v : 0;
          const buf = await decode(a), slices = chop(buf, $("#smp-chop", m).value, src || M.song.bpm);
          if (dead) return close();
          if (t) { // re-chop: notes on slices that no longer exist go (Ctrl+Z brings them back)
            if (t.src_bpm !== src) t.stretch = null;
            Object.assign(t, { slices, src_bpm: src });
            for (const p of Object.values(t.patterns)) p.notes = p.notes.filter((n) => n.p < slices.length);
            edit(["tracks"]); close(); return renderAll();
          }
          const id = newId("t", M.song.tracks.map((x) => x.id));
          M.song.tracks.push({ id, name: a.name.slice(0, 40), kind: "sample", instrument: "sample", asset_id: a.id, src_bpm: src, slices, stretch: null,
            vol: 0.8, pan: 0, mute: false, solo: false, fx: { reverb: 0, delay: 0, cutoff: 1 }, auto: {},
            patterns: { p1: firstPattern(slices, buf.duration, src || M.song.bpm) } });
          edit(["tracks"]); close(); selTrack(id);
        } catch (err) { fail(err); b.disabled = false; b.textContent = label; }
      };
    });
  }
  async function stretch(t, b) { // a pitch-keeping copy at the song's tempo, filed in the library with the original's licence
    const bpm = M.song.bpm, src = t.src_bpm, aid = t.asset_id;
    b.disabled = true; b.innerHTML = `<span class="spin"></span> Stretching…`;
    try {
      const a = await api("/api/music/stretch", { body: { asset_id: aid, from_bpm: src, to_bpm: bpm } });
      M.lib[a.id] = a;
      await decode(a);
      const cur = M.song.tracks.find((x) => x.id === t.id); // still the sound and tempos the copy was made from?
      if (!dead && cur && cur.asset_id === aid && cur.src_bpm === src && M.song.bpm === bpm) { cur.stretch = { asset_id: a.id, bpm }; edit(["tracks"]); }
    } catch (err) { fail(err); }
    if (!dead) renderMix();
  }
  function sampleInfo(t) {
    const a = M.lib?.[t.asset_id], k = esc(t.id), bpm = M.song.bpm;
    const state = !M.lib ? `<span class="dim">Loading sound…</span>` : !a ? `<span class="mu-missing" role="status">Missing sound — it was removed from the library</span>`
      : M.bad.has(a.id) ? `<span class="mu-missing" role="status">Can't read “${esc(a.name)}”</span>` : `<span class="dim grow">${esc(a.name)}</span>`;
    const pitch = !a || !(t.src_bpm > 0) || t.src_bpm === bpm ? "" : t.stretch?.bpm === bpm && M.lib[t.stretch.asset_id] ? `<span class="dim">Pitch kept</span>`
      : `<button class="btn xs" data-stretch="${k}" title="Make a copy at ${esc(bpm)} BPM that keeps the original pitch">Keep pitch at ${esc(bpm)} BPM</button>`;
    return `<div class="row wrap gap-s mu-smp">${state}
      <label class="dim">Source BPM <input type="number" class="mu-num" min="0" max="240" step="0.1" value="${esc(t.src_bpm)}" data-t="${k}" data-k="src_bpm" aria-label="Tempo of ${esc(t.name)}'s sound (0 if it isn't a loop)"></label>
      ${pitch}${a ? `<button class="btn xs" data-rechop="${k}">Re-chop</button>` : ""}</div>`;
  }

  // ----- layout -----
  function layout() {
    view.innerHTML = `<div class="page mu">
      <div class="row wrap mu-top" id="mu-top"></div>
      <div class="card mu-arr-card"><div class="row wrap"><b>Arrangement</b><span class="dim mu-hint">Click an empty bar to place the selected pattern · click a block to select it · Delete removes it</span></div>
        <div class="mu-arr" id="mu-arr"></div><p class="sr-only" id="mu-say" aria-live="polite"></p><div class="row wrap gap-s mu-secs" id="mu-secs"></div></div>
      <div class="mu-main"><div class="card mu-ed" id="mu-ed"></div>
        <div class="mu-side"><div class="card" id="mu-mix"></div><div class="card" id="mu-ai"></div></div></div></div>`;
    renderAll();
    view.onclick = click;
    view.onchange = change;
    view.oninput = input;
  }
  function renderAll() { renderTop(); renderArr(); renderEd(); renderMix(); renderAi(); loadSamples(); }

  function renderTop() {
    const s = M.song;
    $("#mu-top").innerHTML = `<a class="btn ghost sm" href="#/music">← Songs</a>
      <input type="text" id="mu-name" class="mu-name" aria-label="Song name" maxlength="80" value="${esc(s.name)}">
      <label class="row gap-s dim">BPM <input type="number" id="mu-bpm" class="mu-num" min="40" max="240" value="${esc(s.bpm)}" aria-label="Tempo in beats per minute"></label>
      <select id="mu-key" aria-label="Key">${R.KEYS.map((k) => `<option${k === s.key ? " selected" : ""}>${k}</option>`).join("")}</select>
      <select id="mu-scale" aria-label="Scale">${Object.keys(R.SCALES).map((k) => `<option value="${k}"${k === s.scale ? " selected" : ""}>${k.replace("_", " ")}</option>`).join("")}</select>
      <label class="row gap-s dim">Bars <input type="number" id="mu-bars" class="mu-num" min="1" max="128" value="${esc(s.bars)}" aria-label="Song length in bars"></label>
      <button class="btn" id="mu-play" aria-label="Play" title="Play / stop (Space)">▶</button>
      <button class="btn${M.loop ? " on" : ""}" id="mu-loop" aria-pressed="${M.loop}" aria-label="Loop" title="Loop the selected block (or the whole song)">⟲</button>
      <button class="btn ghost" data-act="undo" aria-label="Undo" title="Undo (Ctrl+Z)">↶</button>
      <button class="btn ghost" data-act="redo" aria-label="Redo" title="Redo (Ctrl+Y)">↷</button>
      <span class="grow"></span><span class="dim" id="mu-len-s">${fmt(R.songSeconds(s), 0)}</span>
      <button class="btn primary" id="mu-export">⇩ Export to library</button>`;
    setPlayBtn();
  }

  function renderArr() {
    const s = M.song;
    BW = Math.max(26, Math.floor(($("#mu-arr").clientWidth - NAMEW - 4) / s.bars));
    const w = s.bars * BW, lines = `background-image:repeating-linear-gradient(90deg,#ffffff10 0 1px,transparent 1px ${BW}px),repeating-linear-gradient(90deg,#ffffff26 0 1px,transparent 1px ${BW * 4}px)`;
    const ruler = `<div class="mu-ruler" style="width:${w}px">${s.sections.map((x) => `<span class="mu-sec" style="left:${x.bar * BW}px;width:${x.bars * BW - 2}px" title="${esc(x.name)}">${esc(x.name)}</span>`).join("")}
      ${Array.from({ length: s.bars }, (_, i) => (i % 4 ? "" : `<i style="left:${i * BW}px">${i + 1}</i>`)).join("")}</div>`;
    const lanes = s.tracks.map((t) => `<div class="mu-ln"><button class="mu-lane-name${t.id === M.track ? " sel" : ""}" data-track="${esc(t.id)}">${esc(t.name)}</button>
      <button class="mu-autotog${M.autoOpen.has(t.id) ? " on" : ""}" data-autotog="${esc(t.id)}" aria-pressed="${M.autoOpen.has(t.id)}" aria-label="Automation for ${esc(t.name)}" title="Automation: change volume, tone or effects over time">∿</button></div>
      <div class="mu-lane" data-lane="${esc(t.id)}" style="width:${w}px;${lines}" tabindex="0" role="group" aria-label="${esc(laneLabel(t))}">
        <i class="mu-lcur" style="left:${Math.min(M.lbar, s.bars - 1) * BW}px;width:${BW}px"></i>${s.arrangement.map((a, i) => (a.track !== t.id ? "" :
        `<button class="mu-block${i === M.item ? " sel" : ""}" data-item="${i}" style="left:${a.bar * BW}px;width:${a.bars * BW - 2}px" title="${esc(a.pattern)} · bars ${a.bar + 1}–${a.bar + a.bars}">${esc(a.pattern)}</button>`)).join("")}</div>
      ${M.autoOpen.has(t.id) ? autoRow(t, w) : ""}`).join("");
    $("#mu-arr").innerHTML = `<div class="mu-arr-grid" style="grid-template-columns:${NAMEW}px ${w}px"><div></div>${ruler}${lanes}</div><div class="mu-playhead" hidden></div>`;
    $("#mu-secs").innerHTML = `<span class="dim">Sections</span>${s.sections.map((x, i) => `<span class="mu-secrow">
        <input type="text" data-sec="${i}" data-k="name" value="${esc(x.name)}" maxlength="30" aria-label="Section name">
        <label class="dim">bar <input type="number" class="mu-num" data-sec="${i}" data-k="bar" min="1" max="${s.bars}" value="${x.bar + 1}" aria-label="${esc(x.name)} starts at bar"></label>
        <label class="dim">× <input type="number" class="mu-num" data-sec="${i}" data-k="bars" min="1" max="${s.bars}" value="${x.bars}" aria-label="${esc(x.name)} length in bars"></label>
        <button class="btn xs ghost" data-delsec="${i}" aria-label="Remove section ${esc(x.name)}">×</button></span>`).join("")}
      <button class="btn xs" data-act="addsec">+ Section</button>`;
    const len = $("#mu-len-s");
    if (len) len.textContent = fmt(R.songSeconds(s), 0);
  }

  const laneLabel = (t) => `${t.name} lane, bar ${Math.min(M.lbar, M.song.bars - 1) + 1}: Enter places the selected pattern here, arrow keys move`;
  function laneKey(e) { // the keyboard's way to place a block: a bar cursor on the focused lane
    const lane = e.target, t = M.song.tracks.find((x) => x.id === lane.dataset.lane), d = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (d) {
      e.preventDefault();
      M.lbar = Math.max(0, Math.min(M.song.bars - 1, Math.min(M.lbar, M.song.bars - 1) + d * (e.shiftKey ? 4 : 1)));
      $(".mu-lcur", lane).style.left = `${M.lbar * BW}px`;
      lane.setAttribute("aria-label", laneLabel(t));
      $("#mu-say").textContent = `Bar ${M.lbar + 1}`; // a focused element's new label isn't re-read: say the move
    } else if (e.key === "Enter") {
      e.preventDefault();
      addItem(t.id, Math.min(M.lbar, M.song.bars - 1));
      $(`.mu-lane[data-lane="${CSS.escape(t.id)}"]`)?.focus();
    }
  }

  // ----- automation: points [song step, value] per setting; a lane with points replaces that knob -----
  const ALAB = { vol: "Volume", cutoff: "Tone", reverb: "Reverb", delay: "Delay" }, AH = 60, top = (k) => (k === "vol" ? 1.5 : 1);
  const ptLabel = (k, [s, v]) => `${ALAB[k]} ${v.toFixed(2)} at bar ${Math.floor(s / R.STEPS) + 1} beat ${Math.floor((s % R.STEPS) / 4) + 1}`;
  function autoRow(t, w) {
    const k = M.autoOpen.get(t.id), pts = t.auto?.[k] || [], x = (s) => (s / R.STEPS) * BW, y = (v) => (1 - v / top(k)) * AH;
    const line = pts.length ? [[0, pts[0][1]], ...pts, [M.song.bars * R.STEPS, pts[pts.length - 1][1]]].map(([s, v]) => `${x(s)},${y(v)}`).join(" ") : "";
    return `<select class="mu-autop" data-autop="${esc(t.id)}" aria-label="Setting automated on ${esc(t.name)}">${R.AUTO.map((a) =>
      `<option value="${a}"${a === k ? " selected" : ""}>${ALAB[a]}</option>`).join("")}</select>
      <div class="mu-alane" data-alane="${esc(t.id)}" style="width:${w}px" tabindex="0" role="group" title="Click to add a point · arrow keys move a point · Delete removes it"
        aria-label="${ALAB[k]} automation for ${esc(t.name)}: Enter adds a point at bar 1, then arrow keys move it and Delete removes it">
        <svg width="${w}" height="${AH}" aria-hidden="true">${line ? `<polyline points="${line}"/>` : ""}</svg>
        ${pts.map((p, i) => `<button class="mu-apt" data-apt="${esc(t.id)}" data-i="${i}" style="left:${x(p[0]) - 6}px;top:${y(p[1]) - 6}px" aria-label="${ptLabel(k, p)}"></button>`).join("")}</div>`;
  }
  // Put point i (null: a new one) at step with value v (step null: remove it); a point already on that step gives way.
  function setPoint(t, k, i, step, v) {
    const pts = [...((t.auto ||= {})[k] || [])];
    if (i != null) pts.splice(i, 1);
    const keep = pts.filter((p) => p[0] !== step);
    if (step != null) {
      if (keep.length >= 128) return toast("A lane holds up to 128 points.", "err");
      keep.push([step, v]);
    }
    keep.sort((a, b) => a[0] - b[0]);
    if (keep.length) t.auto[k] = keep; else delete t.auto[k];
    edit(["tracks"]);
    renderArr(); renderMix();
    const j = step == null ? i - 1 : keep.findIndex((p) => p[0] === step), id = CSS.escape(t.id);
    ($(`.mu-apt[data-apt="${id}"][data-i="${j}"]`) || $(`.mu-alane[data-alane="${id}"]`))?.focus();
  }
  function autoKey(e) {
    if (e.target.classList.contains("mu-alane")) { // the lane itself: Enter puts a point at bar 1 at the knob's value
      if (e.key !== "Enter") return;
      e.preventDefault();
      const t = M.song.tracks.find((x) => x.id === e.target.dataset.alane), k = M.autoOpen.get(t.id);
      return setPoint(t, k, null, 0, k === "vol" ? t.vol : t.fx[k]);
    }
    const el = e.target.closest(".mu-apt"), t = M.song.tracks.find((x) => x.id === el.dataset.apt), k = M.autoOpen.get(t.id), i = +el.dataset.i;
    const [s0, v0] = t.auto[k][i], mv = { ArrowLeft: [-4, 0], ArrowRight: [4, 0], ArrowUp: [0, 0.05], ArrowDown: [0, -0.05] }[e.key];
    if (mv) {
      e.preventDefault();
      setPoint(t, k, i, Math.max(0, Math.min(M.song.bars * R.STEPS, s0 + mv[0])), Math.round(Math.max(0, Math.min(top(k), v0 + mv[1])) * 100) / 100);
    } else if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); setPoint(t, k, i, null); }
  }

  function rowsOf(t, p) {
    if (t.kind === "drums") return R.DRUM_LANES.map((name, i) => ({ p: i, label: name.replace("_", " ") }));
    if (t.kind === "sample") return t.slices.map((x, i) => ({ p: i, label: `Slice ${i + 1} · ${x.toFixed(2)} s` }));
    const low = ["bass", "sub808"].includes(t.instrument);
    let lo = low ? 24 : 48, hi = low ? 59 : 83;
    for (const n of p.notes) { lo = Math.min(lo, n.p); hi = Math.max(hi, n.p); }
    return Array.from({ length: hi - lo + 1 }, (_, i) => ({ p: hi - i, label: noteName(hi - i) }));
  }
  function renderEd(focus = false) {
    const t = trk(), p = pat(), box = $("#mu-ed");
    if (!t) { box.innerHTML = `<div class="empty"><b>No tracks yet</b>Add a drum, synth or sample track in the mixer.</div>`; return; }
    const drums = t.kind === "drums", smp = t.kind === "sample", rows = rowsOf(t, p || { notes: [] });
    const head = `<div class="row wrap gap-s mu-edhead"><b>${esc(t.name)}</b>
      <span class="seg" role="group" aria-label="Patterns">${Object.keys(t.patterns).map((id) => `<button data-pat="${esc(id)}" class="${id === M.pattern ? "on" : ""}" aria-pressed="${id === M.pattern}">${esc(id)}</button>`).join("")}</span>
      <button class="btn xs" data-act="newpat" aria-label="New pattern" title="New pattern">+</button>
      ${p ? `<label class="row gap-s dim">Steps <select id="mu-steps" aria-label="Pattern length in steps">${[...new Set([16, 32, 48, 64, 128, p.steps])].sort((a, b) => a - b).map((n) => `<option${n === p.steps ? " selected" : ""}>${n}</option>`).join("")}</select></label>
      ${drums ? "" : `<label class="row gap-s dim">Note <select id="mu-len" aria-label="Length of new notes">${[[1, "1/16"], [2, "1/8"], [4, "1/4"], [8, "1/2"], [16, "1 bar"]].map(([n, l]) => `<option value="${n}"${n === M.len ? " selected" : ""}>${l}</option>`).join("")}</select></label>`}
      <button class="btn xs" data-act="clearpat">Clear pattern</button>` : ""}</div>`;
    if (!p) { box.innerHTML = head + `<div class="empty"><b>No patterns</b>Add one with +.</div>`; return; }
    const cover = new Map();
    for (const n of p.notes) for (let s = n.s; s < Math.min(p.steps, n.s + n.l); s++) cover.set(`${n.p}:${s}`, s === n.s ? "on" : "tail");
    const inScale = new Set(R.scale(M.song.key, M.song.scale));
    M.cur.r = Math.min(M.cur.r, rows.length - 1); M.cur.s = Math.min(M.cur.s, p.steps - 1);
    const cells = rows.map((row, r) => `${smp ? `<button class="mu-rl" data-slice="${row.p}" title="Play this slice">${esc(row.label)}</button>`
      : `<div class="mu-rl${!drums && inScale.has(row.p % 12) ? " in" : ""}">${esc(row.label)}</div>`}${Array.from({ length: p.steps }, (_, s) => {
      const st = cover.get(`${row.p}:${s}`);
      return `<div class="mu-cell${st ? " " + st : ""}${s % 4 ? "" : " beat"}${s % 16 ? "" : " bar"}${r === M.cur.r && s === M.cur.s ? " cur" : ""}" data-r="${r}" data-s="${s}"></div>`;
    }).join("")}`).join("");
    box.innerHTML = head + `<div class="mu-gridwrap"><div class="mu-grid" tabindex="0" role="grid" style="grid-template-columns:${smp ? 110 : 64}px repeat(${p.steps}, 18px)"
      aria-label="${drums ? "Drum grid" : smp ? "Slice grid" : "Piano roll"}: arrow keys move, Enter adds or removes a note, Delete removes one">${cells}</div></div>`;
    if (focus) $(".mu-grid").focus();
  }

  function renderMix() {
    const range = (t, k, label, lo, hi, v) => `<label>${label}<input type="range" min="${lo}" max="${hi}" step="0.01" value="${v}" data-t="${esc(t.id)}" data-k="${k}" aria-label="${label} for ${esc(t.name)}"${
      t.auto?.[k]?.length ? ` disabled title="Set by its automation lane"` : ""}></label>`;
    $("#mu-mix").innerHTML = `<div class="row"><b>Mixer</b><span class="grow"></span>
        <button class="btn xs" data-addtrack="drums">+ Drums</button><button class="btn xs" data-addtrack="synth">+ Synth</button><button class="btn xs" data-addtrack="sample">+ Sample</button></div>
      ${M.song.tracks.map((t) => `<div class="mu-strip${t.id === M.track ? " sel" : ""}" data-strip="${esc(t.id)}">
        <div class="row gap-s"><input type="text" class="mu-tname grow" data-t="${esc(t.id)}" data-k="name" value="${esc(t.name)}" maxlength="40" aria-label="Track name">
          ${t.kind === "sample" ? "" : `<select data-t="${esc(t.id)}" data-k="instrument" aria-label="Sound for ${esc(t.name)}">${(t.kind === "drums" ? R.KITS : R.SYNTHS).map((x) => `<option${x === t.instrument ? " selected" : ""}>${x}</option>`).join("")}</select>`}
          <button class="btn xs${t.mute ? " on" : ""}" data-tog="mute" data-t="${esc(t.id)}" aria-pressed="${t.mute}" aria-label="Mute ${esc(t.name)}" title="Mute">M</button>
          <button class="btn xs${t.solo ? " on" : ""}" data-tog="solo" data-t="${esc(t.id)}" aria-pressed="${t.solo}" aria-label="Solo ${esc(t.name)}" title="Solo">S</button>
          <button class="btn xs ghost" data-deltrack="${esc(t.id)}" aria-label="Remove ${esc(t.name)}" title="Remove track">×</button></div>
        ${t.kind === "sample" ? sampleInfo(t) : ""}
        <div class="mu-knobs">${range(t, "vol", "Vol", 0, 1.5, t.vol)}${range(t, "pan", "Pan", -1, 1, t.pan)}${range(t, "reverb", "Reverb", 0, 1, t.fx.reverb)}${range(t, "delay", "Delay", 0, 1, t.fx.delay)}${range(t, "cutoff", "Tone", 0, 1, t.fx.cutoff)}</div>
      </div>`).join("") || `<div class="empty"><b>No tracks</b>Add drums, a synth or a sample to start.</div>`}`;
  }

  function summary(p) {
    const s = M.song, notes = (x) => x.tracks.reduce((n, t) => n + Object.values(t.patterns).reduce((m, q) => m + q.notes.length, 0), 0);
    const bits = [];
    if (p.bpm !== s.bpm) bits.push(`${s.bpm} → ${p.bpm} BPM`);
    if (p.key !== s.key || p.scale !== s.scale) bits.push(`${p.key} ${p.scale.replace("_", " ")}`);
    if (p.bars !== s.bars) bits.push(`${p.bars} bars`);
    bits.push(`${notes(p)} notes (now ${notes(s)})`, `${p.tracks.length} tracks`);
    return bits.join(" · ");
  }
  function renderAi() {
    const a = M.ai;
    $("#mu-ai").innerHTML = `<b>AI assist</b>
      <p class="dim mu-hint">Say what you want — “darker chords”, “busier hats in the drop”, “a catchy lead”. It writes new notes in this song's style and never copies an existing song.</p>
      <textarea id="mu-ask" rows="3" maxlength="2000" aria-label="What should the AI change?" placeholder="Make the drop hit harder…">${esc(M.askText)}</textarea>
      <div class="row gap-s"><select id="mu-scope" aria-label="What the AI may change">${[["song", "Whole song"], ["track", "This track"], ["pattern", "This pattern"]].map(([v, l]) => `<option value="${v}"${v === M.scope ? " selected" : ""}>${l}</option>`).join("")}</select>
        <button class="btn primary sm" data-act="ask"${M.asking ? " disabled" : ""}>${M.asking ? `<span class="spin"></span> Thinking…` : "✦ Ask"}</button></div>
      ${a ? `<div class="mu-prop" role="status"><p>${esc(a.explanation)}</p><p class="dim">${esc(summary(a.proposal))}</p>
        <div class="row wrap gap-s"><button class="btn sm" data-act="listen">${listening ? "■ Stop" : "▶ Listen"}</button>
        <button class="btn primary sm" data-act="apply">Apply</button><button class="btn sm" data-act="ask"${M.asking ? " disabled" : ""}>Try again</button>
        <button class="btn ghost sm" data-act="discard">Discard</button></div></div>` : ""}`;
  }

  // ----- edits -----
  function toggleNote(r, s, removeOnly = false) {
    const t = trk(), p = pat();
    if (!p) return;
    const row = rowsOf(t, p)[r], i = p.notes.findIndex((n) => n.p === row.p && n.s <= s && s < n.s + n.l);
    if (i >= 0) p.notes.splice(i, 1);
    else if (removeOnly) return;
    else if (p.notes.length >= 1024) return toast("A pattern holds up to 1024 notes.", "err");
    else {
      p.notes.push({ s, p: row.p, l: t.kind === "drums" ? 1 : Math.min(M.len, p.steps - s), v: 0.8 });
      audio().preview(t.id, row.p);
    }
    M.cur = { r, s };
    edit(["tracks"]);
    renderEd(true);
  }
  function gridKey(e) {
    const p = pat(), rows = p && rowsOf(trk(), p).length;
    if (!p) return;
    const mv = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (mv) {
      e.preventDefault();
      M.cur = { r: Math.max(0, Math.min(rows - 1, M.cur.r + mv[0])), s: Math.max(0, Math.min(p.steps - 1, M.cur.s + mv[1])) };
      $(".mu-cell.cur")?.classList.remove("cur");
      const c = $(`.mu-cell[data-r="${M.cur.r}"][data-s="${M.cur.s}"]`);
      c?.classList.add("cur"); c?.scrollIntoView({ block: "nearest", inline: "nearest" });
    } else if (e.key === "Enter") { e.preventDefault(); toggleNote(M.cur.r, M.cur.s); }
    else if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); toggleNote(M.cur.r, M.cur.s, true); }
  }
  function addItem(trackId, bar) {
    const s = M.song, t = s.tracks.find((x) => x.id === trackId);
    const pid = trackId === M.track && t.patterns[M.pattern] ? M.pattern : Object.keys(t.patterns)[0];
    if (!pid) return toast("This track has no patterns yet.", "err");
    if (s.arrangement.length >= 512) return toast("An arrangement holds up to 512 blocks.", "err");
    const bars = Math.min(Math.max(1, Math.ceil(t.patterns[pid].steps / R.STEPS)), s.bars - bar);
    s.arrangement = s.arrangement.filter((a) => a.track !== trackId || a.bar + a.bars <= bar || a.bar >= bar + bars);
    s.arrangement.push({ track: trackId, pattern: pid, bar, bars });
    M.item = s.arrangement.length - 1;
    M.track = trackId; M.pattern = pid;
    edit(["arrangement"]);
    renderArr(); renderEd(); renderMix();
  }
  function removeItem() {
    M.song.arrangement.splice(M.item, 1);
    M.item = -1;
    edit(["arrangement"]);
    renderArr();
  }
  function newId(prefix, taken) {
    let n = 1;
    while (taken.includes(`${prefix}${n}`)) n++;
    return `${prefix}${n}`;
  }
  async function ask() {
    const text = $("#mu-ask").value.trim();
    if (!text) return toast("Say what you'd like changed first.", "err");
    M.askText = text; M.asking = true; renderAi();
    await flush();
    try { M.ai = await api(`${url()}/assist`, { body: { instruction: text, scope: { kind: M.scope, track: M.track, pattern: M.pattern } } }); }
    catch (err) { fail(err); }
    M.asking = false;
    if (!dead) renderAi();
  }
  async function exportSong() {
    const s = M.song, b = $("#mu-export");
    if (!s.arrangement.some((a) => s.tracks.find((t) => t.id === a.track)?.patterns[a.pattern]?.notes.length)) // notes it plays
      return toast("This song has no notes arranged yet — add some before exporting.", "err");
    if (R.songSeconds(s) > 240) return toast("Songs can be exported up to 4 minutes long — shorten the arrangement.", "err");
    b.disabled = true; b.innerHTML = `<span class="spin"></span> Rendering…`;
    try {
      await flush();
      await loadSamples();
      const wav = await R.renderOffline(structuredClone(s), 48000, M.bufs);
      const fd = new FormData();
      fd.append("file", new Blob([wav], { type: "audio/wav" }), "song.wav");
      const a = await api(`${url()}/export`, { body: fd });
      M.song.exports = M.srv.exports = [a.id];
      toast(`“${a.name || s.name}” is in the media library. To use it: open a clip in the Editor → Edit → Audio → From music library.`, "ok", 9000);
    } catch (err) { fail(err); }
    if (!dead) { b.disabled = false; b.textContent = "⇩ Export to library"; }
  }

  // ----- events -----
  async function click(e) {
    if (e.target.closest("input, select, textarea, label")) return; // a control works by itself (a slider drag, a name)
    const b = e.target.closest("button, .mu-cell, .mu-lane, .mu-alane, .mu-strip");
    if (!b) return;
    const d = b.dataset, s = M.song;
    if (b.classList.contains("mu-cell")) return toggleNote(+d.r, +d.s);
    if (d.apt) return; // a point: clicking focuses it, the keys move it
    if (d.alane) {
      const t = s.tracks.find((x) => x.id === d.alane), k = M.autoOpen.get(t.id), [x, y] = localXY(e, b);
      const step = Math.max(0, Math.min(s.bars * R.STEPS, Math.round((x / BW) * 4) * 4)); // snapped to a beat
      return setPoint(t, k, null, step, Math.round(Math.max(0, Math.min(1, 1 - y / AH)) * top(k) * 100) / 100);
    }
    if (d.autotog) {
      const t = s.tracks.find((x) => x.id === d.autotog);
      if (M.autoOpen.has(t.id)) M.autoOpen.delete(t.id);
      else M.autoOpen.set(t.id, R.AUTO.find((k) => t.auto?.[k]?.length) || "vol");
      return renderArr();
    }
    if (d.slice !== undefined) {
      const t = trk(), i = +d.slice;
      return audio().preview(t.id, i, Math.min(2, (t.slices[i + 1] ?? t.slices[i] + 1) - t.slices[i]));
    }
    if (b.id === "mu-play") return togglePlay();
    if (b.id === "mu-export") return exportSong();
    if (b.id === "mu-loop") {
      M.loop = !M.loop;
      b.classList.toggle("on", M.loop); b.setAttribute("aria-pressed", M.loop);
      const [f, t] = loopRange();
      audio().setLoop(f, M.loop ? t : null);
      return setPlayBtn();
    }
    if (d.item !== undefined) {
      M.item = +d.item;
      const a = s.arrangement[M.item];
      return selTrack(a.track, a.pattern);
    }
    if (b.classList.contains("mu-lane")) {
      const bar = Math.floor(localXY(e, b)[0] / BW);
      return bar >= 0 && bar < s.bars && addItem(d.lane, bar);
    }
    if (d.track) return selTrack(d.track);
    if (d.pat) { M.pattern = d.pat; M.cur = { r: 0, s: 0 }; return renderEd(); }
    if (d.tog) {
      const t = s.tracks.find((x) => x.id === d.t);
      t[d.tog] = !t[d.tog];
      edit(["tracks"]);
      return renderMix();
    }
    if (d.addtrack) {
      if (s.tracks.length >= 16) return toast("A song holds up to 16 tracks.", "err");
      if (d.addtrack === "sample") return sampleModal();
      const drums = d.addtrack === "drums", id = newId("t", s.tracks.map((t) => t.id));
      const count = s.tracks.filter((t) => t.kind === d.addtrack).length;
      s.tracks.push({ id, name: `${drums ? "Drums" : "Synth"}${count ? " " + (count + 1) : ""}`, kind: d.addtrack, instrument: drums ? "classic" : "lead",
        vol: 0.8, pan: 0, mute: false, solo: false, fx: { reverb: 0.15, delay: 0, cutoff: 1 }, patterns: { p1: { steps: 16, notes: [] } } });
      edit(["tracks"]);
      return selTrack(id);
    }
    if (d.deltrack) {
      const t = s.tracks.find((x) => x.id === d.deltrack);
      if (!await confirmBox(`Remove ${t.name}?`, "Its patterns and its blocks in the arrangement go with it (Ctrl+Z brings them back).", "Remove")) return;
      s.tracks = s.tracks.filter((x) => x.id !== t.id);
      s.arrangement = s.arrangement.filter((a) => a.track !== t.id);
      M.item = -1;
      edit(["tracks", "arrangement"]);
      fixSel();
      return renderAll();
    }
    if (d.stretch) return stretch(s.tracks.find((x) => x.id === d.stretch), b);
    if (d.rechop) return sampleModal(s.tracks.find((x) => x.id === d.rechop));
    if (d.delsec !== undefined) { s.sections.splice(+d.delsec, 1); edit(["sections"]); return renderArr(); }
    if (b.classList.contains("mu-strip")) return d.strip !== M.track && selTrack(d.strip);
    const t = trk(), p = pat();
    switch (d.act) {
      case "undo": return undoRedo(false);
      case "redo": return undoRedo(true);
      case "newpat": {
        if (!t) return;
        if (Object.keys(t.patterns).length >= 32) return toast("A track holds up to 32 patterns.", "err");
        const id = newId("p", Object.keys(t.patterns));
        t.patterns[id] = { steps: p ? p.steps : 16, notes: [] };
        M.pattern = id;
        edit(["tracks"]);
        return renderEd();
      }
      case "clearpat": p.notes = []; edit(["tracks"]); return renderEd();
      case "addsec": {
        if (s.sections.length >= 32) return toast("A song holds up to 32 sections.", "err");
        const at = Math.min(s.bars - 1, Math.max(0, ...s.sections.map((x) => x.bar + x.bars)));
        s.sections.push({ name: "Section", bar: at, bars: Math.min(4, s.bars - at) });
        edit(["sections"]);
        return renderArr();
      }
      case "ask": return ask();
      case "listen":
        if (listening) return stopListen();
        listening = true;
        audio().load(M.ai.proposal);
        eng.play(0);
        setPlayBtn();
        return renderAi();
      case "apply": {
        const ks = ["bpm", "key", "scale", "bars", "sections", "tracks", "arrangement"];
        if (listening) stopListen();
        for (const k of ks) s[k] = M.ai.proposal[k];
        M.ai = null;
        fixSel();
        edit(ks, 0);
        return renderAll();
      }
      case "discard": if (listening) stopListen(); M.ai = null; return renderAi();
    }
  }

  const int = (v, lo, hi, dflt) => { const n = Math.round(Number(v)); return Number.isFinite(n) ? Math.max(lo, Math.min(hi, n)) : dflt; };
  function change(e) {
    const el = e.target, s = M.song, d = el.dataset;
    if (el.id === "mu-bpm") { s.bpm = int(el.value, 40, 240, s.bpm); el.value = s.bpm; edit(["bpm"]); renderMix(); return renderArr(); }
    if (d.autop) { M.autoOpen.set(d.autop, el.value); return renderArr(); }
    if (d.k === "src_bpm") { // the stretched copy was made from the old tempo: it no longer fits
      const t = s.tracks.find((x) => x.id === d.t), v = Math.round(Number(el.value) * 10) / 10;
      t.src_bpm = v >= 40 && v <= 240 ? v : 0; t.stretch = null; el.value = t.src_bpm;
      edit(["tracks"]);
      return renderMix();
    }
    if (el.id === "mu-key" || el.id === "mu-scale") { s[el.id.slice(3)] = el.value; edit([el.id.slice(3)]); return renderEd(); }
    if (el.id === "mu-bars") {
      s.bars = int(el.value, 1, 128, s.bars); el.value = s.bars;
      const fit = (x) => (x.bar < s.bars ? { ...x, bars: Math.min(x.bars, s.bars - x.bar) } : null);
      s.arrangement = s.arrangement.map(fit).filter(Boolean);
      s.sections = s.sections.map(fit).filter(Boolean);
      for (const t of s.tracks) for (const k of Object.keys(t.auto || {})) { // points past the new end go (the server does the same)
        t.auto[k] = t.auto[k].filter((p) => p[0] <= s.bars * R.STEPS);
        if (!t.auto[k].length) delete t.auto[k];
      }
      M.item = -1;
      edit(["bars", "arrangement", "sections", "tracks"]);
      renderMix();
      return renderArr();
    }
    if (el.id === "mu-steps") {
      const p = pat(), n = int(el.value, 1, 256, p.steps);
      p.steps = n;
      p.notes = p.notes.filter((x) => x.s < n).map((x) => ({ ...x, l: Math.min(x.l, n - x.s) }));
      edit(["tracks"]);
      return renderEd();
    }
    if (el.id === "mu-len") { M.len = +el.value; return; }
    if (el.id === "mu-scope") { M.scope = el.value; return; }
    if (d.k === "instrument") { s.tracks.find((t) => t.id === d.t).instrument = el.value; edit(["tracks"]); return renderEd(); }
    if (d.sec !== undefined) {
      const x = s.sections[+d.sec];
      if (d.k === "name") x.name = el.value.slice(0, 30) || "Section";
      else if (d.k === "bar") x.bar = int(el.value, 1, s.bars, x.bar + 1) - 1;
      else x.bars = int(el.value, 1, s.bars, x.bars);
      x.bars = Math.min(x.bars, s.bars - x.bar);
      s.sections.sort((a, b) => a.bar - b.bar);
      edit(["sections"]);
      return renderArr();
    }
  }
  function input(e) {
    const el = e.target, d = el.dataset;
    if (el.id === "mu-name") { M.song.name = el.value.slice(0, 80); return edit(["name"]); }
    if (el.id === "mu-ask") { M.askText = el.value; return; }
    if (!d.t || !d.k || d.k === "instrument" || d.k === "src_bpm") return;
    const t = M.song.tracks.find((x) => x.id === d.t);
    if (d.k === "name") { t.name = el.value.slice(0, 40); edit(["tracks"]); $(`.mu-lane-name[data-track="${CSS.escape(t.id)}"]`).textContent = t.name; return; }
    const v = Number(el.value);
    if (d.k in t.fx) t.fx[d.k] = v; else t[d.k] = v;
    edit(["tracks"]);
  }
}

routes.music = MusicPage;
