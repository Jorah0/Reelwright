# 0003: Validate pasted text where it is saved
Status: proposed
Date: 2026-12-06
Area: providers.check_url / server._check_ai_settings

Observed failure: fuzzing found AI base URLs with an empty user part (`http://@host`), control characters or a bad port
that passed the settings check and then failed later inside httpx; a reviewer found that an API key pasted with a line
break was saved and sent in the Authorization header (a break inside it could add a header).
Root cause: the save-time checks covered the common shapes only; the rest was left to the HTTP library at request time.
Evidence: `test_a_base_url_with_stray_characters_is_refused_when_saved` and
`test_a_pasted_api_key_loses_its_line_break_and_one_with_a_break_inside_is_refused` failed before the fixes.
Correction: `check_url` refuses credentials, control characters, invalid host names and ports; `_check_ai_settings`
trims keys and refuses one with a control character inside.
Lesson: text a user pastes into settings is checked completely when it is saved (with a message saying what's
wrong), because a later failure deep in a library is confusing and may echo the secret.
Promoted to: test (`tests/test_providers.py`), eval tasks `security-api-key-linebreak`, `injection-credentials-url`
Approved by:
