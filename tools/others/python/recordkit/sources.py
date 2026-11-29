# SPDX-FileCopyrightText: 2026 tb4
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Source parsers for `records import` — every one yields importer.Conversation and writes nothing.

Kept strictly apart from the emitting in importer.py: a parser reads the user's file (read-only,
stdlib only, no network) and hands back the internal shape. Add a source by writing a function
here and registering it in PARSERS.
"""

from __future__ import annotations

import json
import re
import sqlite3
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import frontmatter
from .importer import ASSISTANT, HUMAN, Conversation, Turn

TITLE_LIMIT = 72

# Wrappers Claude Code puts around machinery in a user turn; a real message can follow one.
_CC_NOISE = ("local-command-caveat", "local-command-stdout", "local-command-stderr",
             "command-name", "command-message", "command-args", "system-reminder",
             "ide_opened_file", "ide_selection", "task-notification")
_CC_NOISE_RE = re.compile(r"<(%s)>.*?</\1>" % "|".join(_CC_NOISE), re.DOTALL)
_TITLE_UNSAFE = re.compile(r"[\\/\x00-\x1f]+")


def _clean_title(text: str, limit: int = TITLE_LIMIT) -> str:
    """A title from arbitrary source text: first line, path-safe, truncated on a word boundary.
    ' #' used to be stripped here too, as a workaround for frontmatter.build writing it unquoted;
    build() now quotes it (frontmatter.quote), so a parser-derived '#' survives into the title."""
    first = next((ln for ln in (text or "").splitlines() if ln.strip()), "")
    line = " ".join(_TITLE_UNSAFE.sub("-", first).split()).strip("-. ")
    if len(line) <= limit:
        return line
    return line[:limit].rsplit(" ", 1)[0] or line[:limit]


def _when(stamp: str | None, assume_utc: bool = False) -> datetime | None:
    """An export timestamp (ISO 8601, UTC 'Z' allowed) as a local-zone datetime.
    `assume_utc` is for sources that store UTC without an offset, like llm's `datetime_utc`."""
    if not stamp:
        return None
    text = str(stamp).strip().replace("Z", "+00:00")
    for candidate in (text, re.sub(r"\.\d+", "", text)):
        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError:
            continue
        if parsed.tzinfo is None and assume_utc:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone() if parsed.tzinfo else parsed
    return None


def _coalesce(turns: list) -> list:
    """Merge consecutive same-role turns — tool traffic between two assistant texts is dropped,
    not a turn boundary."""
    merged: list = []
    for turn in turns:
        if merged and merged[-1].role == turn.role:
            merged[-1].text = f"{merged[-1].text}\n\n{turn.text}"
            merged[-1].model = merged[-1].model or turn.model
        else:
            merged.append(turn)
    return merged


# --- Claude Code session transcripts (JSONL) ---------------------------------------------------

def _cc_plain(message: dict) -> str:
    """One row's text blocks as written — no thinking, tools or images, wrappers still in."""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _cc_text(message: dict, role: str) -> str:
    """The human/assistant prose of one row — text blocks only, no thinking, tools or images."""
    text = _cc_plain(message)
    if role == HUMAN:
        text = _CC_NOISE_RE.sub("", text)
    return text.strip()


def _cc_rows(file: Path, strict: bool = True) -> list:
    """Every JSON object in the file, with a clear error naming the line that failed.
    `strict=False` skips such a line instead — a live session's last line can be half-written."""
    rows = []
    with Path(file).open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as e:
                if strict:
                    raise ValueError(f"{Path(file).name}: line {number} is not JSON ({e.msg})") from e
    return rows


def _cc_session(file: Path) -> Conversation | None:
    """One session file as a conversation, or None when it holds no human/assistant prose."""
    rows = _cc_rows(file)
    turns: list = []
    title = ""
    for row in rows:
        if row.get("type") == "ai-title" and row.get("aiTitle"):
            title = str(row["aiTitle"])  # refined as the session runs; the last one wins
        if row.get("type") not in ("user", "assistant") or row.get("isMeta") or row.get("isSidechain"):
            continue
        role = HUMAN if row["type"] == "user" else ASSISTANT
        text = _cc_text(row.get("message") or {}, role)
        if text:
            turns.append(Turn(role, text, model=(row.get("message") or {}).get("model")))

    turns = _coalesce(turns)
    if not turns:
        return None
    first_human = next((t.text for t in turns if t.role == HUMAN), "")
    return Conversation(
        turns=turns,
        title=_clean_title(title or first_human),
        date=next((_when(r.get("timestamp")) for r in rows if r.get("timestamp")), None),
        source_id=next((r["sessionId"] for r in rows if r.get("sessionId")), Path(file).stem),
        kind="claude-code session",
    )


def claude_code(path: Path):
    """Claude Code JSONL transcripts — one session file, or a directory of them."""
    path = Path(path)
    files = sorted(path.rglob("*.jsonl")) if path.is_dir() else [path]
    for file in files:
        conversation = _cc_session(file)
        if conversation:
            yield conversation


# --- Claude Code sessions as exchanges (what recording writes) ----------------------------------

_CC_COMMAND_RE = re.compile(r"\s*<command-(?:name|message)>")
_CC_INTERRUPT_RE = re.compile(r"\[Request interrupted by user[^\]]*\]\Z")
_CC_PASTE_MARK_RE = re.compile(r"^</?pasted_content(?: id=\"[^\"]*\")?>\n?", re.MULTILINE)


@dataclass
class Exchange:
    """One human prompt and the model's final message to it. `assistant` is empty when the turn
    ended without one: interrupted, cut off by an API error, or stopped on a tool call."""
    human: str
    assistant: str = ""
    model: str | None = None
    prompt_id: str | None = None
    when: datetime | None = None


def prompt_text(text: str) -> str:
    """A prompt as the human wrote it: Claude Code's wrappers and pasted-text markers removed."""
    return _CC_PASTE_MARK_RE.sub("", _CC_NOISE_RE.sub("", text or "")).strip()


def _cc_is_tool_result(message: dict) -> bool:
    content = message.get("content")
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content)


def claude_code_exchanges(file: Path) -> list:
    """One session file as exchanges, in order. Unlike `claude_code`, the assistant side is the
    final message alone — text written between tool calls is working, not the answer — and a
    slash-command turn is no exchange at all. Reads leniently: the session may still be running."""
    found: list = []
    current: Exchange | None = None  # None while the rows belong to no human prompt
    for row in _cc_rows(file, strict=False):
        if row.get("isSidechain"):
            continue
        kind, message = row.get("type"), row.get("message") or {}
        if kind == "attachment":
            queued = row.get("attachment") or {}
            if (current and queued.get("type") == "queued_command"
                    and queued.get("commandMode") == "prompt" and prompt_text(queued.get("prompt"))):
                current.human += "\n\n" + prompt_text(queued["prompt"])
        elif kind == "user":
            if row.get("isMeta") or _cc_is_tool_result(message):
                continue  # still inside the turn
            raw = _cc_plain(message)
            text = prompt_text(raw)
            if _CC_INTERRUPT_RE.match(text):
                if current:
                    current.assistant, current.model = "", None
                current = None
            elif row.get("isCompactSummary") or _CC_COMMAND_RE.match(raw) or not text:
                current = None
            else:
                current = Exchange(human=text, prompt_id=row.get("promptId"),
                                   when=_when(row.get("timestamp")))
                found.append(current)
        elif kind == "assistant" and current:
            if row.get("isApiErrorMessage") or message.get("model") == "<synthetic>":
                continue
            content = message.get("content")
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    current.assistant, current.model = "", None
                elif block.get("type") == "text" and block.get("text", "").strip():
                    current.assistant, current.model = block["text"].strip(), message.get("model")
    return found


# --- llm SQLite logs ---------------------------------------------------------------------------

_LLM_COLUMNS = {"conversations": ("id", "name"),
                "responses": ("id", "model", "prompt", "response", "conversation_id",
                              "datetime_utc")}


def llm_connect(path: Path):
    """Open an llm log read-only — the user's history is never written to."""
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"no llm log at {path}")
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def _llm_check(con) -> None:
    """Fail with the missing table or column named, rather than a traceback from the query."""
    for table, columns in _LLM_COLUMNS.items():
        present = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
        if not present:
            raise ValueError(f"not an llm log: no `{table}` table")
        missing = [c for c in columns if c not in present]
        if missing:
            raise ValueError(f"not an llm log: `{table}` is missing {', '.join(missing)}")


def llm(path: Path):
    """Simon Willison's `llm` history — one conversation per conversation id, prompt/response pairs."""
    con = llm_connect(path)
    try:
        _llm_check(con)
        rows = con.execute(
            "SELECT r.id, r.model, r.prompt, r.response, r.conversation_id, r.datetime_utc, c.name"
            "  FROM responses r LEFT JOIN conversations c ON c.id = r.conversation_id"
            " ORDER BY COALESCE(r.conversation_id, r.id), COALESCE(r.datetime_utc, ''), r.id"
        ).fetchall()
    finally:
        con.close()

    current: Conversation | None = None
    key = None
    for row_id, model, prompt, response, conversation_id, stamp, name in rows:
        row_key = conversation_id or row_id
        if row_key != key:
            if current:
                yield current
            key, current = row_key, Conversation(source_id=row_key, title=_clean_title(name or ""),
                                                 date=_when(stamp, assume_utc=True), kind="llm log")
        if prompt:
            current.turns.append(Turn(HUMAN, prompt.strip()))
        if response:
            current.turns.append(Turn(ASSISTANT, response.strip(), model=model))
        if not current.title and prompt:
            current.title = _clean_title(prompt)
    if current:
        yield current


# --- a directory of Markdown -------------------------------------------------------------------

_MD_SKIP_NAMES = {"_index.md", "404.md", "LICENSE.md"}
_MD_SKIP_DIRS = {"node_modules"}
_MD_STAMPS = (("%Y-%m-%d_%H-%M", 16), ("%Y-%m-%d", 10))


def _md_wanted(path: Path, root: Path) -> bool:
    parts = path.relative_to(root).parts if path != root else ()
    return (path.name not in _MD_SKIP_NAMES
            and not any(p.startswith(".") or p in _MD_SKIP_DIRS for p in parts[:-1]))


def _md_tags(raw: str) -> list:
    """`tags: [a, b]` as records write it. Multi-line YAML lists are not read — stdlib only."""
    raw = (raw or "").strip()
    if raw.startswith("[") and raw.endswith("]"):
        return [t.strip().strip("\"'") for t in raw[1:-1].split(",") if t.strip()]
    return [raw.strip("\"'")] if raw else []


def _md_date(path: Path, raw: str | None) -> datetime:
    """Frontmatter date, else a timestamp filename, else the file's mtime."""
    stated = _when(raw)
    if stated:
        return stated
    for layout, width in _MD_STAMPS:
        try:
            return datetime.strptime(path.stem[:width], layout).astimezone()
        except ValueError:
            continue
    return datetime.fromtimestamp(path.stat().st_mtime).astimezone()


def _md_turns(text: str) -> tuple:
    """(turns, kind) — a record's Human/Assistant sections, or the whole body as one human turn."""
    from .turns import split

    found = [Turn(HUMAN if t["role"] == "user" else ASSISTANT, t["content"], model=t["model"])
             for t in split(text)]
    if found:
        return found, "conversation"
    return ([Turn(HUMAN, text.strip())] if text.strip() else []), "body"


def markdown(path: Path):
    """A tree of Markdown — notes, an old blog, records in another flavour. Turn detection is
    best-effort: a file without Human/Assistant headings stays one body, never a guessed dialogue."""
    path = Path(path)
    root = path if path.is_dir() else path.parent
    files = sorted(f for f in path.rglob("*.md") if _md_wanted(f, root)) if path.is_dir() else [path]

    for file in files:
        text = file.read_text(encoding="utf-8")
        meta = frontmatter.read(text)
        content = frontmatter.body(text)
        turns, kind = _md_turns(content)
        if not turns:
            continue
        heading = next((ln[2:] for ln in content.splitlines() if ln.startswith("# ")), "")
        yield Conversation(
            turns=turns,
            title=_clean_title(meta.get("title") or heading or file.stem),
            date=_md_date(file, meta.get("date")),
            source_id=file.relative_to(root).as_posix(),
            tags=_md_tags(meta.get("tags", "")),
            kind=kind,
        )


# --- claude.ai data export (conversations.json, zipped in batches) -----------------------------

def _export_documents(path: Path, name: str) -> list:
    """Every `name` JSON document under `path`: the file itself, a zip holding it, or a directory
    of either — exports now arrive as several `<category>-NNN.zip` batches."""
    path = Path(path)
    if path.is_dir():
        found = [f for f in sorted(path.rglob("*")) if f.name == name or f.suffix == ".zip"]
    elif path.is_file():
        found = [path]
    else:
        raise ValueError(f"no export at {path}")
    docs = []
    for file in found:
        if file.suffix == ".zip":
            with zipfile.ZipFile(file) as archive:
                members = [m for m in archive.namelist() if Path(m).name == name]
                docs += [(f"{file.name}:{m}", archive.read(m)) for m in members]
        else:
            docs.append((file.name, file.read_bytes()))
    if not docs:
        raise ValueError(f"{path.name}: no {name} in it")
    parsed = []
    for label, raw in docs:
        try:
            parsed.append(json.loads(raw))
        except json.JSONDecodeError as e:
            raise ValueError(f"{label} is not JSON ({e.msg})") from e
    return parsed


def _cai_branch(messages: list) -> list:
    """The branch the export last showed: walk parents back from the newest message. An edited
    or regenerated turn leaves its siblings in the list; they are not part of this conversation."""
    by_id = {m.get("uuid"): m for m in messages}
    if not messages or not all(m.get("parent_message_uuid") for m in messages):
        return messages
    leaf = max(messages, key=lambda m: m.get("created_at") or "")
    chain: list = []
    seen: set = set()
    while leaf is not None and leaf.get("uuid") not in seen:
        seen.add(leaf.get("uuid"))
        chain.append(leaf)
        leaf = by_id.get(leaf.get("parent_message_uuid"))
    return chain[::-1]


def _cai_text(message: dict) -> str:
    """Text blocks only — the flat `text` field carries stub lines where tool cards sat."""
    blocks = message.get("content")
    if isinstance(blocks, list) and blocks:
        text = "\n\n".join(b.get("text", "") for b in blocks
                           if isinstance(b, dict) and b.get("type") == "text")
    else:
        text = message.get("text") or ""
    names = [a.get("file_name") for a in (message.get("attachments") or []) + (message.get("files") or [])
             if isinstance(a, dict) and a.get("file_name")]
    notes = "\n".join(f"*[attachment: {n}]*" for n in names)
    return "\n\n".join(part for part in (text.strip(), notes) if part)


def claude_ai(path: Path):
    """claude.ai data export — a conversations.json, a zip holding one, or the unzipped export
    directory. The export names no model, so assistant turns go unsigned."""
    for doc in _export_documents(Path(path), "conversations.json"):
        if not isinstance(doc, list):
            raise ValueError("not a claude.ai export: conversations.json is not a list")
        for conv in doc:
            turns = []
            for message in _cai_branch(conv.get("chat_messages") or []):
                text = _cai_text(message)
                if text:
                    turns.append(Turn(HUMAN if message.get("sender") == "human" else ASSISTANT, text))
            turns = _coalesce(turns)
            if not turns:
                continue
            first_human = next((t.text for t in turns if t.role == HUMAN), "")
            yield Conversation(
                turns=turns,
                title=_clean_title(conv.get("name") or first_human),
                date=_when(conv.get("created_at")),
                source_id=conv.get("uuid"),
                kind="claude.ai conversation",
            )


PARSERS: dict = {
    "claude-ai": claude_ai,
    "claude-code": claude_code,
    "llm": llm,
    "markdown": markdown,
}
