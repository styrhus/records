# SPDX-FileCopyrightText: 2026 tb4
# SPDX-License-Identifier: AGPL-3.0-or-later

import json
import os
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from recordkit import sources

FIXTURES = Path(__file__).parent / "fixtures"
SESSION = FIXTURES / "claude-code-session.jsonl"


def only(path):
    convs = list(sources.claude_code(Path(path)))
    assert len(convs) == 1
    return convs[0]


def test_claude_code_keeps_the_conversation_and_drops_the_trace():
    turns = only(SESSION).turns
    assert [(t.role, t.text) for t in turns] == [
        ("human", "make the icon right-aligned"),
        ("assistant", "Reading the skill file.\n\nDone — the icon now sits in a right-aligned div."),
        ("human", "thanks, ship it"),
    ]


def test_claude_code_drops_thinking_tool_and_image_blocks():
    body = "\n".join(t.text for t in only(SESSION).turns)
    assert "private reasoning" not in body
    assert "toolu_1" not in body and "description: stamp the track" not in body
    assert "iVBORw0KGgo=" not in body


def test_claude_code_drops_meta_and_sidechain_rows():
    body = "\n".join(t.text for t in only(SESSION).turns)
    assert "Base directory for this skill" not in body
    assert "subagent chatter" not in body


def test_claude_code_strips_command_and_ide_wrappers():
    body = "\n".join(t.text for t in only(SESSION).turns)
    assert "<ide_opened_file>" not in body and "SKILL.md in the IDE" not in body
    assert "/gcp" not in body and "Set model to" not in body


def test_claude_code_signs_assistant_turns_with_the_model():
    assistant = [t for t in only(SESSION).turns if t.role == "assistant"]
    assert [t.model for t in assistant] == ["claude-sonnet-5"]


def test_claude_code_title_comes_from_the_ai_title_row():
    assert only(SESSION).title == "Wrap the skill content"


def test_claude_code_session_id_is_the_source_id():
    assert only(SESSION).source_id == "sess-fixture"


def test_claude_code_date_is_the_first_timestamp_in_local_time():
    expected = datetime(2026, 7, 13, 22, 10, 49, 982000, tzinfo=timezone.utc).astimezone()
    assert only(SESSION).date == expected


def test_claude_code_title_falls_back_to_the_first_human_line(tmp_path):
    rows = [json.loads(ln) for ln in SESSION.read_text().splitlines()]
    f = tmp_path / "s.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows if r["type"] != "ai-title") + "\n")
    assert only(f).title == "make the icon right-aligned"


def test_claude_code_title_fallback_is_path_safe(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text(json.dumps({"type": "user", "sessionId": "s", "timestamp": "2026-07-13T22:00:00Z",
                             "message": {"role": "user", "content": "fix src/foo.py please"}}) + "\n")
    assert "/" not in only(f).title


def test_claude_code_title_keeps_a_hash_now_that_build_quotes_it(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text(json.dumps({"type": "user", "sessionId": "s", "timestamp": "2026-07-13T22:00:00Z",
                             "message": {"role": "user", "content": "fix the #tag bug"}}) + "\n")
    assert only(f).title == "fix the #tag bug"


def test_claude_code_reads_a_directory_of_sessions(tmp_path):
    (tmp_path / "a.jsonl").write_text(SESSION.read_text())
    (tmp_path / "b.jsonl").write_text(SESSION.read_text().replace("sess-fixture", "sess-other"))
    assert {c.source_id for c in sources.claude_code(tmp_path)} == {"sess-fixture", "sess-other"}


def test_claude_code_skips_a_session_with_no_conversation(tmp_path):
    f = tmp_path / "empty.jsonl"
    f.write_text(json.dumps({"type": "queue-operation", "sessionId": "s",
                             "timestamp": "2026-07-13T22:00:00Z"}) + "\n")
    assert list(sources.claude_code(f)) == []


def test_claude_code_bad_json_names_the_file_and_line(tmp_path):
    f = tmp_path / "broken.jsonl"
    f.write_text('{"type":"user"}\nnot json at all\n')
    with pytest.raises(ValueError) as e:
        list(sources.claude_code(f))
    assert "broken.jsonl" in str(e.value) and "line 2" in str(e.value)


def test_claude_code_drops_a_task_notification_and_its_nested_tags(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text("\n".join(json.dumps(row) for row in [
        {"type": "user", "sessionId": "s", "timestamp": "2026-07-13T22:00:00Z",
         "message": {"role": "user", "content": "run the thing"}},
        {"type": "user", "sessionId": "s", "timestamp": "2026-07-13T22:01:00Z",
         "message": {"role": "user", "content":
                     "<task-notification>\n<task-id>t1</task-id>\n"
                     "<tool-use-id>toolu_01XMqxUigA1ptcCEboFKmQ6Z</tool-use-id>\n"
                     "<status>completed</status>\n</task-notification>"}},
    ]) + "\n")
    body = "\n".join(t.text for t in only(f).turns)
    assert body == "run the thing"


def test_claude_code_is_registered():
    assert sources.PARSERS["claude-code"] is sources.claude_code


# --- Claude Code sessions as exchanges (what recording writes) ----------------------------------

def _prompt(text, pid, ts="2026-11-29T10:00:00Z", **extra):
    return {"type": "user", "sessionId": "s", "promptId": pid, "timestamp": ts,
            "message": {"role": "user", "content": text}, **extra}


def _reply(*blocks, model="claude-fable-5-2", **extra):
    return {"type": "assistant", "sessionId": "s", "timestamp": "2026-11-29T10:00:05Z",
            "message": {"role": "assistant", "model": model, "content": list(blocks)}, **extra}


def _say(text):
    return {"type": "text", "text": text}


TOOL_CALL = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}


def _tool_result(pid):
    return _prompt([{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}], pid)


def exchanges(tmp_path, rows):
    f = tmp_path / "session.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return sources.claude_code_exchanges(f)


def test_exchanges_pair_a_prompt_with_the_final_message_only(tmp_path):
    found = exchanges(tmp_path, [
        _prompt("fix the bug", "p1"),
        _reply(_say("Let me look at the file.")),
        _reply(TOOL_CALL),
        _tool_result("p1"),
        _reply(_say("Fixed: the loop was off by one.")),
    ])
    assert [(e.prompt_id, e.human, e.assistant, e.model) for e in found] == [
        ("p1", "fix the bug", "Fixed: the loop was off by one.", "claude-fable-5-2")]


def test_exchanges_have_no_reply_when_the_turn_ended_on_a_tool_call(tmp_path):
    found = exchanges(tmp_path, [
        _prompt("fix the bug", "p1"),
        _reply(_say("Let me look at the file.")),
        _reply(TOOL_CALL),
    ])
    assert [(e.human, e.assistant) for e in found] == [("fix the bug", "")]


def test_exchanges_skip_slash_command_turns(tmp_path):
    found = exchanges(tmp_path, [
        _prompt("<command-message>record</command-message>\n<command-name>/record</command-name>"
                "\n<command-args>#tag Title</command-args>", "p1"),
        _prompt("Base directory for this skill: /x/skills/record", "p1", isMeta=True),
        _reply(_say("Recording.")),
        _prompt("what is a monad?", "p2"),
        _reply(_say("A monoid in the category of endofunctors.")),
    ])
    assert [e.human for e in found] == ["what is a monad?"]


def test_exchanges_keep_the_reply_given_before_a_background_notification(tmp_path):
    found = exchanges(tmp_path, [
        _prompt("start the build", "p1"),
        _reply(_say("Started it in the background.")),
        _prompt("<task-notification>\n<task-id>t1</task-id>\n</task-notification>", "p2"),
        _reply(_say("The build finished.")),
    ])
    assert [(e.human, e.assistant) for e in found] == [
        ("start the build", "Started it in the background.")]


def test_exchanges_skip_the_compaction_summary(tmp_path):
    found = exchanges(tmp_path, [
        _prompt("This session is being continued from a previous conversation.", "p1",
                isCompactSummary=True),
        _prompt("and then?", "p2"),
        _reply(_say("Then it rains.")),
    ])
    assert [e.human for e in found] == ["and then?"]


def test_exchanges_join_a_message_queued_while_the_model_worked(tmp_path):
    found = exchanges(tmp_path, [
        _prompt("run the tests", "p1"),
        _reply(TOOL_CALL),
        {"type": "attachment", "sessionId": "s",
         "attachment": {"type": "queued_command", "prompt": "and the linter", "commandMode": "prompt"}},
        _tool_result("p1"),
        _reply(_say("Both pass.")),
    ])
    assert [(e.human, e.assistant) for e in found] == [("run the tests\n\nand the linter", "Both pass.")]


def test_exchanges_leave_an_interrupted_turn_without_a_reply(tmp_path):
    found = exchanges(tmp_path, [
        _prompt("write an essay", "p1"),
        _reply(_say("Once upon a")),
        _prompt([{"type": "text", "text": "[Request interrupted by user]"}], "p1"),
        _prompt("never mind", "p2"),
        _reply(_say("Fine.")),
    ])
    assert [(e.human, e.assistant) for e in found] == [("write an essay", ""), ("never mind", "Fine.")]


def test_exchanges_ignore_the_api_error_shown_in_place_of_a_reply(tmp_path):
    found = exchanges(tmp_path, [
        _prompt("hello", "p1"),
        _reply(_say("You've hit your 5-hour limit"), model="<synthetic>", isApiErrorMessage=True),
    ])
    assert [(e.human, e.assistant, e.model) for e in found] == [("hello", "", None)]


def test_exchanges_strip_ide_tags_and_pasted_text_markers(tmp_path):
    found = exchanges(tmp_path, [_prompt(
        "<ide_opened_file>The user opened the file /x/a.md in the IDE.</ide_opened_file>"
        "From my workstation:\n\n<pasted_content id=\"a4e5\">\n> curl -m 8 example.org\n"
        "</pasted_content id=\"a4e5\">\n\nwhy?", "p1")])
    assert [e.human for e in found] == ["From my workstation:\n\n> curl -m 8 example.org\n\nwhy?"]


def test_exchanges_drop_subagent_rows(tmp_path):
    found = exchanges(tmp_path, [
        _prompt("summarise the repo", "p1"),
        _prompt("You are a subagent. Read everything.", "p9", isSidechain=True),
        _reply(_say("Subagent report."), isSidechain=True),
        _reply(_say("It is a Hugo site.")),
    ])
    assert [(e.human, e.assistant) for e in found] == [("summarise the repo", "It is a Hugo site.")]


def test_exchanges_carry_the_time_the_prompt_was_sent(tmp_path):
    found = exchanges(tmp_path, [_prompt("hello", "p1", ts="2026-11-29T10:00:00Z")])
    assert found[0].when == datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc).astimezone()


def test_exchanges_read_a_session_file_that_is_still_being_written(tmp_path):
    f = tmp_path / "session.jsonl"
    f.write_text(json.dumps(_prompt("hello", "p1")) + "\n" + '{"type":"assistant","mess')
    assert [e.human for e in sources.claude_code_exchanges(f)] == ["hello"]


# --- llm SQLite logs ---------------------------------------------------------------------------

LLM_SCHEMA = """
CREATE TABLE conversations (id TEXT PRIMARY KEY, name TEXT, model TEXT);
CREATE TABLE responses (id TEXT PRIMARY KEY, model TEXT, prompt TEXT, system TEXT,
                        response TEXT, conversation_id TEXT, datetime_utc TEXT);
"""


def llm_db(tmp_path, conversations=(("c1", "Booting a Pi"),), responses=(
        ("r1", "gpt-4o", "how do I flash it?", "Use rpi-imager.", "c1", "2026-07-13T22:10:00"),
        ("r2", "gpt-4o", "and the wifi?", "Put wpa_supplicant.conf on the boot partition.",
         "c1", "2026-07-13T22:12:00"))):
    db = tmp_path / "logs.db"
    con = sqlite3.connect(db)
    con.executescript(LLM_SCHEMA)
    con.executemany("INSERT INTO conversations (id, name) VALUES (?, ?)", conversations)
    con.executemany("INSERT INTO responses (id, model, prompt, response, conversation_id,"
                    " datetime_utc) VALUES (?, ?, ?, ?, ?, ?)", responses)
    con.commit()
    con.close()
    return db


def test_llm_pairs_each_prompt_with_its_response(tmp_path):
    convs = list(sources.llm(llm_db(tmp_path)))
    assert len(convs) == 1
    assert [(t.role, t.text) for t in convs[0].turns] == [
        ("human", "how do I flash it?"),
        ("assistant", "Use rpi-imager."),
        ("human", "and the wifi?"),
        ("assistant", "Put wpa_supplicant.conf on the boot partition."),
    ]


def test_llm_signs_assistant_turns_with_the_row_model(tmp_path):
    turns = list(sources.llm(llm_db(tmp_path)))[0].turns
    assert [t.model for t in turns if t.role == "assistant"] == ["gpt-4o", "gpt-4o"]


def test_llm_title_and_id_come_from_the_conversation(tmp_path):
    conv = list(sources.llm(llm_db(tmp_path)))[0]
    assert (conv.title, conv.source_id) == ("Booting a Pi", "c1")


def test_llm_title_falls_back_to_the_first_prompt(tmp_path):
    conv = list(sources.llm(llm_db(tmp_path, conversations=(("c1", None),))))[0]
    assert conv.title == "how do I flash it?"


def test_llm_date_is_utc_converted_to_local(tmp_path):
    expected = datetime(2026, 7, 13, 22, 10, tzinfo=timezone.utc).astimezone()
    assert list(sources.llm(llm_db(tmp_path)))[0].date == expected


def test_llm_orphan_response_becomes_its_own_conversation(tmp_path):
    db = llm_db(tmp_path, responses=(
        ("r1", "m", "grouped", "a", "c1", "2026-07-13T22:10:00"),
        ("r9", "m", "loose", "b", None, "2026-07-13T22:20:00")))
    assert sorted(c.source_id for c in sources.llm(db)) == ["c1", "r9"]


def test_llm_orders_turns_by_time_not_insertion(tmp_path):
    db = llm_db(tmp_path, responses=(
        ("r2", "m", "second", "b", "c1", "2026-07-13T22:20:00"),
        ("r1", "m", "first", "a", "c1", "2026-07-13T22:10:00")))
    assert [t.text for t in list(sources.llm(db))[0].turns] == ["first", "a", "second", "b"]


def test_llm_connection_refuses_writes(tmp_path):
    con = sources.llm_connect(llm_db(tmp_path))
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        con.execute("CREATE TABLE scribble (x TEXT)")


def test_llm_missing_table_is_named(tmp_path):
    db = tmp_path / "empty.db"
    sqlite3.connect(db).execute("CREATE TABLE conversations (id TEXT, name TEXT)")
    with pytest.raises(ValueError, match="responses"):
        list(sources.llm(db))


def test_llm_missing_column_is_named(tmp_path):
    db = tmp_path / "thin.db"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE conversations (id TEXT, name TEXT);"
                      "CREATE TABLE responses (id TEXT, prompt TEXT);")
    con.close()
    with pytest.raises(ValueError, match="response"):
        list(sources.llm(db))


def test_llm_missing_file_is_named(tmp_path):
    with pytest.raises(ValueError, match="nowhere.db"):
        list(sources.llm(tmp_path / "nowhere.db"))


def test_llm_is_registered():
    assert sources.PARSERS["llm"] is sources.llm


# --- a directory of Markdown -------------------------------------------------------------------

def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def by_id(root):
    return {c.source_id: c for c in sources.markdown(root)}


def test_markdown_passes_frontmatter_through(tmp_path):
    write(tmp_path, "post.md", "---\ntitle: Old Post\ndate: 2019-03-04T05:06:07+02:00\n"
                               "tags: [linux, hw]\n---\n\nsome words\n")
    conv = by_id(tmp_path)["post.md"]
    assert conv.title == "Old Post"
    assert conv.tags == ["linux", "hw"]
    assert conv.date == datetime.fromisoformat("2019-03-04T05:06:07+02:00")


def test_markdown_unstructured_file_becomes_one_body_turn(tmp_path):
    write(tmp_path, "note.md", "just a note\n\nwith two paragraphs\n")
    conv = by_id(tmp_path)["note.md"]
    assert conv.kind == "body"
    assert [(t.role, t.text) for t in conv.turns] == [
        ("human", "just a note\n\nwith two paragraphs")]


def test_markdown_detects_turns_and_keeps_the_signature_model(tmp_path):
    write(tmp_path, "rec.md", "---\ntitle: T\n---\n\n## Human\n\nhi\n\n"
                              "## Assistant\n\nyo\n\n— qwen2.5:14b\n")
    conv = by_id(tmp_path)["rec.md"]
    assert conv.kind == "conversation"
    assert [(t.role, t.text, t.model) for t in conv.turns] == [
        ("human", "hi", None), ("assistant", "yo", "qwen2.5:14b")]


