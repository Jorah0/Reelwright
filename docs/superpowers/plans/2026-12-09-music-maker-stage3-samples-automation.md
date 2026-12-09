# Music Maker stage 3: sample tracks and automation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Use the producer's stems and loops in a song, matched to its tempo and chopped into slices played from the grid. Add automation lanes for each track's volume, tone (cutoff), reverb and delay.

**Architecture:**
- A third track kind, `sample`, plays a library sound. Its grid rows are the sound's slices and a note plays one slice. Validation lives in `music.clean_song`.
- `music.js` decodes nothing itself: the page fetches `/assets/<file>`, decodes it, and hands the `AudioBuffer` to the engine with `setBuffer`.
- Tempo matching uses the playback rate. An optional pitch-keeping pass (`POST /api/music/stretch`, ffmpeg `atempo`) files a stretched copy in the library.
- Automation is per track, in song steps. The engine follows it every scheduler tick, and the offline render schedules it as ramps.
- Credits flow through `derived_from` on library assets, which `assets.used` expands.

**Tech Stack:** Web Audio API (native nodes only), vanilla JS, FastAPI, SQLite JSON store, ffmpeg (LGPL build), pytest, node, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-08-music-maker-design.md` ("Stage 3 design, outline"; constraints and anti-goals throughout).

## Global Constraints

- From the spec: "Sample tracks: import producer stems or loops (audio assets), tempo-match by playback rate with an optional pitch-keeping server pass through ffmpeg `atempo`, chop into slices on transients, and trigger slices from the grid." "Automation lanes for volume, cutoff and send amounts per track."
- Engine and assets:
  - Native audio nodes only: no AudioWorklet, no remote samples (CSP `connect-src 'self'`).
  - No new dependencies, no build step.
  - Sample audio comes only from the creator's media library (`/assets/…`, behind the token cookie).
- CLAUDE.md "Must never" holds:
  - tests use a temporary `REELWRIGHT_DATA`;
  - the guards are untouched;
  - no spending (the AI runs only on Ask);
  - LGPL ffmpeg only (`atempo` is a native LGPL filter).
- Anti-goal: nothing copies another artist's recording. Samples are the creator's own library files, and their licences follow them into exports and credits.
- Done means:
  - a failing test first;
  - `python scripts/verify.py --full` passes;
  - `gfy edits` read;
  - `.exe` rebuilt;
  - reelwright-reviewer run.

## Decisions (rulings, also in the ledger)

- **Sample track shape.** Besides `id, name, vol, pan, mute, solo, fx, patterns, auto`, a sample track has:
  - `kind: "sample"`, `instrument: "sample"`;
  - `asset_id` (str|None);
  - `src_bpm`: 0 or 40–240; 0 means play at its own speed;
  - `slices`: start seconds, sorted and unique, ≥0, 1–64 of them, default `[0]`;
  - `stretch`: `{asset_id, bpm}` or None.

  Note `p` is a slice index (0..len(slices)−1). A note plays slice `p` from its start to the next slice's start (or the file's end), cut at the note's length.
- **Tempo.**
  - Playback rate = `song.bpm / src_bpm` when `src_bpm > 0`; this changes pitch, like a sampler.
  - When `stretch.bpm == song.bpm`, the stretched file plays at rate 1, with slice times scaled by `src_bpm / song.bpm`.
  - A stretch for another tempo is ignored: the original plays at rate, and the strip offers "Keep pitch at N BPM" again.
- **Source tempo default.** The asset's `music.bpm` (a Music tab export) if it has one. Otherwise, from the length: the whole number of bars (1, 2, 4, 8, 16, 32) whose tempo falls in 70–180 and is nearest 120. Editable.
- **Chop modes.** Whole (one slice), every beat, every bar (both at `src_bpm`), or on transients:
  - 10 ms frames;
  - an onset where a frame's energy > 2× the mean of the previous 250 ms and > −45 dBFS;
  - ≥ 80 ms apart, at most 64, always starting at 0.

  The new pattern lays the slices out at their original positions, quantized to steps, so it first sounds like the source.
- **Pitch-keeping pass.** `POST /api/music/stretch {asset_id, from_bpm, to_bpm}`:
  - the ratio must be 0.5–2;
  - ffmpeg `atempo` renders a library sound named "<name> (<to> BPM)";
  - its `source` is the original's, with `derived_from: [original id]`.
- **Credits.**
  - A song export gets `derived_from` = the existing assets its sample tracks use (`asset_id` and `stretch.asset_id`).
  - `assets.used` follows `derived_from` (with a seen-set). It also includes the clip's library music (`edit.music_meta.asset_id`): a stage 1 gap, since a producer's CC BY track picked as clip music was never credited.
- **Automation.**
  - `auto: {vol|cutoff|reverb|delay: [[step, value], …]}`, where step is an absolute song step 0..bars×16 and value is in that knob's range.
  - ≤128 points per lane, sorted; a duplicate step keeps the last.
  - A lane with points replaces its knob: linear between points, held before the first and after the last.
  - Mute/solo move to a separate gate gain, so volume automation cannot un-mute a track.
- **AI.** It may write patterns for existing sample tracks (p = slice index). It cannot add sample tracks (`MusicTrack.kind` stays drums|synth) and does not write automation in this stage. The prompt says so.
- **Deletions.** A song track whose library sound is deleted is silent and shows "Missing sound". Deleting a library sound is not blocked by songs using it.

## Review Focus

1. **The song's tempo changes after a pitch-keeping stretch.** The original plays at rate and the strip offers the stretch again. It never plays the stretched file at the wrong speed.
2. **A silent or very quiet sample chopped on transients.** It gives one slice at 0, never zero slices or a crash.
3. **Shortening the song after drawing automation.** Points past the end are dropped. Volume automation never makes a muted or un-soloed track audible.
4. **A slice longer than its note.** It is cut at the note's length (no endless overlapping tails). A sample note at a song's last step still stops by the export's 2 s tail.
5. **A CC BY stem in a song**, exported and used as clip music. The clip's description credits it, and a CC BY-NC stem raises the NC warning on a monetized channel.

---

### Task 1: Song model — sample tracks and automation (`music.py`, `ai.py`)

**Files:** Modify `reelwright/music.py` (`_track`, `clean_song`, docstring, `guess_bpm`), `reelwright/ai.py` (`MUSIC_SYSTEM` line about sample tracks); Test `tests/test_music.py`.

**Interfaces — Produces:**
- `music.AUTO_PARAMS = {"vol": (0, 1.5), "cutoff": (0, 1), "reverb": (0, 1), "delay": (0, 1)}`, `MAX_SLICES = 64`, `MAX_POINTS = 128`.
- `clean_song` keeps sample tracks in the shape above, plus `auto` on every track (default `{}`).
- `guess_bpm(seconds: float) -> float` (0 when nothing fits).

- [ ] Step 1: tests:
  - `test_sample_track_keeps_its_source_slices_and_stretch`;
  - `test_sample_notes_are_clamped_to_its_slices`;
  - `test_automation_is_sorted_clamped_and_cut_at_the_song_end`;
  - `test_guess_bpm_from_a_loop_length` (8 s → 120, 4 s → 120, 3 s → 160, 0.2 s → 0);
  - `test_ai_merge_keeps_a_sample_track` (monkeypatched `_ask` writing a pattern for the sample track: `asset_id`, `slices`, `auto` survive).
- [ ] Step 2: run, expect FAIL. Step 3: implement. Step 4: run, expect PASS.

### Task 2: Engine — slices, transients, automation (`music.js`)

**Files:** Modify `reelwright/static/music.js`; Test `tests/test_music_js.py`.

**Interfaces — Produces (pure, node-testable):**
- `onsets(samples: Float32Array, rate, max = 64) -> number[]` (seconds, starts with 0).
- `evenSlices(seconds, every) -> number[]`.
- `slicePlan(track, p, songBpm, bufferSeconds) -> {file: "orig"|"stretch", offset, dur, rate}`.
- `autoValue(points, step, fallback) -> number`.

**Browser:** `Engine.setBuffer(assetId, buffer)`. Sample voices use `AudioBufferSourceNode` with `playbackRate`, cut at the note's length. Each strip gets a `gate` node (mute/solo). `tick` follows automation with `setTargetAtTime`. `renderOffline(song, rate, buffers)` schedules ramps.

- [ ] Step 1: node tests:
  - onsets on synthetic clicks at 0/0.5/1.0 s → [0, 0.5, 1.0] ±0.02;
  - silence → [0];
  - evenSlices;
  - slicePlan at rate, with a current stretch, and with a stale stretch;
  - autoValue (before / between / after points, empty → fallback).

  Chromium test: a song with a sample track (a generated 1 s sine buffer) renders non-silent audio, and volume automation 0 → silence in that bar.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS.

### Task 3: Server — stretch, export credits, `assets.used`

**Files:** Modify `reelwright/routes_music.py` (`POST /stretch`; export sets `derived_from`), `reelwright/assets.py` (`used` follows `derived_from` and clip music); Test `tests/test_music.py` (real ffmpeg).

- [ ] Step 1: tests:
  - `test_stretch_keeps_pitch_changes_length_and_inherits_the_licence` (a 2 s 440 Hz sine, 100 → 125 BPM: ≈1.6 s, licence and `derived_from`);
  - `test_stretch_refuses_more_than_double_or_half`;
  - `test_export_credits_the_songs_samples`;
  - `test_clip_music_from_the_library_is_credited` (a CC BY stem → song export → clip `music_meta` → `assets.attributions` names it; CC BY-NC → `licence_issues` NC warning on a monetized account).
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS.

### Task 4: Page — sample tracks (`musicui.js`, `styles.css`)

**Files:** Modify `reelwright/static/musicui.js`, `reelwright/static/styles.css`; Test `tests/test_music_page.py`.

The steps:
- "+ Sample" in the mixer opens a modal:
  - pick a library sound (own music first);
  - source BPM (prefilled from `music.bpm` / `guess_bpm`);
  - chop mode.
- It creates the track and its first pattern. Buffers load on song open and when a track is added; a "Missing sound" state is shown otherwise.
- The grid rows are slices ("Slice 1 · 0.42 s"), and clicking a row label previews the slice.
- The strip shows the source name, the source BPM, "Keep pitch at N BPM" (the stretch route) and "Re-chop".

- [ ] Step 1: Playwright tests:
  - `test_add_a_sample_track_chopped_into_slices` (seeded sound asset; track saved with `asset_id`, more than one slice, pattern notes);
  - `test_missing_sample_sound_is_shown`.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS.

### Task 5: Page — automation lanes

**Files:** Modify `reelwright/static/musicui.js`, `reelwright/static/styles.css`; Test `tests/test_music_page.py`.

- An "Automation" toggle per arrangement lane opens a lane under it, with a parameter select (Volume / Tone / Reverb / Delay).
- Clicking adds a point (snapped to a beat, value from height). Points are focusable buttons:
  - arrows move them (a beat, or 0.05);
  - Delete removes one;
  - `aria-label` "Volume 0.80 at bar 3 beat 2".
- An SVG line draws the curve.

- [ ] Step 1: Playwright test `test_automation_point_added_moved_and_saved` (click adds, ArrowUp raises, Delete removes; the PATCH reaches the server).
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS.

### Task 6: Verify, graph, build, review

- [ ] `python scripts/verify.py --full` → VERIFY PASSED; `gfy edits` read; `python scripts/update_exe.py`.
- [ ] reelwright-reviewer on the stage 3 diff with this plan's Review Focus; fixes RED→GREEN; report.
