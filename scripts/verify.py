"""One command to check a change before calling it done:  python scripts/verify.py

Byte-compiles every module, syntax-checks the UI JavaScript (needs node), lints with ruff when installed,
then runs the test suite. Exits non-zero on the first failing step and says which one.
"""
import hashlib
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


def main() -> int:
    steps = [
        ("compile", [sys.executable, "-m", "compileall", "-q", "reelwright", "scripts", "tests"], True),
        ("ui syntax", ["node", "--check", "reelwright/static/app.js"], False),
        ("lint", ["ruff", "check", "--select", "E9,F63,F7,F82,F401,F811,F841", "reelwright", "tests"], False),
        ("tests", [sys.executable, "-m", "pytest", "-q", "tests"], True),
    ]
    tree, skipped = fingerprint(), [name for name, cmd, _ in steps if cmd[0] != sys.executable and not shutil.which(cmd[0])]
    for name, cmd, required in steps:
        if not step(name, cmd, required):
            print(f"\nVERIFY FAILED at: {name}")
            return 1
    if fingerprint() == tree:  # the marker names only the tree that was checked (not one edited while it ran)
        (ROOT / ".verify").mkdir(exist_ok=True)
        (ROOT / ".verify" / "last.json").write_text(json.dumps({"passed": True, "fingerprint": tree, "skipped": skipped}), "utf-8")
    print("\nVERIFY PASSED" + (f" (skipped: {', '.join(skipped)})" if skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