def test_markdown_title_from_the_first_heading(tmp_path):
    write(tmp_path, "x.md", "# A Real Heading\n\nwords\n")
    assert by_id(tmp_path)["x.md"].title == "A Real Heading"


def test_markdown_title_falls_back_to_the_filename_stem(tmp_path):
    write(tmp_path, "hello-world.md", "words with no heading\n")
    assert by_id(tmp_path)["hello-world.md"].title == "hello-world"


def test_markdown_date_from_a_timestamp_filename(tmp_path):
    write(tmp_path, "2026-07-06_23-22.md", "words\n")
    conv = by_id(tmp_path)["2026-07-06_23-22.md"]
    assert (conv.date.year, conv.date.month, conv.date.hour, conv.date.minute) == (2026, 7, 23, 22)


def test_markdown_date_falls_back_to_mtime(tmp_path):
    path = write(tmp_path, "plain.md", "words\n")
    os.utime(path, (1_500_000_000, 1_500_000_000))
    assert by_id(tmp_path)["plain.md"].date == datetime.fromtimestamp(1_500_000_000).astimezone()


def test_markdown_source_id_is_the_path_relative_to_the_root(tmp_path):
    write(tmp_path, "blog/2019/post.md", "words\n")
    assert "blog/2019/post.md" in by_id(tmp_path)


def test_markdown_skips_hugo_and_hidden_files(tmp_path):
    for name in ("_index.md", "404.md", "LICENSE.md", ".hidden/x.md", "node_modules/y.md"):
        write(tmp_path, name, "words\n")
    write(tmp_path, "keep.md", "words\n")
    assert list(by_id(tmp_path)) == ["keep.md"]


def test_markdown_accepts_a_single_file(tmp_path):
    path = write(tmp_path, "one.md", "words\n")
    assert [c.source_id for c in sources.markdown(path)] == ["one.md"]


def test_markdown_skips_an_empty_file(tmp_path):
    write(tmp_path, "blank.md", "---\ntitle: T\n---\n\n\n")
    assert by_id(tmp_path) == {}


def test_markdown_is_registered():
    assert sources.PARSERS["markdown"] is sources.markdown


# --- claude.ai export --------------------------------------------------------------------------

CLAUDE_AI = FIXTURES / "claude-ai-conversations.json"


def cai(path=CLAUDE_AI):
    return {c.source_id: c for c in sources.claude_ai(Path(path))}


def zipped(tmp_path, name="conversations-000.zip", member="conversations.json"):
    target = tmp_path / name
    with zipfile.ZipFile(target, "w") as archive:
        archive.write(CLAUDE_AI, member)
    return target


def test_claude_ai_keeps_text_blocks_and_drops_the_tool_trace():
    turns = cai()["conv-tools"].turns
    assert [(t.role, t.text) for t in turns] == [
        ("human", "which photo frames work offline?"),
        ("assistant", "Three kinds work offline.\n\nThe simplest is a USB-stick frame."),
    ]
    body = "\n".join(t.text for t in turns)
    assert "private reasoning" not in body and "search result body" not in body
    assert "not supported on your current device" not in body


def test_claude_ai_follows_the_newest_branch():
    turns = cai()["conv-branch"].turns
    assert [t.text for t in turns] == ["what is gitops?", "Git as the source of truth.",
                                       "argo or flux?", "Either; Flux is lighter."]


def test_claude_ai_title_date_and_id():
    conv = cai()["conv-tools"]
    assert conv.title == "Frames without a cloud"
    assert conv.date == datetime(2026, 8, 13, 9, 58, 18, 306505, tzinfo=timezone.utc)
    assert conv.kind == "claude.ai conversation"


def test_claude_ai_untitled_takes_the_first_human_line():
    assert cai()["conv-branch"].title == "what is gitops?"


def test_claude_ai_assistant_turns_go_unsigned():
    assert all(t.model is None for c in cai().values() for t in c.turns)


def test_claude_ai_skips_an_empty_conversation():
    assert "conv-empty" not in cai()


def test_claude_ai_names_attachments_without_their_content():
    text = cai()["conv-attach"].turns[0].text
    assert text == "summarise it\n\n*[attachment: notes.txt]*\n*[attachment: photo.png]*"


def test_claude_ai_reads_the_zip(tmp_path):
    assert set(cai(zipped(tmp_path))) == {"conv-tools", "conv-branch", "conv-attach"}


def test_claude_ai_reads_every_batch_in_a_directory(tmp_path):
    zipped(tmp_path, "conversations-000.zip")
    with zipfile.ZipFile(tmp_path / "light_metadata-000.zip", "w") as archive:
        archive.writestr("users.json", "[]")
    convs = list(sources.claude_ai(tmp_path))
    assert len(convs) == 3


def test_claude_ai_zip_without_conversations_is_an_error(tmp_path):
    zipped(tmp_path, "light.zip", member="users.json")
    with pytest.raises(ValueError, match="no conversations.json"):
        list(sources.claude_ai(tmp_path / "light.zip"))


def test_claude_ai_rejects_a_non_list_document(tmp_path):
    (tmp_path / "conversations.json").write_text("{}")
    with pytest.raises(ValueError, match="not a claude.ai export"):
        list(sources.claude_ai(tmp_path / "conversations.json"))


def test_claude_ai_is_registered():
    assert sources.PARSERS["claude-ai"] is sources.claude_ai


def test_claude_ai_directory_without_conversations_is_an_error(tmp_path):
    zipped(tmp_path, "light_metadata-000.zip", member="users.json")
    with pytest.raises(ValueError, match="no conversations.json"):
        list(sources.claude_ai(tmp_path))
