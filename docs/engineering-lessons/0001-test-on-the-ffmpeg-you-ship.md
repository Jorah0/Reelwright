# 0001: Test on the ffmpeg you ship
Status: proposed
Date: 2026-12-06
Area: media / demo / tests (ffmpeg builds)

Observed failure: with the LGPL ffmpeg that every build now bundles first on PATH, the suite had 28 failures and 4
errors (it passes on the dev PC's GPL gyan.dev build). Demo mode could not make its sample videos
(`test_demo_seed_builds_a_sandbox_library`: "Unknown encoder 'libx264'").
Root cause: `demo._ffmpeg` hard-coded `-c:v libx264` (GPL-only) instead of the app's encoder chain; test fixtures
encoded with libx264 too, and graph tests expected the GPL-only `boxblur` / `eq` names that LGPL builds replace with
`gblur` / `lutyuv`. One QA test relied on the default codec, which on LGPL is mpeg4 (it never reads as frozen).
Evidence: full run with `build/ffmpeg-lgpl/<pin>` first on PATH, before and after; all of `test_render_qa.py` and the
demo tests pass on both builds after the fix.
Correction: `demo._ffmpeg` uses `media.encoders()`; `tests/conftest.py` `H264` (libx264 or OpenH264); graph tests
build the expected text with `media._blur` / `media._eq`. Regression tests:
`test_demo_videos_use_an_encoder_this_ffmpeg_has`, `test_gpl_only_ffmpeg_names_stay_in_media`.
Lesson: GPL-only encoders and filters are named only in `media.ENCODERS`, `media._blur` and `media._eq`; everything
else (app code and test fixtures) goes through them, and a change to rendering is checked once on the LGPL build.
Promoted to: test (`tests/test_engineering_loop.py::test_gpl_only_ffmpeg_names_stay_in_media`,
`tests/test_remote_mobile.py::test_demo_videos_use_an_encoder_this_ffmpeg_has`)
Approved by:
