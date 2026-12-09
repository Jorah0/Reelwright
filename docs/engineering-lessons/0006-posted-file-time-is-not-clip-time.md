# 0006: Posted-file time is not clip time once something is joined around the clip
Status: proposed
Date: 2026-12-09
Area: pipeline._export / _join_bumpers, qa.lint, metrics.retention, assets.used (Music Maker stage 2: intros and outros)

Observed failure: joining an intro and outro into the rendered short broke four readers of the posted file. Each
assumed the file *is* the clip. The whole-branch review of stage 2 found them:
- pre-publish QA flagged the cards as black, frozen or silent;
- a montage would have repeated each part's outro;
- retention curves would have read viewers leaving during the outro as "end the clip earlier", and fed that into
  learned trims;
- credits and licence checks never saw the bumpers' media, because `assets.used` read only `edit.overlays`.
The review also found that a single unreadable outro file would fail every export, and the outro is on by default.

Root cause: the export had no record of where the clip sits inside the file, nor of what media the render added.
Every consumer re-derived "the clip" from the whole file or from the edit.

Evidence:
- `tests/test_bumpers.py::test_qa_checks_the_clip_not_its_cards`
- `test_montage_uses_each_parts_body_without_its_bumpers`
- `test_retention_reads_the_clip_not_its_cards`
- `test_bumper_media_is_credited_and_licence_checked`
- `test_a_bumper_that_cannot_render_is_skipped_not_fatal`

Each failed first, then passed. `python scripts/verify.py --full` passed: 1008 tests, phone e2e 16/16.

Correction: the export records `body` ([a, b], where the clip sits) and `bumper_assets` (library ids the bumpers put in
the file). QA, montage spans and retention read the body; credits and licence checks read `bumper_assets`. A bumper
that fails to render is left out with a `bumper_skipped` QA warning.

Lesson: when the render adds anything the edit doesn't describe, record on the export what was added and where the
clip sits. Then grep every reader of the export file and of `edit` (QA, metrics, credits, montage) and make each one
use that record. Something added on by default must never be able to fail the thing it is added to.

Promoted to: test (`test_bumpers`)
Approved by:
