"""Crossover with Mirradeck (Channel Mirror): a rendered clip goes there through its channelmirror:// link, and its files
come here through Reelwright's own reelwright:// link (registered for this Windows user, read by desktop.py)."""
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

os.environ["REELWRIGHT_DATA"] = os.environ.get("REELWRIGHT_DATA") or tempfile.mkdtemp()

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from reelwright import desktop, mirradeck, pipeline, server, store  # noqa: E402


def _opened(monkeypatch, installed=True):
    seen = []
    monkeypatch.setattr(mirradeck, "installed", lambda: installed)
    monkeypatch.setattr(mirradeck, "_open", seen.append)
    return seen


# ---------- out: Reelwright -> Mirradeck ----------

def test_the_link_is_the_one_mirradeck_reads(tmp_path):
    f = tmp_path / "clip one.mp4"
    link = mirradeck.cm_link("soundboard", [f])
    u = urlsplit(link)
    assert (u.scheme, u.netloc) == ("channelmirror", "open")
    assert parse_qs(u.query) == {"to": ["soundboard"], "file": [str(f)]}  # Mirradeck's link_parse reads exactly these


def test_send_checks_target_files_and_that_mirradeck_is_installed(tmp_path, monkeypatch):
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    seen = _opened(monkeypatch)
    with pytest.raises(ValueError, match="destination"):
        mirradeck.send("format_c", [f])
    with pytest.raises(ValueError, match="not there"):
        mirradeck.send("music", [tmp_path / "gone.mp4"])
    with pytest.raises(ValueError, match="this PC"):
        mirradeck.send("music", [Path(r"\\server\share\a.mp4")])
    assert not seen
    mirradeck.send("music", [f])
    assert seen == [mirradeck.cm_link("music", [f.resolve()])]
    seen = _opened(monkeypatch, installed=False)
    with pytest.raises(LookupError, match="Mirradeck"):
        mirradeck.send("music", [f])
    assert not seen


def _rendered_clip():
    p = pipeline.new_project("md")
    c = pipeline.new_clip(p["id"], {"start": 0.0, "end": 5.0, "title": "Clip"})
    (pipeline.pdir(p["id"]) / "clip.mp4").write_bytes(b"video")
    return store.update("clip", c["id"], fn=lambda d: d.update(export={"status": "done", "rev": d["rev"], "file": "clip.mp4"}))


def test_a_rendered_clip_is_sent_and_an_unrendered_one_is_refused(monkeypatch):
    seen = _opened(monkeypatch)
    c, client = _rendered_clip(), TestClient(server.app, base_url=f"http://127.0.0.1:{server.PORT}")
    assert client.get("/api/mirradeck").json() == {"installed": True, "targets": mirradeck.TARGETS}
    assert client.post(f"/api/clips/{c['id']}/mirradeck", json={"to": "soundboard"}).status_code == 200
    assert seen and parse_qs(urlsplit(seen[0]).query)["file"] == [str((pipeline.pdir(c["project_id"]) / "clip.mp4").resolve())]
    assert client.post(f"/api/clips/{c['id']}/mirradeck", json={"to": "nope"}).status_code == 400
    store.update("clip", c["id"], fn=lambda d: d.update(rev=d["rev"] + 1))  # edited since: the render is stale
    r = client.post(f"/api/clips/{c['id']}/mirradeck", json={"to": "soundboard"})
    assert r.status_code == 409 and "Render" in r.json()["detail"]
    _opened(monkeypatch, installed=False)
    assert client.post(f"/api/clips/{c['id']}/mirradeck", json={"to": "music"}).status_code == 409


# ---------- in: Mirradeck -> Reelwright ----------

def test_incoming_links_carry_only_local_video_files():
    assert mirradeck.parse(r"reelwright://open?file=C%3A%5CRec%5Ca.mkv&file=D:/b.mp4") == [Path(r"C:\Rec\a.mkv"), Path("D:/b.mp4")]
    for bad, why in ((r"https://open?file=C:\a.mp4", "reelwright://"), (r"reelwright://open", "no video"),
                     (r"reelwright://open?file=\\server\share\a.mp4", "this PC"), (r"reelwright://open?file=C:\a.exe", "video"),
                     ("reelwright://open?" + "&".join([r"file=C:\a.mp4"] * 21), "Too many")):
        with pytest.raises(ValueError, match=why):
            mirradeck.parse(bad)
    assert mirradeck.link_arg(["reelwright://open?file=C:/a.mp4"]) == "reelwright://open?file=C:/a.mp4"
    assert mirradeck.link_arg(["--minimized"]) is None
    # Windows starts us with the link as the only argument: a link with a " in it splits into more, so it is ignored
    assert mirradeck.link_arg(["reelwright://open?file=C:/a.mp4", "--minimized"]) is None


def test_a_link_adds_videos_only_after_the_user_says_yes(monkeypatch):
    asked, sent = [], []
    monkeypatch.setattr(desktop, "hand_over", lambda port, files: (sent.append(files), {"added": [], "skipped": []})[1])
    monkeypatch.setattr(desktop, "_alert", lambda *a: None)
    for answer in (False, True):
        monkeypatch.setattr(desktop, "_ask", lambda text, a=answer: (asked.append(text), a)[1])
        desktop._take(38765, [Path(r"C:\Rec\a.mkv")])
    assert "a.mkv" in asked[0] and len(sent) == 1  # "No" added nothing


def test_the_link_is_registered_for_this_user_only(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows registry")
    import winreg
    key = rf"Software\Classes\reelwright-test-{os.getpid()}"
    try:
        mirradeck.register(r"C:\Apps\Reelwright\Reelwright.exe", key)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            assert winreg.QueryValueEx(k, "URL Protocol")[0] == ""
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key + r"\shell\open\command") as k:
            assert winreg.QueryValueEx(k, "")[0] == r'"C:\Apps\Reelwright\Reelwright.exe" "%1"'
        assert mirradeck.registered(key) == r'"C:\Apps\Reelwright\Reelwright.exe" "%1"'
    finally:
        for sub in (r"\shell\open\command", r"\shell\open", r"\shell", ""):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key + sub)
            except OSError:
                pass


def test_the_desktop_hands_linked_files_to_the_running_app_without_autopilot(monkeypatch):
    sent = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return json.dumps({"added": [{"id": "p1"}], "skipped": []}).encode()

    monkeypatch.setattr(desktop.urllib.request, "urlopen", lambda req, timeout=0: (sent.append(req), Resp())[1])
    out = desktop.hand_over(38765, [Path(r"C:\Rec\a.mkv")])
    req = sent[0]
    assert req.full_url == "http://127.0.0.1:38765/api/projects/paths" and req.get_method() == "POST"
    assert json.loads(req.data) == {"paths": [r"C:\Rec\a.mkv"]}  # no autopilot: a link never starts paid AI work
    assert req.get_header("Content-type") == "application/json" and out["added"]
