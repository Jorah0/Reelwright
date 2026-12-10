"""Intros and outros (bumpers.py, routes_bumpers.py, media.bumper_clip, the join in pipeline._export): the bumper
document, the default -> category -> clip rules, rendering a bumper segment and joining it into the clip's file."""
import os
import tempfile

os.environ["REELWRIGHT_DATA"] = os.environ.get("REELWRIGHT_DATA") or tempfile.mkdtemp()

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from reelwright import bumpers, store  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_store():
    for b in store.find("bumper"):
        store.delete("bumper", b["id"])
    store.delete("pref", "bumper_rules")


def _asset(kind="image", name="logo"):
    return store.put("asset", {"kind": kind, "name": name, "file": f"{name}.png", "tags": []})


def _card(kind="outro", **over):
    return store.put("bumper", bumpers.clean({"name": "B", "kind": kind, "visual": {"color": "#112233", "text": "Follow"}, **over}))


# ---------- Task 1: the bumper document, rules and resolution ----------

def test_clean_caps_intro_at_1_5_and_outro_at_5():
    card = {"color": "#000000", "text": "x"}
    assert bumpers.clean({"name": "i", "kind": "intro", "visual": card, "d": 9})["d"] == 1.5
    assert bumpers.clean({"name": "o", "kind": "outro", "visual": card, "d": 9})["d"] == 5.0
    assert bumpers.clean({"name": "o", "kind": "outro", "visual": card, "d": 0})["d"] == 0.5
    assert bumpers.clean({"name": "i", "kind": "intro", "visual": card})["d"] == 1.0  # defaults
    assert bumpers.clean({"name": "o", "kind": "outro", "visual": card})["d"] == 2.5
    with pytest.raises(HTTPException):
        bumpers.clean({"name": "x", "kind": "middle", "visual": card})


def test_visual_must_be_a_library_picture_or_video_or_a_colour_card():
    pic, snd = _asset("image"), _asset("sound", "beep")
    assert bumpers.clean({"name": "a", "kind": "intro", "visual": {"asset_id": pic["id"]}})["visual"] == {"asset_id": pic["id"]}
    for bad in ({"asset_id": snd["id"]}, {"asset_id": "nope"}, {"color": "red", "text": "x"}, {"color": "#123456", "text": "x" * 61}, None):
        with pytest.raises(HTTPException):
            bumpers.clean({"name": "a", "kind": "intro", "visual": bad})
    ok = bumpers.clean({"name": "a", "kind": "outro", "visual": {"color": "#AbCdEf", "text": " Sub "}, "sound_asset_id": snd["id"]})
    assert ok["visual"] == {"color": "#abcdef", "text": "Sub"} and ok["sound_asset_id"] == snd["id"]
    with pytest.raises(HTTPException):  # the sound must be a sound asset
        bumpers.clean({"name": "a", "kind": "outro", "visual": {"color": "#000000", "text": ""}, "sound_asset_id": pic["id"]})


def test_outro_is_always_a_segment():
    card = {"color": "#000000", "text": "x"}
    assert bumpers.clean({"name": "o", "kind": "outro", "visual": card, "mode": "overlay"})["mode"] == "segment"
    assert bumpers.clean({"name": "i", "kind": "intro", "visual": card, "mode": "overlay"})["mode"] == "overlay"
    old = bumpers.clean({"name": "i", "kind": "intro", "visual": card})
    assert bumpers.clean({"kind": "outro", "name": "renamed"}, old)["kind"] == "intro"  # kind is fixed after creation


