# 0005: Reset derived edit keys when their source changes
Status: proposed
Date: 2026-12-08
Area: server.clean_edit (clip edit validation), Music tab

Observed failure: a clip's `music_in` (where its library music starts) and `music_meta` (the library link and sections)
outlived the music they described. Uploading other music, applying a preset or pressing Remove kept the old start, so
the new track played from a point picked for a different song, or from past its end. The whole-branch review of the
Music Maker found it. The first fix, `clean_edit` emitting `music_in: 0.0`, then broke a preset test: a preset's own
cleaned body was fed back in and probed a fake mp3 (`RuntimeError: ffprobe failed`).
Root cause: `music_in` and `music_meta` are derived from `music`, but only the library-pick route wrote them. Every
other path that changed `music` went through `clean_edit` without touching them. `_music_in` also probed the file even
for a zero start, and let an unreadable file raise.
Evidence: `tests/test_music.py::test_changing_the_music_resets_its_start_and_library_link`,
`tests/test_music.py::test_music_start_on_an_unreadable_file_is_zero_not_an_error` and
`tests/test_presets.py::test_cross_project_remap_drops_foreign_angles_and_missing_assets_and_copies_music` each failed
first, then passed. `python scripts/verify.py --full` passed (980 tests, phone e2e 16/16).
Correction: `clean_edit` sets `music_in` 0 and `music_meta` None whenever `music` changes, unless the same PATCH sends
them. `_music_in` returns 0 without probing for a zero start and treats an unreadable file as length 0.
Lesson: a key derived from another key is reset in the shared cleaner, the function every caller goes through, when its
source changes. Not in the one route that sets it. The cleaner's output must also be valid input to the cleaner.
Promoted to: test (`test_music`, `test_presets`)
Approved by:
