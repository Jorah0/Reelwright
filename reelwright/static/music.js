/* Music tab audio engine. The pure core (timing, arrangement -> events, WAV encoding, scales and chords) runs under
   node for tests (tests/test_music_js.py); Engine and renderOffline use the Web Audio API in the app window. Songs
   have the shape music.py keeps valid: 16 steps a bar, 4 beats a bar, an arrangement item longer than its pattern
   repeats the pattern. Everything is synthesised here: no samples, nothing fetched. */
(function (root) {
  "use strict";
  const KEYS = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
  const SCALES = { major: [0, 2, 4, 5, 7, 9, 11], minor: [0, 2, 3, 5, 7, 8, 10], dorian: [0, 2, 3, 5, 7, 9, 10],
    phrygian: [0, 1, 3, 5, 7, 8, 10], harmonic_minor: [0, 2, 3, 5, 7, 8, 11], pentatonic_minor: [0, 3, 5, 7, 10],
    pentatonic_major: [0, 2, 4, 7, 9] };
  const CHORDS = { maj: [0, 4, 7], min: [0, 3, 7], dim: [0, 3, 6], sus2: [0, 2, 7], sus4: [0, 5, 7], "7": [0, 4, 7, 10],
    m7: [0, 3, 7, 10], maj7: [0, 4, 7, 11] };
  const DRUM_LANES = ["kick", "snare", "clap", "hat", "openhat", "tom_lo", "tom_hi", "rim", "808", "crash", "shaker", "perc"];
  const STEPS = 16;

  const stepSeconds = (bpm, stepsPerBar = STEPS) => (60 / bpm) * 4 / stepsPerBar;
  const barSeconds = (bpm) => (60 / bpm) * 4;
  const songSeconds = (song) => Math.max(0, ...(song.arrangement || []).map((a) => a.bar + a.bars)) * 4 * 60 / song.bpm;
  const scale = (key, name) => (SCALES[name] || SCALES.minor).map((i) => (KEYS.indexOf(key) + i) % 12);
  const chord = (rootMidi, quality) => (CHORDS[quality] || CHORDS.maj).map((i) => rootMidi + i);

  // Every note the arrangement plays, in absolute seconds: [{t, d, track, p, v}], sorted by time. Muted tracks drop
  // out; when any track is soloed only soloed tracks play. fromBar/toBar keep events starting in [fromBar, toBar).
  function events(song, fromBar = 0, toBar = Infinity) {
    const step = stepSeconds(song.bpm), lo = fromBar * barSeconds(song.bpm), hi = toBar * barSeconds(song.bpm);
    const tracks = Object.fromEntries((song.tracks || []).map((t) => [t.id, t]));
    const solo = (song.tracks || []).some((t) => t.solo);
    const out = [];
    for (const a of song.arrangement || []) {
      const t = tracks[a.track], pat = t && t.patterns[a.pattern];
      if (!pat || t.mute || (solo && !t.solo)) continue;
      const end = (a.bar + a.bars) * STEPS;
      for (let start = a.bar * STEPS; start < end; start += pat.steps) {
        for (const n of pat.notes) {
          const s = start + n.s;
          if (s >= end) continue;
          const at = s * step;
          if (at >= lo && at < hi) out.push({ t: at, d: Math.min(n.l, end - s) * step, track: t.id, p: n.p, v: n.v }); // ends with its block
        }
      }
    }
    return out.sort((x, y) => x.t - y.t);
  }

  // 16-bit PCM WAV of equal-length Float32Array channels (clipped to ±1).
  function encodeWav(channels, rate) {
    const n = channels[0].length, ch = channels.length, buf = new ArrayBuffer(44 + n * ch * 2), v = new DataView(buf);
    const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
    str(0, "RIFF"); v.setUint32(4, 36 + n * ch * 2, true); str(8, "WAVE"); str(12, "fmt ");
    v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, ch, true); v.setUint32(24, rate, true);
    v.setUint32(28, rate * ch * 2, true); v.setUint16(32, ch * 2, true); v.setUint16(34, 16, true);
    str(36, "data"); v.setUint32(40, n * ch * 2, true);
    let o = 44;
    for (let i = 0; i < n; i++) {
      for (let c = 0; c < ch; c++) {
        const x = Math.max(-1, Math.min(1, channels[c][i]));
        v.setInt16(o, x < 0 ? x * 32768 : x * 32767, true);
        o += 2;
      }
    }
    return buf;
  }

  // ---- sample tracks and automation (pure) ----
  // Slice starts on transients: 10 ms frames; an onset where a frame is > 2x the mean energy of the previous 250 ms and
  // louder than -45 dBFS, at least 80 ms after the last one. Always starts at 0; at most `max` slices.
  function onsets(x, rate, max = 64) {
    const hop = Math.max(1, Math.round(rate * 0.01)), n = Math.floor(x.length / hop), win = 25, gap = 8;
    const e = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      let s = 0;
      for (let j = i * hop; j < (i + 1) * hop; j++) s += x[j] * x[j];
      e[i] = s / hop;
    }
    const out = [0], floor = Math.pow(10, -4.5); // -45 dBFS as mean square
    let last = 0, sum = 0;
    for (let i = 1; i < n && out.length < max; i++) {
      sum += e[i - 1];
      if (i > win) sum -= e[i - 1 - win];
      if (e[i] > floor && e[i] > 2 * (sum / Math.min(i, win)) && i - last >= gap) {
        out.push(Math.round((i * hop / rate) * 1000) / 1000);
        last = i;
      }
    }
    return out;
  }
  // Slice starts every `every` seconds (a beat or a bar at the source tempo); [0] when that can't be done.
  function evenSlices(seconds, every, max = 64) {
    const out = [0];
    if (!(every > 0)) return out;
    for (let t = every; t < seconds - 1e-6 && out.length < max; t += every) out.push(Math.round(t * 1000) / 1000);
    return out;
  }
  // What a sample note plays: slice p (clamped) of the original at a rate matching the song's tempo, or of the
  // pitch-keeping copy (rate 1, times scaled) when that copy was made for this tempo. dur is in file seconds.
  function slicePlan(t, p, bpm, seconds = Infinity) {
    const sl = t.slices && t.slices.length ? t.slices : [0], i = Math.max(0, Math.min(sl.length - 1, p | 0));
    const start = sl[i], dur = Math.max(0, (i + 1 < sl.length ? sl[i + 1] : seconds) - start);
    if (t.src_bpm > 0 && t.stretch && t.stretch.bpm === bpm) {
      const k = t.src_bpm / bpm, r = (v) => Math.round(v * k * 1e6) / 1e6;
      return { file: "stretch", offset: r(start), dur: r(dur), rate: 1 };
    }
    return { file: "orig", offset: start, dur, rate: t.src_bpm > 0 ? bpm / t.src_bpm : 1 };
  }
  // An automation lane's value at a (fractional) song step: linear between points, held outside them.
  function autoValue(pts, step, fallback) {
    if (!pts || !pts.length) return fallback;
    if (step <= pts[0][0]) return pts[0][1];
    for (let i = 1; i < pts.length; i++) {
      const [s1, v1] = pts[i];
      if (step <= s1) { const [s0, v0] = pts[i - 1]; return v0 + (v1 - v0) * (step - s0) / (s1 - s0 || 1); }
    }
    return pts[pts.length - 1][1];
  }
  const AUTO = ["vol", "cutoff", "reverb", "delay"];

  // ---- Web Audio (browser only) ----
  const midiHz = (m) => 440 * Math.pow(2, (m - 69) / 12);
  // Synth voices: oscillators (detune in cents) -> lowpass (optionally swept to lpTo over `decay`) -> gain envelope
  // (attack a, decay to sus*peak, release r after the note's length).
  const SYNTH = {
    bass: { waves: ["sawtooth"], det: [0], lp: 900, a: 0.005, sus: 0.8, r: 0.08, gain: 0.45 },
    sub808: { waves: ["sine"], det: [0], lp: 20000, a: 0.005, sus: 1, r: 0.25, gain: 0.55, glide: true },
    lead: { waves: ["sawtooth", "sawtooth"], det: [-7, 7], lp: 3200, a: 0.01, sus: 0.8, r: 0.15, gain: 0.2 },
    pluck: { waves: ["square"], det: [0], lp: 4000, lpTo: 500, a: 0.002, decay: 0.25, sus: 0, r: 0.1, gain: 0.22 },
    pad: { waves: ["sawtooth", "sawtooth", "sawtooth"], det: [-10, 0, 10], lp: 1600, a: 0.35, sus: 1, r: 0.7, gain: 0.1 },
    keys: { waves: ["triangle", "sine"], det: [0, 1200], lp: 5000, a: 0.005, decay: 0.6, sus: 0.3, r: 0.25, gain: 0.3 },
  };
  // Drum kits: len stretches decays, lp darkens the whole track, kick is the kick's start pitch.
  const KIT = { classic: { len: 1, lp: 20000, kick: 150 }, trap: { len: 1.5, lp: 20000, kick: 170 },
    lofi: { len: 0.8, lp: 3500, kick: 120 } };

  function Engine(ctx) {
    const live = new Set(), bufs = {}; // bufs: library sound id -> decoded AudioBuffer (the page loads them)
    const noise = ctx.createBuffer(1, ctx.sampleRate * 2, ctx.sampleRate);
    noise.getChannelData(0).forEach((_, i, a) => { a[i] = Math.random() * 2 - 1; });
    const master = ctx.createGain(), lim = ctx.createDynamicsCompressor();
    master.gain.value = 0.55; // headroom: the trap kit + sub808 stacks several hot low-end voices
    lim.threshold.value = -3; lim.knee.value = 0; lim.ratio.value = 20; lim.attack.value = 0.003; lim.release.value = 0.1;
    master.connect(lim).connect(ctx.destination);
    const verb = ctx.createConvolver(), n = Math.round(ctx.sampleRate * 2.5), ir = ctx.createBuffer(2, n, ctx.sampleRate);
    for (let c = 0; c < 2; c++) ir.getChannelData(c).forEach((_, i, a) => { a[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / n, 3); });
    verb.buffer = ir;
    verb.connect(master);
    const delay = ctx.createDelay(2), fb = ctx.createGain();
    fb.gain.value = 0.35;
    delay.connect(fb).connect(delay);
    delay.connect(master);
    let song = null, strips = {}, loop = null, stepCb = null, timer = null, queue = [], qi = 0, t0 = 0, lo = 0, span = 0, last = -1;
    let from = 0, to = 0, bar = 0, sched = 0; // the playing range in bars, the bar length it was built with, scheduled up to

    const start = (src, at, end) => {
      src.start(at); src.stop(end);
      live.add(src); src.onended = () => live.delete(src);
    };
    // One drum hit through `out`: a source, optional filter, exponential decay.
    function hit(src, at, dec, lvl, out, filter) {
      const g = ctx.createGain();
      g.gain.setValueAtTime(lvl, at); g.gain.exponentialRampToValueAtTime(0.0001, at + dec);
      (filter ? src.connect(filter) : src).connect(g).connect(out);
      start(src, at, at + dec + 0.02);
    }
    function tone(type, f0, f1, at, dec, lvl, out) {
      const o = ctx.createOscillator();
      o.type = type; o.frequency.setValueAtTime(f0, at);
      if (f1 !== f0) o.frequency.exponentialRampToValueAtTime(f1, at + dec * 0.6);
      hit(o, at, dec, lvl, out);
    }
    function hiss(type, f, at, dec, lvl, out) {
      const s = ctx.createBufferSource(), fl = ctx.createBiquadFilter();
      s.buffer = noise; s.loop = true; fl.type = type; fl.frequency.value = f;
      hit(s, at, dec, lvl, out, fl);
    }
    function drum(lane, kit, at, v, out) {
      const k = KIT[kit] || KIT.classic, L = k.len;
      switch (lane) {
        case "kick": tone("sine", k.kick, 45, at, 0.35 * L, v, out); break;
        case "808": tone("sine", 62, 48, at, 1.1 * L, 0.9 * v, out); break;
        case "snare": hiss("highpass", 1500, at, 0.18 * L, 0.5 * v, out); tone("triangle", 190, 160, at, 0.1, 0.4 * v, out); break;
        case "clap": for (const d of [0, 0.012, 0.024]) hiss("bandpass", 1100, at + d, 0.2 * L, 0.6 * v, out); break;
        case "hat": hiss("highpass", 7000, at, 0.05 * L, 0.3 * v, out); break;
        case "openhat": hiss("highpass", 6500, at, 0.3 * L, 0.25 * v, out); break;
        case "tom_lo": tone("sine", 110, 70, at, 0.3 * L, 0.7 * v, out); break;
        case "tom_hi": tone("sine", 180, 120, at, 0.25 * L, 0.6 * v, out); break;
        case "rim": tone("triangle", 800, 800, at, 0.04, 0.5 * v, out); break;
        case "crash": hiss("highpass", 5000, at, 1.2 * L, 0.25 * v, out); break;
        case "shaker": hiss("bandpass", 6000, at, 0.08 * L, 0.25 * v, out); break;
        default: tone("sine", 600, 400, at, 0.12 * L, 0.4 * v, out); // perc
      }
    }
    function synth(kind, p, at, dur, v, out) {
      const s = SYNTH[kind] || SYNTH.lead, f = midiHz(p), lp = ctx.createBiquadFilter(), g = ctx.createGain();
      const peak = s.gain * v, end = at + Math.max(dur, s.a), stop = end + s.r * 3;
      lp.type = "lowpass"; lp.frequency.setValueAtTime(s.lp, at);
      if (s.lpTo) lp.frequency.exponentialRampToValueAtTime(s.lpTo, at + s.decay);
      g.gain.setValueAtTime(0, at); g.gain.linearRampToValueAtTime(peak, at + s.a);
      if (s.decay) g.gain.setTargetAtTime(peak * s.sus, at + s.a, s.decay / 3);
      g.gain.setTargetAtTime(0, end, s.r / 3);
      lp.connect(g).connect(out);
      s.waves.forEach((w, i) => {
        const o = ctx.createOscillator();
        o.type = w; o.detune.value = s.det[i];
        o.frequency.setValueAtTime(s.glide ? f * 1.06 : f, at);
        if (s.glide) o.frequency.exponentialRampToValueAtTime(f, at + 0.05);
        o.connect(lp);
        start(o, at, stop);
      });
    }
    // A sample note: its slice from the library sound, cut at the note's length with a 5 ms fade (no clicks, no
    // endless tails). A sound not loaded (deleted, still decoding) is silent.
    function sampled(t, e, at, out) {
      const fresh = t.stretch && bufs[t.stretch.asset_id], orig = bufs[t.asset_id];
      const plan = slicePlan(fresh ? t : Object.assign({}, t, { stretch: null }), e.p, song.bpm, orig ? orig.duration : Infinity);
      const buf = plan.file === "stretch" ? fresh : orig;
      if (!buf) return;
      const off = Math.min(plan.offset, buf.duration), d = Math.min(Math.min(plan.dur, buf.duration - off) / plan.rate, e.d);
      if (!(d > 0.005)) return;
      const src = ctx.createBufferSource(), g = ctx.createGain();
      src.buffer = buf; src.playbackRate.value = plan.rate;
      g.gain.setValueAtTime(e.v, at); g.gain.setValueAtTime(e.v, at + d - 0.005); g.gain.linearRampToValueAtTime(0, at + d);
      src.connect(g).connect(out);
      src.start(at, off); src.stop(at + d + 0.01);
      live.add(src); src.onended = () => live.delete(src);
    }
    function voice(e, at) {
      const t = song && song.tracks.find((x) => x.id === e.track), strip = strips[e.track];
      if (!t || !strip) return;
      if (t.kind === "drums") drum(DRUM_LANES[e.p], t.instrument, at, e.v, strip.in);
      else if (t.kind === "sample") sampled(t, e, at, strip.in);
      else synth(t.instrument, e.p, at, e.d, e.v, strip.in);
    }

    // Per track: in -> lowpass (fx.cutoff, darker for the lofi kit) -> vol -> gate -> pan -> master, with post-fader
    // sends to the reverb and the delay. Mute/solo close the gate (at once while playing); automation drives vol,
    // cutoff and the sends, never the gate, so it can't make a muted track audible.
    const knob = (t, k) => (k === "vol" ? t.vol : t.fx[k]);
    const lane = (t, k) => t.auto && t.auto[k] && t.auto[k].length ? t.auto[k] : null;
    function setParam(t, s, k, v, at) {
      const kitLp = t.kind === "drums" ? (KIT[t.instrument] || KIT.classic).lp : 20000;
      const [param, val] = k === "vol" ? [s.vol.gain, v] : k === "cutoff" ? [s.lp.frequency, Math.min(kitLp, 200 * Math.pow(100, v))]
        : k === "reverb" ? [s.verb.gain, v * 0.6] : [s.delay.gain, v * 0.5];
      if (at == null) param.value = val; else param.setTargetAtTime(val, at, 0.02);
    }
    let cur = 0; // the song step automation was last followed at
    function follow(step, at) {
      cur = step;
      for (const t of song.tracks) for (const k of AUTO) { const pts = lane(t, k); if (pts && strips[t.id]) setParam(t, strips[t.id], k, autoValue(pts, step, knob(t, k)), at); }
    }
    function mix() {
      const solo = song.tracks.some((t) => t.solo);
      for (const t of song.tracks) {
        const s = strips[t.id];
        s.gate.gain.value = t.mute || (solo && !t.solo) ? 0 : 1;
        s.pan.pan.value = t.pan;
        for (const k of AUTO) if (!lane(t, k)) setParam(t, s, k, knob(t, k));
      }
      follow(cur);
    }
    // A song, or a new version of it while playing: strips are kept for tracks that stay (their notes already scheduled
    // keep sounding) and the queue is rebuilt from where the scheduler had got to, so an edit is heard at the next note.
    function load(s) {
      song = s;
      for (const id of Object.keys(strips)) {
        if (!song.tracks.some((t) => t.id === id)) { strips[id].pan.disconnect(); delete strips[id]; }
      }
      for (const t of song.tracks) {
        if (strips[t.id]) continue;
        const st = { in: ctx.createGain(), lp: ctx.createBiquadFilter(), vol: ctx.createGain(), gate: ctx.createGain(),
          pan: ctx.createStereoPanner(), verb: ctx.createGain(), delay: ctx.createGain() };
        st.lp.type = "lowpass";
        st.in.connect(st.lp).connect(st.vol).connect(st.gate).connect(st.pan).connect(master);
        st.pan.connect(st.verb).connect(verb);
        st.pan.connect(st.delay).connect(delay);
        strips[t.id] = st;
      }
      delay.delayTime.value = Math.min(2, 0.75 * 60 / song.bpm); // dotted eighth
      mix();
      if (!timer) return;
      if (barSeconds(song.bpm) !== bar) return play(Math.floor((lo + ctx.currentTime - t0) / bar)); // new tempo: restart here
      if (!loop) { to = songSeconds(song) / bar; span = (to - from) * bar; }
      queue = events(open(), from, to);
      qi = queue.findIndex((e) => t0 + e.t - lo >= sched);
      if (qi < 0) qi = queue.length;
    }
    // Every note regardless of mute/solo (the strips gate them), so muting while playing is immediate.
    const open = () => Object.assign({}, song, { tracks: song.tracks.map((t) => Object.assign({}, t, { mute: false, solo: false })) });
    function tick() {
      const now = ctx.currentTime, ahead = now + 0.1;
      sched = ahead;
      for (;;) {
        if (qi < queue.length) {
          const at = t0 + queue[qi].t - lo;
          if (at >= ahead) break;
          voice(queue[qi++], Math.max(at, now));
        } else if (loop && t0 + span < ahead) { t0 += span; qi = 0; } else break;
      }
      const pos = now - t0;
      if (!loop && pos > span) { stop(); if (stepCb) stepCb(null); return; }
      const exact = (lo + Math.max(0, pos)) / stepSeconds(song.bpm), step = Math.floor(exact);
      follow(exact, now);
      if (step !== last && stepCb) stepCb(step);
      last = step;
    }
    function play(fromBar = 0) {
      stop();
      if (!song) return;
      if (ctx.resume) ctx.resume();
      bar = barSeconds(song.bpm); from = loop ? loop[0] : fromBar; to = loop ? loop[1] : songSeconds(song) / bar;
      lo = from * bar; span = (to - from) * bar;
      queue = events(open(), from, to); qi = 0; last = -1;
      t0 = ctx.currentTime + 0.05;
      timer = setInterval(tick, 25);
      tick();
    }
    function stop() {
      if (timer) clearInterval(timer);
      timer = null;
      for (const s of live) { try { s.stop(); } catch (e) { /* already stopped */ } }
      live.clear();
    }
    return {
      ctx, load, play, stop, voice, open,
      playing: () => timer !== null,
      setLoop(fromBar, toBar) {
        loop = toBar != null && toBar > fromBar ? [fromBar, toBar] : null;
        if (timer) play(fromBar);
      },
      onStep(cb) { stepCb = cb; },
      setBuffer(id, buf) { bufs[id] = buf; },
      hasBuffer: (id) => !!bufs[id],
      // Automation over the whole song, scheduled ahead (the offline render: no scheduler ticks there).
      automate() {
        const end = Math.max(0, ...song.tracks.flatMap((t) => AUTO.map((k) => { const p = lane(t, k); return p ? p[p.length - 1][0] : 0; })));
        for (let s = 0; s <= end; s++) follow(s, s * stepSeconds(song.bpm));
      },
      preview(track, p, d) {
        const id = typeof track === "string" ? track : track.id;
        voice({ track: id, p, v: 0.9, d: d || (song ? stepSeconds(song.bpm) * 2 : 0.25) }, ctx.currentTime + 0.01);
      },
      setMix(trackId, m) {
        const t = song && song.tracks.find((x) => x.id === trackId);
        if (!t) return;
        for (const k of ["vol", "pan", "mute", "solo"]) if (m[k] !== undefined) t[k] = m[k];
        if (m.fx) Object.assign(t.fx, m.fx);
        mix();
      },
    };
  }

  // The whole song, rendered faster than real time, as a stereo WAV (2 s of tail for reverb and decays).
  // buffers: {library sound id: AudioBuffer} for the song's sample tracks (an AudioBuffer works in any context).
  async function renderOffline(song, rate = 48000, buffers = {}) {
    const ctx = new OfflineAudioContext(2, Math.ceil((songSeconds(song) + 2) * rate), rate), e = Engine(ctx);
    for (const [id, b] of Object.entries(buffers)) e.setBuffer(id, b);
    e.load(song);
    e.automate();
    for (const ev of events(e.open())) e.voice(ev, ev.t);
    const buf = await ctx.startRendering();
    return encodeWav([buf.getChannelData(0), buf.getChannelData(1)], rate);
  }

  const api = { KEYS, SCALES, CHORDS, DRUM_LANES, STEPS, AUTO, stepSeconds, barSeconds, songSeconds, scale, chord, events, encodeWav,
    onsets, evenSlices, slicePlan, autoValue,
    KITS: Object.keys(KIT), SYNTHS: Object.keys(SYNTH), Engine, renderOffline };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.RWMusic = api;
})(typeof self !== "undefined" ? self : this);