def test_resolve_clip_over_category_over_default_and_none_turns_it_off():
    d_out, g_out, c_out = _card(name="default"), _card(name="gaming"), _card(name="clip")
    store.put("pref", {"id": "bumper_rules", **bumpers.clean_rules({"outro": d_out["id"], "by_type": {"gaming": {"outro": g_out["id"]}}})})
    gaming, podcast = {"video_type": {"type": "gaming"}}, {"video_type": {"type": "podcast"}}
    clip = {"edit": {}}
    assert bumpers.resolve(clip, podcast)["outro"]["id"] == d_out["id"]
    assert bumpers.resolve(clip, gaming)["outro"]["id"] == g_out["id"]
    assert bumpers.resolve({"edit": {"outro": c_out["id"]}}, gaming)["outro"]["id"] == c_out["id"]
    assert bumpers.resolve({"edit": {"outro": "none"}}, gaming)["outro"] is None
    assert bumpers.resolve(clip, podcast)["intro"] is None  # intro off unless chosen
    store.put("pref", {"id": "bumper_rules", **bumpers.clean_rules({"outro": d_out["id"], "by_type": {"gaming": {"outro": "none"}}})})
    assert bumpers.resolve(clip, gaming)["outro"] is None
    assert bumpers.resolve(clip, None)["outro"]["id"] == d_out["id"]  # no project: the default


def test_resolve_drops_a_deleted_bumper():
    b = _card()
    store.put("pref", {"id": "bumper_rules", **bumpers.clean_rules({"outro": b["id"]})})
    store.delete("bumper", b["id"])
    assert bumpers.resolve({"edit": {}}, None)["outro"] is None
    assert bumpers.rules()["outro"] is None
    assert bumpers.resolve({"edit": {"outro": b["id"]}}, None)["outro"] is None


# ---------- Task 2: routes and the clip edit keys ----------

@pytest.fixture
def api():
    from fastapi.testclient import TestClient
    from reelwright import server
    return TestClient(server.app, base_url=f"http://127.0.0.1:{server.PORT}")


CARD = {"color": "#000000", "text": "Thanks for watching"}


def test_bumper_crud_and_first_outro_becomes_the_default(api):
    o = api.post("/api/bumpers", json={"name": "End", "kind": "outro", "visual": CARD}).json()
    assert api.get("/api/bumpers/rules").json()["outro"] == o["id"]  # outro on by default
    o2 = api.post("/api/bumpers", json={"name": "End 2", "kind": "outro", "visual": CARD}).json()
    assert api.get("/api/bumpers/rules").json()["outro"] == o["id"]  # only the first
    r = api.patch(f"/api/bumpers/{o2['id']}", json={"name": "Renamed", "d": 9})
    assert r.status_code == 200 and r.json()["name"] == "Renamed" and r.json()["d"] == 5.0
    assert [b["name"] for b in api.get("/api/bumpers").json()] == ["Renamed", "End"]
    assert api.post("/api/bumpers", json={"kind": "outro", "visual": {"color": "nope"}}).status_code == 400
    assert api.delete(f"/api/bumpers/{o['id']}").status_code == 200
    assert api.get("/api/bumpers/rules").json()["outro"] is None
    assert api.patch(f"/api/bumpers/{o['id']}", json={"name": "x"}).status_code == 404


def test_first_intro_is_not_a_default(api):
    api.post("/api/bumpers", json={"name": "Hi", "kind": "intro", "visual": CARD})
    assert api.get("/api/bumpers/rules").json()["intro"] is None


def test_rules_reject_a_bumper_of_the_wrong_kind(api):
    i = api.post("/api/bumpers", json={"name": "Hi", "kind": "intro", "visual": CARD}).json()
    assert api.put("/api/bumpers/rules", json={"outro": i["id"]}).status_code == 400
    assert api.put("/api/bumpers/rules", json={"by_type": {"nope": {"intro": i["id"]}}}).status_code == 400
    ok = api.put("/api/bumpers/rules", json={"intro": i["id"], "by_type": {"gaming": {"intro": "none"}}}).json()
    assert ok["intro"] == i["id"] and ok["by_type"] == {"gaming": {"intro": "none", "outro": "default"}}
    assert "gaming" in api.get("/api/bumpers/rules").json()["types"]  # the categories, for the UI


def test_clip_edit_intro_outro_validate():
    from reelwright import server
    i, o = _card("intro"), _card("outro")
    clip = {"project_id": "x", "start": 0.0, "end": 10.0, "edit": {}}
    assert server.clean_edit({"intro": i["id"], "outro": "none"}, clip) == {"intro": i["id"], "outro": "none"}
    assert server.clean_edit({"intro": "auto"}, clip) == {"intro": "auto"}
    for bad in ({"intro": o["id"]}, {"outro": "nope"}, {"outro": 3}):
        with pytest.raises(HTTPException):
            server.clean_edit(bad, clip)


# ---------- Task 3: rendering one bumper segment; concat keeps fps ----------

def _ff(*args):
    import subprocess
    from reelwright import media
    subprocess.run([media.FFMPEG, "-y", "-v", "error", *args], check=True, creationflags=media.NO_WINDOW)


def _max_db(path, a=0.0, b=None):
    import re
    from reelwright import media
    af = f"atrim={a}" + (f":{b}" if b is not None else "") + ",volumedetect"
    err = media._run([media.FFMPEG, "-i", str(path), "-af", af, "-f", "null", "-"]).stderr
    return float(re.search(r"max_volume: (-?[\d.]+|-inf) dB", err).group(1).replace("-inf", "-200"))


def _media(tmp_path):
    pic, snd = tmp_path / "logo.png", tmp_path / "beep.wav"
    _ff("-f", "lavfi", "-i", "color=c=red:s=320x200", "-frames:v", "1", str(pic))
    _ff("-f", "lavfi", "-i", "sine=f=440:d=4", "-ar", "48000", str(snd))
    return pic, snd


def test_colour_card_bumper_has_the_size_fps_length_and_audio(tmp_path):
    from reelwright import media
    b = bumpers.clean({"name": "o", "kind": "outro", "visual": CARD, "d": 2})
    out = tmp_path / "card.mp4"
    media.bumper_clip(b, None, None, None, out, (1080, 1920), 60, True, [])
    m = media.probe(out)
    assert (m["width"], m["height"]) == (1080, 1920) and round(m["fps"]) == 60
    assert abs(m["duration"] - 2.0) < 0.1 and m["has_audio"]


def test_picture_bumper_with_a_song_export_sound(tmp_path):
    from reelwright import media
    pic, snd = _media(tmp_path)
    b = bumpers.clean({"name": "i", "kind": "intro", "visual": CARD, "d": 1.5})
    out = tmp_path / "pic.mp4"
    media.bumper_clip(b, pic, "image", snd, out, (720, 1280), 30, False, [])
    m = media.probe(out)
    assert (m["width"], m["height"]) == (720, 1280) and abs(m["duration"] - 1.5) < 0.1 and m["has_audio"]
    assert _max_db(out) > -40  # the sound plays (ffmpeg's sine is -18 dBFS; the silence fallback is below -90)


def test_card_text_with_ass_specials_renders(tmp_path):
    from reelwright import media
    b = bumpers.clean({"name": "o", "kind": "outro", "visual": {"color": "#202020", "text": r'{\b1} "Sub" \N now'}, "d": 1})
    out = tmp_path / "specials.mp4"
    media.bumper_clip(b, None, None, None, out, (540, 960), 30, False, [])
    assert abs(media.probe(out)["duration"] - 1.0) < 0.1


def test_concat_keeps_the_given_fps(tmp_path):
    from reelwright import media
    b = bumpers.clean({"name": "o", "kind": "outro", "visual": CARD, "d": 1})
    a1, a2 = tmp_path / "a1.mp4", tmp_path / "a2.mp4"
    media.bumper_clip(b, None, None, None, a1, (540, 960), 60, False, [])
    media.bumper_clip(b, None, None, None, a2, (540, 960), 60, False, [])
    out = tmp_path / "joined.mp4"
    media.concat([a1, a2], out, (540, 960), fps=60)
    m = media.probe(out)
    assert round(m["fps"]) == 60 and abs(m["duration"] - 2.0) < 0.15


# ---------- Task 4: the join at export; an intro shown over the clip ----------

def _project(fps=24):
    from reelwright import pipeline
    p = pipeline.new_project("bumpers")
    (pipeline.pdir(p["id"]) / "source.mp4").write_bytes(b"x")
    store.update("project", p["id"], {"source": "source.mp4", "status": "ready", "video_type": {"type": "gaming"},
                                      "meta": {"width": 1920, "height": 1080, "fps": fps, "duration": 60, "has_audio": True}})
    pipeline.save_json(p["id"], "transcript.json", {"segments": []})
    return p


def _clip(p, **edit):
    return store.put("clip", {"project_id": p["id"], "start": 10.0, "end": 14.0, "title": "t", "edit": {"aspect": "9:16", **edit}, "rev": 1})


def _fake_render(monkeypatch, fps=24, audio=True):
    from reelwright import pipeline

    def render(c, prog):
        rel = f"exports/{c['id']}.mp4"
        (pipeline.pdir(c["project_id"]) / "exports").mkdir(exist_ok=True)
        _ff("-f", "lavfi", "-i", f"testsrc2=duration=4:size=1080x1920:rate={fps}",
            *(["-f", "lavfi", "-i", "sine=f=440:r=48000:d=4", "-c:a", "aac"] if audio else []),
            "-pix_fmt", "yuv420p", str(pipeline.pdir(c["project_id"]) / rel))
        return rel
    monkeypatch.setattr(pipeline, "_render_clip", render)


def _export(clip):
    from reelwright import pipeline
    job = store.put("job", {"kind": "export", "clip_id": clip["id"], "status": "running"})
    pipeline._export(job)
    store.update("job", job["id"], {"status": "done"})
    c = store.get("clip", clip["id"])
    return c["export"], pipeline.pdir(c["project_id"]) / c["export"]["file"]


def _rules(**r):
    store.put("pref", {"id": "bumper_rules", **bumpers.clean_rules(r)})


def test_export_joins_intro_clip_outro_and_keeps_fps(monkeypatch):
    from reelwright import media
    p = _project(fps=24)
    i, o = _card("intro", d=1.0), _card("outro", d=2.0)
    _rules(intro=i["id"], outro=o["id"])
    _fake_render(monkeypatch, fps=24)
    exp, f = _export(_clip(p))
    m = media.probe(f)
    assert abs(m["duration"] - 7.0) < 0.2 and round(m["fps"]) == 24 and (m["width"], m["height"]) == (1080, 1920)
    assert exp["body"] == [1.0, 5.0]  # where the clip itself sits in the file
    assert exp["cover_t"] is None or exp["cover_t"] >= 1.0  # the cover comes from the clip, never the cards
    assert not list(f.parent.glob(".bumper_*"))  # temp segments removed


def test_export_without_bumpers_is_unchanged(monkeypatch):
    from reelwright import media
    p = _project()
    _fake_render(monkeypatch)
    exp, f = _export(_clip(p))
    assert abs(media.probe(f)["duration"] - 4.0) < 0.1 and exp["body"] is None


def test_clip_pick_none_and_a_category_rule(monkeypatch):
    from reelwright import media
    p = _project()
    o, g = _card("outro", d=1.0), _card("outro", d=3.0)
    _rules(outro=o["id"], by_type={"gaming": {"outro": g["id"]}})
    _fake_render(monkeypatch)
    assert abs(media.probe(_export(_clip(p))[1])["duration"] - 7.0) < 0.2  # the gaming outro
    assert abs(media.probe(_export(_clip(p, outro="none"))[1])["duration"] - 4.0) < 0.1


def test_overlay_intro_adds_no_length_and_is_drawn_over_the_clip(monkeypatch):
    from reelwright import media, pipeline
    p = _project()
    i = _card("intro", d=1.5, mode="overlay", visual={"color": "#000000", "text": "Hello there"})
    _rules(intro=i["id"])
    seen = {}
    monkeypatch.setattr(media, "render", lambda *a, **kw: seen.update(ass=a[6], placed=a[10]))
    pipeline._render_clip(_clip(p), lambda f: None)
    assert "Hello there" in seen["ass"]
    _fake_render(monkeypatch)
    exp, f = _export(_clip(p))
    assert abs(media.probe(f)["duration"] - 4.0) < 0.1 and exp["body"] is None


def test_deleted_visual_falls_back_to_the_card_and_a_silent_clip_keeps_audio(monkeypatch, tmp_path):
    from reelwright import media
    p = _project()
    pic = _asset("image", "gone")
    o = store.put("bumper", bumpers.clean({"name": "o", "kind": "outro", "visual": {"asset_id": pic["id"]}, "d": 1.0}))
    store.delete("asset", pic["id"])
    _rules(outro=o["id"])
    _fake_render(monkeypatch, audio=False)
    exp, f = _export(_clip(p))
    m = media.probe(f)
    assert abs(m["duration"] - 5.0) < 0.2 and m["has_audio"]


def test_montage_uses_each_parts_body_without_its_bumpers(monkeypatch):
    from reelwright import media
    p = _project()
    o = _card("outro", d=1.0)
    _rules(outro="")
    _fake_render(monkeypatch)
    a, b = _clip(p), _clip(p)
    for c in (a, b):  # each part posted alone first, with its own outro
        store.update("clip", c["id"], {"edit": {**c["edit"], "outro": o["id"]}})
        assert abs(media.probe(_export(store.get("clip", c["id"]))[1])["duration"] - 5.0) < 0.2
    mont = store.put("clip", {"project_id": p["id"], "start": 0.0, "end": 8.0, "title": "m", "parts": [a["id"], b["id"]],
                              "edit": {"aspect": "9:16"}, "rev": 1})
    exp, f = _export(mont)
    assert abs(media.probe(f)["duration"] - 8.0) < 0.3  # 4 + 4: no outro between or after the parts


def test_qa_checks_the_clip_not_its_cards(monkeypatch):
    p = _project()
    i = _card("intro", d=1.5, visual={"color": "#000000", "text": ""})  # black and silent: on purpose here
    o = _card("outro", d=5.0, visual={"color": "#000000", "text": ""})
    _rules(intro=i["id"], outro=o["id"])
    _fake_render(monkeypatch)
    exp, f = _export(_clip(p))
    codes = {x["code"] for x in exp["qa"] or []}
    assert not codes & {"black", "frozen", "no_hook"}, codes


# ---------- Task 5: preview ----------

def test_preview_renders_once_and_is_cached(api, monkeypatch):
    from reelwright import media
    o = api.post("/api/bumpers", json={"name": "End", "kind": "outro", "visual": CARD, "d": 1}).json()
    calls = []
    real = media.bumper_clip
    monkeypatch.setattr(media, "bumper_clip", lambda *a, **kw: (calls.append(a[5]), real(*a, **kw)))
    r = api.get(f"/api/bumpers/{o['id']}/preview")
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4" and len(r.content) > 1000
    assert calls == [(540, 960)]
    api.get(f"/api/bumpers/{o['id']}/preview")
    assert len(calls) == 1  # cached
    api.patch(f"/api/bumpers/{o['id']}", json={"visual": {"color": "#ff0000", "text": "New"}})
    api.get(f"/api/bumpers/{o['id']}/preview")
    assert len(calls) == 2  # changed: rendered again, the old preview removed
    from reelwright import config
    assert len(list((config.DATA / "cache" / "bumpers").glob(f"{o['id']}-*.mp4"))) == 1
    assert api.get("/api/bumpers/nope/preview").status_code == 404
    api.delete(f"/api/bumpers/{o['id']}")
    assert not list((config.DATA / "cache" / "bumpers").glob(f"{o['id']}-*.mp4"))  # removed with the bumper


# ---------- Final review fixes ----------

def test_a_default_outro_turned_off_stays_off_when_another_outro_is_made(api):
    api.put("/api/bumpers/rules", json={"outro": None})  # the creator chose "None"
    api.post("/api/bumpers", json={"name": "Gaming end", "kind": "outro", "visual": CARD})
    assert api.get("/api/bumpers/rules").json()["outro"] is None
    gone = api.post("/api/bumpers", json={"name": "Old", "kind": "outro", "visual": CARD}).json()
    api.put("/api/bumpers/rules", json={"outro": gone["id"]})
    api.delete(f"/api/bumpers/{gone['id']}")  # the default deleted: the next outro made takes its place
    new = api.post("/api/bumpers", json={"name": "New", "kind": "outro", "visual": CARD}).json()
    assert api.get("/api/bumpers/rules").json()["outro"] == new["id"]


def test_a_deleted_clip_pick_falls_back_to_automatic():
    d, gone = _card(), _card()
    _rules(outro=d["id"])
    store.delete("bumper", gone["id"])
    assert bumpers.resolve({"edit": {"outro": gone["id"]}}, None)["outro"]["id"] == d["id"]  # what the Editor shows


def test_a_bumper_that_cannot_render_is_skipped_not_fatal(monkeypatch):
    from reelwright import assets, media
    p = _project()
    bad = store.put("asset", {"kind": "video", "name": "broken", "file": "broken.mp4", "tags": []})
    assets.ASSETS.mkdir(parents=True, exist_ok=True)
    assets.path(bad).write_bytes(b"not a video at all")
    o = store.put("bumper", bumpers.clean({"name": "Broken end", "kind": "outro", "visual": {"asset_id": bad["id"]}, "d": 1.0}))
    _rules(outro=o["id"])
    _fake_render(monkeypatch)
    exp, f = _export(_clip(p))
    assert abs(media.probe(f)["duration"] - 4.0) < 0.1 and exp["body"] is None  # the clip, without the outro
    skipped = [x for x in exp["qa"] or [] if x["code"] == "bumper_skipped"]
    assert skipped and "Broken end" in skipped[0]["msg"]
    assert not list(f.parent.glob(".bumper_*"))


def test_bumper_media_is_credited_and_licence_checked(monkeypatch):
    from reelwright import assets
    p = _project()
    assets.ASSETS.mkdir(parents=True, exist_ok=True)
    snd = store.put("asset", {"kind": "sound", "name": "tune", "file": "cc_tune.m4a", "tags": [],
                              "source": {"licence": "cc-by", "attribution_text": "Tune by Someone (CC BY)"}})
    _ff("-f", "lavfi", "-i", "sine=f=330:r=48000:d=2", "-c:a", "aac", str(assets.path(snd)))
    o = _card("outro", d=1.0, sound_asset_id=snd["id"])
    i = _card("intro", d=1.0, mode="overlay", sound_asset_id=snd["id"])
    _rules(outro=o["id"], intro=i["id"])
    _fake_render(monkeypatch)
    c = _clip(p)
    exp, _ = _export(c)
    assert exp["bumper_assets"] == [snd["id"]]
    assert "Tune by Someone" in assets.attributions(store.get("clip", c["id"]))
    assert "licences" in {x["code"] for x in exp["qa"] or []}


def test_retention_reads_the_clip_not_its_cards(monkeypatch):
    from datetime import datetime, timezone

    from reelwright import metrics, pipeline
    rows = []
    for k in range(1, 101):  # 7 s file: 1 s intro, the clip 1-5 s holding everyone, an outro everyone swipes away from
        t = k / 100 * 7.0
        rows.append([k / 100, 1.0 if t <= 5.0 else 1.0 - 0.9 * (t - 5.0) / 2.0])
    assert metrics.retention(rows, 7.0)["trim"][1] < 0  # read whole, the outro looks like a weak ending
    r = metrics.retention(rows, 7.0, body=[1.0, 5.0])
    assert r["available"] and r["trim"] == [0.0, 0.0] and r["curve"][0][0] < 0.1 and r["curve"][-1][0] <= 4.0
    p = _project()
    c = store.put("clip", {"project_id": p["id"], "start": 10.0, "end": 14.0, "title": "t", "edit": {}, "rev": 1,
                           "export": {"status": "done", "body": [1.0, 5.0]}})
    seen = {}
    monkeypatch.setattr(pipeline, "_account_of", lambda u: {"id": "A"})
    monkeypatch.setattr(metrics, "posted_at", lambda u: datetime(2026, 12, 1, tzinfo=timezone.utc))
    monkeypatch.setattr(metrics, "youtube_retention", lambda *a, **kw: seen.update(kw) or {"available": False})
    u = store.put("upload", {"clip_id": c["id"], "video_id": "v"})
    pipeline._retention(u, {})
    assert seen.get("body") == [1.0, 5.0]


# ---------- deferred items (plan 2026-12-09-music-maker-deferred-items) ----------

