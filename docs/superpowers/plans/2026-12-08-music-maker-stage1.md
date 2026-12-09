# Music Maker, stage 1: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Music tab where the creator makes songs (drum grid, piano roll, sections, mixer, built-in synths and
drums) with AI help, exports them to the media library, and uses any library track as a clip's music from a chosen
point (snippet), by hand or with "Fit to clip".

**Architecture:** The audio engine runs in the app window on the Web Audio API (`static/music.js`; pure parts are
node-testable like `undo.js`). The page is `static/musicui.js`, registered as `routes.music`. The server side is
`reelwright/music.py` (validation, templates, fit maths) plus `reelwright/routes_music.py` (CRUD, AI, export, clip
music). Rendering gains `music_in` and a fade when the music runs out, through one shared helper `media.music_bed`
used by both `media.render` and `longform._join`.

**Tech Stack:** FastAPI, SQLite JSON store, Pydantic structured output through `ai._ask`, vanilla JS + Web Audio,
ffmpeg (LGPL build), pytest, node for pure-JS tests.

**Spec:** `docs/superpowers/specs/2026-12-08-music-maker-design.md`

## Global Constraints

- **No commits** unless the user asks (CLAUDE.md "Must never"). Each task's "Commit" step means: the task's tests
  pass, and the change and its message are noted for the final report. The user decides when to commit.
- No new dependencies (Python or JS); no build step; scripts are plain `<script>` tags.
- Native Web Audio nodes only: no AudioWorklet, no remote samples, nothing fetched outside `'self'` (CSP).
- All `/api/music/*` routes sit behind the existing token/Host/Origin guards (they are under `/api/`, so nothing to add;
  do not add exemptions).
- AI runs only on an explicit click; demo mode and a missing key give the same errors `_ask` already raises (→ 400).
- The AI system prompt forbids reproducing any existing song's melody, lyrics or recording; a named artist means
  traits only.
- Tests use a temporary `REELWRIGHT_DATA` (set before importing `reelwright`, as `tests/test_media_library.py` does).
- Files in this repo are CRLF: edit with the editor tool, never shell heredocs or `-c` code with backslashes.
- Caps: `bpm` 40-240, `bars` 1-128, tracks ≤ 16, patterns per track ≤ 32, notes per pattern ≤ 1024, arrangement
  items ≤ 512, sections ≤ 32, song name ≤ 80 chars. Export ≤ 4 min (the 50 MB sound cap holds ~4.3 min of
  48 kHz stereo 16-bit WAV).
- New licence code `"own": ("Own music", False, False)` in `assets.LICENCES`; exports carry
  `source = {"provider": "reelwright-music", "licence": "own"}`.

## Review Focus

1. **AI returns junk** (pitch 300, step past the pattern, a track that doesn't exist, 5000 notes): it is clamped or
   dropped by `music.clean_song`, never stored raw and never breaks the editor. Tested in Task 1 and Task 3.
2. **`music_in` past the end of the track**: clamped to `max(0, length - 0.5)` in `clean_edit`. The render still has
   music (fades) and doesn't fail. Tested in Task 5.
3. **Exporting an empty or over-long song** (no notes, or > 4 min) is refused with a clear message before the WAV is
   uploaded (client) and again on upload (server). Tested in Task 4.
4. **Fit to clip with no analysis** (no `signals.json`, no loud spikes in the clip, a track without sections) gives
   `music_in` from the loudest window or 0, never an error. Tested in Task 6.
5. **Song names with HTML or quotes** are shown through `esc()` everywhere in the page. Checked in Task 9's
   Playwright smoke test (`<b>x</b>` name renders as text).

---

### Task 1: Song model, validation and CRUD

**Files:**
- Create: `reelwright/music.py`, `reelwright/routes_music.py`, `tests/test_music.py`
- Modify: `reelwright/server.py` (include the router next to `routes_media`, ~L2530)

**Interfaces:**
- Produces: `music.clean_song(doc: dict, base: dict | None = None) -> dict` (a full valid song; `base` fills missing
  keys on PATCH). `music.new_song(name: str = "New song", template: str | None = None) -> dict`.
  `music.song_seconds(song: dict) -> float` (length of the arrangement = last arranged bar end × 4 beats × 60 / bpm).
  Routes: `GET /api/music/songs` (list: id, name, bpm, bars, updated), `POST /api/music/songs {name?, template?}`,
  `GET/PATCH/DELETE /api/music/songs/{id}`, `POST /api/music/songs/{id}/duplicate`. Store kind `"song"`.
- Shape: as in the spec's "Song document". Pattern ids and track ids are short strings (`[A-Za-z0-9_-]{1,24}`).
  Drum lanes are `p` 0-11 (`DRUM_LANES = ("kick","snare","clap","hat","openhat","tom_lo","tom_hi","rim","808",
  "crash","shaker","perc")`); synth `p` is MIDI 0-127. `instrument` must be in `SYNTHS = ("bass","sub808","lead",
  "pluck","pad","keys")` for synth tracks or `KITS = ("classic","trap","lofi")` for drum tracks, else the first.

- [ ] **Step 1: Write the failing tests** in `tests/test_music.py`:
  `test_clean_song_clamps_and_drops` (bpm 999 → 240; a note `{s: 99, p: 300, l: 0, v: 5}` in a 16-step pattern is
  dropped for `s`, clamped for the rest when `s` is valid; an arrangement item naming a missing track is dropped;
  6000 notes → 1024); `test_song_crud_round_trip` (POST → GET equal; PATCH `{bpm: 90}` keeps the tracks; duplicate
  gets a new id and name "… (copy)"; DELETE → 404 after); `test_song_name_is_text` (name `<b>x</b>` stored as is,
  capped at 80); `test_music_routes_need_token` (a client with `headers={}` gets 401/403 like other `/api/*`).
- [ ] **Step 2:** `pytest tests/test_music.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3:** Implement `music.clean_song`, `new_song`, `song_seconds` and the routes. PATCH = `clean_song({**old,
  **body}, old)`; `updated` = `time.time()`.
- [ ] **Step 4:** `pytest tests/test_music.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(music): song model, validation and CRUD`.

### Task 2: Offline genre templates

**Files:** Modify `reelwright/music.py`, `reelwright/routes_music.py`, `tests/test_music.py`

**Interfaces:**
- Produces: `music.TEMPLATES: dict[str, dict]` with keys `trap, lofi, house, drill, pop, cinematic, phonk`. Each is a
  partial song (bpm, key, scale, sections, tracks with patterns, arrangement) written here, original material.
  `GET /api/music/templates` → `[{id, name, bpm, description}]`. `new_song(template=id)` starts from it.
- [ ] **Step 1: Failing tests:** `test_templates_are_valid_songs` (for each, `clean_song(t) == clean_song(clean_song(t))`,
  i.e. nothing was clamped, has ≥ 2 tracks with notes and ≥ 2 sections); `test_new_song_from_template`
  (POST `{template: "trap"}` → bpm in 130-160 and a drums track).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Write the templates. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat(music): offline genre starters`.

### Task 3: AI music assist

**Files:** Modify `reelwright/ai.py`, `reelwright/routes_music.py`, `tests/test_music.py`

**Interfaces:**
- Produces: Pydantic `MusicPatch` (`explanation: str`, optional `bpm`, `key`, `scale`, `sections`, `tracks`
  (list of `{id?, name, kind, instrument, patterns: {pid: {steps, notes}}}`), `arrangement`); add
  `"MusicPatch": "other"` to `TASK_OF`. `ai.music_assist(instruction: str, song: dict, scope: dict) -> dict`
  returning `{"song": <patched song before cleaning>, "explanation": str}`. `scope = {"kind": "song"|"track"|"pattern",
  "track": id?, "pattern": id?}`: with track or pattern scope only that part of the reply is merged.
  Route `POST /api/music/songs/{id}/assist {instruction, scope}` → `{"proposal": clean_song(...), "explanation"}`.
  It does **not** save; the UI applies the proposal with a PATCH (so Apply is undoable).
  `RuntimeError` from `_ask` → 400 with its message. Instruction capped at 2000 chars.
- System prompt (exact intent): an original-music arranger inside Reelwright. Write notes on a 16-steps-per-bar grid
  using the given drum lanes and MIDI pitches in the song's key. Never reproduce or closely paraphrase any existing
  song's melody, lyrics or recording. When an artist or song is named, use only general traits (tempo range, drum
  feel, harmony, sound palette, arrangement habits) and say so in the explanation. Explain choices in ≤ 3 sentences.
  Include `music.TEMPLATES["trap"]` as one example of the shape.
- [ ] **Step 1: Failing tests** (monkeypatch `ai._ask` to return a fixed `MusicPatch`):
  `test_assist_returns_clean_proposal_and_does_not_save` (the proposal's junk note is clamped; GET song unchanged);
  `test_assist_pattern_scope_only_touches_that_pattern`; `test_assist_without_key_is_400` (no monkeypatch,
  key unset → 400 with "API key"); `test_assist_prompt_forbids_copying` (the captured system prompt contains
  "Never reproduce").
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat(music): AI assist proposals`.

### Task 4: Export to the media library

**Files:** Modify `reelwright/assets.py` (`LICENCES`), `reelwright/routes_music.py`, `tests/test_music.py`

**Interfaces:**
- Produces: `POST /api/music/songs/{id}/export` (multipart `file`, a `.wav`). Refuses (400) when the song has no notes
  or `song_seconds > 240`. Calls `assets.add(tmp, f"{name}.wav", name=song name, tags=["music", "reelwright"],
  source={"provider": "reelwright-music", "licence": "own"})`, then `store.update("asset", id, {"music": {"song_id",
  "bpm", "sections": [{name, t, d}]}})` with seconds from bars. The song's previous export asset (if any and not the
  same id) is removed with `assets.remove`; `song.exports = [new_id]`. Returns the asset doc.
- [ ] **Step 1: Failing tests** (need ffmpeg; make the WAV with `media.FFMPEG -f lavfi -i sine=d=2`):
  `test_export_files_own_music_with_sections` (asset kind `sound`, licence `own`, `music.sections[1].t` = the second
  section's bar × 4 × 60 / bpm, `assets.licence_issues` empty for an item using it);
  `test_reexport_replaces_previous`; `test_export_refuses_empty_or_long_song`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat(music): export songs to the library`.

### Task 5: Render from `music_in`, fade when the music runs out

**Files:** Modify `reelwright/media.py` (`DEFAULT_EDIT`, new `music_bed`, `render`), `reelwright/longform.py`
(`_join`), `reelwright/server.py` (`EDIT_RANGES`, `clean_edit`), `tests/test_render_qa.py`

**Interfaces:**
- Produces: `DEFAULT_EDIT["music_in"] = 0.0`, `DEFAULT_EDIT["music_meta"] = None`.
  `media.music_bed(music: Path, e: dict, out_dur: float, idx: int) -> tuple[list[str], str]`: the ffmpeg input args
  and the bed chain (without output label). With `music_in == 0`: exactly today's
  `["-stream_loop", "-1", "-i", music]` and `[idx:a]volume=…,atrim=0:{out_dur},asetpts=PTS-STARTPTS`. With
  `music_in > 0`: `["-ss", f"{music_in:.3f}", "-i", music]` and, when `avail = probe(music).duration - music_in <
  out_dur`, `afade=t=out:st={max(avail-1,0)}:d={min(1,avail)},apad` before the `atrim`. `render` and `_join` both call it.
- `clean_edit`: `music_in` clamped to `[0, max(0, length - 0.5)]`, where `length` is the probed duration of the clip's
  current `music` file (0 when none). `music_meta` kept only as `{asset_id: str, bpm: num, sections: [{name, t, d}]}`
  (≤ 32 sections). Neither key goes into `learn.py`.
- [ ] **Step 1: Failing tests:** `test_music_bed_default_matches_today` (args and chain strings exactly as today);
  `test_music_bed_seeks_and_fades_when_short` (`music_in=8` on a 10 s tone, `out_dur=5` → `-ss 8.000` and
  `afade=t=out`); `test_render_with_music_in_keeps_music_to_the_end` (render a 4 s clip with a 3 s tone from
  `music_in=1`: the output has audio for 4 s and is not silent in the first 1.5 s);
  `test_music_in_past_end_is_clamped` (PATCH `music_in: 999` → ≤ length - 0.5).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS, and the existing
  `test_ducking_lowers_the_music_under_speech` still passes.
- [ ] **Step 5:** Commit `feat(render): music snippet start and run-out fade`.

### Task 6: Clip music from the library and "Fit to clip"

**Files:** Modify `reelwright/music.py`, `reelwright/routes_music.py`, `tests/test_music.py`

**Interfaces:**
- Consumes: `pipeline.clip_keeps`, `media.remap`, `media.audio_signals`, `signals.json` `loud` = `[{t, energy}]`.
- Produces: `music.clip_peak(clip: dict) -> float | None`: the highest-energy `loud` spike inside
  `[start, end]`, mapped to output time with `remap` over `clip_keeps` and divided by `speed`.
  `music.loudest_window(peaks: list[float], win_s: float) -> float`: start (s) of the loudest window in 10/s peaks.
  `music.fit_offset(meta: dict | None, peaks: list[float], clip_len: float, peak_t: float | None,
  section: str | None) -> float`: the section start (named, else "drop", else the loudest section) minus `peak_t`
  (or minus 0 with no peak), clamped ≥ 0; with no sections it uses `loudest_window(peaks, clip_len)`.
  Routes: `POST /api/clips/{cid}/music/library {asset_id}` copies the asset file to the project's `music/`
  (`music/<safe name>.wav`), sets `edit.music`, `music_in = 0` and `music_meta` from the asset's `music` (or
  `{asset_id}`), via `patch_clip`. `POST /api/clips/{cid}/music/fit {section?}` sets `music_in` through `patch_clip`.
  Both go through `server._editable` (a posted clip is not edited in place).
- [ ] **Step 1: Failing tests:** `test_fit_lines_drop_up_with_peak` (sections Drop at 12 s, peak at 3 s → 9.0);
  `test_fit_without_peak_starts_section_at_zero` (→ 12.0); `test_fit_without_sections_uses_loudest_window`
  (synthetic peaks loud at 20-25 s, clip 5 s → 20.0); `test_fit_no_signals_file_does_not_fail` (route → 200);
  `test_library_pick_copies_into_project_music` (the file is under `pdir/music`, `edit.music` points to it, and the
  render accepts it).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat(music): library tracks and fit-to-clip for clips`.

### Task 7: Audio engine, pure core (node-tested)

**Files:** Create `reelwright/static/music.js`, `tests/test_music_js.py`

**Interfaces:**
- `music.js` is a UMD module like `undo.js` (`module.exports` under node, `root.RWMusic` in the page). Pure exports:
  `stepSeconds(bpm, stepsPerBar = 16) -> number`; `events(song, fromBar = 0, toBar = Infinity) -> [{t, d, track, p, v}]`
  (arrangement flattened to absolute seconds, muted tracks dropped, solo honoured); `encodeWav(channels:
  Float32Array[], rate) -> ArrayBuffer` (16-bit PCM, clipped to ±1); `scale(key, scaleName) -> number[]` (pitch
  classes); `chord(rootMidi, quality) -> number[]`; `songSeconds(song)` (same maths as `music.song_seconds`).
- [ ] **Step 1: Failing test** `tests/test_music_js.py::test_music_core_under_node` (skip without node, run the module
  like `test_undo_stack_logic_under_node`): `stepSeconds(120) == 0.125`; a one-bar pattern arranged at bar 2 of a
  120 BPM song gives its first event at `t == 4.0`; a muted track gives no events and a soloed one silences the
  rest; `encodeWav([new Float32Array([0, 1, -2])], 48000)` is 50 bytes with "RIFF"/"WAVE" and samples
  `0, 32767, -32768`; `scale("A", "minor")` = `[9, 11, 0, 2, 4, 5, 7]`; `songSeconds` matches the Python value for
  the trap template.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat(music): engine core`.

### Task 8: Audio engine, sound (browser)

**Files:** Modify `reelwright/static/music.js`

**Interfaces:**
- Produces (browser only, on `RWMusic`): `Engine(ctx: BaseAudioContext)` with `load(song)`, `play(fromBar = 0)`,
  `stop()`, `setLoop(fromBar, toBar | null)`, `onStep(cb)` (playhead), `preview(track, p)` (one note when clicking
  the grid), `setMix(trackId, {vol, pan, mute, solo, fx})`. `renderOffline(song, rate = 48000) -> Promise<ArrayBuffer>`
  (an `OfflineAudioContext` with the same `Engine`, `songSeconds + 2` s for tails, then `encodeWav`).
