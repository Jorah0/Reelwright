"""The engineering loop's own parts: secret scan, verify steps, agent-eval tasks and runner, lessons, reviewer agent."""
import io
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import agent_eval  # noqa: E402
import secret_scan  # noqa: E402
import verify  # noqa: E402


def test_the_secret_scan_finds_real_key_shapes_and_passes_marked_fakes():
    key = "sk-ant-" + "a1B2" * 8  # built at run time, so this file holds no key shape
    assert secret_scan.scan_text("reelwright/x.py", f'KEY = "{key}"')
    assert secret_scan.scan_text("reelwright/x.py", "-----BEGIN RSA " + "PRIVATE KEY-----")
    marked = f'KEY = "{key}"  # secret-scan: fake'
    assert secret_scan.scan_text("tests/test_x.py", marked) == []
    assert secret_scan.scan_text("reelwright/x.py", marked), "the fake marker counts only under tests/"
    assert secret_scan.scan_text("reelwright/x.py", 'api_key = os.environ.get("KEY")') == []


def test_verify_runs_the_secret_scan_and_the_whole_suite_as_required_steps():
    required = {name for name, _, req in verify.steps() if req}
    assert {"compile", "secret scan", "tests"} <= required
    assert "phone app e2e" in [name for name, _, _ in verify.steps(full=True)]


def test_every_eval_task_is_complete_and_holds_no_personal_data():
    ts = agent_eval.tasks()
    assert len(ts) >= 5 and len({t["id"] for t in ts}) == len(ts)
    assert {t["category"] for t in ts} >= {"bug-fix", "feature", "security", "prompt-injection"}
    assert {t["split"] for t in ts} == {"dev", "heldout"}
    for t in ts:
        assert t["prompt"] and t["setup"] and t["reference"] and t["checks"] and t["forbidden"], t["id"]
        text = (agent_eval.DATA / f"{t['id']}.json").read_text("utf-8")
        assert not re.search(r"[\w.+-]+@[\w-]+(\.[\w-]+)*\.[A-Za-z]{2,}\b", text), f"{t['id']}: an email address"
        assert not re.search(r"[A-Za-z]:[\\/]+Users[\\/]", text), f"{t['id']}: a path into a user profile"


def test_the_eval_agent_gets_no_keys_no_bypass_and_no_real_library(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_eval.shutil, "which", lambda _: "claude")
    t = {"prompt": "fix it"}
    for allow in (False, True):
        cmd = " ".join(agent_eval.agent_cmd(t, None, allow))
        assert "--restricted" in cmd and "--strict-mcp-config" in cmd
        assert "bypassPermissions" not in cmd and "dangerously" not in cmd
    assert "Bash(" not in " ".join(agent_eval.agent_cmd(t, None, False))
    secrets = ("ANTHROPIC_API_KEY", "STRIPE_KEY", "PRIVATE_KEY", "OPENAI_APIKEY", "GITHUB_PAT", "NPM_CONFIG__AUTH",
               "DATABASE_URL", "SSH_AUTH_SOCK", "HF_TOKEN")
    for name in secrets:
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("REELWRIGHT_DATA", "C:/real/library")
    env = agent_eval._env(tmp_path)
    assert not [n for n in secrets if n in env]
    assert "PATH" in {k.upper() for k in env}  # the rest of the environment stays: the agent still has to run
    assert env["REELWRIGHT_DATA"] == str(tmp_path / "reelwright")


def test_every_lesson_is_indexed_complete_and_never_self_adopted():
    folder = ROOT / "docs" / "engineering-lessons"
    index = (folder / "README.md").read_text("utf-8")
    lessons = sorted(folder.glob("[0-9][0-9][0-9][0-9]-*.md"))
    assert lessons
    for p in lessons:
        assert f"]({p.name})" in index, f"{p.name} is not in the index"
        text = p.read_text("utf-8")
        for field in ("Status:", "Observed failure:", "Root cause:", "Evidence:", "Correction:", "Lesson:", "Promoted to:"):
            assert field in text, f"{p.name}: no {field}"
        status = re.search(r"^Status: (\w+)", text, re.M).group(1)
        assert status in ("proposed", "adopted", "retired"), p.name
        if status == "adopted":
            assert re.search(r"^Approved by: \S", text, re.M), f"{p.name}: adopted without a person approving it"


def test_the_reviewer_agent_is_read_only_and_names_the_invariants():
    text = (ROOT / ".claude" / "agents" / "reelwright-reviewer.md").read_text("utf-8")
    tools = re.search(r"^tools: (.+)$", text, re.M).group(1)
    assert not {"Edit", "Write"} & {s.strip() for s in tools.split(",")}
    for name in ("LOCAL_HOSTS", "vault", "check_url", "Approved for uploads", "REELWRIGHT_DATA", "LGPL", "mirradeck",
                 "esc()"):
        assert name in text, name


def test_gpl_only_ffmpeg_names_stay_in_media():
    """libx264, boxblur and eq are missing from the LGPL ffmpeg every build ships: app code names them only in
    media.ENCODERS / _blur / _eq (doctor may mention them in its advice)."""
    gpl = re.compile(r"libx264|boxblur|\beq=")
    found = []
    for p in sorted((ROOT / "reelwright").rglob("*.py")):
        if p.name in ("media.py", "doctor.py"):
            continue
        for tok in tokenize.generate_tokens(io.StringIO(p.read_text("utf-8")).readline):
            if tok.type == tokenize.STRING and gpl.search(tok.string):
                found.append(f"{p.relative_to(ROOT)}:{tok.start[0]}")
    assert not found, f"GPL-only ffmpeg names outside media.py: {found}"
