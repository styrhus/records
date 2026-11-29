# SPDX-FileCopyrightText: 2026 tb4
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Mechanical recording for Claude Code: the skill writes a marker, the hooks write the turns.

`start` (run by /record, /all, /me) creates the record and a marker keyed by the session id;
`hook` (run by Claude Code on UserPromptSubmit, UserPromptExpansion and Stop) pairs each prompt
with the final message and appends the turn; `stop` (run by /esc) removes the marker. No model
takes part. Hooks may be registered twice (skill and settings) and then run in parallel, so a
turn is written only by the process that claimed its pending prompt with an atomic rename.
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from . import config, create, frontmatter, sources, writer
from .atomicio import atomic_write_text

MODES = ("record", "all", "me")
FROM_START = "--from-start"
# The one hook line, the same in every skill and in settings. Quiet without the engine or with
# one too old to know `hook` (argparse exits 2, which would block the prompt); loud on exit 1.
HOOK_COMMAND = "command -v records >/dev/null 2>&1 || exit 0; records hook; [ $? -ne 1 ] || exit 1"
STATE_ENV = "RECORDS_STATE_DIR"
_TAIL = 256 * 1024  # how far back in the session file a turn's model is looked for


def state_dir() -> Path:
    """Where markers live: $RECORDS_STATE_DIR, else records/ under the XDG state home."""
    if os.environ.get(STATE_ENV):
        return Path(os.environ[STATE_ENV])
    home = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(home) / "records"


def _slot(state: Path | None, session: str, suffix: str) -> Path:
    name = re.sub(r"[^A-Za-z0-9._-]", "_", session)
    return Path(state or state_dir()) / "recording" / f"{name}{suffix}"


def _load(state: Path | None, session: str) -> dict | None:
    try:
        return json.loads(_slot(state, session, ".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _save(state: Path | None, marker: dict) -> None:
    path = _slot(state, marker["session"], ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(marker, indent=1) + "\n")


# --- the pending prompt: stashed on submit, claimed on stop ---------------------------------------

def _peek(state: Path | None, session: str) -> dict | None:
    try:
        return json.loads(_slot(state, session, ".pending.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _stash(state: Path | None, session: str, pending: dict) -> None:
    path = _slot(state, session, ".pending.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(pending) + "\n")


def _claim(state: Path | None, session: str) -> dict | None:
    """Take the pending prompt for this process alone — the rename has exactly one winner."""
    source = _slot(state, session, ".pending.json")
    mine = source.with_name(f"{source.name}.{os.getpid()}.claim")
    try:
        os.replace(source, mine)
    except FileNotFoundError:
        return None
    try:
        return json.loads(mine.read_text(encoding="utf-8"))
    except ValueError:
        return None
    finally:
        mine.unlink(missing_ok=True)


def _another_prompt(pending: dict, prompt_id: str | None) -> bool:
    """Both sides name a prompt and the names differ. Unnamed (old Claude Code) is never 'another'."""
    return bool(prompt_id and pending.get("prompt_id") and pending["prompt_id"] != prompt_id)


def _new_turn(pending: dict, prompt_id: str | None, text: str) -> bool:
    """A submitted prompt opens a new turn unless it belongs to the waiting one: same prompt id,
    or — unnamed — the same text again, which is one hook delivered twice."""
    if prompt_id and pending.get("prompt_id"):
        return pending["prompt_id"] != prompt_id
    return text not in pending.get("prompts", [])


# --- writing a turn -------------------------------------------------------------------------------

def _turn_model(transcript: str | None, prompt_id: str | None) -> str | None:
    """The model that answered this prompt, read from the end of the session file."""
    if not transcript or not prompt_id:
        return None
    try:
        with open(transcript, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - _TAIL))
            lines = handle.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    model, ours = None, False
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue  # a line cut by the seek, or still being written
        if not isinstance(row, dict) or row.get("isSidechain"):
            continue
        if row.get("type") == "user":
            ours = row.get("promptId") == prompt_id
        elif row.get("type") == "assistant" and ours:
            named = (row.get("message") or {}).get("model")
            if named and named != "<synthetic>":
                model = named
    return model


def _write(marker: dict, human: str, assistant: str = "", model: str | None = None) -> None:
    file = Path(marker["file"])
    if not file.is_file():
        raise RuntimeError(f"the record is gone: {file}")
    if marker["mode"] != "record":
        writer.append_user(file, human)
        return
    writer.append_human(file, human, name=marker.get("name"))
    if assistant:
        writer.append_assistant(file, assistant, model=model)


def _flush(state: Path | None, session: str, assistant: str = "",
           transcript: str | None = None) -> None:
    """Write the pending prompt as a turn, if this process is the one that claims it."""
    pending = _claim(state, session)
    if not pending or pending.get("skip") or not pending.get("prompts"):
        return
    marker = _load(state, session)  # re-read: only the claimant may change it
    if marker is None:
        return
    prompt_id = pending.get("prompt_id")
    model = (_turn_model(transcript, prompt_id) or marker.get("model")) if assistant else None
    _write(marker, "\n\n".join(pending["prompts"]), assistant, model)
    if prompt_id:
        marker["recorded"].append(prompt_id)
    marker["turns"] += 1
    marker["model"] = model or marker.get("model")
    marker["transcript"] = transcript or marker.get("transcript")
    _save(state, marker)


def find_transcript(session: str, home: Path | None = None) -> Path | None:
    """This session's file under Claude Code's projects directory, or None."""
    home = Path(home or os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    name = re.sub(r"[^A-Za-z0-9._-]", "_", session) + ".jsonl"
    return next(iter(sorted((home / "projects").glob(f"*/{name}"))), None)


def _keep(marker: dict, exchanges: list) -> int:
    """Write exchanges read from the session file and remember them as recorded."""
    for exchange in exchanges:
        _write(marker, exchange.human, exchange.assistant, exchange.model)
        if exchange.prompt_id:
            marker["recorded"].append(exchange.prompt_id)
    marker["turns"] += len(exchanges)
    return len(exchanges)


def _missed(marker: dict) -> list:
    """Exchanges in the session file since the recording began that no hook wrote. Skill-scoped
    hooks do not survive a resumed session; the session file does."""
    transcript = marker.get("transcript")
    if not transcript or not Path(transcript).is_file():
        return []
    found = sources.claude_code_exchanges(Path(transcript))
    recorded = set(marker["recorded"])
    if recorded and not recorded & {e.prompt_id for e in found}:
        return []  # the file numbers its prompts differently: nothing can be told apart
    started = datetime.fromisoformat(marker["started"])
    return [e for e in found
            if e.prompt_id and e.prompt_id not in recorded and e.when and e.when >= started]


def _shown(file: str) -> str:
    """The record's path as the skill should say it: relative when it is under the cwd."""
    try:
        return str(Path(file).resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(file)


def _language(marker: dict) -> str | None:
    try:
        text = Path(marker["file"]).read_text(encoding="utf-8")
    except OSError:
        return None
    return frontmatter.read(text).get("language") or None


# --- the three commands ---------------------------------------------------------------------------

def start(session: str, arguments: str = "", mode: str = "record",
          records_dir: Path | None = None, transcript: Path | None = None,
          state: Path | None = None, name: str | None = None, language: str | None = None,
          now: datetime | None = None) -> dict:
    """Create the record and arm the hooks for this session (/record, /all, /me).

    A leading `--from-start` also writes the conversation so far, read from the session file.
    Started again with no arguments while recording, it reattaches instead: same record, and the
    turns the hooks missed are written."""
    if mode not in MODES:
        raise ValueError(f"unknown mode: {mode} (known: {', '.join(MODES)})")
    if not session:
        raise ValueError("no session id — recording needs the one Claude Code hands its hooks")
    arguments = " ".join(arguments.split())  # typed over several lines, it is still one title
    words = arguments.split(None, 1)
    from_start = bool(words) and words[0] == FROM_START
    if from_start:
        arguments = words[1] if len(words) > 1 else ""

    marker = _load(state, session)
    if marker and marker["mode"] == mode and not arguments.strip() and not from_start:
        _claim(state, session)  # this /record turn is no part of the record
        marker["transcript"] = str(transcript) if transcript else marker.get("transcript")
        backfilled = _keep(marker, _missed(marker))
        _save(state, marker)
        return {"recording": True, "path": _shown(marker["file"]), "mode": mode, "resumed": True,
                "backfilled": backfilled, "language": _language(marker)}
    past: list = []
    if from_start:
        if not transcript or not Path(transcript).is_file():
            raise ValueError(f"{FROM_START} reads the session file, and none was found")
        past = sources.claude_code_exchanges(Path(transcript))
    closed = stop(session, state=state).get("path") if marker else None
    now = (past[0].when if past and past[0].when else now or datetime.now()).astimezone()
    records_dir = Path(records_dir) if records_dir else config.resolve_records_dir(Path("."))
    made = create.new_record(records_dir, arguments=arguments, draft=(mode == "me"), when=now,
                             extra={"language": language} if language else None)
    marker = {"session": session, "mode": mode, "file": str(Path(made["path"]).resolve()),
              "name": name, "started": now.isoformat(),
              "transcript": str(transcript) if transcript else None,
              "recorded": [], "turns": 0, "model": None}
    backfilled = _keep(marker, past)
    _save(state, marker)
    out = {"recording": True, "path": _shown(marker["file"]), "mode": mode, "title": made["title"],
           "backfilled": backfilled, "language": language}
    return {**out, "closed": closed} if closed else out


def stop(session: str, only: str = "", state: Path | None = None,
         transcript: Path | None = None) -> dict:
    """End the recording (/esc), writing first the turns the hooks missed. `only` is /esc's own
    argument: a mode that is not a recording mode (`poet`, `eq`, …) leaves it running."""
    _claim(state, session)  # the /esc turn is no part of the record
    marker = _load(state, session)
    words = [w.lower().lstrip("/") for w in only.split()]
    if marker is None or (words and not set(words) & set(MODES)):
        return {"stopped": False}
    marker["transcript"] = marker.get("transcript") or (str(transcript) if transcript else None)
    gone = not Path(marker["file"]).is_file()
    backfilled = 0 if gone else _keep(marker, _missed(marker))
    _slot(state, session, ".json").unlink(missing_ok=True)
    out = {"stopped": True, "path": _shown(marker["file"]), "mode": marker["mode"],
           "turns": marker["turns"], "backfilled": backfilled, "language": _language(marker)}
    return {**out, "gone": True} if gone else out


def hook(payload: dict, state: Path | None = None) -> None:
    """One Claude Code hook event. Silent, and a no-op in a session that is not recording."""
    session = payload.get("session_id") or ""
    marker = _load(state, session)
    if marker is None:
        return
    event, prompt_id = payload.get("hook_event_name"), payload.get("prompt_id")
    waiting = _peek(state, session)
    if event == "Stop":
        if waiting and not _another_prompt(waiting, prompt_id):
            _flush(state, session, (payload.get("last_assistant_message") or "").strip(),
                   payload.get("transcript_path") or marker.get("transcript"))
    elif event == "UserPromptExpansion":
        if waiting and _another_prompt(waiting, prompt_id):
            _flush(state, session)
        _stash(state, session, {"prompt_id": prompt_id, "prompts": [], "skip": True})
    elif event == "UserPromptSubmit":
        _submitted(state, session, waiting, prompt_id, sources.prompt_text(payload.get("prompt")))


def _submitted(state: Path | None, session: str, waiting: dict | None,
               prompt_id: str | None, text: str) -> None:
    if waiting and not waiting.get("skip") and _new_turn(waiting, prompt_id, text):
        _flush(state, session)  # that prompt never reached Stop: interrupted
        waiting = None
    elif waiting and waiting.get("skip") and _another_prompt(waiting, prompt_id):
        _claim(state, session)  # a command turn that never reached Stop
        waiting = None
    if waiting is None:
        _stash(state, session, {"prompt_id": prompt_id, "prompts": [text] if text else [],
                                "skip": False})
    elif not waiting.get("skip") and text and text not in waiting["prompts"]:
        waiting["prompts"].append(text)
        _stash(state, session, waiting)


def main(argv: list[str] | None = None) -> int:
    """`records hook` — one hook event as JSON on stdin. Prints nothing on stdout, which Claude
    Code would feed to the model; exits 0, or 1 with the reason on stderr. Never 2: that code
    blocks the prompt."""
    if argv:
        print("usage: records hook  (a Claude Code hook event as JSON on stdin)", file=sys.stderr)
        return 1
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict):
            raise ValueError("stdin is not a hook event")
        hook(payload)
    except Exception as e:  # a failed hook must not take the turn down with it
        print(f"records hook: {e}", file=sys.stderr)
        return 1
    return 0