def test_rename_a_bumper_whose_picture_was_deleted(api):
    pic = _asset("image", "logo_gone")
    b = api.post("/api/bumpers", json={"name": "A", "kind": "outro", "visual": {"asset_id": pic["id"]}}).json()
    store.delete("asset", pic["id"])
    r = api.patch(f"/api/bumpers/{b['id']}", json={"name": "B", "d": 3})
    assert r.status_code == 200 and r.json()["name"] == "B" and r.json()["visual"] == {"asset_id": pic["id"]}
    assert api.patch(f"/api/bumpers/{b['id']}", json={"visual": {"asset_id": pic["id"]}}).status_code == 400  # picked again: checked


def test_preview_is_written_beside_and_moved_in_whole(api, monkeypatch):
    import re

    from reelwright import config, media
    o = api.post("/api/bumpers", json={"name": "End", "kind": "outro", "visual": CARD, "d": 1}).json()
    outs, real = [], media.bumper_clip
    monkeypatch.setattr(media, "bumper_clip", lambda *a, **kw: (outs.append(a[4]), real(*a, **kw)))
    assert api.get(f"/api/bumpers/{o['id']}/preview").status_code == 200
    assert not re.fullmatch(rf"{o['id']}-\w+\.mp4", outs[0].name)  # never the file another request may be serving
    assert [f.name for f in (config.DATA / "cache" / "bumpers").iterdir() if o["id"] in f.name] == \
        [f.name for f in (config.DATA / "cache" / "bumpers").glob(f"{o['id']}-*.mp4")]  # nothing left beside it


def test_a_silent_clip_with_an_outro_is_not_flagged_for_its_sound(monkeypatch):
    p = _project()
    _rules(outro=_card("outro", d=1.0)["id"])
    _fake_render(monkeypatch, audio=False)  # a clip with no sound at all: the join gives it a silent track
    exp, _ = _export(_clip(p))
    assert "no_hook" not in {x["code"] for x in exp["qa"] or []}


def test_an_overlay_intro_lasts_its_length_in_the_output():
    from reelwright import media
    b = bumpers.clean({"name": "i", "kind": "intro", "mode": "overlay", "visual": CARD, "d": 1.0})
    keeps = [(10.0, 10.4), (11.0, 14.0)]  # a cut 0.4-1.0 s into the clip, played at 2x
    o = bumpers.overlays(b, 4.0, 10.0, keeps, 2.0)[0]
    a, z = media.overlay_window(o["t"], o["d"], 10.0, keeps, 2.0)
    assert abs((z - a) - 1.0) < 0.01
    assert bumpers.overlays(b, 4.0)[0]["d"] == 1.0  # no cuts, normal speed: as before
    assert bumpers.overlays(b, 0.6, 10.0, [(10.0, 10.6)], 1.0)[0]["d"] == 0.6  # never past the clip's end


def test_concat_copies_parts_that_match_and_encodes_the_rest(tmp_path, monkeypatch):
    from reelwright import media
    b = bumpers.clean({"name": "o", "kind": "outro", "visual": CARD, "d": 1})
    a1, a2, big = tmp_path / "a1.mp4", tmp_path / "a2.mp4", tmp_path / "big.mp4"
    for f, size in ((a1, (540, 960)), (a2, (540, 960)), (big, (720, 1280))):
        media.bumper_clip(b, None, None, None, f, size, 30, False, [])
    encodes, real = [], media._encode
    monkeypatch.setattr(media, "_encode", lambda *a, **kw: (encodes.append(1), real(*a, **kw)))
    out = tmp_path / "joined.mp4"
    media.concat([a1, a2], out, (540, 960), fps=30)
    m = media.probe(out)
    assert not encodes and abs(m["duration"] - 2.0) < 0.15 and m["has_audio"] and (m["width"], m["height"]) == (540, 960)
    media.concat([a1, big], out, (540, 960), fps=30)
    assert encodes and (media.probe(out)["width"], media.probe(out)["height"]) == (540, 960)
    assert not [f for f in tmp_path.iterdir() if f.name.startswith(".")]  # no list or temp file left


