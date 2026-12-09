# Music Maker stage 2: intros and outros (bumpers) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reusable intro and outro bumpers, chosen by default, per category or per clip, joined into the rendered short so the published file already contains them.

**Architecture:** A `bumper` store doc and one `pref` rules doc (`bumpers.py`, routes in `routes_bumpers.py`). `media.bumper_clip` renders one bumper segment to an mp4 at the clip's size and fps. `pipeline._export` renders the clip as today, takes the cover from it, then joins intro + clip + outro with `media.concat` (given the clip's fps). An intro in overlay mode is drawn over the clip's first seconds instead of being a segment. UI: an "Intros & outros" section on the Music page, and Intro / Outro pickers in the Editor's Audio section.

**Tech Stack:** FastAPI, SQLite JSON store, ffmpeg (LGPL build), vanilla JS, pytest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-08-music-maker-design.md` ("Stage 2 design").

## Global Constraints

- Bumper doc: `{ name, kind: "intro"|"outro", visual: asset (video/image) or colour card + text, d (s), sound: asset or song export }`. A song export is a sound asset, so `sound_asset_id` covers both.
- Outro on by default, intro off. An intro is capped at 1.5 s, with a note that intros cost Shorts retention. An intro can be an overlay on the first second(s) instead of a separate segment.
- Joined at render time; keeps the clip's aspect (size), fps and loudness pass.
- No new dependencies; LGPL ffmpeg only (no `drawtext` reliance: text is drawn with `subtitles=` like captions).
- CLAUDE.md "Must never" holds: temp `REELWRIGHT_DATA` in tests, token/Host/Origin guards untouched, no spend.
- Done: failing test first, `python scripts/verify.py --full`, `gfy edits`, `.exe` rebuilt, reelwright-reviewer.

## Decisions (rulings, also in the ledger)

- "Per account" cannot pick what goes into a render: a clip renders one file before it is posted, possibly to several accounts. Rules are **default (the creator's own, app-wide) → per category (project `video_type`) → per clip**. Cost if wrong: a creator with two channels sets the outro per clip.
- Outro max 5 s (intro max 1.5 s); both min 0.5 s. Defaults: intro 1.0 s, outro 2.5 s.
- The first outro made becomes the default outro when none is set (outro on by default). An intro never becomes a default on its own.
- A bumper or rule change applies to the next render (clip `rev` is not bumped). Per-clip picks change the edit, so they re-render as usual.
- A video visual with no sound picked keeps its own audio; otherwise silence.
- Long-form programmes get no bumpers in this stage.
- Cover frame is taken from the clip render before the join, then shifted by the intro length (an outro card never becomes the thumbnail).

## Review Focus

1. A bumper whose visual or sound asset was deleted from the library: the render must not fail (falls back to the colour card / silence).
2. A clip whose project has no audio track: the joined file must still have audio throughout (silence in the clip part).
3. A source at 60 fps or landscape aspect: the bumper takes the clip's size and fps; nothing letterboxes the clip itself.
4. Deleting a bumper still named by a clip edit or a rule: the clip renders without it; the Editor shows "Automatic".
5. Text on a colour card with quotes, braces or backslashes: it renders as typed (ASS escaping), never breaks the render.

---

### Task 1: Bumper docs, rules and resolution (`bumpers.py`)

**Files:** Create `reelwright/bumpers.py`; Test `tests/test_bumpers.py`.

**Interfaces — Produces:**
- `KINDS = ("intro", "outro")`, `LIMITS = {"intro": (0.5, 1.5, 1.0), "outro": (0.5, 5.0, 2.5)}` (min, max, default).
- `clean(body: dict, old: dict | None = None) -> dict` → `{name, kind, visual, d, sound_asset_id, mode}`; raises `HTTPException(400)` on bad input. `visual` is `{"asset_id"}` (asset kind image/video/gif) or `{"color": "#RRGGBB", "text": str ≤ 60}`; `mode` is `"segment"|"overlay"` (an outro is always `"segment"`). `kind` cannot change on PATCH.
- `rules() -> dict` → `{"intro": id|None, "outro": id|None, "by_type": {vt: {"intro": "default"|"none"|id, "outro": ...}}}` (pref doc `bumper_rules`, missing ids dropped).
- `clean_rules(body: dict) -> dict` (validates ids against bumpers of the right kind, `vt` against `ai.VIDEO_TYPES`).
- `resolve(clip: dict, proj: dict | None) -> dict` → `{"intro": bumper|None, "outro": bumper|None}`: clip edit `intro`/`outro` (`"auto"` default, `"none"`, or an id) → `by_type[video_type]` → default. A missing bumper resolves to None.

- [ ] Step 1: tests: `test_clean_caps_intro_at_1_5_and_outro_at_5`, `test_visual_must_be_a_library_picture_or_video_or_a_colour_card`, `test_outro_is_always_a_segment`, `test_resolve_clip_over_category_over_default_and_none_turns_it_off`, `test_resolve_drops_a_deleted_bumper`.
- [ ] Step 2: run, expect ImportError/FAIL.
- [ ] Step 3: implement.
- [ ] Step 4: run, expect PASS.

### Task 2: Routes and the clip edit keys

**Files:** Create `reelwright/routes_bumpers.py`; Modify `reelwright/server.py` (include router; `clean_edit` branch for `intro`/`outro`), `reelwright/media.py` (`DEFAULT_EDIT["intro"] = DEFAULT_EDIT["outro"] = "auto"`); Test `tests/test_bumpers.py`.

**Interfaces — Produces:** `GET/POST /api/bumpers`, `PATCH/DELETE /api/bumpers/{id}`, `GET/PUT /api/bumpers/rules`. POST of the first outro while `rules.outro` is None sets it as the default. Edit keys `intro`/`outro`: `"auto"`, `"none"` or an existing bumper id of that kind, else 400.

- [ ] Step 1: tests: `test_bumper_crud_and_first_outro_becomes_the_default`, `test_first_intro_is_not_a_default`, `test_rules_reject_a_bumper_of_the_wrong_kind`, `test_clip_edit_intro_outro_validate`.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS.

### Task 3: Render one bumper segment; concat keeps fps

**Files:** Modify `reelwright/media.py` (`bumper_clip`, `concat(..., fps=30)`); Test `tests/test_bumpers.py` (real ffmpeg).

**Interfaces — Produces:** `media.bumper_clip(b: dict, visual: Path | None, visual_kind: str | None, sound: Path | None, out: Path, size: (W, H), fps: float, loudnorm: bool, fonts: list) -> None`. Colour card: `color=` source + a one-line centred ASS file through `subtitles=` (text escaped by `build_ass`'s overlay path). Image: looped for `d`. Video/gif: first `d` s, last frame held if shorter. Sound: first `d` s with a 0.3 s fade-out, `LOUDNORM` when `loudnorm`; video's own audio when no sound; else silence. Output: H.264 yuv420p, AAC 48 kHz stereo, exactly `d` s.

- [ ] Step 1: tests: `test_colour_card_bumper_has_the_size_fps_length_and_audio` (1080x1920 @ 60 → probe 1080x1920, fps 60, duration ≈ d, has_audio), `test_picture_bumper_with_a_song_export_sound`, `test_card_text_with_ass_specials_renders`, `test_concat_keeps_the_given_fps`.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS.

### Task 4: Join at export; intro as overlay

**Files:** Modify `reelwright/pipeline.py` (`_export`, `_render_clip`), `reelwright/bumpers.py` (`overlays(b, length) -> list`, `segment_files(...)`); Test `tests/test_bumpers.py`.

**Interfaces — Consumes:** `bumpers.resolve`, `media.bumper_clip`, `media.concat(fps=)`.
- `_export`: after the clip render and its cover, if the resolved intro (mode segment) or outro exists: render each to `exports/.bumper_{clip_id}_{kind}.mp4`, `media.concat([intro?, clip, outro?], exports/{id}.mp4, size, prog, fps=probe(clip)["fps"])`, delete the temp files, `cover_t += intro d`. Then QA on the joined file as today.
- `_render_clip`: an intro in overlay mode adds its overlays (picture/video: centred, `w` 0.6, `anim` "fade", top layer; colour card: its text centred; sound: a sound overlay at 0) for `min(d, clip length)`.

- [ ] Step 1: tests: `test_export_joins_intro_clip_outro_and_keeps_fps` (real render of a 3 s synthetic source: duration ≈ intro + 3 + outro, fps = source fps, `export.cover_t ≥ intro d`), `test_export_without_bumpers_is_unchanged`, `test_overlay_intro_adds_no_length`, `test_deleted_visual_falls_back_to_the_card`.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS.

### Task 5: Preview route

**Files:** Modify `reelwright/routes_bumpers.py`; Test `tests/test_bumpers.py`.

**Interfaces — Produces:** `GET /api/bumpers/{id}/preview` → `video/mp4` at 540x960, 30 fps, cached at `DATA/cache/bumpers/{id}-{hash}.mp4` where hash covers the doc and its assets' checksums; older previews of that id are removed.

- [ ] Step 1: test `test_preview_renders_once_and_is_cached`. Step 2: FAIL. Step 3: implement. Step 4: PASS.

### Task 6: UI

**Files:** Modify `reelwright/static/musicui.js` (list page section), `reelwright/static/app.js` (Editor Audio section pickers), `reelwright/static/styles.css`; Test `tests/test_music_page.py`.

- Music page: "Intros & outros" below "Your songs": each bumper as a card (name, kind, length, Edit, Delete); "New intro" / "New outro" open a modal: name, look (library picture/video select, or colour + text), length (slider within its limits; an intro shows "Intros cost Shorts viewers: keep it short, or show it over the first second"), sound (none / library sound select, own music first), intro only: "Show as" segment / over the clip's start. A Preview button plays `/api/bumpers/{id}/preview`. Defaults: Default intro / Default outro selects, and per category rows (`ai.VIDEO_TYPES` from `/api/bumpers/rules` response `types`).
- Editor Audio section: Intro and Outro selects: "Automatic (…name or none)", "None", each bumper of that kind; a note "Added when the clip renders."
- [ ] Step 1: tests: `test_make_an_outro_and_it_becomes_the_default`, `test_editor_picks_none_for_the_outro_and_it_is_saved`.
- [ ] Step 2: FAIL. Step 3: implement. Step 4: PASS.

### Task 7: Verify, graph, build, review

- [ ] `python scripts/verify.py --full` → VERIFY PASSED; `gfy edits` read; `python scripts/update_exe.py`; reelwright-reviewer on the stage 2 diff; fixes RED→GREEN; report.
