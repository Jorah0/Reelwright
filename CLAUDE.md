# Reelwright

Local-first AI clip editor: a FastAPI server (`reelwright/`, SQLite JSON store) behind a vanilla-JS UI
(`reelwright/static/app.js`) in a pywebview window, packaged as `dist/Reelwright/Reelwright.exe` with PyInstaller.

## Project contract

- **Verify (the one command):** `python scripts/verify.py`: compile, secret scan, UI syntax, lint, every test. Add
  `--full` for UI, remote or phone work (drives the phone app end to end with Playwright). Output read; a skipped step
  is reported as skipped, never as a pass. The Stop hook lets a session finish only on a tree verify passed.
- **Done means:** a failing test first, then the smallest fix in the shared function every caller goes through;
  verify passed on the current tree; `gfy edits` read and every affected caller still fits; the `.exe` rebuilt with
  `python scripts/update_exe.py`; a fresh-context review by the `reelwright-reviewer` agent; a report with evidence.
- **Reviewer:** `.claude/agents/reelwright-reviewer.md` (read-only; holds the invariants below in full).
- **Lessons:** `docs/engineering-lessons/` (a fixed mistake becomes a `proposed` record; only the user adopts one).
- **Evals:** clip finding: `python scripts/eval.py` (offline, free; `--live` spends and asks first). Claude working on
  this repo: `python scripts/agent_eval.py validate` (free), then `run --split dev` only with the user's go-ahead (it
  spends Claude Code usage). Only the user saves a baseline. Run the agent evals after changing this file, `.claude/`
  agents or rules, or the model.

## Must never

- Touch the real library: tests, evals and tools run with a temporary `REELWRIGHT_DATA`; demo mode refuses the real one.
- Weaken the local server's guards: Host must be in `server.LOCAL_HOSTS`, no non-GET from a foreign Origin, the
  per-launch token on `/api/*` and `/files/*`.
- Return, log or print a key or token; keys are sealed by `vault`, the API shows only `api_key_set` / a hint.
- Post or spend without the user: uploads need an account "Approved for uploads"; Autopilot is opt-in per project; an
  import from a link or another app never turns it on; paid evals ask first.
- Ship a GPL ffmpeg: every build bundles the LGPL one (`scripts/build_exe.py`); GPL-only encoders and filters are
  named only in `media.ENCODERS`, `media._blur` and `media._eq`.
- Offer Mirradeck's `reelwright` destination from Reelwright (it would loop back); outgoing targets are
  `mirradeck.TARGETS` only, whose keys are a contract with Mirradeck's `LINK_TARGETS`.
- Edit files through shell heredocs or `-c` code with backslashes, or a scripted replace that doesn't assert its
  target exists once (files here are CRLF): use the editor tool, or a script file that normalises line endings.
- Commit or push unless asked. Before a push: raise the version, build, sign the `.exe`, verify, check the signature.