def test_a_montage_credits_its_parts_overlay_intro_not_their_outros(monkeypatch):
    from reelwright import assets
    p = _project()
    assets.ASSETS.mkdir(parents=True, exist_ok=True)
    snd = {}
    for k, f in (("intro", 330), ("outro", 550)):
        snd[k] = store.put("asset", {"kind": "sound", "name": k, "file": f"cc_{k}.m4a", "tags": [],
                                     "source": {"licence": "cc-by", "attribution_text": f"{k.title()} tune by Someone (CC BY)"}})
        _ff("-f", "lavfi", "-i", f"sine=f={f}:r=48000:d=2", "-c:a", "aac", str(assets.path(snd[k])))
    _rules(intro=_card("intro", d=1.0, mode="overlay", sound_asset_id=snd["intro"]["id"])["id"],
           outro=_card("outro", d=1.0, sound_asset_id=snd["outro"]["id"])["id"])
    _fake_render(monkeypatch)
    a, b = _clip(p), _clip(p)
    mont = store.put("clip", {"project_id": p["id"], "start": 0.0, "end": 8.0, "title": "m", "parts": [a["id"], b["id"]],
                              "edit": {"aspect": "9:16", "intro": "none", "outro": "none"}, "rev": 1})
    _export(mont)  # each part's intro is drawn inside its body, which the montage keeps; its outro is cut off
    credits = assets.attributions(store.get("clip", mont["id"]))
    assert "Intro tune by Someone" in credits and "Outro tune" not in credits


def test_concat_reencodes_when_the_copy_cannot_be_judged_or_fails(tmp_path, monkeypatch):
    from reelwright import media
    b = bumpers.clean({"name": "o", "kind": "outro", "visual": CARD, "d": 1})
    a1, a2, out = tmp_path / "a1.mp4", tmp_path / "a2.mp4", tmp_path / "joined.mp4"
    for f in (a1, a2):
        media.bumper_clip(b, None, None, None, f, (540, 960), 30, False, [])
    odd = [{"codec_type": "video", "width": 540, "height": 960, "r_frame_rate": "0/0"}, {"codec_type": "audio"}]
    with monkeypatch.context() as m:
        m.setattr(media, "_streams", lambda f: odd)  # a probe that reports no frame rate
        media.concat([a1, a2], out, (540, 960), fps=30)
    assert abs(media.probe(out)["duration"] - 2.0) < 0.15
    out.unlink()
    real = media._run

    def run(args, *a, **kw):
        if "concat" in args and "copy" in args:
            raise RuntimeError("the copy failed")
        return real(args, *a, **kw)
    monkeypatch.setattr(media, "_run", run)
    media.concat([a1, a2], out, (540, 960), fps=30)
    assert abs(media.probe(out)["duration"] - 2.0) < 0.15
    assert not [f for f in tmp_path.iterdir() if f.name.startswith(".")]


def test_a_preview_another_request_just_made_is_served(api, monkeypatch):
    import re
    import shutil
    from pathlib import Path

    from reelwright import routes_bumpers
    o = api.post("/api/bumpers", json={"name": "End", "kind": "outro", "visual": CARD, "d": 1}).json()
    real = routes_bumpers.os.replace

    def busy(src, dst):  # Windows: the other request's copy is in place and being streamed, so it can't be replaced
        if not re.fullmatch(rf"{o['id']}-\w+\.mp4", Path(dst).name):
            return real(src, dst)  # the render's own steps
        shutil.copyfile(src, dst)
        raise PermissionError(13, "The process cannot access the file because it is being used by another process")
    monkeypatch.setattr(routes_bumpers.os, "replace", busy)
    r = api.get(f"/api/bumpers/{o['id']}/preview")
    assert r.status_code == 200 and len(r.content) > 1000


def test_card_text_keeps_braces_and_backslashes():
    from reelwright import media
    BS, WJ = "\\", "⁠"
    assert media._ass_text(f"{{{BS}b1}} 50% off{BS}N now\nhere") == f"{BS}{{{BS}{WJ}b1{BS}}} 50% off{BS}{WJ}N now here"
