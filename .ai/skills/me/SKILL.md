---
name: me
description: Use when the user invokes /me to start transcribing the user's messages verbatim into a draft markdown file (kept out of the published site) until /esc is invoked
disable-model-invocation: true
model: haiku
effort: low
argument-hint: "[--from-start] [#tags] [optional filename]"
allowed-tools:
  - Bash(records *)
  - Bash(mkdir *)
  - Bash(ls *)
  - Bash(find *)
  - Bash(date *)
  - Bash(grep *)
  - Bash(cat >> *)
  - Read
  - Edit
  - Write
hooks:
  UserPromptSubmit:
    - hooks:
        - type: command
          command: 'command -v records >/dev/null 2>&1 || exit 0; records hook; [ $? -ne 1 ] || exit 1'
  UserPromptExpansion:
    - hooks:
        - type: command
          command: 'command -v records >/dev/null 2>&1 || exit 0; records hook; [ $? -ne 1 ] || exit 1'
  Stop:
    - hooks:
        - type: command
          command: 'command -v records >/dev/null 2>&1 || exit 0; records hook; [ $? -ne 1 ] || exit 1'
---

The user invoked /me: set up the transcript and get out of the way — no greeting, no summary, nothing beyond what is asked below. The user continues the conversation "fresh"; your only job on this turn is the setup.

Claude Code ran this block before you read it. The `records` engine creates the file, and this skill's hooks then write every message the user sends — with no work from you:

```!
records recording start --session ${CLAUDE_SESSION_ID} --mode me --arguments - <<'RECORDS_ARGUMENTS_EOF'
$ARGUMENTS
RECORDS_ARGUMENTS_EOF
true
```

- **It printed JSON with `"recording": true`** → recording is mechanical and already set up: run no commands. Reply with exactly one line, `Recording: <path>` with the JSON's `"path"`, and nothing else. That file is the active recording for /stick, /mucke and /esc. You have **no recording duties** — never write to it, on this turn or any later one.
- **Anything else** — an error, `command not found`, a usage message, or the command still standing there unexecuted (your runtime is not Claude Code: do not run it) → the engine is not available and you record by hand: read `manual.md` next to this file (`${CLAUDE_SKILL_DIR}/manual.md`) and follow it.

Arguments, for the manual path: `$ARGUMENTS`
