"""Music Maker (music.py, routes_music.py): the song document and its validation, offline genre starters, AI assist
proposals (the AI call faked), export into the media library, and a clip's music from the library ("fit to clip")."""
import os
import tempfile

os.environ["REELWRIGHT_DATA"] = os.environ.get("REELWRIGHT_DATA") or tempfile.mkdtemp()

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from reelwright import music, server  # noqa: E402


@pytest.fixture
def api():
    return TestClient(server.app, base_url=f"http://127.0.0.1:{server.PORT}")


def _song(**over):
    s = {"name": "T", "bpm": 120, "key": "A", "scale": "minor", "bars": 4, "sections": [{"name": "Intro", "bar": 0, "bars": 2}],
         "tracks": [{"id": "d", "name": "Drums", "kind": "drums", "instrument": "trap", "vol": 1, "pan": 0,
                     "patterns": {"p1": {"steps": 16, "notes": [{"s": 0, "p": 0, "l": 1, "v": 1}]}}}],
         "arrangement": [{"track": "d", "pattern": "p1", "bar": 0, "bars": 1}]}
    s.update(over)
    return s


# ---------- Task 1: the song document ----------

def test_clean_song_clamps_and_drops():
    notes = [{"s": 99, "p": 3, "l": 1, "v": 1},  # past a 16-step pattern: dropped
             {"s": 2, "p": 300, "l": 0, "v": 5}]  # valid step: pitch, length and velocity clamped
    s = music.clean_song(_song(bpm=999, tracks=[{"id": "k", "name": "Keys", "kind": "synth", "instrument": "nope",
                                                   "patterns": {"a": {"steps": 16, "notes": notes}}}],
                               arrangement=[{"track": "k", "pattern": "a", "bar": 0, "bars": 1},
                                            {"track": "ghost", "pattern": "a", "bar": 0, "bars": 1}]))
    assert s["bpm"] == 240
    t = s["tracks"][0]
    assert t["instrument"] == music.SYNTHS[0]
    assert t["patterns"]["a"]["notes"] == [{"s": 2, "p": 127, "l": 1, "v": 1.0}]
    assert s["arrangement"] == [{"track": "k", "pattern": "a", "bar": 0, "bars": 1}]
    many = music.clean_song(_song(tracks=[{"id": "k", "kind": "synth", "patterns": {"p": {"steps": 64, "notes": [
        {"s": i % 64, "p": i // 64 % 128, "l": 1, "v": 1} for i in range(6000)]}}}]))  # all different notes
    assert len(many["tracks"][0]["patterns"]["p"]["notes"]) == music.MAX_NOTES == 1024


def test_drum_lanes_are_clamped_to_the_kit():
    s = music.clean_song(_song(tracks=[{"id": "d", "kind": "drums", "patterns": {"p": {"steps": 16, "notes": [
        {"s": 0, "p": 40, "l": 1, "v": 1}]}}}]))
    assert s["tracks"][0]["patterns"]["p"]["notes"][0]["p"] == len(music.DRUM_LANES) - 1


def test_song_crud_round_trip(api):
    made = api.post("/api/music/songs", json={"name": "Hype bed"}).json()
    assert api.get(f"/api/music/songs/{made['id']}").json() == made
    full = api.patch(f"/api/music/songs/{made['id']}", json=_song(name="Hype bed")).json()
    assert full["tracks"][0]["id"] == "d"
    p = api.patch(f"/api/music/songs/{made['id']}", json={"bpm": 90}).json()
    assert p["bpm"] == 90 and p["tracks"] == full["tracks"]
    dup = api.post(f"/api/music/songs/{made['id']}/duplicate").json()
    assert dup["id"] != made["id"] and dup["name"] == "Hype bed (copy)" and dup["tracks"] == full["tracks"]
    assert any(x["id"] == made["id"] for x in api.get("/api/music/songs").json())
    assert api.delete(f"/api/music/songs/{made['id']}").status_code == 200
    assert api.get(f"/api/music/songs/{made['id']}").status_code == 404


def test_song_name_is_text(api):
    s = api.post("/api/music/songs", json={"name": "<b>x</b>" + "y" * 200}).json()
    assert s["name"].startswith("<b>x</b>") and len(s["name"]) == 80


@pytest.mark.parametrize("tid", ["trap", "lofi", "house", "drill", "pop", "cinematic", "phonk"])
def test_templates_are_valid_songs(tid):
    t = music.TEMPLATES[tid]
    clean = music.clean_song(t)
    assert clean == music.clean_song(clean)
    for k in ("bpm", "key", "scale", "bars"):  # nothing in a template needed clamping
        assert clean[k] == t[k], k
    assert len(clean["arrangement"]) == len(t["arrangement"])
    assert sum(1 for tr in clean["tracks"] if any(p["notes"] for p in tr["patterns"].values())) >= 2
    assert len(clean["sections"]) >= 2 and music.song_seconds(clean) > 0


def test_new_song_from_template(api):
    s = api.post("/api/music/songs", json={"template": "trap"}).json()
    assert 130 <= s["bpm"] <= 160 and any(t["kind"] == "drums" for t in s["tracks"])
    listed = {t["id"]: t for t in api.get("/api/music/templates").json()}
    assert set(listed) == set(music.TEMPLATES) and listed["trap"]["bpm"] == s["bpm"] and listed["trap"]["description"]


# ---------- Task 3: AI assist (the Claude call faked) ----------

def _fake_ai(monkeypatch, seen=None):
    from reelwright import ai

    reply = ai.MusicPatch(explanation="Darker and faster.", bpm=150, tracks=[ai.MusicTrack(
        id="d", name="Drums", kind="drums", instrument="trap", patterns=[
            ai.MusicPattern(id="p1", steps=16, notes=[ai.MusicNote(s=4, p=1, l=1, v=0.9), ai.MusicNote(s=3, p=300, l=1, v=1)]),
            ai.MusicPattern(id="p2", steps=16, notes=[ai.MusicNote(s=8, p=2, l=1, v=0.9)])])])

    def fake(system, user, schema, **kw):
        if seen is not None:
            seen.update(system=system, user=user, schema=schema)
        return reply
    monkeypatch.setattr(ai, "_ask", fake)


def _two_pattern_song(api):
    s = api.post("/api/music/songs", json={"name": "AI"}).json()
    body = _song(tracks=[{"id": "d", "kind": "drums", "instrument": "trap", "patterns": {
        "p1": {"steps": 16, "notes": [{"s": 0, "p": 0, "l": 1, "v": 1}]}, "p2": {"steps": 16, "notes": [{"s": 0, "p": 3, "l": 1, "v": 1}]}}}])
    return api.patch(f"/api/music/songs/{s['id']}", json=body).json()


def test_assist_returns_clean_proposal_and_does_not_save(api, monkeypatch):
    _fake_ai(monkeypatch)
    s = _two_pattern_song(api)
    r = api.post(f"/api/music/songs/{s['id']}/assist", json={"instruction": "darker", "scope": {"kind": "song"}}).json()
    assert r["explanation"] == "Darker and faster." and r["proposal"]["bpm"] == 150
    p1 = r["proposal"]["tracks"][0]["patterns"]["p1"]["notes"]
    assert {"s": 3, "p": len(music.DRUM_LANES) - 1, "l": 1, "v": 1.0} in p1  # the junk pitch clamped to the last lane
    assert r["proposal"]["id"] == s["id"]
    assert api.get(f"/api/music/songs/{s['id']}").json() == s  # a proposal, not saved


def test_assist_pattern_scope_only_touches_that_pattern(api, monkeypatch):
    _fake_ai(monkeypatch)
    s = _two_pattern_song(api)
    r = api.post(f"/api/music/songs/{s['id']}/assist",
                 json={"instruction": "busier", "scope": {"kind": "pattern", "track": "d", "pattern": "p1"}}).json()["proposal"]
    assert r["bpm"] == s["bpm"]
    pats = r["tracks"][0]["patterns"]
    assert pats["p2"] == s["tracks"][0]["patterns"]["p2"] and pats["p1"] != s["tracks"][0]["patterns"]["p1"]


def test_assist_without_key_is_400(api):
    from reelwright import config
    assert not config.api_key()
    s = api.post("/api/music/songs", json={}).json()
    r = api.post(f"/api/music/songs/{s['id']}/assist", json={"instruction": "x", "scope": {"kind": "song"}})
    assert r.status_code == 400 and "API key" in r.json()["detail"]


def test_assist_prompt_forbids_copying(api, monkeypatch):
    seen = {}
    _fake_ai(monkeypatch, seen)
    s = _two_pattern_song(api)
    api.post(f"/api/music/songs/{s['id']}/assist", json={"instruction": "x" * 5000, "scope": {"kind": "song"}})
    assert "Never reproduce" in seen["system"]
    assert "x" * 2000 in str(seen["user"]) and "x" * 2001 not in str(seen["user"])


# ---------- Task 4: export to the media library ----------

def _wav(seconds=2.0, freq=440):
    import subprocess

    from reelwright import media
    if subprocess.run([media.FFMPEG, "-version"], capture_output=True).returncode:
        pytest.skip("no ffmpeg")
    out = os.path.join(tempfile.mkdtemp(), "song.wav")
    subprocess.run([media.FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=f={freq}:d={seconds}", out], check=True)
    return out


def _export(api, sid, freq=440):
    with open(_wav(freq=freq), "rb") as f:
        return api.post(f"/api/music/songs/{sid}/export", files={"file": ("song.wav", f, "audio/wav")})


def test_export_files_own_music_with_sections(api):
    from reelwright import assets
    s = api.post("/api/music/songs", json={"template": "house", "name": "My house"}).json()
    a = _export(api, s["id"]).json()
    assert a["kind"] == "sound" and a["name"] == "My house" and "music" in a["tags"]
    assert a["source"] == {**a["source"], "provider": "reelwright-music", "licence": "own"}
    bar = 4 * 60 / 124
    assert a["music"]["song_id"] == s["id"] and a["music"]["bpm"] == 124
    assert a["music"]["sections"][1] == {"name": "Build", "t": round(4 * bar, 3), "d": round(4 * bar, 3)}
    assert api.get(f"/api/music/songs/{s['id']}").json()["exports"] == [a["id"]]
    assert assets.licence_issues({"edit": {"overlays": [{"asset_id": a["id"]}]}}) == []  # the creator's own music


def test_reexport_replaces_previous(api):
    from reelwright import store
    s = api.post("/api/music/songs", json={"template": "pop"}).json()
    first = _export(api, s["id"], 440).json()
    second = _export(api, s["id"], 550).json()
    assert second["id"] != first["id"] and store.get("asset", first["id"]) is None
    assert api.get(f"/api/music/songs/{s['id']}").json()["exports"] == [second["id"]]


def test_export_refuses_empty_or_long_song(api):
    empty = api.post("/api/music/songs", json={}).json()
    r = _export(api, empty["id"])
    assert r.status_code == 400 and "no notes" in r.json()["detail"]
    long = api.post("/api/music/songs", json={"template": "lofi"}).json()
    long = api.patch(f"/api/music/songs/{long['id']}", json={"bpm": 40, "bars": 128, "arrangement": [
        {"track": "drums", "pattern": "full", "bar": 0, "bars": 128}]}).json()
    r = _export(api, long["id"])
    assert r.status_code == 400 and "4 minutes" in r.json()["detail"]


# ---------- Task 6: a clip's music from the library, "fit to clip" ----------

DROP = {"asset_id": "a", "bpm": 120, "sections": [{"name": "Intro", "t": 0, "d": 8}, {"name": "Build", "t": 8, "d": 4},
                                                  {"name": "Drop", "t": 12, "d": 8}]}


def test_fit_lines_drop_up_with_peak():
    assert music.fit_offset(DROP, [], 10, 3.0, None) == 9.0
    assert music.fit_offset(DROP, [], 10, 3.0, "Build") == 5.0
    assert music.fit_offset(DROP, [], 10, 20.0, None) == 0.0  # never before the track's start


def test_fit_without_peak_starts_section_at_zero():
    assert music.fit_offset(DROP, [], 10, None, None) == 12.0


def test_fit_without_sections_uses_loudest_window():
    peaks = [0.1] * 200 + [0.9] * 50 + [0.1] * 100  # 10 per second: loud from 20 s to 25 s
    assert music.loudest_window(peaks, 5) == 20.0
    assert music.fit_offset(None, peaks, 5, None, None) == 20.0
    assert music.fit_offset({"asset_id": "x", "bpm": 0, "sections": []}, peaks, 5, 2.0, None) == 20.0
    assert music.loudest_window([0.5] * 10, 5) == 0.0  # a track shorter than the clip


def test_loudest_section_when_no_drop():
    meta = {"sections": [{"name": "A", "t": 0, "d": 10}, {"name": "B", "t": 10, "d": 10}]}
    peaks = [0.1] * 100 + [0.8] * 100
    assert music.fit_offset(meta, peaks, 5, None, None) == 10.0


def _project_clip(signals=None):
    from reelwright import pipeline, store
    p = store.put("project", {"name": "m", "meta": {"duration": 120.0, "width": 1920, "height": 1080, "has_audio": True}})
    pipeline.pdir(p["id"]).mkdir(parents=True, exist_ok=True)
    pipeline.save_json(p["id"], "transcript.json", {"segments": []})
    if signals is not None:
        pipeline.save_json(p["id"], "signals.json", signals)
    return pipeline.new_clip(p["id"], {"start": 10.0, "end": 30.0, "title": "c", "score": 50}, source="ai")


def test_clip_peak_maps_to_clip_time():
    clip = _project_clip({"loud": [{"t": 5.0, "energy": 1.0}, {"t": 14.0, "energy": 0.6}, {"t": 22.0, "energy": 0.9}],
                          "silences": []})
    assert music.clip_peak(clip) == 12.0  # the strongest spike inside 10-30 s, 12 s into the clip
    assert music.clip_peak({**clip, "edit": {**clip["edit"], "speed": 2.0}}) == 6.0
    assert music.clip_peak(_project_clip()) is None  # no signals.json


def test_library_pick_copies_into_project_music(api):
    from reelwright import pipeline
    s = api.post("/api/music/songs", json={"template": "house", "name": "Pick me"}).json()
    a = _export(api, s["id"]).json()
    clip = _project_clip()
    c = api.post(f"/api/clips/{clip['id']}/music/library", json={"asset_id": a["id"]}).json()
    e = c["edit"]
    assert e["music"].startswith("music/") and (pipeline.pdir(clip["project_id"]) / e["music"]).is_file()
    assert e["music_in"] == 0 and e["music_meta"]["asset_id"] == a["id"] and e["music_meta"]["sections"][2]["name"] == "Drop"
    assert api.post(f"/api/clips/{clip['id']}/music/library", json={"asset_id": "nope"}).status_code == 404


def test_fit_no_signals_file_does_not_fail(api):
    s = api.post("/api/music/songs", json={"template": "trap"}).json()
    a = _export(api, s["id"]).json()
    clip = _project_clip()
    assert api.post(f"/api/clips/{clip['id']}/music/fit", json={}).status_code == 400  # no music picked yet
    api.post(f"/api/clips/{clip['id']}/music/library", json={"asset_id": a["id"]})
    r = api.post(f"/api/clips/{clip['id']}/music/fit", json={})
    assert r.status_code == 200
    assert r.json()["edit"]["music_in"] >= 0  # the 2 s test WAV: the drop is past its end, so it's clamped, never an error


def test_music_routes_need_token():
    bare = TestClient(server.app, base_url=f"http://127.0.0.1:{server.PORT}", headers={})
    assert bare.get("/api/music/songs").status_code in (401, 403)


# ----- final review fixes -----

def test_changing_the_music_resets_its_start_and_library_link():
    clip = {"project_id": "x", "start": 0.0, "end": 20.0,
            "edit": {"music": "music/old.wav", "music_in": 40.0, "music_meta": {"asset_id": "a", "bpm": 120, "sections": []}}}
    out = server.clean_edit({"music": "music/new.wav"}, clip)  # an upload / Replace / preset picks other music
    assert out["music_in"] == 0.0 and out["music_meta"] is None
    assert "music_in" not in server.clean_edit({"music": "music/old.wav"}, clip)  # the same music: left as it is
    assert server.clean_edit({"music": ""}, clip)["music_in"] == 0.0  # Remove


def test_music_start_on_an_unreadable_file_is_zero_not_an_error():
    from reelwright import pipeline
    (pipeline.pdir("badmp3") / "music").mkdir(parents=True, exist_ok=True)
    (pipeline.pdir("badmp3") / "music" / "beat.mp3").write_bytes(b"ID3")
    clip = {"project_id": "badmp3", "start": 0.0, "end": 20.0, "edit": {"music": "music/beat.mp3"}}
    assert server.clean_edit({"music_in": 12.0}, clip)["music_in"] == 0.0


def test_reexport_keeps_an_export_a_clip_overlay_or_kit_still_uses(api):
    from reelwright import store
    s = api.post("/api/music/songs", json={"template": "house"}).json()
    first = _export(api, s["id"]).json()
    clip = _project_clip()
    store.update("clip", clip["id"], {"edit": {**clip["edit"], "overlays": [{"id": "o1", "kind": "sound", "asset_id": first["id"], "t": 0, "d": 1}]}})
    second = _export(api, s["id"], freq=550).json()
    assert store.get("asset", first["id"])  # a clip's sound overlay still plays it
    store.put("kit", {"name": "k", "asset_ids": [second["id"]]})
    third = _export(api, s["id"], freq=660).json()
    assert store.get("asset", second["id"])  # a kit still holds it
    assert api.get(f"/api/music/songs/{s['id']}").json()["exports"] == [third["id"]]


def test_only_the_music_tab_files_own_music():
    from reelwright import assets
    for provider in ("some-kit", "reelwright-music"):  # a kit manifest can claim any provider name
        assert assets._clean_source({"provider": provider, "licence": "own"})["licence"] == ""


# ---------- Stage 3, Task 1: sample tracks and automation in the song ----------

def _sample(**over):
    return {"id": "s", "name": "Stem", "kind": "sample", "asset_id": "abc123", "src_bpm": 90, "slices": [0, 0.5, 1.25],
            "stretch": {"asset_id": "def456", "bpm": 120},
            "patterns": {"p1": {"steps": 16, "notes": [{"s": 0, "p": 2, "l": 4, "v": 1}]}}, **over}


def test_sample_track_keeps_its_source_slices_and_stretch():
    t = music.clean_song(_song(tracks=[_sample()]))["tracks"][0]
    assert (t["kind"], t["instrument"], t["asset_id"], t["src_bpm"]) == ("sample", "sample", "abc123", 90)
    assert t["slices"] == [0.0, 0.5, 1.25] and t["stretch"] == {"asset_id": "def456", "bpm": 120} and t["auto"] == {}
    t = music.clean_song(_song(tracks=[_sample(slices=[2, "x", 0.5, 0.5, -1, 1e9], src_bpm=0, stretch={"asset_id": "../x"},
                                               asset_id="bad id!")]))["tracks"][0]
    assert t["slices"] == [0.0, 0.5, 2.0] and t["src_bpm"] == 0 and t["stretch"] is None and t["asset_id"] is None
    assert music.clean_song(_song(tracks=[_sample(slices=[])]))["tracks"][0]["slices"] == [0.0]  # always one slice
    assert len(music.clean_song(_song(tracks=[_sample(slices=list(range(200)))]))["tracks"][0]["slices"]) == music.MAX_SLICES
    assert music.clean_song(_song(tracks=[_sample(src_bpm=300)]))["tracks"][0]["src_bpm"] == 240


def test_sample_notes_are_clamped_to_its_slices():
    t = music.clean_song(_song(tracks=[_sample(patterns={"p1": {"steps": 16, "notes": [{"s": 0, "p": 40, "l": 1, "v": 1}]}})]))["tracks"][0]
    assert t["patterns"]["p1"]["notes"][0]["p"] == 2  # the last slice


def test_automation_is_sorted_clamped_and_cut_at_the_song_end():
    auto = {"vol": [[32, 2.0], [0, 0.5], [16, "x"], [16, 0.25], [64, 1], [80, 1]], "cutoff": [[4, -1]], "pitch": [[0, 1]],
            "delay": "nope"}
    t = music.clean_song(_song(bars=4, tracks=[{"id": "d", "kind": "drums", "auto": auto, "patterns": {}}]))["tracks"][0]
    assert t["auto"] == {"vol": [[0, 0.5], [16, 0.25], [32, 1.5], [64, 1.0]], "cutoff": [[4, 0.0]]}  # 64 = the song's end
    many = {"reverb": [[i % 64, 0.5] for i in range(500)]}
    t = music.clean_song(_song(tracks=[{"id": "d", "kind": "synth", "auto": many, "patterns": {}}]))["tracks"][0]
    assert len(t["auto"]["reverb"]) <= music.MAX_POINTS


def test_guess_bpm_from_a_loop_length():
    assert music.guess_bpm(8.0) == 120 and music.guess_bpm(4.0) == 120 and music.guess_bpm(2.5) == 96
    assert music.guess_bpm(0.2) == 0 and music.guess_bpm(0) == 0


def test_ai_merge_keeps_a_sample_track(api, monkeypatch):
    from reelwright import ai
    seen = {}
    reply = ai.MusicPatch(explanation="Chopped.", tracks=[ai.MusicTrack(id="s", name="Stem", kind="drums", instrument="trap", patterns=[
        ai.MusicPattern(id="p1", steps=16, notes=[ai.MusicNote(s=8, p=1, l=2, v=1)])])])
    monkeypatch.setattr(ai, "_ask", lambda system, user, schema, **kw: seen.update(system=system) or reply)
    s = api.post("/api/music/songs", json={"name": "S"}).json()
    s = api.patch(f"/api/music/songs/{s['id']}", json=_song(tracks=[_sample(auto={"vol": [[0, 1]]})],
                                                            arrangement=[{"track": "s", "pattern": "p1", "bar": 0, "bars": 1}])).json()
    t = api.post(f"/api/music/songs/{s['id']}/assist", json={"instruction": "chop it", "scope": {"kind": "song"}}).json()["proposal"]["tracks"][0]
    assert (t["kind"], t["asset_id"], t["slices"], t["auto"]) == ("sample", "abc123", [0.0, 0.5, 1.25], {"vol": [[0, 1.0]]})
    assert t["patterns"]["p1"]["notes"] == [{"s": 8, "p": 1, "l": 2, "v": 1.0}]
    assert "sample" in seen["system"].lower() and "slice" in seen["system"].lower()


# ---------- Stage 3, Task 3: the pitch-keeping pass and credits for samples ----------

_FREQ = iter(range(300, 1000, 7))  # a different tone per stem: the library dedups identical files by checksum


def _stem(licence="cc-by", seconds=2.0, name="Stem", freq=None):
    from reelwright import assets
    return assets.add(__import__("pathlib").Path(_wav(seconds=seconds, freq=freq or next(_FREQ))), f"{name}.wav", name, ["stem"],
                      source={"provider": "freesound", "licence": licence, "author": "Prod", "attribution_text": f"{name} by Prod ({licence})"})


def _zero_crossings_per_s(path):
    import array
    import wave
    with wave.open(str(path)) as w:
        ch, rate, n = w.getnchannels(), w.getframerate(), w.getnframes()
        x = array.array("h", w.readframes(n))[::ch]
    return sum(1 for a, b in zip(x, x[1:]) if (a < 0) != (b < 0)) / (n / rate), n / rate


def test_stretch_keeps_pitch_changes_length_and_inherits_the_licence(api):
    from reelwright import assets
    a = _stem(freq=441)
    r = api.post("/api/music/stretch", json={"asset_id": a["id"], "from_bpm": 100, "to_bpm": 125})
    assert r.status_code == 200, r.text
    s = r.json()
    zc, secs = _zero_crossings_per_s(assets.path(s))
    assert abs(secs - 1.6) < 0.05 and abs(zc - 882) < 30  # 25 % faster, still 441 Hz
    assert s["kind"] == "sound" and s["name"] == "Stem (125 BPM)" and s["music"]["bpm"] == 125
    assert s["source"]["licence"] == "cc-by" and s["derived_from"] == [a["id"]]


def test_stretch_refuses_more_than_double_or_half(api):
    a = _stem()
    for body in ({"from_bpm": 60, "to_bpm": 130}, {"from_bpm": 130, "to_bpm": 60}, {"from_bpm": "x", "to_bpm": 120},
                 {"from_bpm": 0, "to_bpm": 120}, {"to_bpm": 120}):
        assert api.post("/api/music/stretch", json={"asset_id": a["id"], **body}).status_code == 400, body
    assert api.post("/api/music/stretch", json={"asset_id": "nope", "from_bpm": 100, "to_bpm": 110}).status_code == 404


def test_export_credits_the_songs_samples(api):
    from reelwright import assets
    stem = _stem(name="Loop")
    copy = api.post("/api/music/stretch", json={"asset_id": stem["id"], "from_bpm": 100, "to_bpm": 120}).json()
    s = api.post("/api/music/songs", json={"name": "With samples"}).json()
    api.patch(f"/api/music/songs/{s['id']}", json=_song(tracks=[_song()["tracks"][0], _sample(asset_id=stem["id"], src_bpm=100,
                                                         stretch={"asset_id": copy["id"], "bpm": 120}),
                                                         _sample(id="gone", asset_id="deleted1", stretch=None)]))
    exp = _export(api, s["id"]).json()
    assert exp["derived_from"] == [stem["id"], copy["id"]]  # a sound no longer in the library isn't listed
    clip = _project_clip()
    c = api.post(f"/api/clips/{clip['id']}/music/library", json={"asset_id": exp["id"]}).json()
    assert [a["id"] for a in assets.used(c)] == [exp["id"], stem["id"], copy["id"]]
    assert "Loop by Prod" in assets.attributions(c)


def test_reexport_keeps_the_export_a_clip_credits(api):
    from reelwright import assets, store
    stem = _stem(name="Loop2")
    s = api.post("/api/music/songs", json={"name": "Twice"}).json()
    api.patch(f"/api/music/songs/{s['id']}", json=_song(tracks=[_song()["tracks"][0], _sample(asset_id=stem["id"], stretch=None)]))
    e1 = _export(api, s["id"], freq=331).json()
    c = api.post(f"/api/clips/{_project_clip()['id']}/music/library", json={"asset_id": e1["id"]}).json()
    _export(api, s["id"], freq=332)  # the creator re-exports after an edit
    assert store.get("asset", e1["id"])  # the clip's music still names it
    assert "Loop2 by Prod" in assets.attributions(c)


def test_reexport_keeps_the_export_an_outro_plays(api):
    from reelwright import store
    s = api.post("/api/music/songs", json={"template": "house", "name": "Sting"}).json()
    e1 = _export(api, s["id"], freq=333).json()
    api.post("/api/bumpers", json={"kind": "outro", "name": "O", "d": 2, "visual": {"color": "#000000", "text": ""}, "sound_asset_id": e1["id"]})
    _export(api, s["id"], freq=334)
    assert store.get("asset", e1["id"])


def test_clip_music_from_the_library_is_credited(api):
    from reelwright import assets, config
    stem = _stem(licence="cc-by-nc", name="NC beat")
    clip = _project_clip()
    c = api.post(f"/api/clips/{clip['id']}/music/library", json={"asset_id": stem["id"]}).json()
    assert "NC beat by Prod" in assets.attributions(c)
    before = config.load()["media_monetized"]
    config.save({"media_monetized": True})
    try:
        assert "licence_nc" in {i["code"] for i in assets.licence_issues(c)}
    finally:
        config.save({"media_monetized": before})


# ---------- deferred items (plan 2026-12-09-music-maker-deferred-items) ----------

def _monetized():
    from reelwright import config
    before = config.load()["media_monetized"]
    config.save({"media_monetized": True})
    return lambda: config.save({"media_monetized": before})


def _sample_song(api, stem_id, name="Sampled"):
    s = api.post("/api/music/songs", json={"name": name}).json()
    api.patch(f"/api/music/songs/{s['id']}", json=_song(tracks=[_song()["tracks"][0], _sample(asset_id=stem_id, stretch=None)]))
    return s


def test_duplicate_notes_are_dropped():
    s = music.clean_song(_song(tracks=[{"id": "k", "kind": "synth", "patterns": {"a": {"steps": 16, "notes": [
        {"s": 2, "p": 60, "l": 1, "v": 1}, {"s": 2, "p": 62, "l": 1, "v": 1}, {"s": 2, "p": 60, "l": 4, "v": 0.5}]}}}]))
    assert s["tracks"][0]["patterns"]["a"]["notes"] == [{"s": 2, "p": 60, "l": 4, "v": 0.5}, {"s": 2, "p": 62, "l": 1, "v": 1.0}]


def test_stretch_refuses_the_same_tempo(api):
    a = _stem()
    r = api.post("/api/music/stretch", json={"asset_id": a["id"], "from_bpm": 120, "to_bpm": 120})
    assert r.status_code == 400 and "already" in r.json()["detail"]


def test_stretch_twice_reuses_the_copy_as_it_is(api):
    from reelwright import store
    a = _stem()
    one = api.post("/api/music/stretch", json={"asset_id": a["id"], "from_bpm": 100, "to_bpm": 110}).json()
    store.update("asset", one["id"], {"music": {"bpm": 110, "note": "mine"}})
    two = api.post("/api/music/stretch", json={"asset_id": a["id"], "from_bpm": 100, "to_bpm": 110})
    assert two.status_code == 200 and two.json()["id"] == one["id"] and two.json()["music"]["note"] == "mine"


def test_licences_count_a_stretched_copy_once(api):
    from reelwright import assets
    stem = _stem(licence="cc-by-nc", name="Twin")
    copy = api.post("/api/music/stretch", json={"asset_id": stem["id"], "from_bpm": 100, "to_bpm": 120}).json()
    item = {"edit": {"overlays": [{"asset_id": stem["id"]}, {"asset_id": copy["id"]}]}}
    undo = _monetized()
    try:
        issues = assets.licence_issues(item)
    finally:
        undo()
    assert issues[0]["msg"] == "Licences: CC BY-NC ×1"
    assert len([i for i in issues if i["code"] == "licence_nc"]) == 1


def test_nc_sample_warns_through_a_song_export(api):
    from reelwright import assets
    stem = _stem(licence="cc-by-nc", name="NC loop")
    exp = _export(api, _sample_song(api, stem["id"])["id"], freq=771).json()
    c = api.post(f"/api/clips/{_project_clip()['id']}/music/library", json={"asset_id": exp["id"]}).json()
    undo = _monetized()
    try:
        nc = [i for i in assets.licence_issues(c) if i["code"] == "licence_nc"]
    finally:
        undo()
    assert len(nc) == 1 and "NC loop" in nc[0]["msg"]


def test_deleted_stem_keeps_its_credit(api):
    from reelwright import assets, store
    stem = _stem(name="Gone loop")
    exp = _export(api, _sample_song(api, stem["id"])["id"], freq=772).json()
    c = api.post(f"/api/clips/{_project_clip()['id']}/music/library", json={"asset_id": exp["id"]}).json()
    assets.remove(stem["id"])  # the creator tidies the library: the clip's music still has the stem in it
    c = store.get("clip", c["id"])
    assert "Gone loop by Prod" in assets.attributions(c)
    assert "CC BY ×1" in assets.licence_issues(c)[0]["msg"]


def test_deleted_original_and_its_live_stretched_copy_count_once(api):
    from reelwright import assets, store
    stem = _stem(licence="cc-by-nc", name="Loop")
    store.update("asset", stem["id"], {"source": {**stem["source"], "downloaded_at": 1765000000}})  # as provider imports keep
    copy = api.post("/api/music/stretch", json={"asset_id": stem["id"], "from_bpm": 100, "to_bpm": 110}).json()
    c = api.post(f"/api/clips/{_project_clip()['id']}/music/library", json={"asset_id": copy["id"]}).json()
    assets.remove(stem["id"])  # the snapshot keeps the original, trimmed to its licence fields
    undo = _monetized()
    try:
        issues = assets.licence_issues(store.get("clip", c["id"]))
    finally:
        undo()
    assert issues[0]["msg"] == "Licences: CC BY-NC ×1"
    assert len([i for i in issues if i["code"] == "licence_nc"]) == 1


def test_stretch_by_a_tenth_of_a_bpm_is_made(api):
    a = _stem()  # the page offers "Keep pitch" whenever the tempos differ; the BPM fields step by 0.1
    r = api.post("/api/music/stretch", json={"asset_id": a["id"], "from_bpm": 120.1, "to_bpm": 120})
    assert r.status_code == 200 and r.json()["music"]["bpm"] == 120


def test_credits_snapshot_holds_a_full_song():
    from reelwright import server
    creds = [{"id": f"a{i}", "name": f"S{i}", "source": {"licence": "cc-by"}} for i in range(33)]  # export + 16 stems + 16 copies
    assert len(server._music_meta({"asset_id": "x", "credits": creds})["credits"]) == 33


def test_patch_song_keeps_exports_written_meanwhile(api, monkeypatch):
    import threading

    from reelwright import store
    s = api.post("/api/music/songs", json={"name": "Race"}).json()
    real, t = music.clean_song, []

    def slow_clean(doc, base=None):  # an export finishes while the save is being checked
        t.append(threading.Thread(target=lambda: store.update("song", s["id"], {"exports": ["exp1"]})))
        t[0].start()
        t[0].join(0.5)
        return real(doc, base)
    monkeypatch.setattr(music, "clean_song", slow_clean)
    assert api.patch(f"/api/music/songs/{s['id']}", json={"bpm": 99}).status_code == 200
    t[0].join()
    got = store.get("song", s["id"])
    assert got["exports"] == ["exp1"] and got["bpm"] == 99
    monkeypatch.setattr(music, "clean_song", real)
    assert api.patch("/api/music/songs/nope", json={"bpm": 99}).status_code == 404


def test_music_length_is_probed_outside_the_store_lock(api, monkeypatch):
    from reelwright import media, store
    exp = _export(api, api.post("/api/music/songs", json={"template": "house"}).json()["id"], freq=773).json()
    clip = _project_clip()
    api.post(f"/api/clips/{clip['id']}/music/library", json={"asset_id": exp["id"]})
    held = []
    monkeypatch.setattr(media, "audio_length", lambda f: held.append(store._lock._is_owned()) or 2.0)
    r = api.patch(f"/api/clips/{clip['id']}", json={"edit": {"music_in": 1.2}})
    assert r.status_code == 200 and r.json()["edit"]["music_in"] == 1.2
    assert held and not any(held)


def test_export_needs_arranged_notes(api):
    s = api.post("/api/music/songs", json={}).json()
    api.patch(f"/api/music/songs/{s['id']}", json=_song(
        tracks=[{"id": "d", "kind": "drums", "patterns": {"p1": {"steps": 16, "notes": []},
                                                          "p2": {"steps": 16, "notes": [{"s": 0, "p": 0}]}}}],
        arrangement=[{"track": "d", "pattern": "p1", "bar": 0, "bars": 1}]))  # notes only in a pattern never placed
    r = _export(api, s["id"])
    assert r.status_code == 400 and "no notes" in r.json()["detail"]


def test_montage_credits_include_its_parts_media():
    from reelwright import assets, store
    stem = _stem(name="Part beat")
    a = _project_clip()
    store.update("clip", a["id"], fn=lambda c: c["edit"].update(overlays=[{"asset_id": stem["id"]}]))
    mont = {"parts": [a["id"], "deleted-part"], "edit": {}}
    assert "Part beat by Prod" in assets.attributions(mont)
