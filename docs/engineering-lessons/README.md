# Engineering lessons

Reviewed lessons from real mistakes in Reelwright: the "verified learning" layer of the engineering loop. A lesson is
here only when the failure was reproduced, fixed, and protected by a test, a hook or a rule. One-off details stay in the
commit; nothing here comes from a guess.

## The rule: evidence before permanence

1. **Capture** what failed and how it was detected (test name, command output).
2. **Find the root cause**, not the first guess.
3. **Fix the code and add the regression test first.** Never change instructions to make up for a software defect.
4. **Ask if it generalises.** A lesson must be accurate, reusable, non-sensitive and not in conflict with another rule.
5. **Promote it to the narrowest layer that enforces it**: test or verify step > hook / permission > CLAUDE.md or
   `.claude/rules/` > skill > agent definition > this file alone.
6. **Review**: a lesson is `proposed` until a person accepts it (status `adopted`). An AI may draft one; it never
   adopts one.
7. **Prune**: when the code changes so a lesson no longer holds, mark it `retired` (keep the file: the history matters).

Never put keys, passwords, tokens, personal data or real recordings in a lesson.

## Template

Copy to `NNNN-short-title.md`:

```markdown
# NNNN: <short title>
Status: proposed | adopted | retired
Date: YYYY-MM-DD
Area: <module / workflow>

Observed failure: what happened and how it was detected.
Root cause: the verified cause.
Evidence: reproduction, test names, command output.
Correction: the code fix and the regression test.
Lesson: the smallest accurate general rule.
Promoted to: test | hook | rule | skill | agent | ADR | none (and where)
Approved by: <name, when adopted>
```

## Index

| # | Lesson | Promoted to | Status |
|---|---|---|---|
| [0001](0001-test-on-the-ffmpeg-you-ship.md) | Code and tests that name GPL-only ffmpeg features pass on the dev PC and break on the LGPL build the app ships | test (`test_engineering_loop`, `test_remote_mobile`) | proposed |
| [0002](0002-cancel-must-restore-what-queueing-changed.md) | A state change made when a job is queued must be undone when it is canceled | test (`test_timeline`) | proposed |
| [0003](0003-validate-pasted-text-where-it-is-saved.md) | Pasted settings (URLs, keys) are checked when saved, not left to fail deep inside a library | test (`test_providers`) | proposed |
| [0004](0004-scripted-edits-on-crlf-files.md) | Heredocs mangle backslashes and CRLF files defeat naive replaces: edit with the editor tool or an asserting script | rule (CLAUDE.md) | proposed |
| [0005](0005-reset-derived-edit-keys-when-their-source-changes.md) | A key derived from another (music start from music) is reset in the shared cleaner when its source changes, and the cleaner's output is valid input | test (`test_music`, `test_presets`) | proposed |
| [0006](0006-posted-file-time-is-not-clip-time.md) | Once intros/outros are joined, the posted file isn't the clip: the export records where the clip sits and what was added, and QA, retention, montage and credits read that | test (`test_bumpers`) | proposed |
| [0007](0007-pointer-math-in-css-pixels.md) | The app runs under CSS zoom: a click becomes a bar, step or value through `localXY`, never `clientX - rect.left` | test (`test_music_page`) | proposed |
| [0008](0008-read-modify-write-inside-store-update.md) | A route that reads a doc, cleans it and writes it back does both inside `store.update(fn=…)`, keeping fields other writers own | test (`test_music`) | proposed |