- Synths (`bass, sub808, lead, pluck, pad, keys`): oscillators + `BiquadFilter` (cutoff from `fx.cutoff`) + gain
  envelope. Drum lanes synthesised (sine sweep kick, noise + tone snare, filtered-noise hats, and so on) per kit.
  Per track: gain → panner → master, with sends to a `ConvolverNode` (generated decaying-noise impulse, 2.5 s) and a
  feedback delay (dotted eighth). Master: `DynamicsCompressor` as limiter (threshold -3, ratio 20).
  Scheduler: `setInterval` 25 ms, schedules events from `events()` up to 0.1 s ahead on `ctx.currentTime`.
- [ ] **Step 1:** Extend `test_music_js.py` with `test_engine_offline_render_in_browser`, skipped unless Playwright and
  Chromium are installed (as `verify --full` uses): in a page that loads `music.js`, `renderOffline(trap)` returns a
  WAV longer than `songSeconds` and with peak > 0.05.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS (or SKIP, reported as skipped).
- [ ] **Step 5:** Commit `feat(music): web audio engine`.

### Task 9: Music page (`#/music`)

**Files:** Create `reelwright/static/musicui.js`; modify `reelwright/static/index.html` (nav link `#/music` "Music"
with icon ♫ after Long form; `<script src="music.js">` and `<script src="musicui.js">` **after** `app.js`),
`reelwright/static/styles.css`, `scripts/verify.py` (ui syntax checks `music.js` and `musicui.js` too)

**Interfaces:**
- Consumes: the routes in Tasks 1-4; `RWMusic`; `RWUndo.History` (per song: PATCH bodies are whole-song snapshots of
  the changed top-level keys); app.js globals `api`, `esc`, `toast`, `fail`, `routes`.
- Produces: `routes.music = MusicPage` with `mount()`/`destroy()` (stop the engine and close the `AudioContext` on
  `destroy`). The list view (new from template / blank, duplicate, delete with an in-page confirm, not `confirm()`) →
  editor view as in the spec's sketch. Saves are debounced 600 ms PATCHes. AI panel: instruction box + scope picker →
  proposal summary + "Apply" (PATCH, an undo step) / "Try again". Export: client-side check (has notes, ≤ 240 s),
  `renderOffline`, multipart upload, toast with "Use in a clip" hint. Empty / loading / error states; `aria-label`
  on icon buttons; space = play/stop when focus is not in a text field.
- [ ] **Step 1:** Write `tests/test_music_page.py` (Playwright, skipped without it, using the same server fixture as
  the existing full checks): the nav shows "Music"; creating a song from "trap" shows the grid; a song named
  `<b>x</b>` shows the literal text; clicking a grid cell then reloading keeps the note; Export adds a library asset.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS; `python scripts/verify.py` passes with the
  new syntax checks listed.
- [ ] **Step 5:** Commit `feat(music): music maker page`.

### Task 10: Studio Audio tab: library picker and snippet picker

**Files:** Modify `reelwright/static/app.js` (Audio tab ~L1860, `syncMusic` preview), `tests/test_music_page.py`

**Interfaces:**
- Consumes: `POST /api/clips/{cid}/music/library`, `POST /api/clips/{cid}/music/fit`, assets listing (`kind ==
  "sound"`, `source.provider == "reelwright-music"` first, showing BPM and sections).
- Produces: in the Audio tab, "From music library" next to the upload button; when music is set, a snippet strip:
  the track's waveform picture, a window as wide as the clip, section markers from `music_meta`, drag → PATCH
  `music_in` (debounced), "Fit to clip" (+ section select when sections exist), and a "music runs out at m:ss" note
  when `length - music_in < clip length`. The Studio preview player starts the music at `music_in`.
- [ ] **Step 1:** Extend `test_music_page.py`: pick a library track in a clip's Audio tab → the timeline music lane
  shows its name; Fit to clip changes `music_in` in the clip doc.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat(studio): pick and fit library music`.

### Task 11: Finish

- [ ] `python scripts/verify.py --full`: output read; every skip named in the report.
- [ ] `gfy edits`: every changed symbol's callers checked (`render`, `_join`, `clean_edit`, `DEFAULT_EDIT` users,
  `LICENCES` users).
- [ ] `python scripts/update_exe.py`, then launch `dist/Reelwright/Reelwright.exe` and play a template song.
- [ ] Fresh-context review by the `reelwright-reviewer` agent with the diff and the spec; fix what it confirms.
- [ ] Report with evidence. A lesson record only if a mistake was found and fixed.
