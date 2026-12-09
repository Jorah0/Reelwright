"""The Music tab's audio engine (static/music.js): its pure core under node (timing, arrangement → events, WAV
encoding, scales), and its Web Audio rendering in headless Chromium when Playwright is installed."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from reelwright import music

STATIC = Path(__file__).resolve().parent.parent / "reelwright" / "static"


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_music_core_under_node(tmp_path):
    trap = music.clean_song(music.TEMPLATES["trap"])
    (tmp_path / "trap.json").write_text(json.dumps(trap), "utf-8")
    script = r"""
const M = require(process.argv[1]);
const trap = JSON.parse(require("fs").readFileSync(process.argv[2], "utf8"));
const out = {};
out.step = M.stepSeconds(120);
const one = (extra) => Object.assign({ bpm: 120, bars: 4, tracks: [
  { id: "a", kind: "drums", mute: false, solo: false, patterns: { p: { steps: 16, notes: [{ s: 4, p: 0, l: 2, v: 1 }] } } },
  { id: "b", kind: "synth", mute: false, solo: false, patterns: { q: { steps: 16, notes: [{ s: 0, p: 60, l: 4, v: 0.5 }] } } }],
  arrangement: [{ track: "a", pattern: "p", bar: 2, bars: 1 }, { track: "b", pattern: "q", bar: 0, bars: 2 }] }, extra);
const ev = M.events(one({}));
out.first = ev.map((e) => [e.track, e.t, e.d]);
const muted = one({}); muted.tracks[1].mute = true; out.muted = M.events(muted).map((e) => e.track);
const solo = one({}); solo.tracks[0].solo = true; out.solo = M.events(solo).map((e) => e.track);
out.window = M.events(one({}), 1, 2).map((e) => [e.track, e.t]);
const wav = new DataView(M.encodeWav([new Float32Array([0, 1, -2])], 48000));
out.wavLen = wav.byteLength;
out.riff = String.fromCharCode(...[0, 1, 2, 3].map((i) => wav.getUint8(i))) + String.fromCharCode(...[8, 9, 10, 11].map((i) => wav.getUint8(i)));
out.rate = wav.getUint32(24, true);
out.samples = [wav.getInt16(44, true), wav.getInt16(46, true), wav.getInt16(48, true)];
out.scale = M.scale("A", "minor");
out.chord = M.chord(57, "min");
out.trapSeconds = M.songSeconds(trap);
console.log(JSON.stringify(out));
"""
    res = subprocess.run(["node", "-e", script, str(STATIC / "music.js"), str(tmp_path / "trap.json")],
                         capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert res.returncode == 0, res.stderr
    o = json.loads(res.stdout)
    assert o["step"] == 0.125
    assert o["first"] == [["b", 0, 0.5], ["b", 2, 0.5], ["a", 4.5, 0.25]]  # b repeats over its 2 bars; a at bar 2, step 4
    assert o["muted"] == ["a"] and o["solo"] == ["a"]
    assert o["window"] == [["b", 2]]  # bar 1 only (2 s at 120 BPM)
    assert o["wavLen"] == 50 and o["riff"] == "RIFFWAVE" and o["rate"] == 48000
    assert o["samples"] == [0, 32767, -32768]
    assert o["scale"] == [9, 11, 0, 2, 4, 5, 7] and o["chord"] == [57, 60, 64]
    assert abs(o["trapSeconds"] - music.song_seconds(trap)) < 1e-9


def _chromium(pw):
    try:
        return pw.chromium.launch(headless=True)
    except Exception as e:  # browser binary not installed: `python -m playwright install chromium`
        pytest.skip(f"chromium not available: {str(e).splitlines()[0]}")


def test_engine_offline_render_in_browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    trap = music.clean_song(music.TEMPLATES["trap"])
    with sync_api.sync_playwright() as pw:
        browser = _chromium(pw)
        try:
            page = browser.new_page()
            page.add_script_tag(content=(STATIC / "music.js").read_text("utf-8"))
            o = page.evaluate("""async (song) => {
              const buf = await RWMusic.renderOffline(song), v = new DataView(buf);
              const ch = v.getUint16(22, true), rate = v.getUint32(24, true), n = (buf.byteLength - 44) / 2;
              let peak = 0, clipped = 0;
              for (let i = 0; i < n; i++) {
                const x = Math.abs(v.getInt16(44 + i * 2, true)) / 32768;
                peak = Math.max(peak, x);
                if (x > 0.999) clipped++;
              }
              return { seconds: n / ch / rate, rate, ch, peak, clipped, song: RWMusic.songSeconds(song) };
            }""", trap)
        finally:
            browser.close()
    assert o["rate"] == 48000 and o["ch"] == 2
    assert o["seconds"] > o["song"]  # tails rendered past the last bar
    assert o["peak"] > 0.05
    assert o["clipped"] == 0  # the hottest template (trap kit + 808) stays under full scale


# ---------- Stage 3: sample tracks and automation ----------

@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_slices_transients_and_automation_under_node():
    script = r"""
