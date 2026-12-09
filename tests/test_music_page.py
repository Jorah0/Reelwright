"""The Music page (#/music) end to end: a real Reelwright on a temporary library and a free port, driven in headless
Chromium. Skipped when Playwright or its Chromium isn't installed (pip install -r requirements-dev.txt &&
python -m playwright install chromium)."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parent.parent
# A project with one clip (no video file: the Editor's Audio section doesn't need one), made in the server's data folder
# before it starts; prints {"pid", "cid"}.
SEED = """
import json
from reelwright import config, pipeline, store
config.save({"retention_mode": "off"})  # chosen: the first-run "save disk space?" dialog would cover the page mid-test
p = store.put("project", {"name": "m", "status": "ready", "meta": {"duration": 120.0, "width": 1920, "height": 1080, "has_audio": True}})
pipeline.pdir(p["id"]).mkdir(parents=True, exist_ok=True)
pipeline.save_json(p["id"], "transcript.json", {"segments": []})
c = pipeline.new_clip(p["id"], {"start": 10.0, "end": 30.0, "title": "c", "score": 50}, source="ai")
# a 2-bar loop at 120 BPM: a short click on every beat, for the sample track
import math, struct, tempfile, wave
from pathlib import Path
from reelwright import assets
loop = Path(tempfile.mkdtemp()) / "loop.wav"
with wave.open(str(loop), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000)
    w.writeframes(b"".join(struct.pack("<h", int(20000 * math.sin(i / 48000 * 2 * math.pi * 880)) if i % 24000 < 960 else 0)
                           for i in range(48000 * 4)))
a = assets.add(loop, "loop.wav", "Click loop", ["loop"])
store.update("asset", a["id"], {"music": {"bpm": 120}})
assets.ensure_builtins()  # made here, not on the first /api/assets during a test (25 s on a busy machine)
print(json.dumps({"pid": p["id"], "cid": c["id"], "loop": a["id"]}))
"""


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "REELWRIGHT_DATA": str(tmp_path_factory.mktemp("rw-music-page")), "REELWRIGHT_PORT": str(port),
           "REELWRIGHT_NO_BROWSER": "1"}
    ids = json.loads(subprocess.run([sys.executable, "-c", SEED], cwd=ROOT, env=env, capture_output=True, text=True,
                                    check=True).stdout.strip().splitlines()[-1])
    proc = subprocess.Popen([sys.executable, "-m", "reelwright"], cwd=ROOT, env=env, stdout=subprocess.PIPE, text=True)
    try:
        line = proc.stdout.readline()
        assert line.startswith("Reelwright: "), line
        url = line.split(" ", 1)[1].strip()
        token = url.split("rw_token=", 1)[1]
        base = f"http://127.0.0.1:{port}/"
        for _ in range(100):
            try:
                urllib.request.urlopen(base, timeout=2)
                break
            except OSError:
                time.sleep(0.2)

        def call(path, body=None, method=None):
            req = urllib.request.Request(base + path.lstrip("/"), data=None if body is None else json.dumps(body).encode(),
                                         headers={"X-Reelwright-Token": token, "Content-Type": "application/json"},
                                         method=method or ("POST" if body is not None else "GET"))
            return json.loads(urllib.request.urlopen(req, timeout=10).read())

        yield {"url": url, "base": base, "call": call, **ids}
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(scope="module")
def page(app):
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True, args=["--autoplay-policy=no-user-gesture-required"])
        except Exception as e:
            pytest.skip(f"chromium not available: {str(e).splitlines()[0]}")
        pg = browser.new_page()
        pg.set_default_timeout(15000)
        errors: list[str] = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(app["url"])  # the launch link: swapped for the session cookie
        pg.wait_for_selector("nav a[data-nav=music]")
        pg.errors = errors
        yield pg
        browser.close()


def test_nav_shows_music_and_a_template_opens_the_editor(page, app):
    assert app["call"]("/api/settings")["retention_mode"] == "off"  # the seed reached this sandbox: no first-run dialog
    link = page.locator("nav a[data-nav=music]")
    assert link.inner_text().strip() == "♫\nMusic" or "Music" in link.inner_text()
    link.click()
    page.locator("[data-new=trap]").click()
    page.wait_for_selector(".mu-grid .mu-cell")
    assert page.locator(".mu-cell.on").count() > 0  # the template's pattern is drawn
    assert "/music/" in page.url
    assert page.errors == []


def test_song_name_is_shown_as_text(page, app):
    app["call"]("/api/music/songs", {"name": "<b>x</b>"})
    page.evaluate("location.hash = '#/music'")
    page.wait_for_selector(".mu-song")
    assert "<b>x</b>" in page.locator(".mu-list").inner_text()
    assert "x" not in [t.strip() for t in page.locator(".mu-list b").all_inner_texts()]  # no real <b>x</b> element


def test_a_grid_click_is_saved(page):
    page.evaluate("location.hash = '#/music'")
    page.locator("[data-new=house]").click()
    page.wait_for_selector(".mu-grid .mu-cell")
    cell = page.locator(".mu-grid .mu-cell:not(.on):not(.tail)").first
    r, s = cell.get_attribute("data-r"), cell.get_attribute("data-s")
    with page.expect_response(lambda res: "/api/music/songs/" in res.url and res.request.method == "PATCH"):
        cell.click()
    page.reload()
    page.wait_for_selector(".mu-grid .mu-cell")
    assert "on" in page.locator(f".mu-grid .mu-cell[data-r='{r}'][data-s='{s}']").get_attribute("class").split()


def test_play_moves_the_playhead_then_stops(page):
    page.locator("#mu-play").click()
    page.wait_for_function("document.querySelector('.mu-playhead') && document.querySelector('.mu-playhead').style.left !== ''"
                           " && parseFloat(document.querySelector('.mu-playhead').style.left) > 0")
    page.locator("#mu-play").click()  # stop
    assert page.locator("#mu-play").get_attribute("aria-label") == "Play"
    assert page.errors == []


def test_export_files_the_song_in_the_media_library(page, app):
    with page.expect_response(lambda res: res.url.endswith("/export") and res.request.method == "POST", timeout=60000) as r:
        page.locator("#mu-export").click()
    assert r.value.ok, r.value.text()
    page.locator("#toasts .toast", has_text="media library").wait_for()
    assets = app["call"]("/api/assets")
    mine = [a for a in assets if (a.get("source") or {}).get("provider") == "reelwright-music"]
    assert len(mine) == 1 and mine[0]["music"]["bpm"] == 124  # house


def _clip(app):
    return next(c for c in app["call"](f"/api/projects/{app['pid']}")["clips"] if c["id"] == app["cid"])


def test_pick_library_music_then_fit_it_to_the_clip(page, app):
    page.evaluate(f"location.hash = '#/editor/{app['pid']}'")
    page.locator(f".clip[data-id='{app['cid']}']").click()
    page.locator(".tabs button[data-tab=edit]").click()
    page.locator("[data-act=musiclib]").click()
    row = page.locator(".mlib-row").first  # own music first
    assert "BPM" in row.inner_text() and "Drop" in row.inner_text()
    row.click()
    page.locator("#toasts .toast", has_text="Music added").wait_for()
    e = _clip(app)["edit"]
    assert e["music"].startswith("music/") and e["music_in"] == 0 and e["music_meta"]["bpm"] == 124
    strip = page.locator("#ed-snip")
    strip.wait_for()
    assert strip.locator(".ed-snip-sec", has_text="Drop").count() == 1  # section markers from the song
    page.locator("#ed-fitsec").select_option("Drop")
    with page.expect_response(lambda r: r.url.endswith("/music/fit")):
        page.locator("[data-act=musicfit]").click()
    assert abs(_clip(app)["edit"]["music_in"] - 8 * 4 * 60 / 124) < 0.01  # the drop starts the clip (no peak: offset 0)
    assert page.errors == []


def test_make_an_outro_and_it_becomes_the_default(page, app):
    page.evaluate("location.hash = '#/music'")
    page.locator("[data-bnew=outro]").click()
    m = page.locator(".modal")
    m.locator("#bp-name").fill("Thanks card")
    m.locator("#bp-text").fill("Thanks for watching <3")
    with page.expect_response(lambda r: r.url.endswith("/api/bumpers") and r.request.method == "POST"):
        m.locator("#bp-save").click()
    card = page.locator(".bp-card", has_text="Thanks card")
    card.wait_for()
    assert "Outro" in card.inner_text()
    rules = app["call"]("/api/bumpers/rules")
    bid = rules["outro"]
    assert bid and app["call"]("/api/bumpers")[0]["visual"]["text"] == "Thanks for watching <3"  # outro on by default
    assert page.locator("#bp-def-outro").input_value() == bid
    page.locator("#bp-def-outro").select_option("")  # the creator turns the default off
    for _ in range(50):
        if app["call"]("/api/bumpers/rules")["outro"] is None:
            break
        time.sleep(0.1)
    assert app["call"]("/api/bumpers/rules")["outro"] is None
    page.locator("#bp-def-outro").select_option(bid)
    for _ in range(50):
        if app["call"]("/api/bumpers/rules")["outro"] == bid:
            break
        time.sleep(0.1)
    assert page.errors == []


def test_editor_picks_none_for_the_outro_and_it_is_saved(page, app):
    page.evaluate(f"location.hash = '#/editor/{app['pid']}'")
    page.locator(f".clip[data-id='{app['cid']}']").click()
    page.locator(".tabs button[data-tab=edit]").click()
    sel = page.locator("select[data-k=outro]")
    sel.wait_for()
    assert "Automatic (Thanks card)" in sel.inner_text()  # the default outro (made in the test above)
    with page.expect_response(lambda r: f"/api/clips/{app['cid']}" in r.url and r.request.method == "PATCH"):
        sel.select_option("none")
    assert _clip(app)["edit"]["outro"] == "none"
    assert page.locator("text=Added when the clip renders").count() >= 1
    assert page.errors == []


def _song_id(page):
    return page.url.rsplit("/music/", 1)[1]


def test_add_a_sample_track_chopped_into_slices(page, app):
    page.evaluate("location.hash = '#/music'")
    page.locator("[data-new='']").click()
    page.wait_for_selector("#mu-mix [data-addtrack=sample]")
    page.locator("[data-addtrack=sample]").click()
    m = page.locator(".modal")
    m.locator("#smp-asset").select_option(app["loop"])
    assert m.locator("#smp-bpm").input_value() == "120"  # from the sound's music.bpm
    m.locator("#smp-chop").select_option("beat")
    with page.expect_response(lambda r: "/api/music/songs/" in r.url and r.request.method == "PATCH"):
        m.locator("#smp-add").click()
    t = next(x for x in app["call"](f"/api/music/songs/{_song_id(page)}")["tracks"] if x["kind"] == "sample")
    assert t["asset_id"] == app["loop"] and t["src_bpm"] == 120
    assert t["slices"] == [0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5]  # 4 s chopped on every beat
    assert len(t["patterns"]["p1"]["notes"]) == 8 and t["patterns"]["p1"]["steps"] == 32
    assert page.locator(".mu-rl", has_text="Slice 2 · 0.50 s").count() == 1
    page.locator(".mu-rl", has_text="Slice 2").click()  # previews the slice
    assert "Click loop" in page.locator(".mu-strip.sel").inner_text()
    assert page.errors == []


def test_missing_sample_sound_is_shown(page, app):
    s = app["call"]("/api/music/songs", {"name": "Gone"})
    app["call"](f"/api/music/songs/{s['id']}", {"tracks": [{"id": "t1", "name": "Vox", "kind": "sample", "asset_id": "deleted0000",
                                                           "slices": [0, 0.5], "patterns": {"p1": {"steps": 16, "notes": [{"s": 0, "p": 1, "l": 2}]}}}]},
                method="PATCH")
    page.evaluate(f"location.hash = '#/music/{s['id']}'")
    page.locator(".mu-strip", has_text="Missing sound").wait_for()
    page.locator("#mu-play").click()  # plays silence for it, no error
    page.locator("#mu-play").click()
    assert page.errors == []


def _auto(app, sid):
    return app["call"](f"/api/music/songs/{sid}")["tracks"][0]["auto"]


def test_automation_point_added_moved_and_saved(page, app):
    page.evaluate("location.hash = '#/music'")
    page.locator("[data-new='']").click()
    page.locator("#mu-mix [data-addtrack=synth]").click()
    page.locator("[data-autotog]").first.click()
    lane = page.locator(".mu-alane").first
    box, bars = lane.bounding_box(), int(page.locator("#mu-bars").input_value())
    bw = box["width"] / bars
    with page.expect_response(lambda r: "/api/music/songs/" in r.url and r.request.method == "PATCH"):
        lane.click(position={"x": 2.25 * bw + 1, "y": box["height"] * (1 - 0.8 / 1.5)})  # bar 3 beat 2, volume 0.8
    pt = page.locator(".mu-apt")
    sid = _song_id(page)
    [[step, v]] = _auto(app, sid)["vol"]
    assert step == 36 and abs(v - 0.8) < 0.03  # a click is as exact as a screen pixel
    assert pt.get_attribute("aria-label") == f"Volume {v:.2f} at bar 3 beat 2"
    pt.focus()
    page.keyboard.press("ArrowUp")
    with page.expect_response(lambda r: "/api/music/songs/" in r.url and r.request.method == "PATCH"):
        page.keyboard.press("ArrowRight")
    assert page.locator(".mu-apt").get_attribute("aria-label") == f"Volume {v + 0.05:.2f} at bar 3 beat 3"
    assert _auto(app, sid) == {"vol": [[40, round(v + 0.05, 2)]]}
    assert page.locator("#mu-mix input[data-k=vol]").first.is_disabled()  # the knob gives way to the lane
    with page.expect_response(lambda r: "/api/music/songs/" in r.url and r.request.method == "PATCH"):
        page.keyboard.press("Delete")
    assert page.locator(".mu-apt").count() == 0 and _auto(app, sid) == {}
    assert page.errors == []


def test_automation_lane_works_from_the_keyboard(page, app):
    # the song above, its lane open and empty: focus is back on the lane after the last point went
    assert page.evaluate("document.activeElement.classList.contains('mu-alane')")
    with page.expect_response(lambda r: "/api/music/songs/" in r.url and r.request.method == "PATCH"):
        page.keyboard.press("Enter")  # a point at bar 1, at the knob's value
    assert page.locator(".mu-apt").get_attribute("aria-label") == "Volume 0.80 at bar 1 beat 1"
    assert page.evaluate("document.activeElement.classList.contains('mu-apt')")
    assert _auto(app, _song_id(page)) == {"vol": [[0, 0.8]]}


def test_lane_click_places_the_block_on_the_bar_under_the_pointer(page, app):
    lane = page.locator(".mu-lane").first  # the synth track of the song above (the page is zoomed: screen px != CSS px)
    box, bars = lane.bounding_box(), int(page.locator("#mu-bars").input_value())
    with page.expect_response(lambda r: "/api/music/songs/" in r.url and r.request.method == "PATCH"):
        lane.click(position={"x": 5.5 * box["width"] / bars, "y": box["height"] / 2})
    assert app["call"](f"/api/music/songs/{_song_id(page)}")["arrangement"][0]["bar"] == 5
    assert page.errors == []
