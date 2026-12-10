"""Music Maker: songs made in the Music tab (static/music.js plays and renders them; this module keeps them valid).

A song doc (store kind "song"): {id, name, bpm, key, scale, steps_per_bar, bars, sections: [{name, bar, bars}],
tracks: [{id, name, kind: drums|synth, instrument, vol, pan, mute, solo, fx: {reverb, delay, cutoff},
patterns: {pid: {steps, notes: [{s, p, l, v}]}}}], arrangement: [{track, pattern, bar, bars}], exports: [asset_id],
created, updated}. s = step in the pattern (16 per bar), p = MIDI pitch (synth) or drum lane (drums), l = length in
steps, v = velocity 0..1. An arrangement item longer than its pattern repeats the pattern.
A sample track (kind sample) plays a library sound: {asset_id, src_bpm (its tempo; 0 = play at its own speed),
slices: [start seconds, from 0], stretch: {asset_id, bpm} (a pitch-keeping copy for that song tempo) | None}; its p
is a slice number. Every track has auto: {vol|cutoff|reverb|delay: [[song step, value]]}, a lane replacing that
knob (static/music.js follows it). Everything that writes a
song (the page, the AI, templates) goes through clean_song, which clamps what it can and drops what it can't place, so
a bad value never reaches the audio engine."""
import math
import re
import time

STEPS_PER_BAR = 16
KEYS = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
SCALES = {"major": (0, 2, 4, 5, 7, 9, 11), "minor": (0, 2, 3, 5, 7, 8, 10), "dorian": (0, 2, 3, 5, 7, 9, 10),
          "phrygian": (0, 1, 3, 5, 7, 8, 10), "harmonic_minor": (0, 2, 3, 5, 7, 8, 11),
          "pentatonic_minor": (0, 3, 5, 7, 10), "pentatonic_major": (0, 2, 4, 7, 9)}
DRUM_LANES = ("kick", "snare", "clap", "hat", "openhat", "tom_lo", "tom_hi", "rim", "808", "crash", "shaker", "perc")
SYNTHS = ("bass", "sub808", "lead", "pluck", "pad", "keys")
KITS = ("classic", "trap", "lofi")
MAX_TRACKS, MAX_PATTERNS, MAX_NOTES, MAX_ARRANGED, MAX_SECTIONS, MAX_BARS = 16, 32, 1024, 512, 32, 128
MAX_STEPS = 256  # one pattern: up to 16 bars
MAX_SLICES, MAX_POINTS = 64, 128
AUTO_PARAMS = {"vol": (0, 1.5), "cutoff": (0, 1), "reverb": (0, 1), "delay": (0, 1)}  # automation lanes: the knobs' ranges
ID = re.compile(r"^[A-Za-z0-9_-]{1,24}$")
ASSET_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
TEMPLATES: dict[str, dict] = {}  # offline genre starters (filled below)