const M = require(process.argv[1]);
const rate = 48000, out = {};
const clicks = (at, amp) => { const x = new Float32Array(rate * 1.5); for (const t of at) for (let i = 0; i < 240; i++) x[Math.round(t * rate) + i] = amp * (i % 2 ? -1 : 1); return x; };
out.clicks = M.onsets(clicks([0, 0.5, 1.0], 0.9), rate);
out.late = M.onsets(clicks([0.3, 0.9], 0.9), rate);
out.silence = M.onsets(new Float32Array(rate), rate);
out.quiet = M.onsets(clicks([0.5], 0.001), rate);
out.many = M.onsets(clicks(Array.from({ length: 14 }, (_, i) => i * 0.1), 0.9), rate, 5).length;
out.even = M.evenSlices(2, 0.5); out.evenNone = M.evenSlices(2, 0);
const t = { slices: [0, 0.5, 1.25], src_bpm: 100, stretch: null };
out.rate = M.slicePlan(t, 1, 125, 2);
out.last = M.slicePlan(t, 9, 125, 2);
out.fresh = M.slicePlan(Object.assign({}, t, { stretch: { asset_id: "x", bpm: 125 } }), 1, 125, 2);
out.stale = M.slicePlan(Object.assign({}, t, { stretch: { asset_id: "x", bpm: 120 } }), 1, 125, 2);
out.own = M.slicePlan({ slices: [0], src_bpm: 0 }, 0, 140, 3);
const pts = [[0, 0], [16, 1]];
out.auto = [M.autoValue(pts, 8, 5), M.autoValue(pts, -1, 5), M.autoValue(pts, 20, 5), M.autoValue([], 3, 5), M.autoValue(null, 3, 5)];
console.log(JSON.stringify(out));
"""
    res = subprocess.run(["node", "-e", script, str(STATIC / "music.js")], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert res.returncode == 0, res.stderr
    o = json.loads(res.stdout)
    assert len(o["clicks"]) == 3 and all(abs(a - b) < 0.02 for a, b in zip(o["clicks"], [0, 0.5, 1.0]))
    assert o["late"][0] == 0 and len(o["late"]) == 3  # a slice always starts at 0, then each hit
    assert o["silence"] == [0] and o["quiet"] == [0] and o["many"] == 5
    assert o["even"] == [0, 0.5, 1, 1.5] and o["evenNone"] == [0]
    assert o["rate"] == {"file": "orig", "offset": 0.5, "dur": 0.75, "rate": 1.25}  # 100 BPM loop in a 125 BPM song
    assert o["last"] == {"file": "orig", "offset": 1.25, "dur": 0.75, "rate": 1.25}  # past the last slice: the last one
    assert o["fresh"] == {"file": "stretch", "offset": 0.4, "dur": 0.6, "rate": 1}  # the pitch-kept copy, times scaled
    assert o["stale"]["file"] == "orig" and o["stale"]["rate"] == 1.25  # a copy for another tempo is never played
    assert o["own"] == {"file": "orig", "offset": 0, "dur": 3, "rate": 1}  # no source tempo: its own speed
    assert o["auto"] == [0.5, 0, 1, 5, 5]


def test_a_note_stops_at_the_end_of_its_block():
    # a 4-bar one-slice pattern placed as a 1-bar block (the song ends there): the note is cut at the block's end
    script = r"""
const M = require(process.argv[1]);
const song = { bpm: 120, bars: 1, tracks: [{ id: "s", kind: "sample", patterns: { p1: { steps: 64, notes: [{ s: 0, p: 0, l: 64, v: 1 }] } } }],
  arrangement: [{ track: "s", pattern: "p1", bar: 0, bars: 1 }] };
console.log(JSON.stringify(M.events(song)));
"""
    res = subprocess.run(["node", "-e", script, str(STATIC / "music.js")], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert res.returncode == 0, res.stderr
    [ev] = json.loads(res.stdout)
    assert ev["t"] == 0 and ev["d"] == 2.0  # one bar at 120 BPM, not the note's 8 s


def test_sample_track_and_volume_automation_render_in_browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as pw:
        browser = _chromium(pw)
        try:
            page = browser.new_page()
            page.add_script_tag(content=(STATIC / "music.js").read_text("utf-8"))
            o = page.evaluate("""async () => {
              const rate = 48000, buf = new AudioBuffer({ length: rate, sampleRate: rate, numberOfChannels: 1 });
              buf.getChannelData(0).forEach((_, i, a) => { a[i] = 0.5 * Math.sin(2 * Math.PI * 330 * i / rate); });
              const song = (track) => ({ bpm: 120, bars: 2, tracks: [Object.assign({ id: "s", kind: "sample", instrument: "sample",
                asset_id: "a1", src_bpm: 0, slices: [0], stretch: null, vol: 1, pan: 0, mute: false, solo: false,
                fx: { reverb: 0, delay: 0, cutoff: 1 }, auto: { vol: [[0, 1], [15, 1], [16, 0]] },
                patterns: { p: { steps: 16, notes: [{ s: 0, p: 0, l: 16, v: 1 }] } } }, track)],
                arrangement: [{ track: "s", pattern: "p", bar: 0, bars: 2 }] });
              const peak = async (s, a, b) => {
                const v = new DataView(await RWMusic.renderOffline(s, rate, { a1: buf }));
                let m = 0;
                for (let i = Math.round(a * rate) * 2; i < Math.round(b * rate) * 2; i++) m = Math.max(m, Math.abs(v.getInt16(44 + i * 2, true)) / 32768);
                return m;
              };
              return { bar1: await peak(song({}), 0.1, 0.9), gap: await peak(song({}), 1.1, 1.9), bar2: await peak(song({}), 2.2, 3.9),
                       muted: await peak(song({ mute: true }), 0, 3.9), missing: await peak(song({ asset_id: "gone" }), 0, 3.9) };
            }""")
        finally:
            browser.close()
    assert o["bar1"] > 0.05  # the sample plays (1 s long, so it stops before the 2 s note ends)
    assert o["gap"] < 0.01 and o["bar2"] < 0.01  # cut at its length; automation takes bar 2 to 0
    assert o["muted"] < 0.001  # volume automation never un-mutes a track
    assert o["missing"] < 0.001  # a sound that isn't loaded is silent, not an error
