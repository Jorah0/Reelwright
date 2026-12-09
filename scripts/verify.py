"""One command to check a change before calling it done:  python scripts/verify.py [--full]

Byte-compiles every module, scans for committed secrets, syntax-checks the UI JavaScript (needs node), lints with ruff
when installed, then runs the test suite. --full also drives the phone app end to end (scripts/mobile_test.py, needs
Playwright): use it for UI, remote or phone work. Exits non-zero on the first failing step and says which one. A step
whose tool is missing is reported as skipped, never as a pass.
"""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def step(name: str, cmd: list[str], required: bool = True) -> bool:
    exe = shutil.which(cmd[0]) if cmd[0] != sys.executable else sys.executable
    if not exe:
        print(f"-- {name}: skipped ({cmd[0]} not installed)")
        return not required
    print(f"-- {name}: {' '.join(cmd[1:])}")
    env = {**os.environ, "REELWRIGHT_DATA": tempfile.mkdtemp(prefix="rw-verify-")}  # never touch the real library
    ok = subprocess.run([exe, *cmd[1:]], cwd=ROOT, env=env).returncode == 0
    print(f"   {'PASS' if ok else 'FAIL'}")
    return ok


def _git(*args: str) -> bytes:
    p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, timeout=20)
    return p.stdout if p.returncode == 0 else b""


def fingerprint() -> str:
    """What the tree holds beyond HEAD (tracked changes + untracked, not-ignored files): the same hash as the engineering
    loop's Stop hook, which lets a session finish only on a tree this script passed."""
    h = hashlib.sha256(_git("diff", "HEAD", "--binary", "--no-ext-diff", "--no-color"))
    for rel in sorted(p for p in _git("ls-files", "-o", "--exclude-standard", "-z").decode("utf-8", "replace").split("\0") if p):
        h.update(rel.encode() + b"\0")
        try:
            h.update((ROOT / rel).read_bytes())
        except OSError:
            pass
    return h.hexdigest()


def steps(full: bool = False) -> list[tuple[str, list[str], bool]]:
    out = [
        ("compile", [sys.executable, "-m", "compileall", "-q", "reelwright", "scripts", "tests"], True),
        ("secret scan", [sys.executable, "scripts/secret_scan.py"], True),
        ("ui syntax", ["node", "--check", "reelwright/static/app.js"], False),
        ("ui syntax (music)", ["node", "--check", "reelwright/static/music.js"], False),
        ("ui syntax (music page)", ["node", "--check", "reelwright/static/musicui.js"], False),
        ("lint", ["ruff", "check", "--select", "E9,F63,F7,F82,F401,F811,F841", "reelwright", "tests"], False),
        ("tests", [sys.executable, "-m", "pytest", "-q", "tests"], True),
    ]
    if full:  # playwright missing: the step names a command that isn't there, so it is reported skipped
        e2e = importlib.util.find_spec("playwright") is not None
        out.append(("phone app e2e", [sys.executable if e2e else "playwright", "scripts/mobile_test.py"], False))
    return out


def main(argv: list[str]) -> int:
    steps_ = steps("--full" in argv)
    tree, skipped = fingerprint(), [name for name, cmd, _ in steps_ if cmd[0] != sys.executable and not shutil.which(cmd[0])]
    for name, cmd, required in steps_:
        if not step(name, cmd, required):
            print(f"\nVERIFY FAILED at: {name}")
            return 1
    if fingerprint() == tree:  # the marker names only the tree that was checked (not one edited while it ran)
        (ROOT / ".verify").mkdir(exist_ok=True)
        (ROOT / ".verify" / "last.json").write_text(json.dumps({"passed": True, "fingerprint": tree, "skipped": skipped}), "utf-8")
    print("\nVERIFY PASSED" + (f" (skipped: {', '.join(skipped)})" if skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
