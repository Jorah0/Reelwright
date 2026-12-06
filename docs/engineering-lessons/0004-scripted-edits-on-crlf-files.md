# 0004: Scripted edits on CRLF files
Status: proposed
Date: 2026-12-06
Area: workflow (how Claude edits files here)

Observed failure: code passed through a shell heredoc had its `\n` / `\b` escapes rewritten; a Python one-off that
replaced a multi-line block in `scripts/build_exe.py` found nothing to replace, because files in this checkout are
CRLF and the search text used LF.
Root cause: the shell processes escapes before the code runs, and a byte-for-byte search doesn't match across line
ending styles.
Evidence: the heredoc edits needed a fix-up script earlier in the session; the build_exe replace raised
`ValueError: substring not found` (it asserted, so nothing was half-written).
Correction: edits made with the editor tool, or a script file that reads with universal newlines, asserts each target
text occurs exactly once, and writes the file's own line endings back.
Lesson: never pass code with backslashes through a heredoc or `-c`; a scripted edit asserts its target exists once and
keeps the file's line endings.
Promoted to: rule (CLAUDE.md "Must never")
Approved by:
