# 0007: Pointer math must be in CSS pixels: the app runs under CSS zoom
Status: proposed
Date: 2026-12-09
Area: static/musicui.js lane clicks (Music Maker stage 3), any click mapped to a position

Observed failure: in the Music page's arrangement, clicking a lane put the block a bar early. This is pre-existing, from
stage 1. Clicking the new automation lane put a point on the wrong beat and at the wrong value. The UI scale zooms the
main view (0.9 in the tests). `e.clientX - getBoundingClientRect().left` is in screen pixels, but the bar width `BW`
comes from `clientWidth` in CSS pixels. Clicks drifted further off the further right they were.

Root cause: app.js already has `localXY(ev, el)`, which corrects for the zoom, and the Editor's timeline uses it.
musicui.js computed the position by hand. No test clicked at a known spot. (Math that divides by `rect.width` stays
correct: both sides are in screen pixels.)

Evidence:
- `tests/test_music_page.py::test_lane_click_places_the_block_on_the_bar_under_the_pointer` (RED 4 != 5, then GREEN)
- `test_automation_point_added_moved_and_saved` (RED "bar 3 beat 1", then GREEN)

`python scripts/verify.py --full` passed.

Correction: both lane clicks use `localXY(e, b)`.

Lesson: a pointer position becomes a value (time, bar, step, level) through `localXY`, never through
`clientX - rect.left`. A test for such a click clicks at a computed position and checks the stored value, so the
zoomed test page catches the drift.

Promoted to: test (`test_music_page`)
Approved by:
