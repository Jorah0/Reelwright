# 0002: Cancel must restore what queueing changed
Status: proposed
Date: 2026-12-06
Area: pipeline.request_export / server.cancel_job

Observed failure: once a render marked its clip "rendering" at the moment it was queued (so Studio polls from the
start), canceling that queued job left the clip saying "Rendering…" forever and hid its previous render. Found by the
fresh-context code reviewer, not by a test.
Root cause: `request_export` changed the clip when queuing, but `cancel_job` only changed the job; nothing put the
clip's previous export back.
Evidence: `test_canceling_a_queued_render_gives_the_clip_its_last_render_back` failed before the fix.
Correction: the job carries `prev_export`; `cancel_job` restores it while the clip still says "rendering". Test above.
Lesson: any state a queued job writes outside itself must be restored by every way the job can end without running
(cancel, restart, failure); write the cancel test together with the queue-time change.
Promoted to: test (`tests/test_timeline.py`), eval task `bugfix-cancel-queued-render`
Approved by:
