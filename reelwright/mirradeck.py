"""Crossover with Mirradeck (Channel Mirror, a separate app on this PC).

Out: a rendered clip goes to one of Mirradeck's destinations through its own channelmirror://open?to=…&file=… link (the
one its "Send to" and linked computers use; it is registered when Mirradeck is installed).
In: Mirradeck (or anything on this PC) opens reelwright://open?file=…; Reelwright.exe registers that link for this Windows
user, and desktop.py hands the files to the running app's /api/projects/paths (each becomes a project, never with
Autopilot: a link can't start paid AI work). Only video files on a local drive, a few at a time."""
import os
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

SCHEME, KEY = "reelwright", r"Software\Classes\reelwright"
CM_SCHEME, CM_KEY = "channelmirror", r"Software\Classes\channelmirror"
# Mirradeck's LINK_TARGETS (channel-mirror cmlib/link.py), worded for a clip
TARGETS = {"soundboard": "Stream Deck soundboard (new profile)", "import": "Stream Deck keys (Import to folders)",
           "music": "Music player (a playlist)", "mirror": "Channel Mirror (fix or split the audio channels)",
           "vts": "VTube Studio background", "files": "Just keep the file (Mirradeck's Incoming folder)"}
MAX_IN = 20
_LOCAL = re.compile(r"^[A-Za-z]:[\\/]")  # a drive on this PC, never a network share


def installed() -> bool:
    """Mirradeck's link is registered for this Windows user (its installer and first start do that)."""
    if sys.platform != "win32":
        return False
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, CM_KEY))
        return True
    except OSError:
        return False


def cm_link(target: str, files) -> str:
    """The link Mirradeck reads (its link_make: to=, then one file= per path on this PC)."""
    return f"{CM_SCHEME}://open?{urlencode([('to', target)] + [('file', str(f)) for f in files])}"


def _open(link: str) -> None:
    os.startfile(link)  # noqa: S606  Windows hands the link to whatever registered it (Mirradeck)


def send(target: str, files) -> str:
    """Open Mirradeck with these files for target. ValueError: a bad target or file; LookupError: Mirradeck missing."""
    if target not in TARGETS:
        raise ValueError(f"Unknown Mirradeck destination {target!r} (one of: {', '.join(TARGETS)}).")
    paths = []
    for f in files:
        if not _LOCAL.match(str(f)):
            raise ValueError(f"Mirradeck only takes files on this PC: {f}")
        if not Path(f).is_file():
            raise ValueError(f"The file is not there any more: {f}")
        paths.append(Path(f).resolve())
    if not installed():
        raise LookupError("Mirradeck isn't installed for this Windows user: install it (ChannelMirror.exe › Install), "
                          "then send again.")
    link = cm_link(target, paths)
    _open(link)
    return link


def parse(link: str) -> list[Path]:
    """The video files in a reelwright://open?file=… link; ValueError for anything else."""
    from .media import VIDEO_EXT
    u = urlsplit(str(link).strip())
    if u.scheme.lower() != SCHEME:
        raise ValueError("Not a reelwright:// link.")
    raw = parse_qs(u.query).get("file", [])
    if not raw:
        raise ValueError("The link has no video file in it.")
    if len(raw) > MAX_IN:
        raise ValueError(f"Too many files in one link (at most {MAX_IN}).")
    if any(not _LOCAL.match(f) for f in raw):
        raise ValueError("Files in a link need their full path on this PC (like C:\\Videos\\clip.mp4).")
    if any(Path(f).suffix.lower() not in VIDEO_EXT for f in raw):
        raise ValueError("Links only carry video files.")
    return [Path(f) for f in raw]


def link_arg(argv) -> str | None:
    """The reelwright:// link Reelwright was started with, or None. Windows passes it as the only argument ("%1"): a
    link with a " in it splits into more arguments, so it is ignored rather than half read."""
    return argv[0] if len(argv) == 1 and str(argv[0]).lower().startswith(f"{SCHEME}:") else None


def _command(exe: str) -> str:
    return f'"{exe}" "%1"'


def registered(key: str = KEY) -> str:
    """The command the link runs now ('' when it isn't registered)."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key + r"\shell\open\command") as k:
            return winreg.QueryValueEx(k, "")[0]
    except OSError:
        return ""


def register(exe: str, key: str = KEY) -> None:
    """reelwright:// opens this exe, for this Windows user only (HKCU: no admin rights)."""
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:Reelwright link")
        winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key + r"\shell\open\command") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, _command(exe))


def ensure_registered(exe: str) -> None:
    """At start-up of the packaged app: point the link at this exe (a moved or rebuilt one included)."""
    if sys.platform == "win32" and registered() != _command(exe):
        register(exe)
