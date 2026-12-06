"""Build dist/Reelwright/Reelwright.exe (a self-contained Windows app folder) with PyInstaller.

    python scripts/build_exe.py            # GPU build (bundles NVIDIA cuBLAS/cuDNN for fast transcription)
    python scripts/build_exe.py --cpu-only # smaller build; transcription runs on the CPU
    python scripts/build_exe.py --path-ffmpeg  # personal build: bundles the ffmpeg on PATH instead of the LGPL one

ffmpeg: a GPL ffmpeg must not ship with a closed app, so every build bundles the LGPL one by default: the FFmpeg-Builds
(formerly BtbN) win64 LGPL build, downloaded once into build/ffmpeg-lgpl/ (gitignored) and checked against its
sha256 (--lgpl is still accepted and changes nothing). --path-ffmpeg copies the ffmpeg on PATH instead, for a personal
build that keeps libx264 (e.g. gyan.dev's GPL "full" build): never hand that one out. The LGPL build has NVENC/QSV/AMF/Media Foundation and OpenH264 but no libx264 (media.ENCODERS falls back to OpenH264) and no
boxblur/eq filters (media._blur/_eq substitute gblur/lutyuv). The pin (URL + sha256), the extraction and the licence notice
live in reelwright/deps.py, shared with the app's own automatic ffmpeg install: move the pin there.
"""
import hashlib
import shutil
import site
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from reelwright.deps import FF_TOOLS as TOOLS, FFMPEG_NOTICE, LGPL_SHA256, LGPL_URL, extract_ffmpeg  # noqa: E402

SEP = ";" if sys.platform == "win32" else ":"
LGPL_CACHE = ROOT / "build" / "ffmpeg-lgpl"


def fetch_lgpl(cache: Path = LGPL_CACHE, url: str = LGPL_URL, sha: str = LGPL_SHA256) -> list[Path]:
    """The pinned LGPL ffmpeg.exe, ffprobe.exe and its LICENSE.txt, downloaded once (cached by checksum), verified, and
    pulled out of the zip by name only (deps.extract_ffmpeg: no paths from the archive are used)."""
    key = sha[:16]
    folder, zpath = cache / key, cache / f"{key}.zip"
    found = [folder / t for t in TOOLS]
    if all(p.is_file() for p in found):
        return found
    cache.mkdir(parents=True, exist_ok=True)
    if not zpath.is_file() or hashlib.sha256(zpath.read_bytes()).hexdigest() != sha:
        part = zpath.with_suffix(".part")
        print(f"downloading {url}")
        with urllib.request.urlopen(url, timeout=60) as r, open(part, "wb") as f:
            shutil.copyfileobj(r, f)
        got = hashlib.sha256(part.read_bytes()).hexdigest()
        if got != sha:
            part.unlink()
            raise RuntimeError(f"LGPL ffmpeg checksum mismatch: expected {sha}, got {got} ({url})")
        part.replace(zpath)
    return extract_ffmpeg(zpath, folder)


def bundle_ffmpeg(out: Path, argv: list[str]) -> None:
    """The ffmpeg next to Reelwright.exe. Default: the verified LGPL build, its licence and where it came from (a build
    that may be handed out). --path-ffmpeg: the one on PATH instead (a personal build keeping libx264)."""
    if "--path-ffmpeg" not in argv:
        ff, fp, lic = fetch_lgpl()
        shutil.copy2(ff, out / "ffmpeg.exe")
        shutil.copy2(fp, out / "ffprobe.exe")
        shutil.copy2(lic, out / "FFMPEG-LICENSE.txt")
        (out / "FFMPEG-NOTICE.txt").write_text(FFMPEG_NOTICE.format(licence="FFMPEG-LICENSE.txt"), "utf-8")
        return
    for name in ("FFMPEG-LICENSE.txt", "FFMPEG-NOTICE.txt"):  # left by an earlier LGPL build: no longer true
        (out / name).unlink(missing_ok=True)
    for tool in ("ffmpeg", "ffprobe"):
        src = shutil.which(tool)
        if src:
            shutil.copy2(src, out / Path(src).name)
        else:
            print(f"warning: {tool} not found on PATH; install it or place {tool}.exe next to Reelwright.exe")


def main():
    cpu_only = "--cpu-only" in sys.argv
    subprocess.run([sys.executable, str(ROOT / "scripts" / "make_icon.py")], check=True)
    args = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", "Reelwright",
        "--icon", str(ROOT / "assets" / "reelwright.ico"),
        "--add-data", f"{ROOT / 'reelwright' / 'static'}{SEP}reelwright/static",
        "--add-data", f"{ROOT / 'reelwright' / 'training' / 'worker.py'}{SEP}reelwright/training",  # runs in the training env
        "--add-data", f"{ROOT / 'reelwright' / 'relay.py'}{SEP}reelwright",  # OBS page: "Download reelwright_relay.py"
        "--collect-all", "faster_whisper", "--collect-all", "ctranslate2", "--collect-all", "webview",
        "--collect-data", "googleapiclient", "--collect-submodules", "uvicorn", "--collect-submodules", "yt_dlp",
        "--collect-submodules", "websockets",  # OBS link: websockets loads its sync client lazily
        "--collect-submodules", "reelwright",  # every app module, incl. models/ and training/ sub-packages
        "--collect-submodules", "mcp",  # Claude Desktop link (Reelwright.exe --mcp): FastMCP loads parts lazily
        "--collect-submodules", "segno",  # phone remote: the pairing QR (imported only while pairing)
        "--collect-all", "sherpa_onnx",  # audio events: its .pyd + its own onnxruntime.dll in sherpa_onnx/lib (~29 MB)
        "--hidden-import", "clr", "--hidden-import", "google_auth_oauthlib.flow",
        # ML stacks pulled in transitively that Reelwright never imports (keeps the build lean)
        *[a for m in ("torch", "torchvision", "torchaudio", "tensorflow", "keras", "jax", "transformers", "diffusers",
                      "matplotlib", "pandas", "scipy", "sklearn", "IPython", "notebook", "tkinter", "PyQt5", "PyQt6", "PySide6")
          for a in ("--exclude-module", m)],
        "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"), "--specpath", str(ROOT / "build"),
        str(ROOT / "Reelwright.pyw"),
    ]
    if not cpu_only:
        for sp in [*site.getsitepackages(), site.getusersitepackages()]:
            for bin_dir in Path(sp).glob("nvidia/*/bin"):
                args[-1:-1] = ["--add-binary", f"{bin_dir}{SEP}nvidia/{bin_dir.parent.name}/bin"]
    subprocess.run(args, check=True, cwd=ROOT)
    out = ROOT / "dist" / "Reelwright"
    bundle_ffmpeg(out, sys.argv[1:])
    print(f"\nBuilt {out / 'Reelwright.exe'}")


if __name__ == "__main__":
    main()