def _num(v, lo: float, hi: float, default: float, integer: bool = False) -> float | int:
    """v clamped to [lo, hi]; anything that isn't a finite number (bools included) is `default`."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        v = default
    v = min(max(v, lo), hi)
    return int(round(v)) if integer else round(float(v), 3)


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _text(v, n: int, default: str = "") -> str:
    return (v if isinstance(v, str) else default).strip()[:n] or default


def _ids(items, n: int, prefix: str):
    """(id, item) for the first n dict items; a missing, malformed or repeated id gets a fresh one."""
    seen = set()
    for i, it in enumerate(x for x in items if isinstance(x, dict)):
        if i >= n:
            break
        iid = it.get("id") if isinstance(it.get("id"), str) and ID.match(it["id"]) and it["id"] not in seen else None
        if not iid:
            iid = next(f"{prefix}{k}" for k in range(i + 1, i + n + 2) if f"{prefix}{k}" not in seen)
        seen.add(iid)
        yield iid, it


def _pattern(p: dict, top: int) -> dict:
    steps = _num(p.get("steps"), 1, MAX_STEPS, STEPS_PER_BAR, True)
    notes: dict[tuple, dict] = {}  # one note per step and pitch: a repeat replaces it (in its place)
    for n in _list(p.get("notes"))[:MAX_NOTES * 8]:
        s = n.get("s") if isinstance(n, dict) else None
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(s) or not 0 <= s < steps:
            continue  # a note we can't place in this pattern
        note = {"s": int(s), "p": _num(n.get("p"), 0, top, 0, True), "l": _num(n.get("l"), 1, steps, 1, True),
                "v": _num(n.get("v"), 0, 1, 0.8)}
        if len(notes) < MAX_NOTES or (note["s"], note["p"]) in notes:
            notes[note["s"], note["p"]] = note
    return {"steps": steps, "notes": list(notes.values())}


def _finite(v) -> bool:
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def _asset(v) -> str | None:
    return v if isinstance(v, str) and ASSET_ID.match(v) else None


def _auto(v, end: int) -> dict:
    """Automation lanes: points sorted by song step (0..end, the song's last step), values clamped to the knob's range,
    a repeated step keeps its last value."""
    out = {}
    for k, pts in _dict(v).items():
        if k not in AUTO_PARAMS:
            continue
        lo, hi = AUTO_PARAMS[k]
        by: dict[int, float] = {}
        for x in _list(pts)[:MAX_POINTS * 8]:
            if isinstance(x, list) and len(x) == 2 and _finite(x[0]) and _finite(x[1]) and 0 <= x[0] <= end:
                by[int(x[0])] = _num(x[1], lo, hi, lo)
        if by:
            out[k] = [[s, by[s]] for s in sorted(by)][:MAX_POINTS]
    return out


def _sample_fields(t: dict) -> dict:
    """A sample track's source: the library sound, its tempo, its slices (always one at 0) and a pitch-keeping copy."""
    src = _num(t.get("src_bpm"), 0, 240, 0)
    slices = sorted({0.0} | {round(float(x), 3) for x in _list(t.get("slices")) if _finite(x) and 0 <= x <= 3600})[:MAX_SLICES]
    st = _dict(t.get("stretch"))
    stretch = {"asset_id": st["asset_id"], "bpm": _num(st.get("bpm"), 40, 240, 120)} if _asset(st.get("asset_id")) else None
    return {"asset_id": _asset(t.get("asset_id")), "src_bpm": max(src, 40) if src else 0, "slices": slices, "stretch": stretch}


def guess_bpm(seconds: float) -> float:
    """A loop's tempo from its length: the whole number of bars (1-32) giving a tempo in 70-180, nearest 120 (0 = none)."""
    if not _finite(seconds) or seconds <= 0:
        return 0
    fits = [b * 240 / seconds for b in (1, 2, 4, 8, 16, 32) if 70 <= b * 240 / seconds <= 180]
    return round(min(fits, key=lambda x: abs(x - 120)), 1) if fits else 0


def _track(t: dict, tid: str, end: int) -> dict:
    kind = t.get("kind") if t.get("kind") in ("drums", "synth", "sample") else "synth"
    sample = _sample_fields(t) if kind == "sample" else None
    choices = {"drums": KITS, "synth": SYNTHS, "sample": ("sample",)}[kind]
    top = {"drums": len(DRUM_LANES) - 1, "synth": 127, "sample": len(sample["slices"]) - 1 if sample else 0}[kind]
    fx = _dict(t.get("fx"))
    patterns: dict[str, dict] = {}
    for pid, p in _dict(t.get("patterns")).items():
        if len(patterns) >= MAX_PATTERNS:
            break
        if isinstance(pid, str) and ID.match(pid) and isinstance(p, dict):
            patterns[pid] = _pattern(p, top)
    return {"id": tid, "name": _text(t.get("name"), 40, {"drums": "Drums", "synth": "Synth", "sample": "Sample"}[kind]),
            "kind": kind, "instrument": t.get("instrument") if t.get("instrument") in choices else choices[0],
            **(sample or {}),
            "vol": _num(t.get("vol"), 0, 1.5, 1), "pan": _num(t.get("pan"), -1, 1, 0),
            "mute": t.get("mute") is True, "solo": t.get("solo") is True,
            "fx": {"reverb": _num(fx.get("reverb"), 0, 1, 0.15), "delay": _num(fx.get("delay"), 0, 1, 0),
                   "cutoff": _num(fx.get("cutoff"), 0, 1, 1)},
            "auto": _auto(t.get("auto"), end), "patterns": patterns}


def clean_song(doc: dict, base: dict | None = None) -> dict:
    """A complete, valid song from `doc` (keys it lacks come from `base`, the stored song on a PATCH)."""
    src = {**(base or {}), **(doc if isinstance(doc, dict) else {})}
    bars = _num(src.get("bars"), 1, MAX_BARS, 8, True)
    tracks = [_track(t, tid, bars * STEPS_PER_BAR) for tid, t in _ids(_list(src.get("tracks")), MAX_TRACKS, "t")]
    pats = {t["id"]: t["patterns"] for t in tracks}
    arrangement: list[dict] = []
    for a in _list(src.get("arrangement")):
        if len(arrangement) >= MAX_ARRANGED:
            break
        if isinstance(a, dict) and a.get("pattern") in pats.get(a.get("track"), {}):
            bar = _num(a.get("bar"), 0, bars - 1, 0, True)
            arrangement.append({"track": a["track"], "pattern": a["pattern"], "bar": bar,
                                "bars": _num(a.get("bars"), 1, bars - bar, 1, True)})
    sections: list[dict] = []
    for s in _list(src.get("sections")):
        if len(sections) < MAX_SECTIONS and isinstance(s, dict):
            bar = _num(s.get("bar"), 0, bars - 1, 0, True)
            sections.append({"name": _text(s.get("name"), 30, "Section"), "bar": bar,
                             "bars": _num(s.get("bars"), 1, bars - bar, 1, True)})
    out = {"name": _text(src.get("name"), 80, "New song"), "bpm": _num(src.get("bpm"), 40, 240, 120),
           "key": src.get("key") if src.get("key") in KEYS else "C",
           "scale": src.get("scale") if src.get("scale") in SCALES else "minor",
           "steps_per_bar": STEPS_PER_BAR, "bars": bars, "sections": sorted(sections, key=lambda s: s["bar"]),
           "tracks": tracks, "arrangement": arrangement,
           "exports": [x for x in _list(src.get("exports")) if isinstance(x, str)][:10]}
    for k in ("id", "created", "updated"):
        if k in src:
            out[k] = src[k]
    return out


def song_seconds(song: dict) -> float:
    """How long the arranged song plays: up to the end of its last arranged pattern (4 beats a bar)."""
    end = max((a["bar"] + a["bars"] for a in song.get("arrangement") or []), default=0)
    return end * 4 * 60 / float(song["bpm"])


def section_times(song: dict) -> list[dict]:
    """The song's sections in seconds: [{name, t, d}]."""
    bar_s = 4 * 60 / float(song["bpm"])
    return [{"name": s["name"], "t": round(s["bar"] * bar_s, 3), "d": round(s["bars"] * bar_s, 3)} for s in song.get("sections") or []]


# ---------- a clip's music: where the track should start so its best part meets the clip's peak ----------

def loudest_window(peaks: list[float], win_s: float) -> float:
    """Start (s) of the loudest win_s-long stretch of a track, from its waveform peaks (10 a second)."""
    n = max(1, int(round(win_s * 10)))
    if len(peaks) <= n:
        return 0.0
    acc = [0.0]
    for p in peaks:
        acc.append(acc[-1] + p)
    best = max(range(len(peaks) - n + 1), key=lambda i: acc[i + n] - acc[i])
    return best / 10


def _loudness(peaks: list[float], t: float, d: float) -> float:
    part = peaks[int(t * 10):int((t + d) * 10)]
    return sum(part) / len(part) if part else 0.0


def fit_offset(meta: dict | None, peaks: list[float], clip_len: float, peak_t: float | None, section: str | None) -> float:
    """music_in that starts the chosen section at the clip's peak (peak_t, clip seconds; None = at the clip's start).
    The section: the one named, else a drop, else the loudest. A track without sections (an upload) starts at its
    loudest clip-long stretch instead."""
    secs = (meta or {}).get("sections") or []
    if not secs:
        return loudest_window(peaks, clip_len)
    pick = next((s for s in secs if section and s["name"].lower() == section.lower()), None) \
        or next((s for s in secs if "drop" in s["name"].lower()), None) \
        or max(secs, key=lambda s: _loudness(peaks, s["t"], s["d"]))
    return round(max(0.0, pick["t"] - (peak_t or 0.0)), 3)


def _clip_timing(clip: dict):
    from . import media, pipeline
    e = {**media.DEFAULT_EDIT, **(clip.get("edit") or {})}
    keeps = pipeline.clip_keeps(clip, e, pipeline.transcript_words(clip["project_id"]))
    return keeps, float(e["speed"])


def clip_length(clip: dict) -> float:
    """The rendered clip's length (s): after jump cuts and speed."""
    keeps, speed = _clip_timing(clip)
    return (sum(b - a for a, b in keeps) if keeps else clip["end"] - clip["start"]) / speed


def clip_peak(clip: dict) -> float | None:
    """The clip's strongest loudness/hype spike (signals.json "loud") in clip output seconds; None without one."""
    from . import media, pipeline
    loud = [x for x in (pipeline.load_json(clip["project_id"], "signals.json", {}) or {}).get("loud") or []
            if clip["start"] <= x.get("t", -1) <= clip["end"]]
    if not loud:
        return None
    t = max(loud, key=lambda x: x.get("energy", 0))["t"]
    keeps, speed = _clip_timing(clip)
    return round((media.remap(t, keeps) if keeps else t - clip["start"]) / speed, 3)


# ---------- offline genre starters: original material, generated from a short recipe each ----------

def _hits(**lanes: str) -> list[dict]:
    """Drum notes from one string per lane, one character a step: x = hit, o = soft hit, anything else = rest."""
    return [{"s": i, "p": DRUM_LANES.index(lane), "l": 1, "v": 0.9 if c == "x" else 0.5}
            for lane, row in lanes.items() for i, c in enumerate(row) if c in "xo"]


def _pitch(key: str, scale: str, base: int, degree: int) -> int:
    sc = SCALES[scale]
    return base + KEYS.index(key) + sc[degree % len(sc)] + 12 * (degree // len(sc))


def _template(name: str, description: str, bpm: int, key: str, scale: str, kit: str, full: dict, light: dict,
              progression: list[int], chords: str, bass: str, bass_rhythm: str, lead: str, motif: list[tuple]) -> dict:
    """16 bars: Intro (chords), Build (+ light drums, lead), Drop (full drums, bass). One chord a bar, 4-bar loop.
    bass_rhythm: one character a step over a bar (x = the chord's root, held to the next hit); motif: (step, degree,
    length) over 2 bars, degrees in the key's scale an octave above middle C."""
    p = lambda base, d: _pitch(key, scale, base, d)  # noqa: E731
    chord_notes = [{"s": 16 * i, "p": p(48, d + k), "l": 16, "v": 0.6} for i, d in enumerate(progression) for k in (0, 2, 4)]
    hits = [i for i, c in enumerate(bass_rhythm) if c == "x"]
    bass_notes = [{"s": 16 * b + s, "p": p(36, d), "l": (hits + [16])[j + 1] - s, "v": 0.9}
                  for b, d in enumerate(progression) for j, s in enumerate(hits)]
    tracks = [{"id": "drums", "name": "Drums", "kind": "drums", "instrument": kit,
               "patterns": {"full": {"steps": 16, "notes": _hits(**full)}, "light": {"steps": 16, "notes": _hits(**light)}}},
              {"id": "chords", "name": "Chords", "kind": "synth", "instrument": chords, "fx": {"reverb": 0.35},
               "patterns": {"prog": {"steps": 64, "notes": chord_notes}}},
              {"id": "bass", "name": "Bass", "kind": "synth", "instrument": bass, "fx": {"reverb": 0},
               "patterns": {"line": {"steps": 64, "notes": bass_notes}}},
              {"id": "lead", "name": "Lead", "kind": "synth", "instrument": lead, "fx": {"reverb": 0.25, "delay": 0.2},
               "patterns": {"motif": {"steps": 32, "notes": [{"s": s, "p": p(60, d), "l": n, "v": 0.8} for s, d, n in motif]}}}]
    return {"name": name, "description": description, "bpm": bpm, "key": key, "scale": scale, "bars": 16,
            "sections": [{"name": "Intro", "bar": 0, "bars": 4}, {"name": "Build", "bar": 4, "bars": 4},
                         {"name": "Drop", "bar": 8, "bars": 8}],
            "tracks": tracks,
            "arrangement": [{"track": "chords", "pattern": "prog", "bar": 0, "bars": 16},
                            {"track": "drums", "pattern": "light", "bar": 4, "bars": 4},
                            {"track": "lead", "pattern": "motif", "bar": 4, "bars": 12},
                            {"track": "drums", "pattern": "full", "bar": 8, "bars": 8},
                            {"track": "bass", "pattern": "line", "bar": 8, "bars": 8}]}


TEMPLATES.update({
    "trap": _template("Trap", "Dark minor pads, rolling hats and a gliding 808 under a pluck hook.", 140, "F", "minor", "trap",
                      dict(kick="x.....x...x.....", snare="........x.......", hat="x.x.x.x.x.x.xxxx"),
                      dict(hat="x...x...x...x..."), [0, 5, 2, 6], "pad", "sub808", "x.....x...x.....", "pluck",
                      [(0, 7, 2), (3, 9, 2), (6, 8, 2), (8, 7, 4), (16, 4, 2), (19, 6, 2), (22, 5, 2), (24, 4, 6)]),
    "lofi": _template("Lo-fi", "Dusty swung drums and warm dorian keys; laid-back study vibe.", 82, "D", "dorian", "lofi",
                      dict(kick="x......x..x.....", snare="....x.......x...", hat="o.o.o.o.o.o.o.oo"),
                      dict(hat="o.o.o.o.o.o.o.o.", rim="....x.......x..."), [0, 3, 6, 2], "keys", "bass",
                      "x.......x.......", "keys", [(0, 4, 3), (4, 2, 2), (8, 1, 6), (16, 3, 3), (20, 4, 2), (24, 6, 6)]),
    "house": _template("House", "Four-on-the-floor kick, off-beat open hats and stabby minor keys.", 124, "A", "minor", "classic",
                       dict(kick="x...x...x...x...", clap="....x.......x...", openhat="..x...x...x...x.", hat="oooooooooooooooo"),
                       dict(kick="x...x...x...x..."), [0, 5, 3, 4], "keys", "bass", "..x...x...x...x.", "pluck",
                       [(0, 7, 1), (2, 7, 1), (6, 9, 2), (10, 8, 2), (16, 7, 1), (18, 7, 1), (22, 4, 4)]),
    "drill": _template("Drill", "Sliding 808s, skippy hats and tense harmonic-minor chords.", 142, "C#", "harmonic_minor", "trap",
                       dict(kick="x......x..x.....", snare="........x.......", hat="x..x..x.x..x.x..", perc="......x.......x."),
                       dict(hat="x..x..x.x..x.x.."), [0, 5, 6, 4], "pad", "sub808", "x......x..x.....", "lead",
                       [(0, 7, 3), (3, 6, 3), (6, 4, 2), (8, 6, 8), (16, 7, 3), (19, 9, 3), (22, 8, 2), (24, 6, 8)]),
    "pop": _template("Pop", "Bright major progression, steady backbeat and a singable lead.", 110, "G", "major", "classic",
                     dict(kick="x.......x.x.....", snare="....x.......x...", hat="x.x.x.x.x.x.x.x."),
                     dict(kick="x.......x.......", hat="x.x.x.x.x.x.x.x."), [0, 4, 5, 3], "keys", "bass",
                     "x.....x.x.......", "lead", [(0, 4, 2), (2, 4, 2), (4, 5, 2), (6, 4, 4), (12, 2, 4), (16, 1, 2), (18, 2, 2), (20, 4, 8)]),
    "cinematic": _template("Cinematic", "Big low toms, a crash on every bar and wide minor pads that swell.", 90, "D", "minor", "classic",
                           dict(tom_lo="x.......x..x....", crash="x...............", tom_hi="..........x..x.."),
                           dict(tom_lo="x.......x......."), [0, 5, 2, 6], "pad", "bass", "x...............", "lead",
                           [(0, 4, 8), (8, 5, 8), (16, 6, 8), (24, 4, 8)]),
    "phonk": _template("Phonk", "Cowbell-style perc riff, hard kick and a dark phrygian loop.", 130, "G", "phrygian", "trap",
                       dict(kick="x..x..x...x..x..", snare="....x.......x...", hat="x.x.x.x.x.x.x.x.", perc="x..x..x.x..x..x."),
                       dict(perc="x..x..x.x..x..x."), [0, 1, 0, 6], "pluck", "sub808", "x..x..x...x..x..", "pluck",
                       [(0, 7, 2), (2, 8, 2), (4, 7, 2), (6, 5, 2), (8, 4, 4), (16, 7, 2), (18, 8, 2), (20, 10, 4)]),
})


def template_list() -> list[dict]:
    return [{"id": k, "name": t["name"], "bpm": t["bpm"], "description": t["description"]} for k, t in TEMPLATES.items()]


def new_song(name: str = "New song", template: str | None = None) -> dict:
    base = TEMPLATES.get(template or "") or {}
    return {**clean_song({**base, "name": name or base.get("name") or "New song"}), "updated": time.time()}
