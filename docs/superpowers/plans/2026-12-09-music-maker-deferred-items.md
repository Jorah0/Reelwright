# Music Maker — deferred items Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Fix every item the stage 1–3 ledgers deferred, plus the parked credit ruling (a deleted stem drops its credit).

**Architecture:** Each fix goes in the shared function every caller goes through. Server fixes come first, then UI.

**Tech Stack:** FastAPI + SQLite JSON store, vanilla JS, Web Audio, ffmpeg (LGPL), pytest + Playwright.

**Spec:** the stage 1–3 plans in this folder; their ledgers' `minor (deferred)` lines are the requirements.

## Global Constraints

- CLAUDE.md "Must never" applies:
  - temporary `REELWRIGHT_DATA` only;
  - no guard weakened;
  - no keys or tokens printed;
  - LGPL ffmpeg only;
  - editor-tool edits, never heredocs;
  - no commits.
- Done means:
  - a failing test first;
  - `python scripts/verify.py --full` passes;
  - `gfy edits` read;
  - `python scripts/update_exe.py` run;
  - the reelwright-reviewer has reviewed it;
  - an evidence report.

## Review Focus

- An older clip whose `music_meta` has no credits snapshot: credits still come from the live asset.
- A concat whose stream copy fails: it falls back to the re-encode, and the join still succeeds.
- A bumper card with `\`, `{`, `}` and `\N` in its text: the card shows the text literally.
- Speed ≠ 1 combined with a cut: the intro overlay's length in the output equals the bumper's length.
- Two quick song saves: the last one wins and `exports` survives.

## Tasks (each: RED test → fix → GREEN)

### A. Server

| # | Item | Test (file::name) |
|---|------|-------------------|
| f | `clean_song` drops duplicate (s,p) notes in a pattern | test_music.py::test_duplicate_notes_are_dropped |
| s | stretch refuses ratio 1; a duplicate stretch result keeps the existing asset's fields | test_music.py::test_stretch_refuses_the_same_tempo, ::test_stretch_twice_reuses_the_copy |
| t | licence warnings count a stem and its stretched copy once | test_music.py::test_nc_warning_counts_a_stretched_copy_once |
| u1 | NC warning reaches a clip through a song export's derived_from | test_music.py::test_nc_sample_warns_through_a_song_export |
| P | credits snapshot in `music_meta` at pick time; `assets.used` falls back to it when the asset is gone | test_music.py::test_deleted_stem_keeps_its_credit |
| c1 | `patch_song` merges under the store lock (`store.update(fn=)`), so `exports` from a parallel export survives | test_music.py::test_patch_song_keeps_exports_written_meanwhile |
| e | `_music_in` probes the length outside the store lock | test_music.py::test_music_length_probed_outside_the_lock |
| h | export refuses when only unarranged patterns have notes | test_music.py::test_export_needs_arranged_notes |
| m | name-only PATCH of a bumper whose visual file was deleted succeeds | test_bumpers.py::test_rename_bumper_whose_visual_was_deleted |
| n1 | bumper preview renders to a temp file and then `os.replace` | test_bumpers.py::test_preview_writes_atomically |
| k | the joined clip's QA uses the clip's own has_audio | test_bumpers.py::test_silent_clip_with_bumper_is_not_flagged_no_hook |
| l | overlay intro length is measured in output seconds (speed, cuts) | test_bumpers.py::test_overlay_intro_length_in_output_time |
| o | a montage's credits include its parts' media | test_music.py / test_pipeline::test_montage_credits_include_parts |
| i | concat uses stream copy when the streams match, and falls back otherwise | test_bumpers.py::test_concat_stream_copies_matching_parts |
| j | card text is escaped literally (`\`, `{}`) | test_bumpers.py::test_card_text_keeps_braces_and_backslashes |

### B. UI (Playwright: tests/test_music_page.py, tests/test_editor*.py)

| # | Item | Test |
|---|------|------|
| a | snippet slider arrows don't seek the video | test_music_page::test_snippet_arrows_do_not_seek |
| b | pointercancel ends a snippet drag | (same file) test_snippet_drag_ends_on_pointercancel |
| g | musicInfo refreshes after a new pick | test_music_page::test_music_info_follows_a_new_pick |
| d | Space on a focused button doesn't toggle playback; an arrangement lane is keyboard-placeable | test_space_on_a_button_does_not_play, test_place_block_from_the_keyboard |
| c2 | saves are serialised (one in flight) | test_saves_are_serialised |
| h2 | page export check looks at arranged patterns only | covered by h + test_export_button_needs_arranged_notes |
| p | stale stretch reply is not attached | test_stale_stretch_reply_is_dropped |
| q | deleted stretched copy re-offers the stretch | test_deleted_stretch_copy_reoffers_stretch |
| r | sampleModal stops after close (dead) | review only (no observable without races); ruling |
| n2 | preview modal has loading / error states and an aria-label | test_bumper_preview_shows_loading_and_error |
| u2 | page re-offers stretch after a tempo change | test_tempo_change_reoffers_stretch |
