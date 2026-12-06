"""Automatic dependency installs (deps.py): the pinned LGPL ffmpeg, yt-dlp updates (a verified PyPI wheel when frozen, pip from
source), a source checkout's missing packages, the WebView2 runtime and Ollama. No test touches the real network."""
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

os.environ["REELWRIGHT_DATA"] = os.environ.get("REELWRIGHT_DATA") or tempfile.mkdtemp()

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from reelwright import config, deps, desktop, doctor, media, pipeline, server, store  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class Reply(io.BytesIO):
    """A urlopen() response: read(n) semantics, a final url (after redirects)."""
    def __init__(self, body: bytes, url: str = "https://example.com/x"):
        super().__init__(body)
        self.url, self.headers = url, {"Content-Length": str(len(body))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def serve(monkeypatch, routes: dict):
    """urlopen answers from {url: body | (body, final_url)}; records what was asked."""
    asked = []

    def urlopen(url, timeout=None):
        url = getattr(url, "full_url", url)
        asked.append(url)
        body = routes[url]
        return Reply(*body) if isinstance(body, tuple) else Reply(body, url)
    monkeypatch.setattr(deps.urllib.request, "urlopen", urlopen)
    return asked


@pytest.fixture
def data(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA", tmp_path)
    return tmp_path


# ---------- the shared capped, verified download ----------

def test_download_refuses_a_checksum_mismatch_and_leaves_nothing(monkeypatch, tmp_path):
    serve(monkeypatch, {"https://h.example/f": b"tampered"})
    dest = tmp_path / "d" / "f.bin"
    with pytest.raises(RuntimeError, match="SHA-256"):
        deps.download("https://h.example/f", dest, 1 << 20, sha256="0" * 64)
    assert not dest.exists() and not list(dest.parent.glob("*"))  # no file, no .part
    good = hashlib.sha256(b"ok").hexdigest()
    serve(monkeypatch, {"https://h.example/f": b"ok"})
    assert deps.download("https://h.example/f", dest, 1 << 20, sha256=good).read_bytes() == b"ok"


def test_download_is_size_capped_and_https_only(monkeypatch, tmp_path):
    serve(monkeypatch, {"https://h.example/big": b"x" * 5000,
                        "https://h.example/redir": (b"x", "http://evil.example/x")})
    with pytest.raises(RuntimeError, match="too big"):
        deps.download("https://h.example/big", tmp_path / "big", 1000)
    with pytest.raises(RuntimeError, match="https"):
        deps.download("https://h.example/redir", tmp_path / "r", 1000)  # redirected off https
    with pytest.raises(RuntimeError, match="https"):
        deps.download("http://h.example/big", tmp_path / "p", 1000)
    assert not list(tmp_path.iterdir())


# ---------- ffmpeg ----------

def _ffzip(extra=()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in ("ffmpeg", "ffprobe", "ffplay"):
            z.writestr(f"ffmpeg-x-win64-lgpl/bin/{n}.exe", n)
        z.writestr("ffmpeg-x-win64-lgpl/LICENSE.txt", "LGPL")
        z.writestr("ffmpeg-x-win64-lgpl/doc/ffmpeg.html", "doc")
        for name in extra:
            z.writestr(name, "evil")
    return buf.getvalue()


def test_ffmpeg_install_verifies_the_pin_extracts_only_the_tools_and_switches_media(monkeypatch, data):
    body = _ffzip(extra=("../../evil.exe", "x/bin/../../ffmpeg.exe"))
    serve(monkeypatch, {deps.LGPL_URL: body})
    monkeypatch.setattr(deps, "ffmpeg_works", lambda exe: True)
    monkeypatch.setattr(deps, "LGPL_SHA256", "0" * 64)
    with pytest.raises(RuntimeError, match="SHA-256"):
        deps.install_ffmpeg()
    folder = data / "tools" / "ffmpeg"
    assert not folder.exists() and not list((data / "tools").glob("*"))  # nothing unverified is kept
    monkeypatch.setattr(deps, "LGPL_SHA256", hashlib.sha256(body).hexdigest())
    monkeypatch.setattr(media, "FFMPEG", media.FFMPEG)
    monkeypatch.setattr(media, "FFPROBE", media.FFPROBE)
    deps.install_ffmpeg()
    assert sorted(p.name for p in folder.iterdir()) == ["FFMPEG-NOTICE.txt", "LICENSE.txt", "ffmpeg.exe", "ffprobe.exe"]
    assert (folder / "ffmpeg.exe").read_text() == "ffmpeg" and not (data / "evil.exe").exists()
    assert deps.LGPL_URL in (folder / "FFMPEG-NOTICE.txt").read_text() and "LGPL" in (folder / "FFMPEG-NOTICE.txt").read_text()
    assert media.FFMPEG == str(folder / "ffmpeg.exe") and media.FFPROBE == str(folder / "ffprobe.exe")
    assert not list((data / "tools").glob("*.zip*"))  # the zip is removed once unpacked


def test_ensure_ffmpeg_downloads_only_when_the_current_one_cannot_run(monkeypatch, data):
    installs = []
    monkeypatch.setattr(deps, "install_ffmpeg", lambda progress=None: installs.append(1) or "installed")
    monkeypatch.setattr(deps, "ffmpeg_works", lambda exe: True)
    assert "works" in deps.ensure_ffmpeg() and not installs
    monkeypatch.setattr(deps, "ffmpeg_works", lambda exe: False)
    deps.ensure_ffmpeg()
    assert installs == [1]


def test_media_finds_ffmpeg_next_to_the_app_then_path_then_the_data_folder(monkeypatch, data):
    monkeypatch.setattr(media.shutil, "which", lambda n: None)
    assert media._tool("ffmpeg") == "ffmpeg"  # nothing anywhere: the bare name (fails visibly, the doctor flags it)
    local = data / "tools" / "ffmpeg" / "ffmpeg.exe"
    local.parent.mkdir(parents=True)
    local.write_text("x")
    assert media._tool("ffmpeg") == str(local)
    monkeypatch.setattr(media.shutil, "which", lambda n: r"C:\bin\ffmpeg.exe")
    assert media._tool("ffmpeg") == r"C:\bin\ffmpeg.exe"  # PATH wins over the downloaded copy


def test_build_script_uses_the_same_pin_as_the_app():
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_exe
    assert build_exe.LGPL_URL == deps.LGPL_URL and build_exe.LGPL_SHA256 == deps.LGPL_SHA256
    assert deps.LGPL_URL.startswith("https://github.com/") and len(deps.LGPL_SHA256) == 64


# ---------- yt-dlp ----------

@pytest.fixture
def clean_ytdlp(monkeypatch):
    """Each test sees the bundled yt_dlp again afterwards (sys.path and sys.modules restored)."""
    saved = {k: v for k, v in sys.modules.items() if k == "yt_dlp" or k.startswith("yt_dlp.")}
    path = list(sys.path)
    yield
    for k in [k for k in sys.modules if k == "yt_dlp" or k.startswith("yt_dlp.")]:
        del sys.modules[k]
    sys.modules.update(saved)
    sys.path[:] = path


def _fake_ytdlp(root: Path, ver: str, broken=False) -> Path:
    d = root / "pylib" / f"yt_dlp-{ver}"
    (d / "yt_dlp").mkdir(parents=True)
    (d / "yt_dlp" / "__init__.py").write_text("raise ImportError('broken build')\n" if broken else "")
    (d / "yt_dlp" / "version.py").write_text(f"__version__ = '{ver}'\n")
    return d


def test_activate_puts_the_newest_working_download_first_and_falls_back(monkeypatch, data, clean_ytdlp):
    deps._stamp_pylib()
    old = _fake_ytdlp(data, "2099.01.01")
    bad = _fake_ytdlp(data, "2099.02.02", broken=True)
    assert deps.activate_ytdlp() == "2099.01.01"
    import yt_dlp
    assert sys.path[0] == str(old) and Path(yt_dlp.__file__).resolve().is_relative_to(old.resolve())
    assert not bad.exists()  # a download that doesn't import is removed (the next update fetches a good one)


def test_activate_uses_the_bundled_copy_when_every_download_fails(monkeypatch, data, clean_ytdlp):
    deps._stamp_pylib()
    bad = _fake_ytdlp(data, "2099.02.02", broken=True)
    assert deps.activate_ytdlp() is None
    assert str(bad) not in sys.path
    import yt_dlp.version
    assert not Path(yt_dlp.__file__).resolve().is_relative_to(data.resolve())  # the bundled one


def test_activate_drops_downloads_made_for_another_build_of_the_app(monkeypatch, data, clean_ytdlp):
    d = _fake_ytdlp(data, "2099.01.01")
    (data / "pylib" / "build.txt").write_text("another exe")
    assert deps.activate_ytdlp() is None and not d.exists()  # a new Reelwright.exe ships its own current yt-dlp


def test_activate_keeps_the_winner_and_one_older_for_rollback(monkeypatch, data, clean_ytdlp):
    deps._stamp_pylib()
    for v in ("2099.01.01", "2099.02.02", "2099.03.03"):
        _fake_ytdlp(data, v)
    assert deps.activate_ytdlp() == "2099.03.03"
    assert sorted(p.name for p in (data / "pylib").glob("yt_dlp-*")) == ["yt_dlp-2099.02.02", "yt_dlp-2099.03.03"]


def _wheel(ver: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("yt_dlp/__init__.py", "")
        z.writestr("yt_dlp/version.py", f"__version__ = '{ver}'\n")
        z.writestr(f"yt_dlp-{ver}.dist-info/METADATA", "x")
        z.writestr("../escape.py", "evil")
        z.writestr("other/__init__.py", "evil")
    return buf.getvalue()


def _pypi(ver: str, wheel: bytes, sha: str | None = None) -> dict:
    whl = f"https://files.pythonhosted.org/packages/aa/yt_dlp-{ver}-py3-none-any.whl"
    meta = {"info": {"version": ver}, "urls": [
        {"packagetype": "sdist", "filename": f"yt_dlp-{ver}.tar.gz", "url": "https://files.pythonhosted.org/x.tar.gz",
         "digests": {"sha256": "1" * 64}, "size": 10},
        {"packagetype": "bdist_wheel", "filename": f"yt_dlp-{ver}-py3-none-any.whl", "url": whl,
         "digests": {"sha256": sha or hashlib.sha256(wheel).hexdigest()}, "size": len(wheel)}]}
    return {deps.PYPI_YTDLP: json.dumps(meta).encode(), whl: wheel}


def test_frozen_update_installs_a_verified_pure_python_wheel(monkeypatch, data):
    monkeypatch.setattr(deps, "FROZEN", True)
    monkeypatch.setattr(deps, "ytdlp_version", lambda: "2026.01.01")
    body = _wheel("2099.04.04")
    serve(monkeypatch, _pypi("2099.04.04", body, sha="0" * 64))
    with pytest.raises(RuntimeError, match="SHA-256"):
        deps.update_ytdlp()
    assert not list((data / "pylib").glob("yt_dlp-*")) and not list((data / "pylib").glob("*.whl*"))
    asked = serve(monkeypatch, _pypi("2099.04.04", body))
    assert "2099.04.04" in deps.update_ytdlp()
    assert asked[0] == "https://pypi.org/pypi/yt-dlp/json" and asked[1].endswith("-py3-none-any.whl")
    d = data / "pylib" / "yt_dlp-2099.04.04"
    assert sorted(p.name for p in d.iterdir()) == ["yt_dlp"]  # only the package: no dist-info, no escapes
    assert not (data / "pylib" / "escape.py").exists() and not (data / "escape.py").exists()
    assert "up to date" in deps.update_ytdlp() or "next start" in deps.update_ytdlp()  # same version: no second copy


def test_frozen_update_refuses_a_wheel_that_is_not_pure_python_or_not_on_pypi(monkeypatch, data):
    monkeypatch.setattr(deps, "FROZEN", True)
    monkeypatch.setattr(deps, "ytdlp_version", lambda: "2026.01.01")
    routes = _pypi("2099.04.04", _wheel("2099.04.04"))
    meta = json.loads(routes[deps.PYPI_YTDLP])
    meta["urls"][1]["filename"] = "yt_dlp-2099.04.04-cp314-win_amd64.whl"
    serve(monkeypatch, {deps.PYPI_YTDLP: json.dumps(meta).encode()})
    with pytest.raises(RuntimeError, match="wheel"):
        deps.update_ytdlp()
    meta["urls"][1]["filename"], meta["urls"][1]["url"] = "yt_dlp-2099.04.04-py3-none-any.whl", "https://evil.example/y.whl"
    serve(monkeypatch, {deps.PYPI_YTDLP: json.dumps(meta).encode()})
    with pytest.raises(RuntimeError, match="wheel"):
        deps.update_ytdlp()


def test_frozen_update_skips_when_pypi_has_nothing_newer(monkeypatch, data):
    monkeypatch.setattr(deps, "FROZEN", True)
    monkeypatch.setattr(deps, "ytdlp_version", lambda: "2099.04.04")
    asked = serve(monkeypatch, _pypi("2099.04.04", _wheel("2099.04.04")))
    assert "up to date" in deps.update_ytdlp() and len(asked) == 1  # no wheel download


def test_source_update_runs_pip_in_the_running_interpreter(monkeypatch):
    monkeypatch.setattr(deps, "FROZEN", False)
    runs = []
    monkeypatch.setattr(deps.subprocess, "run", lambda argv, **k: runs.append((argv, k)) or
                        type("R", (), {"returncode": 0, "stdout": "ok", "stderr": ""})())
    deps.update_ytdlp()
    assert runs[0][0] == [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"] and not runs[0][1].get("shell")


def test_auto_update_runs_when_older_than_60_days_at_most_once_a_day_and_obeys_the_setting(monkeypatch, data):
    queued = []
    monkeypatch.setattr(deps, "queue_job", queued.append)
    monkeypatch.setattr(deps, "ytdlp_version", lambda: time.strftime("%Y.%m.%d"))
    assert not deps.auto_update_ytdlp() and not queued  # fresh: no network at all
    monkeypatch.setattr(deps, "ytdlp_version", lambda: "2020.01.01")
    config.save({"auto_update_ytdlp": False})
    assert not deps.auto_update_ytdlp() and not queued
    config.save({"auto_update_ytdlp": True})
    assert deps.auto_update_ytdlp() and queued == ["ytdlp"]
    assert not deps.auto_update_ytdlp() and queued == ["ytdlp"]  # checked today already
    stamp = data / "pylib" / "checked"
    os.utime(stamp, (time.time() - 2 * 86400, time.time() - 2 * 86400))
    assert deps.auto_update_ytdlp() and queued == ["ytdlp", "ytdlp"]


def test_auto_update_never_runs_in_the_demo_sandbox(monkeypatch, data):
    """The demo (and scripts/mobile_test.py through it) runs on a fresh temporary data folder: its once-a-day stamp was always
    new, so every run pip-upgraded yt-dlp in the developer's own Python."""
    monkeypatch.setattr(deps, "queue_job", lambda a: pytest.fail("queued an update in the demo"))
    monkeypatch.setattr(deps, "ytdlp_version", lambda: "2020.01.01")
    monkeypatch.setattr(config, "DEMO", True)
    assert not deps.auto_update_ytdlp()


def test_a_package_older_than_its_pin_counts_as_missing(monkeypatch):
    real = deps.importlib.metadata.version
    monkeypatch.setattr(deps.importlib.metadata, "version", lambda n: "0.100.0" if n == "fastapi" else real(n))
    assert deps.missing_requirements() == [next(r for r in deps.runtime_requirements(
        (ROOT / "requirements.txt").read_text("utf-8")) if r.startswith("fastapi"))]
    assert deps.meets("segno==1.6.6", "1.6.6") and not deps.meets("segno==1.6.6", "1.6.7")
    assert deps.meets("fastapi>=0.136,<1", "0.136.2") and not deps.meets("fastapi>=0.136,<1", "1.0.0")
    assert deps.meets("yt-dlp>=2026.6.9", "2026.11.23") and not deps.meets("pydantic>=2.13,<3", "2.9.1")


def test_auto_update_setting_defaults_on():
    assert config.DEFAULTS["auto_update_ytdlp"] is True


# ---------- a source checkout's missing packages ----------

def test_runtime_requirements_are_the_app_part_of_requirements_txt():
    reqs = deps.runtime_requirements((ROOT / "requirements.txt").read_text("utf-8"))
    names = [deps._dist_name(r) for r in reqs]
    assert "fastapi" in names and "yt-dlp" in names and "segno" in names and "pywebview" in names
    assert not {"pyinstaller", "pytest", "ruff", "pillow", "nvidia-cublas-cu12"} & set(names)
    assert "fastapi>=0.136,<1" in reqs  # the exact line, comment stripped


def test_missing_source_packages_are_pip_installed_exactly_and_never_when_frozen(monkeypatch):
    runs = []
    monkeypatch.setattr(deps.subprocess, "run", lambda argv, **k: runs.append((argv, k)) or type("R", (), {"returncode": 0})())
    monkeypatch.setattr(deps, "_installed", lambda name: name != "segno")
    monkeypatch.setattr(deps, "FROZEN", True)
    assert deps.ensure_source_requirements() is None and not runs
    monkeypatch.setattr(deps, "FROZEN", False)
    assert deps.ensure_source_requirements() is None
    assert runs[0][0] == [sys.executable, "-m", "pip", "install", "segno==1.6.6"] and not runs[0][1].get("shell")
    monkeypatch.setattr(deps.subprocess, "run", lambda argv, **k: type("R", (), {"returncode": 1})())
    msg = deps.ensure_source_requirements()
    assert "segno==1.6.6" in msg and "pip install" in msg


def test_nothing_is_installed_when_every_package_is_present(monkeypatch):
    monkeypatch.setattr(deps, "FROZEN", False)
    monkeypatch.setattr(deps.subprocess, "run", lambda *a, **k: pytest.fail("pip ran"))
    assert deps.missing_requirements() == [] and deps.ensure_source_requirements() is None  # this test env has them all


# ---------- WebView2 ----------

def test_no_webview2_opens_the_app_in_the_browser(monkeypatch):
    opened, alerts = [], []
    monkeypatch.setattr(sys, "argv", ["Reelwright.exe"])
    monkeypatch.setenv("REELWRIGHT_PORT", "38765")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(desktop, "pick_port", lambda want: (38765, True))  # already running: no server is started here
    monkeypatch.setattr(desktop.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("old build")))
    monkeypatch.setattr(deps, "webview2_version", lambda: None)
    monkeypatch.setattr(desktop, "open_url", lambda u: opened.append(u) or True)
    monkeypatch.setattr(desktop, "_alert", alerts.append)
    import types
    fail = lambda *a, **k: pytest.fail("pywebview was started without WebView2")  # noqa: E731
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(create_window=fail, start=fail, settings={}))
    monkeypatch.setattr(desktop, "FALLBACK_URL", "")
    desktop.main()
    assert len(opened) == 1 and opened[0].startswith("http://127.0.0.1:38765/?rw_token=")
    assert desktop.FALLBACK_URL == opened[0]


def test_webview2_installer_must_be_signed_by_microsoft(monkeypatch, data):
    serve(monkeypatch, {deps.WEBVIEW2_URL: (b"MZ fake", "https://msedge.sf.dl.delivery.mp.microsoft.com/x.exe")})
    started, checks = [], []

    def ps(argv, **k):
        checks.append((argv, k))
        return type("R", (), {"returncode": 0, "stdout": json.dumps(sig), "stderr": ""})()
    monkeypatch.setattr(deps.subprocess, "run", ps)
    monkeypatch.setattr(deps.subprocess, "Popen", lambda argv, **k: started.append((argv, k)))
    for sig in ({"status": "NotSigned", "subject": ""},
                {"status": "Valid", "subject": "CN=Evil Corp, O=Evil Corp, C=US"},
                {"status": "HashMismatch", "subject": "CN=Microsoft Corporation, O=Microsoft Corporation, C=US"}):
        with pytest.raises(RuntimeError, match="signature"):
            deps.install_webview2()
        assert not started and not list((data / "tools").glob("*Webview2*"))  # refused and deleted
    argv, k = checks[0]
    assert argv[0].lower().endswith("powershell.exe") and not k.get("shell")
    setup = data / "tools" / "MicrosoftEdgeWebview2Setup.exe"
    assert str(setup) not in " ".join(argv) and k["env"]["RW_SIGNED_FILE"] == str(setup)  # the path never enters the script
    sig = {"status": "Valid", "subject": "CN=Microsoft Corporation, O=Microsoft Corporation, L=Redmond, S=Washington, C=US"}
    deps.install_webview2()
    (argv, k), = started
    assert argv == [str(setup), "/install"] and k["creationflags"] & desktop.BREAKAWAY  # outlives the app


# ---------- Ollama ----------

def test_install_ollama_uses_winget_else_opens_the_download_page(monkeypatch):
    runs, opened = [], []
    monkeypatch.setattr(deps.shutil, "which", lambda n: r"C:\winget.exe" if n == "winget" else None)
    monkeypatch.setattr(deps.subprocess, "run", lambda argv, **k: runs.append((argv, k)) or
                        type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})())
    monkeypatch.setattr(desktop, "open_url", lambda u: opened.append(u) or True)
    deps.install_ollama()
    assert runs[0][0] == [r"C:\winget.exe", "install", "--id", "Ollama.Ollama", "-e", "--accept-source-agreements",
                          "--accept-package-agreements"] and not runs[0][1].get("shell") and not opened
    monkeypatch.setattr(deps.shutil, "which", lambda n: None)
    deps.install_ollama()
    assert opened == ["https://ollama.com/download"] and len(runs) == 1


# ---------- API + doctor ----------

def test_deps_route_needs_the_token_and_queues_one_job(monkeypatch):
    monkeypatch.setattr(pipeline, "_enqueue", lambda job: None)
    base = f"http://127.0.0.1:{server.PORT}"
    assert TestClient(server.app, base_url=base, headers={}).post("/api/deps/ffmpeg").status_code == 403
    c = TestClient(server.app, base_url=base)
    assert c.post("/api/deps/rm-rf").status_code == 404
    j = c.post("/api/deps/ffmpeg").json()
    assert j["kind"] == "deps" and j["action"] == "ffmpeg" and j["status"] == "queued"
    assert c.post("/api/deps/ffmpeg").json()["id"] == j["id"]  # one at a time per action
    store.update("job", j["id"], {"status": "done"})
    assert "deps" in pipeline.HANDLERS and "deps" in pipeline.NO_MEDIA


def test_a_restart_never_relaunches_an_installer_but_resumes_a_download(monkeypatch):
    queued = []
    monkeypatch.setattr(pipeline, "_enqueue", lambda job: queued.append(job["id"]))
    ids = {a: store.put("job", {"id": store.new_id(), "kind": "deps", "action": a, "status": "running",
                                 "created": time.time()})["id"] for a in ("webview2", "ollama", "ffmpeg")}
    pipeline._recover_jobs()
    assert ids["ffmpeg"] in queued and ids["webview2"] not in queued and ids["ollama"] not in queued
    for a in ("webview2", "ollama"):  # an installer the user started must not pop up again on its own
        j = store.get("job", ids[a])
        assert j["status"] == "failed" and "again" in j["error"]
    store.update("job", ids["ffmpeg"], {"status": "done"})


def test_doctor_rows_carry_an_action_and_exe_users_never_see_pip(monkeypatch):
    real = media.FFMPEG
    monkeypatch.setattr(media, "FFMPEG", "no-such-ffmpeg-binary")
    r = doctor._check("FFmpeg", doctor._ffmpeg)
    assert r["status"] == doctor.FAIL and r["action"] == "ffmpeg"
    monkeypatch.setattr(media, "FFMPEG", real)  # before run(): the encoder/filter lists are cached for the session
    monkeypatch.setattr(deps, "ytdlp_version", lambda: "2020.01.01")
    for frozen in (True, False):
        monkeypatch.setattr(doctor, "FROZEN", frozen)
        r = doctor._check("Video downloader", doctor._ytdlp)
        assert r["status"] == doctor.WARN and r["action"] == "ytdlp"
        assert ("pip" in r["fix"]) is not frozen
    monkeypatch.setattr(doctor, "FROZEN", True)
    rows = doctor.run()
    assert all("pip" not in r["fix"] for r in rows) and all("action" in r for r in rows)
    assert not any(r["name"] == "Python packages" for r in rows)  # the exe bundles them
    assert {a for r in rows if (a := r["action"])} <= set(deps.ACTIONS)
