"""/api/music/*: the Music tab's songs (music.py), AI help, export to the media library, and a clip's music from the
library. Behind the same token / Host / Origin guards as every /api/* route (server.py)."""
import re
import shutil
import time
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile

from . import assets, music, store

router = APIRouter(prefix="/api/music")


def _song(sid: str) -> dict:
    s = store.get("song", sid)
    if not s:
        raise HTTPException(404, "That song no longer exists.")
    return s


@router.get("/songs")
def list_songs():
    songs = sorted(store.find("song"), key=lambda s: -(s.get("updated") or s.get("created") or 0))
    return [{k: s.get(k) for k in ("id", "name", "bpm", "bars", "updated")} for s in songs]


@router.get("/templates")
def templates():
    return music.template_list()


@router.post("/songs")
def create_song(body: dict | None = None):
    body = body or {}
    return store.put("song", music.new_song(str(body.get("name") or ""), body.get("template")))


@router.get("/songs/{sid}")
def get_song(sid: str):
    return _song(sid)


@router.patch("/songs/{sid}")
def patch_song(sid: str, body: dict):
    body = {k: v for k, v in (body or {}).items() if k not in ("id", "created", "exports")}  # server-owned

    def apply(s):  # under the store lock: an export filing its id meanwhile isn't overwritten
        new = {**music.clean_song(body, s), "updated": time.time()}
        s.clear()
        s.update(new)
    song = store.update("song", sid, fn=apply)
    if not song:
        raise HTTPException(404, "That song no longer exists.")
    return song


@router.delete("/songs/{sid}")
def delete_song(sid: str):
    _song(sid)
    store.delete("song", sid)  # its exports stay in the library: they're the creator's music now
    return {"ok": True}


@router.post("/songs/{sid}/assist")
def assist(sid: str, body: dict):
    """The AI's proposal for the song, validated but not saved: the page applies it with a PATCH (one undo step)."""
    from . import ai

    song = _song(sid)
    scope = body.get("scope") if isinstance(body.get("scope"), dict) else {}
    try:
        r = ai.music_assist(str(body.get("instruction") or "")[:2000], song, scope)
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    return {"proposal": music.clean_song(r["song"], song), "explanation": r["explanation"]}


@router.post("/stretch")
def stretch(body: dict):
    """A copy of a library sound at another tempo with its pitch kept (ffmpeg atempo), filed next to it in the library:
    a sample track plays it at rate 1 when the song is at that tempo. Same source and licence as the original."""
    from . import media

    a = store.get("asset", str(body.get("asset_id") or ""))
    if not a or a.get("kind") != "sound" or not assets.path(a).is_file():
        raise HTTPException(404, "That sound isn't in the media library any more.")
    try:
        frm, to = float(body.get("from_bpm")), float(body.get("to_bpm"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Give the sound's tempo and the song's tempo.")
    if not (40 <= frm <= 240 and 40 <= to <= 240):  # NaN fails this too
        raise HTTPException(400, "Tempos are 40 to 240 BPM.")
    ratio = to / frm
    if abs(ratio - 1) < 1e-6:  # the same tempo; a 0.1 BPM step is still a stretch (the page offers it)
        raise HTTPException(400, "The sound is already at the song's tempo.")
    if not 0.5 <= ratio <= 2:
        raise HTTPException(400, "That's more than twice as fast or slow: pick a closer tempo, or let it change pitch.")
    tmp = assets.ASSETS / f".stretch-{store.new_id()}.wav"
    name = f"{a['name']} ({to:g} BPM)"[:80]
    try:
        media._run([media.FFMPEG, "-y", "-v", "error", "-i", str(assets.path(a)), "-af", f"atempo={ratio:.6f}",
                    "-ar", "48000", "-ac", "2", str(tmp)])
        out = assets.add(tmp, f"{name}.wav", name, list(dict.fromkeys([*(a.get("tags") or []), "stretched"]))[:20])
    except (RuntimeError, ValueError) as e:
        raise HTTPException(400, f"Couldn't change that sound's tempo: {str(e)[:200]}")
    finally:
        tmp.unlink(missing_ok=True)
    if out.get("duplicate"):  # made before (or the same file is already in the library): use it as it is
        return {k: v for k, v in out.items() if k != "duplicate"}
    return store.update("asset", out["id"], {"source": a.get("source"), "derived_from": [a["id"]], "music": {"bpm": to}})


MAX_EXPORT_S = 240  # the 50 MB sound cap holds ~4.3 min of 48 kHz stereo 16-bit WAV


@router.post("/songs/{sid}/export")
def export_song(sid: str, file: UploadFile = File(...)):
    """The page's rendered WAV of the song, filed in the media library as the creator's own music (with its BPM and
    sections in seconds, for "fit to clip"). It replaces the song's previous export; clips keep their own copies."""
    song = _song(sid)
    pats = {(t["id"], k): p for t in song["tracks"] for k, p in t["patterns"].items()}
    if not any(pats[a["track"], a["pattern"]]["notes"] for a in song["arrangement"]):  # notes the song actually plays
        raise HTTPException(400, "This song has no notes arranged yet — add some before exporting.")
    if music.song_seconds(song) > MAX_EXPORT_S:
        raise HTTPException(400, "Songs can be exported up to 4 minutes long — shorten the arrangement.")
    if Path(file.filename or "").suffix.lower() != ".wav":
        raise HTTPException(400, "The export must be a WAV file.")
    tmp = assets.ASSETS / f".upload-{store.new_id()}.wav"
    try:
        size = 0
        with open(tmp, "wb") as f:
            while chunk := file.file.read(1 << 20):
                size += len(chunk)
                if size > assets.CAPS["sound"]:
                    raise HTTPException(413, "That export is over 50 MB.")
                f.write(chunk)
        a = assets.add(tmp, f"{song['name']}.wav", song["name"], ["music", "reelwright"],
                       source={"provider": "reelwright-music", "licence": "own"})
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        tmp.unlink(missing_ok=True)
    samples = [x for t in song["tracks"] if t["kind"] == "sample"
               for x in (t.get("asset_id"), (t.get("stretch") or {}).get("asset_id")) if x and store.get("asset", x)]
    a = store.update("asset", a["id"], {"source": {**(a.get("source") or {}), "licence": "own"},  # imports can't claim it
                                        "music": {"song_id": sid, "bpm": song["bpm"], "sections": music.section_times(song)},
                                        "derived_from": list(dict.fromkeys(samples))})  # their licences follow (assets.used)
    in_use = ({o.get("asset_id") for _, ovs in store.fields("clip", "edit.overlays") for o in ovs or []} | set(assets.kit_names())
              | {(m or {}).get("asset_id") for _, m in store.fields("clip", "edit.music_meta")}  # its credits follow it
              | {b for _, b in store.fields("bumper", "sound_asset_id")})
    for old in song.get("exports") or []:
        if old != a["id"] and old not in in_use:  # a clip's overlay or music, a bumper or a kit still using it keeps it
            assets.remove(old)
    store.update("song", sid, {"exports": [a["id"]]})
    return a


# ---------- a clip's music from the library (clips router: /api/clips/{cid}/music/*) ----------

clips = APIRouter(prefix="/api/clips")


@clips.post("/{cid}/music/library")
def clip_music_from_library(cid: str, body: dict):
    """Use a library sound (a Music tab export, the producer's upload…) as the clip's music: the file is copied into
    the project (the render only takes music from there) and the track's BPM and sections go with it."""
    from . import pipeline, server

    clip = server._editable(cid)
    a = store.get("asset", str(body.get("asset_id") or ""))
    if not a or a.get("kind") != "sound" or not assets.path(a).is_file():
        raise HTTPException(404, "That track isn't in the media library any more.")
    folder = pipeline.pdir(clip["project_id"]) / "music"
    folder.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^\w.-]+", "_", a["name"])[:50].strip("._") or "track"
    rel = f"music/{name}-{a['id'][:6]}{assets.path(a).suffix.lower()}"
    if not (folder.parent / rel).is_file():
        shutil.copyfile(assets.path(a), folder.parent / rel)
    m = a.get("music") or {}
    meta = {"asset_id": a["id"], "bpm": m.get("bpm") or 0, "sections": m.get("sections") or [],
            "credits": assets.credits_of({"edit": {"music_meta": {"asset_id": a["id"]}}})}  # a stem deleted later stays credited
    return server.patch_clip(cid, {"edit": {"music": rel, "music_in": 0, "music_meta": meta}})


@clips.post("/{cid}/music/fit")
def fit_clip_music(cid: str, body: dict | None = None):
    """Start the clip's music so its drop (or the section asked for, or its loudest part) lands on the clip's peak."""
    from . import media, pipeline, server

    clip = server._editable(cid)
    e = clip.get("edit") or {}
    f = pipeline.pdir(clip["project_id"]) / e["music"] if e.get("music") else None
    if not f or not f.is_file():
        raise HTTPException(400, "Pick the clip's music first.")
    meta = e.get("music_meta") or {}
    section = str((body or {}).get("section") or "") or None
    named_or_drop = any(section and s["name"].lower() == section.lower() or "drop" in s["name"].lower()
                        for s in meta.get("sections") or [])
    peaks = [] if named_or_drop else media.audio_signals(f)[0]  # the waveform only when loudness decides
    offset = music.fit_offset(meta, peaks, music.clip_length(clip), music.clip_peak(clip), section)
    return server.patch_clip(cid, {"edit": {"music_in": offset}})


@router.post("/songs/{sid}/duplicate")
def duplicate_song(sid: str):
    old = _song(sid)
    copy = {k: v for k, v in old.items() if k not in ("id", "created", "exports")}
    return store.put("song", {**music.clean_song({**copy, "name": f"{old['name']} (copy)"[:80]}), "updated": time.time()})
