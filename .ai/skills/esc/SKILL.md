---
name: esc
description: Use when the user invokes /esc to stop active session modes (recording, poetic, equal, pirate, spell correction)
disable-model-invocation: true
model: haiku
effort: low
argument-hint: "[mode]"
allowed-tools:
  - Bash(records *)
  - Read
  - Edit
---

The user invoked /esc: stop session modes. This invocation and this response are NOT recorded.

Mode argument: `$ARGUMENTS` — if this names a mode (record / all / me / poet / eq / pirate / spellcorrect), stop only it; if blank, stop every active mode.

## 1. Recording the engine writes

Claude Code ran this block before you read it. It stops a recording the `records` engine has been writing through hooks, and leaves it running when the mode argument names another mode:

```!
records recording stop --session ${CLAUDE_SESSION_ID} --only - <<'RECORDS_ARGUMENTS_EOF'
$ARGUMENTS
RECORDS_ARGUMENTS_EOF
true
```

- **It printed JSON with `"stopped": true` and `"language": null`** → a recording was active and is now stopped, and its file has no language yet. Before you reply, Read the file at the JSON's `"path"` and use the Edit tool to add `language: <code>` as the last frontmatter line, directly above the closing `---` — the ISO 639-1 code of the language the user wrote in (`nb`, `de`, `en`, …), unquoted, lowercase. Then your reply carries the line `Recording stopped: <path>`, and no word about the language.
- **It printed JSON with `"stopped": true` and a language** → a recording was active and is now stopped. Your reply carries the line `Recording stopped: <path>` with the JSON's `"path"`.
- **Anything else** → the engine stopped nothing (if the command is still standing there unexecuted, your runtime is not Claude Code: do not run it).

## 2. Modes you carry yourself

- Recording by hand (/record, /all, /me without the engine): stop appending to the transcript. Confirm: `Recording stopped: <path>`
- Poetic mode (/poet): resume normal prose. Confirm: `Poetic mode stopped.`
- Equal mode (/eq): drop the token-length cap on replies. Confirm: `Equal mode stopped.`
- Pirate mode (/pirate): resume normal voice. Confirm: `Pirate mode stopped.`
- Spell correction (/spellcorrect): stop appending the P.S. Confirm: `Spell correction stopped.`

## Reply

One confirmation line per stopped mode; a recording the engine stopped in part 1 counts as one. Only when part 1 stopped nothing and no mode from part 2 was active, reply: `No active mode.`
