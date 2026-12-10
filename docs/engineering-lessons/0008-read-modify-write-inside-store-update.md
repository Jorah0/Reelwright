# 0008: A read-modify-write of a stored doc happens inside `store.update(fn=…)`
Status: proposed
Date: 2026-12-09
Area: routes_music.patch_song (Music Maker), any route that reads a doc, cleans it and writes it back

Observed failure: saving a song could undo an export that had just been filed against it. `patch_song` read the song,
ran `music.clean_song(body, old)` and then wrote the whole cleaned doc with `store.put`. An export that finished in
between appended its id to `song.exports`. That id was then overwritten by the copy read before the export finished.
After that, the song no longer listed the export, and deleting the song could leave the export orphaned.

Root cause: the read and the write were two separate store calls, with slow work (validation) between them. The
store's RLock only protects one call. `store.update(kind, id, fn=…)` runs `fn` on the current doc while holding that
lock, and other routes (exports, assets) already use it.

Evidence:
- `tests/test_music.py::test_patch_song_keeps_exports_written_meanwhile` (RED: `exports == []`, then GREEN). The test
  holds `clean_song` while another thread files an export.

`python scripts/verify.py --full` passed.

Correction: `patch_song` cleans and replaces the doc inside `store.update("song", sid, fn=apply)`. It returns 404 when
the song is gone.

Lesson: a route that writes back a whole doc it read earlier does both inside `store.update(fn=…)`, and keeps the
fields other writers own (here `exports`) from the stored doc rather than from the request. Slow work that needs no
lock, such as probing a file, runs before the update, as `patch_clip` warms `_music_in`'s cache.

Promoted to: test (`test_music`)
Approved by:
