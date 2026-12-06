"""Every TestClient sends the running app's per-launch API token (server.py requires it on /api/* and /files/*), as the
desktop window's cookie does. A test that passes its own headers= gets exactly those (to check the refusal)."""
import shutil
import subprocess
import sys

from starlette.testclient import TestClient

_init = TestClient.__init__


def _with_token(self, *a, headers=None, **k):
    srv = sys.modules.get("reelwright.server")  # looked up per client: a test may have reloaded server (new token)
    if headers is None and srv is not None:
        headers = {srv.TOKEN_HEADER: srv.TOKEN}
    _init(self, *a, headers=headers, **k)


TestClient.__init__ = _with_token

# Test videos' codec: libx264 when this ffmpeg has it, else OpenH264 (the LGPL build every .exe bundles has no
# libx264). Asked of ffmpeg directly: importing reelwright here would load settings before a test picks its data folder.
_ff = shutil.which("ffmpeg")
H264 = "libx264" if _ff and " libx264 " in subprocess.run([_ff, "-hide_banner", "-encoders"], capture_output=True,
                                                         text=True).stdout else "libopenh264"
