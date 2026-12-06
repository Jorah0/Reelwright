"""What Reelwright installs for itself when it's missing or stale: ffmpeg (the pinned LGPL build), yt-dlp (a verified PyPI
wheel in the .exe, pip from source), a source checkout's missing packages, the WebView2 runtime and, on request, Ollama.

Every download is https only, size-capped and checked (a pinned SHA-256, PyPI's digest, or Microsoft's signature) before it
is used; nothing runs through a shell. Python packages can't be pip-installed into the frozen .exe: the only one it updates
is yt-dlp (pure Python, put first on sys.path at start-up). Stdlib-only imports at the top: ensure_source_requirements runs
before the packages it checks for are known to be there."""
import hashlib
import importlib
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
ROOT = Path(__file__).resolve().parent.parent
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CHUNK = 1 << 20

# ffmpeg: the FFmpeg-Builds (formerly BtbN) win64 LGPL build, FFmpeg 8.1.3 release branch, built 2026-10-31. The one pin for
# both the app's automatic install and scripts/build_exe.py (every build). To move it, take a month-end autobuild (those are kept)
# from https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases and copy its URL and the sha256 GitHub shows for the asset.
LGPL_URL = ("https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-10-31-12-59/"
            "ffmpeg-n8.1.3-27-g8dca1586f4-win64-lgpl-8.1.zip")
LGPL_SHA256 = "d4c2a42673917b4a97104a3e9f082729a9730796b98664e37c0b7eba6c6c613d"
LGPL_MAX = 400 << 20  # the zip is ~160 MB
FF_TOOLS = ("ffmpeg.exe", "ffprobe.exe", "LICENSE.txt")
FFMPEG_NOTICE = (
    "This program runs FFmpeg (ffmpeg.exe, ffprobe.exe), licensed under the GNU LGPL v2.1 or later ({licence}).\n"
    f"Binaries: {LGPL_URL}\nsha256: {LGPL_SHA256}\n"
    "Source code: https://git.ffmpeg.org/ffmpeg.git (release/8.1, commit 8dca1586f4) and the build scripts at\n"
    "https://github.com/FFmpeg-Builds/FFmpeg-Builds. They are separate programs: replace them with any compatible build.\n")

PYPI_YTDLP = "https://pypi.org/pypi/yt-dlp/json"
WHEEL_HOST = "https://files.pythonhosted.org/"
WHEEL_MAX = 50 << 20  # the wheel is ~3 MB
YTDLP_MAX_AGE = 60    # days: sites change and an older yt-dlp starts failing imports
DAY = 86400

WEBVIEW2_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"  # Microsoft's Evergreen bootstrapper
WEBVIEW2_MAX = 20 << 20
OLLAMA_PAGE = "https://ollama.com/download"
ACTIONS = ("ffmpeg", "ytdlp", "webview2", "ollama", "packages")
LABELS = {"ffmpeg": "FFmpeg", "ytdlp": "yt-dlp", "webview2": "WebView2", "ollama": "Ollama", "packages": "Python packages"}


def _data() -> Path:
    from . import config  # at call time: tests and REELWRIGHT_DATA move it
    return config.DATA


def _https(url: str) -> bool:
    return str(url or "").lower().startswith("https://")


def _open(url: str, timeout: float = 30):
    if not _https(url):
        raise RuntimeError(f"Refusing a download that isn't https: {url}")
    r = urllib.request.urlopen(url, timeout=timeout)
    if not _https(getattr(r, "url", None) or url):  # urllib follows redirects, https -> http included
        r.close()
        raise RuntimeError(f"The download from {url} was redirected off https; not using it.")
    return r


def download(url: str, dest: Path, cap: int, sha256: str | None = None, progress=None) -> Path:
    """url -> dest, streamed to dest.part and renamed only when whole, under `cap` bytes and (with sha256) matching it.
    A refused or interrupted download leaves nothing behind."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    h, n = hashlib.sha256(), 0
    try:
        with _open(url) as r, open(part, "wb") as f:
            total = int((getattr(r, "headers", None) or {}).get("Content-Length") or 0)
            while chunk := r.read(CHUNK):
                n += len(chunk)
                if n > cap:
                    raise RuntimeError(f"Download of {dest.name} is too big (over {cap >> 20} MB); not using it.")
                h.update(chunk)
                f.write(chunk)
                if progress and total:
                    progress(min(n / total, 1.0))
        if sha256 and h.hexdigest() != sha256:
            raise RuntimeError(f"Download of {dest.name} failed its SHA-256 check (expected {sha256[:12]}…); not using it.")
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)
    return dest


def _json(url: str, cap: int = 8 << 20) -> dict:
    with _open(url, timeout=20) as r:
        body = r.read(cap + 1)
    if len(body) > cap:
        raise RuntimeError(f"The reply from {url} is too big.")
    return json.loads(body)


# ---------- ffmpeg ----------

def ffmpeg_works(exe: str) -> bool:
    try:
        return subprocess.run([exe, "-hide_banner", "-version"], capture_output=True, timeout=15,
                              creationflags=NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def ffmpeg_dir() -> Path:
    return _data() / "tools" / "ffmpeg"


def extract_ffmpeg(zpath: Path, folder: Path) -> list[Path]:
    """ffmpeg.exe, ffprobe.exe (from its bin/) and the top-level LICENSE.txt, pulled out by name only: no path from the
    archive is ever used, so nothing lands outside `folder`. Whole files only (written to .part, then renamed)."""
    folder.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():
            parts = name.split("/")
            if ".." in parts:
                continue
            if (parts[-1] in FF_TOOLS[:2] and parts[-2:-1] == ["bin"]) or (parts[-1] == FF_TOOLS[2] and len(parts) == 2):
                part = folder / (parts[-1] + ".part")
                part.write_bytes(z.read(name))
                part.replace(folder / parts[-1])
    found = [folder / t for t in FF_TOOLS]
    missing = [p.name for p in found if not p.is_file()]
    if missing:
        raise RuntimeError(f"The LGPL ffmpeg zip has no {', '.join(missing)}")
    return found


def install_ffmpeg(progress=None) -> str:
    """Download the pinned LGPL ffmpeg into DATA/tools/ffmpeg (with its licence and a notice) and use it from now on."""
    if sys.platform != "win32":
        raise RuntimeError("Automatic FFmpeg install is for Windows: install ffmpeg with your package manager.")
    from . import media
    folder = ffmpeg_dir()
    zpath = folder.parent / "ffmpeg-lgpl.zip"
    try:
        download(LGPL_URL, zpath, LGPL_MAX, LGPL_SHA256, progress=progress and (lambda f: progress(f * 0.9, "Downloading FFmpeg")))
        if progress:
            progress(0.92, "Unpacking FFmpeg")
        extract_ffmpeg(zpath, folder)
    finally:
        zpath.unlink(missing_ok=True)
    (folder / "FFMPEG-NOTICE.txt").write_text(FFMPEG_NOTICE.format(licence="LICENSE.txt"), "utf-8")
    if not ffmpeg_works(str(folder / "ffmpeg.exe")):
        raise RuntimeError("The downloaded FFmpeg doesn't run on this PC.")
    media.use_ffmpeg(folder)
    return f"FFmpeg (LGPL) installed in {folder}"


def ensure_ffmpeg(progress=None) -> str:
    """ffmpeg and ffprobe run: nothing to do. Else use (or first download) the copy in the data folder."""
    from . import media
    if ffmpeg_works(media.FFMPEG) and ffmpeg_works(media.FFPROBE):
        return "FFmpeg works"
    folder = ffmpeg_dir()
    if ffmpeg_works(str(folder / "ffmpeg.exe")) and ffmpeg_works(str(folder / "ffprobe.exe")):
        media.use_ffmpeg(folder)
        return f"Using FFmpeg from {folder}"
    return install_ffmpeg(progress)


# ---------- yt-dlp ----------

def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v))


def _pylib() -> Path:
    return _data() / "pylib"


def _build_id() -> str:
    """Which build of the app made the downloads: a new Reelwright.exe ships its own current yt-dlp."""
    try:
        return str(Path(sys.executable).stat().st_mtime_ns)
    except OSError:
        return ""


def _stamp_pylib() -> None:
    _pylib().mkdir(parents=True, exist_ok=True)
    (_pylib() / "build.txt").write_text(_build_id(), "utf-8")


def _ytdlp_dirs() -> list[Path]:
    """Downloaded copies, newest version first."""
    return sorted((p for p in _pylib().glob("yt_dlp-*") if (p / "yt_dlp" / "__init__.py").is_file()),
                  key=lambda p: _ver(p.name[7:]), reverse=True)


def _unload_ytdlp() -> None:
    for k in [k for k in sys.modules if k == "yt_dlp" or k.startswith("yt_dlp.")]:
        del sys.modules[k]


def activate_ytdlp() -> str | None:
    """At start-up, before anything imports yt_dlp: the newest downloaded copy that imports goes first on sys.path (its
    version is returned); one that fails to import is removed and the next is tried, then the bundled copy (None). Keeps the
    winner and one older copy (rollback), prunes the rest."""
    stamp = _pylib() / "build.txt"
    if stamp.is_file() and stamp.read_text("utf-8") != _build_id():  # made for another build of the app
        for d in _ytdlp_dirs():
            shutil.rmtree(d, ignore_errors=True)
        stamp.unlink(missing_ok=True)
        return None
    found = _ytdlp_dirs()
    for i, d in enumerate(found):
        _unload_ytdlp()  # never a copy imported before this one
        importlib.invalidate_caches()
        sys.path.insert(0, str(d))
        try:
            import yt_dlp.version
            if Path(yt_dlp.__file__).resolve().is_relative_to(d.resolve()):
                for old in found[i + 2:]:
                    shutil.rmtree(old, ignore_errors=True)
                return yt_dlp.version.__version__
        except Exception:
            pass
        sys.path.remove(str(d))
        _unload_ytdlp()
        shutil.rmtree(d, ignore_errors=True)
        from . import log
        log.event("deps", f"downloaded yt-dlp {d.name} didn't import; removed it")
    return None


def ytdlp_version() -> str:
    import yt_dlp.version
    return yt_dlp.version.__version__


def ytdlp_age(v: str) -> int:
    return (datetime.now() - datetime.strptime(v[:10], "%Y.%m.%d")).days


def _unpack_wheel(whl: Path, dest: Path) -> None:
    """Only the yt_dlp/ package from the wheel, each member checked to stay inside `dest`."""
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        with zipfile.ZipFile(whl) as z:
            for name in z.namelist():
                parts = name.split("/")
                if parts[0] != "yt_dlp" or name.endswith("/") or any(p in ("", ".", "..") or ":" in p or "\\" in p for p in parts):
                    continue
                out = tmp.joinpath(*parts)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(z.read(name))
        if not (tmp / "yt_dlp" / "__init__.py").is_file():
            raise RuntimeError("The yt-dlp wheel has no yt_dlp package.")
        os.replace(tmp, dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def update_ytdlp(progress=None) -> str:
    """Frozen: the latest yt-dlp wheel from PyPI (pure Python only, its SHA-256 checked against PyPI's digest), unpacked to
    DATA/pylib/yt_dlp-<ver>/ and used from the next start. From source: pip install -U yt-dlp into this interpreter."""
    if not FROZEN:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-U", "yt-dlp"], capture_output=True, text=True,
                           creationflags=NO_WINDOW, timeout=600)
        if r.returncode:
            raise RuntimeError(f"pip install -U yt-dlp failed: {(r.stderr or r.stdout).strip()[-400:]}")
        return "yt-dlp updated with pip: Reelwright uses it from the next start"
    meta = _json(PYPI_YTDLP)
    latest = str(meta["info"]["version"])
    if _ver(latest) <= _ver(ytdlp_version()):
        return f"yt-dlp {ytdlp_version()} is up to date"
    dest = _pylib() / f"yt_dlp-{latest}"
    if (dest / "yt_dlp" / "__init__.py").is_file():
        return f"yt-dlp {latest} is downloaded: Reelwright uses it from the next start"
    whl = next((u for u in meta.get("urls", []) if u.get("packagetype") == "bdist_wheel"
                and str(u.get("filename", "")).endswith("-py3-none-any.whl") and str(u.get("url", "")).startswith(WHEEL_HOST)
                and re.fullmatch(r"[0-9a-f]{64}", str((u.get("digests") or {}).get("sha256", "")))), None)
    if not whl:
        raise RuntimeError(f"PyPI lists no pure-Python yt-dlp {latest} wheel on {WHEEL_HOST}; not updating.")
    path = _pylib() / f"yt_dlp-{latest}.whl"
    try:
        download(whl["url"], path, WHEEL_MAX, whl["digests"]["sha256"], progress=progress)
        _unpack_wheel(path, dest)
    finally:
        path.unlink(missing_ok=True)
    _stamp_pylib()
    for old in _ytdlp_dirs()[2:]:  # the new one + the last good one (rollback if the new one fails to import)
        shutil.rmtree(old, ignore_errors=True)
    return f"yt-dlp {latest} downloaded: Reelwright uses it from the next start"


def auto_update_ytdlp() -> bool:
    """Queue an update when the active yt-dlp is over YTDLP_MAX_AGE days old: at most one check a day, only while the
    setting is on. A current yt-dlp means no network request at all."""
    from . import config
    if config.DEMO:  # a fresh sandbox every run: its once-a-day stamp is always new, and it must not touch the real Python
        return False
    if not config.load().get("auto_update_ytdlp", True) or ytdlp_age(ytdlp_version()) <= YTDLP_MAX_AGE:
        return False
    stamp = _pylib() / "checked"
    if stamp.is_file() and time.time() - stamp.stat().st_mtime < DAY:
        return False
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(datetime.now().isoformat(), "utf-8")
    queue_job("ytdlp")
    return True


# ---------- a source checkout's packages ----------

BUILD_ONLY = "# --- build / test / lint only ---"


def runtime_requirements(text: str) -> list[str]:
    """The requirement lines the app needs to run (above the build/test block), comments stripped."""
    out = []
    for line in text.split(BUILD_ONLY)[0].splitlines():
        line = line.split("#")[0].strip()
        if line:
            out.append(line)
    return out


def _dist_name(req: str) -> str:
    return re.match(r"[A-Za-z0-9._-]+", req).group()


def _installed(name: str) -> bool:
    try:
        importlib.metadata.distribution(name)
        return True
    except importlib.metadata.PackageNotFoundError:
        return False


_OPS = {">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b, "==": lambda a, b: a == b, "!=": lambda a, b: a != b,
        ">": lambda a, b: a > b, "<": lambda a, b: a < b}


def meets(req: str, version: str) -> bool:
    """version satisfies req's pins (">=0.136,<1", "==1.6.6"); numeric parts only.
    ponytail: no pre-release / wildcard / ~= handling, add packaging.specifiers if requirements.txt ever uses them."""
    v = _ver(version)
    return all(_OPS[op](v, _ver(want)) for op, want in re.findall(r"(>=|<=|==|!=|>|<)\s*([\w.]+)", req.split(";")[0]))


def _too_old(req: str) -> bool:
    try:
        return not meets(req, importlib.metadata.version(_dist_name(req)))
    except importlib.metadata.PackageNotFoundError:
        return True


def missing_requirements() -> list[str]:
    """Runtime requirements that aren't installed, or are installed outside their pins (pip install brings them in line)."""
    try:
        text = (ROOT / "requirements.txt").read_text("utf-8")
    except OSError:
        return []
    return [r for r in runtime_requirements(text) if not _installed(_dist_name(r)) or _too_old(r)]


def ensure_source_requirements() -> str | None:
    """From source: pip-install the missing runtime requirements into this interpreter (never in the .exe). None when all
    is well, else a message saying what to install."""
    if FROZEN:
        return None
    missing = missing_requirements()
    if not missing:
        return None
    log = None
    if sys.stdout is None:  # pythonw (Reelwright.pyw): no console, so pip's output goes to the log
        log = open(_data() / "reelwright.log", "a", encoding="utf-8")
    else:
        print(f"Reelwright: installing missing packages: {' '.join(missing)}", flush=True)
    try:
        ok = subprocess.run([sys.executable, "-m", "pip", "install", *missing], stdout=log, stderr=log,
                            creationflags=NO_WINDOW).returncode == 0
    except OSError:
        ok = False
    finally:
        if log:
            log.close()
    if ok:
        return None
    return ("Reelwright couldn't install some Python packages it needs. Run this in a terminal, then start it again:\n\n"
            f"{Path(sys.executable).name} -m pip install " + " ".join(f'"{r}"' for r in missing))


# ---------- WebView2 (the desktop window) ----------

WEBVIEW2_KEY = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def webview2_version() -> str | None:
    """The installed WebView2 runtime's version (per-machine or per-user), else None."""
    try:
        import winreg
    except ImportError:
        return None
    for hive, path in ((winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\{WEBVIEW2_KEY}"),
                       (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\{WEBVIEW2_KEY}"),
                       (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\{WEBVIEW2_KEY}")):
        try:
            with winreg.OpenKey(hive, path) as k:
                v = str(winreg.QueryValueEx(k, "pv")[0])
        except OSError:
            continue
        if v and v != "0.0.0.0":
            return v
    return None


POWERSHELL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
SIG_SCRIPT = ("$s = Get-AuthenticodeSignature -LiteralPath $env:RW_SIGNED_FILE; "
              "@{status = [string]$s.Status; subject = [string]$s.SignerCertificate.Subject} | ConvertTo-Json -Compress")


def signed_by_microsoft(path: Path) -> bool:
    """A valid Authenticode signature from Microsoft Corporation. The file's path goes in through the environment, never into
    the script text."""
    try:
        r = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", SIG_SCRIPT], capture_output=True,
                           text=True, timeout=60, creationflags=NO_WINDOW, env={**os.environ, "RW_SIGNED_FILE": str(path)})
        sig = json.loads(r.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    return sig.get("status") == "Valid" and bool(re.search(r"(^|,\s*)O=Microsoft Corporation(,|$)", sig.get("subject") or ""))


def install_webview2(progress=None) -> str:
    """Microsoft's Evergreen bootstrapper, checked for Microsoft's signature, started outside the app's job object (it
    keeps installing if Reelwright closes)."""
    from . import desktop
    setup = _data() / "tools" / "MicrosoftEdgeWebview2Setup.exe"
    download(WEBVIEW2_URL, setup, WEBVIEW2_MAX, progress=progress)
    if not signed_by_microsoft(setup):
        setup.unlink(missing_ok=True)
        raise RuntimeError("The WebView2 installer's signature isn't a valid Microsoft one; it was deleted, not run.")
    try:
        subprocess.Popen([str(setup), "/install"], creationflags=desktop.BREAKAWAY, close_fds=True)
    except OSError:  # a parent job that forbids breakaway: it still runs, inside ours
        subprocess.Popen([str(setup), "/install"], close_fds=True)
    return "The WebView2 installer is running: restart Reelwright when it finishes"


# ---------- Ollama (optional local AI) ----------

def ollama_installed() -> bool:
    exe = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs" / "Ollama" / "ollama.exe"
    return bool(shutil.which("ollama")) or exe.is_file()


def install_ollama(progress=None) -> str:
    """winget when it's there (Ollama's own per-user installer), else Ollama's download page in the browser."""
    winget = shutil.which("winget")
    if not winget:
        from . import desktop
        desktop.open_url(OLLAMA_PAGE)
        return "Opened Ollama's download page in your browser"
    if progress:
        progress(0.1, "Installing Ollama with winget")
    r = subprocess.run([winget, "install", "--id", "Ollama.Ollama", "-e", "--accept-source-agreements",
                        "--accept-package-agreements"], capture_output=True, text=True, timeout=1800, creationflags=NO_WINDOW)
    if r.returncode:
        raise RuntimeError(f"winget couldn't install Ollama: {(r.stdout or r.stderr).strip()[-400:]}")
    return "Ollama installed: start it from the Start menu, then pick it in Settings › AI providers"


# ---------- jobs ----------

def _packages(progress=None) -> str:
    if FROZEN:
        return "The app bundles its Python packages"
    msg = ensure_source_requirements()
    if msg:
        raise RuntimeError(msg)
    return "Python packages installed: restart Reelwright to load them"


RUN = {"ffmpeg": ensure_ffmpeg, "ytdlp": update_ytdlp, "webview2": install_webview2, "ollama": install_ollama,
       "packages": _packages}


def queue_job(action: str) -> dict:
    """The install as a background job (pipeline 'deps', shown by the status indicator); one per action at a time."""
    from . import pipeline, store
    for j in store.find("job", kind="deps", action=action):
        if j["status"] in ("queued", "running"):
            return j
    return pipeline.submit("deps", action=action, message=f"Waiting to install {LABELS[action]}")


def run_job(job: dict, progress) -> str:
    return RUN[job["action"]](progress)


def start() -> None:
    """At start-up, in the background: a missing or broken ffmpeg is installed; yt-dlp is checked now and every 6 h."""
    threading.Thread(target=_watch, daemon=True, name="deps").start()


def _watch() -> None:
    from . import log, media
    if sys.platform == "win32" and not (ffmpeg_works(media.FFMPEG) and ffmpeg_works(media.FFPROBE)):
        log.event("deps", "ffmpeg is missing or broken: installing it")
        queue_job("ffmpeg")
    while True:
        try:
            auto_update_ytdlp()
        except Exception:
            log.error("deps", "yt-dlp update check failed")
        time.sleep(6 * 3600)
