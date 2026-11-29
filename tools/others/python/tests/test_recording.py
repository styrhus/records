# SPDX-FileCopyrightText: 2026 tb4
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Mechanical recording: `/record` writes a marker, Claude Code's hooks write the turns."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from recordkit import frontmatter, recording, turns


class Chat:
    """One Claude Code session as the engine sees it: the skills' commands and the hook events."""

    def __init__(self, tmp_path, session="sess-1"):
        self.id = session
        self.state = tmp_path / "state"
        self.records = tmp_path / "records"
        self.transcript = tmp_path / f"{session}.jsonl"

    def start(self, arguments="", **kwargs):
        return recording.start(self.id, arguments, records_dir=self.records, state=self.state,
                               **kwargs)

    def end(self, only="", **kwargs):
        return recording.stop(self.id, only, state=self.state, **kwargs)

    def event(self, name, **fields):
        return recording.hook({"hook_event_name": name, "session_id": self.id, **fields},
                              state=self.state)

    def submit(self, prompt, pid="p1", **fields):
        return self.event("UserPromptSubmit", prompt_id=pid, prompt=prompt, **fields)

    def expand(self, pid="p1"):
        return self.event("UserPromptExpansion", prompt_id=pid, expansion_type="slash_command",
                          command_name="poet", prompt="/poet")

    def reply(self, text, pid="p1", **fields):
        return self.event("Stop", prompt_id=pid, last_assistant_message=text, **fields)

    def session_file(self, rows):
        self.transcript.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        return self.transcript


def written(result):
    """The record's turns as (role, content, model)."""
    text = Path(result["path"]).read_text()
    return [(t["role"], t["content"], t["model"]) for t in turns.split(text)]


def prose(result):
    """Everything under the record's frontmatter."""
    return frontmatter.body(Path(result["path"]).read_text()).strip()


def user_row(text, pid, ts="2026-11-29T10:00:00Z", **extra):
    return {"type": "user", "sessionId": "sess-1", "promptId": pid, "timestamp": ts,
            "message": {"role": "user", "content": text}, **extra}


def model_row(text, model="claude-fable-5-2"):
    return {"type": "assistant", "sessionId": "sess-1", "timestamp": "2026-11-29T10:00:05Z",
            "message": {"role": "assistant", "model": model,
                        "content": [{"type": "text", "text": text}]}}


COMMAND = "<command-message>{0}</command-message>\n<command-name>/{0}</command-name>"


@pytest.fixture
def chat(tmp_path):
    return Chat(tmp_path)


# --- /record, /all, /me: the setup ---------------------------------------------------------------

def test_start_creates_the_record_the_arguments_name(chat):
    result = chat.start("#linux Fix the fan")
    assert result["recording"] is True
    assert Path(result["path"]).resolve() == (chat.records / "linux" / "fix-the-fan.md").resolve()
    assert frontmatter.read(Path(result["path"]).read_text())["title"] == "Fix the fan"


def test_start_me_writes_a_draft(chat):
    result = chat.start(mode="me")
    assert frontmatter.read(Path(result["path"]).read_text())["draft"] == "true"


def test_start_writes_the_sites_language_when_one_is_configured(chat):
    result = chat.start(language="nb")
    assert frontmatter.read(Path(result["path"]).read_text())["language"] == "nb"
    assert result["language"] == "nb"


def test_start_rejects_a_mode_it_does_not_know(chat):
    with pytest.raises(ValueError, match="unknown mode"):
        chat.start(mode="shout")


# --- the hooks: one turn ---------------------------------------------------------------------------

def test_a_turn_is_written_when_the_model_stops(chat):
    result = chat.start()
    chat.submit("what is a monad?")
    chat.reply("A monoid in the category of endofunctors.")
    assert written(result) == [("user", "what is a monad?", None),
                               ("assistant", "A monoid in the category of endofunctors.", None)]


def test_nothing_is_written_before_the_model_stops(chat):
    result = chat.start()
    chat.submit("what is a monad?")
    assert written(result) == []


def test_the_reply_is_signed_with_the_model_the_session_file_names(chat):
    result = chat.start()
    transcript = str(chat.session_file([user_row("hi", "p1"), model_row("hello")]))
    chat.submit("hi", transcript_path=transcript)
    chat.reply("hello", transcript_path=transcript)
    assert written(result)[1] == ("assistant", "hello", "claude-fable-5-2")


def test_the_signature_is_this_turns_model_not_an_earlier_turns(chat):
    result = chat.start()
    transcript = str(chat.session_file([
        user_row(COMMAND.format("record"), "p0"), model_row("", model="claude-haiku-5-5"),
        user_row("hi", "p1")]))  # the reply's own row has not reached the file yet
    chat.submit("hi", transcript_path=transcript)
    chat.reply("hello", transcript_path=transcript)
    assert written(result)[1] == ("assistant", "hello", None)


def test_a_saved_name_heads_the_human_turns(chat):
    result = chat.start(name="Ada")
    chat.submit("hi")
    chat.reply("hello")
    assert "## Human (Ada)\n\nhi" in prose(result)


def test_hooks_do_nothing_in_a_session_that_is_not_recording(chat):
    chat.submit("hi")
    chat.reply("hello")
    assert not chat.records.exists()


def test_the_ide_wrapper_around_a_prompt_is_not_recorded(chat):
    result = chat.start()
    chat.submit("<ide_opened_file>The user opened the file /x/a.md in the IDE.</ide_opened_file>hi")
    chat.reply("hello")
    assert written(result)[0] == ("user", "hi", None)


def test_a_turn_without_a_final_message_keeps_the_prompt(chat):
    result = chat.start()
    chat.submit("run the build")
    chat.reply("")
    assert written(result) == [("user", "run the build", None)]


# --- the hooks: turns that are not one prompt and one reply ---------------------------------------

def test_a_slash_command_turn_is_not_recorded(chat):
    result = chat.start()
    chat.submit("/poet")
    chat.expand()
    chat.reply("Verse it is.")
    assert written(result) == []


def test_a_slash_command_is_skipped_whichever_hook_arrives_first(chat):
    result = chat.start()
    chat.expand()
    chat.submit("/poet")
    chat.reply("Verse it is.")
    assert written(result) == []


def test_the_turn_after_a_slash_command_is_recorded(chat):
    result = chat.start()
    chat.submit("/poet", pid="p1")
    chat.expand(pid="p1")
    chat.reply("Verse it is.", pid="p1")
    chat.submit("hi", pid="p2")
    chat.reply("hello", pid="p2")
    assert written(result) == [("user", "hi", None), ("assistant", "hello", None)]


def test_an_interrupted_prompt_is_kept_without_a_reply(chat):
    result = chat.start()
    chat.submit("write an essay", pid="p1")  # interrupted: no Stop follows
    chat.submit("never mind", pid="p2")
    chat.reply("Fine.", pid="p2")
    assert written(result) == [("user", "write an essay", None), ("user", "never mind", None),
                               ("assistant", "Fine.", None)]


def test_a_message_queued_mid_turn_joins_its_prompt(chat):
    result = chat.start()
    chat.submit("run the tests", pid="p1")
    chat.submit("and the linter", pid="p1")  # Claude Code hands it the running turn's id
    chat.reply("Both pass.", pid="p1")
    assert written(result) == [("user", "run the tests\n\nand the linter", None),
                               ("assistant", "Both pass.", None)]


def test_a_hook_registered_twice_records_the_turn_once(chat):
    result = chat.start()
    chat.submit("hi")
    chat.submit("hi")
    chat.reply("hello")
    chat.reply("hello")
    assert written(result) == [("user", "hi", None), ("assistant", "hello", None)]


def test_the_user_only_modes_write_the_message_alone(chat):
    result = chat.start(mode="all")
    chat.submit("first thought", pid="p1")
    chat.reply("Noted.", pid="p1")
    chat.submit("second thought", pid="p2")
    chat.reply("Noted too.", pid="p2")
    assert prose(result) == "first thought\n\nsecond thought"


def test_a_stop_for_another_prompt_leaves_the_waiting_one_alone(chat):
    result = chat.start()
    chat.submit("write an essay", pid="p1")  # interrupted
    chat.reply("The background build finished.", pid="p9")  # a turn no prompt started
    chat.submit("never mind", pid="p2")
    chat.reply("Fine.", pid="p2")
    assert written(result) == [("user", "write an essay", None), ("user", "never mind", None),
                               ("assistant", "Fine.", None)]


# --- a Claude Code too old to number its prompts --------------------------------------------------

def test_a_turn_is_written_when_the_hooks_carry_no_prompt_id(chat):
    result = chat.start()
    chat.submit("hi", pid=None)
    chat.reply("hello", pid=None)
    chat.submit("and you?", pid=None)
    chat.reply("Fine.", pid=None)
    assert [content for _role, content, _model in written(result)] == [
        "hi", "hello", "and you?", "Fine."]


def test_a_slash_command_is_skipped_when_the_hooks_carry_no_prompt_id(chat):
    result = chat.start()
    chat.submit("/poet", pid=None)
    chat.expand(pid=None)
    chat.reply("Verse it is.", pid=None)
    assert written(result) == []


# --- /esc -----------------------------------------------------------------------------------------

def test_stop_ends_the_recording(chat):
    result = chat.start()
    chat.submit("hi", pid="p1")
    chat.reply("hello", pid="p1")
    ended = chat.end()
    chat.submit("anyone?", pid="p2")
    chat.reply("No.", pid="p2")
    assert (ended["stopped"], ended["mode"], ended["turns"]) == (True, "record", 1)
    assert Path(ended["path"]).resolve() == Path(result["path"]).resolve()
    assert written(result) == [("user", "hi", None), ("assistant", "hello", None)]


def test_the_esc_turn_itself_is_not_recorded(chat):
    result = chat.start()
    chat.submit("/esc")
    chat.end()
    chat.reply("Recording stopped.")
    assert written(result) == []


def test_stop_without_a_recording_has_nothing_to_stop(chat):
    assert chat.end() == {"stopped": False}


@pytest.mark.parametrize("only", ["record", "all", "me", " /Record "])
def test_stop_naming_a_recording_mode_stops_it(chat, only):
    chat.start()
    assert chat.end(only)["stopped"] is True


def test_stop_naming_another_mode_leaves_the_recording_running(chat):
    result = chat.start()
    chat.submit("/esc poet", pid="p1")
    ended = chat.end("poet")
    chat.reply("Poetic mode stopped.", pid="p1")
    chat.submit("hi", pid="p2")
    chat.reply("hello", pid="p2")
    assert ended == {"stopped": False}
    assert written(result) == [("user", "hi", None), ("assistant", "hello", None)]


def test_stop_reports_the_language_the_record_carries(chat):
    chat.start(language="nb")
    assert chat.end()["language"] == "nb"


def test_stop_reports_a_record_without_a_language(chat):
    chat.start()
    assert chat.end()["language"] is None


# --- turns the hooks missed: a resumed session has lost the skill's hooks -------------------------

NINE = datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc)
FABLE = "claude-fable-5-2"


def test_stop_writes_the_turns_the_hooks_missed(chat):
    result = chat.start(transcript=chat.transcript, now=NINE)
    chat.session_file([user_row("hi", "p1"), model_row("hello")])
    chat.submit("hi", pid="p1")
    chat.reply("hello", pid="p1")
    chat.session_file([user_row("hi", "p1"), model_row("hello"),
                       user_row("still there?", "p2"), model_row("Yes."),
                       user_row(COMMAND.format("esc"), "p3")])
    ended = chat.end()
    assert (ended["backfilled"], ended["turns"]) == (1, 2)
    assert written(result) == [("user", "hi", None), ("assistant", "hello", FABLE),
                               ("user", "still there?", None), ("assistant", "Yes.", FABLE)]


def test_recording_again_reattaches_and_writes_the_missed_turns(chat):
    first = chat.start(transcript=chat.transcript, now=NINE)
    chat.session_file([user_row("hi", "p1"), model_row("hello"),
                       user_row(COMMAND.format("record"), "p2")])
    again = chat.start(transcript=chat.transcript)
    assert Path(again["path"]).resolve() == Path(first["path"]).resolve()
    assert (again["resumed"], again["backfilled"]) == (True, 1)
    assert written(first) == [("user", "hi", None), ("assistant", "hello", FABLE)]


def test_turns_from_before_the_recording_are_not_backfilled(chat):
    result = chat.start(transcript=chat.transcript,
                        now=datetime(2026, 11, 29, 10, 30, tzinfo=timezone.utc))
    chat.session_file([user_row("earlier", "p0", ts="2026-11-29T10:00:00Z"), model_row("Old."),
                       user_row("later", "p1", ts="2026-11-29T11:00:00Z"), model_row("New.")])
    chat.end()
    assert written(result) == [("user", "later", None), ("assistant", "New.", FABLE)]


def test_nothing_is_backfilled_when_the_session_file_numbers_prompts_differently(chat):
    result = chat.start(transcript=chat.transcript, now=NINE)
    chat.submit("hi", pid="hook-1")
    chat.reply("hello", pid="hook-1")
    chat.session_file([user_row("hi", "file-1"), model_row("hello")])
    assert chat.end()["backfilled"] == 0
    assert len(written(result)) == 2


def test_starting_with_arguments_while_recording_begins_a_new_record(chat):
    first = chat.start("One")
    second = chat.start("Two")
    chat.submit("hi")
    chat.reply("hello")
    assert Path(second["path"]).name == "two.md"
    assert (written(first), len(written(second))) == ([], 2)


def test_starting_another_mode_while_recording_begins_a_new_record(chat):
    first = chat.start()
    second = chat.start(mode="all")
    assert Path(second["path"]).resolve() != Path(first["path"]).resolve()
    assert second["mode"] == "all"


# --- /record --from-start: the conversation so far -----------------------------------------------

SO_FAR = [user_row("hi", "p1", ts="2026-11-29T10:00:00Z"), model_row("hello"),
          user_row("why?", "p2", ts="2026-11-29T10:01:00Z"), model_row("Because."),
          user_row(COMMAND.format("record"), "p3", ts="2026-11-29T10:02:00Z")]


def test_from_start_records_the_conversation_so_far(chat):
    chat.session_file(SO_FAR)
    result = chat.start("--from-start #talk Small talk", transcript=chat.transcript)
    assert Path(result["path"]).resolve() == (chat.records / "talk" / "small-talk.md").resolve()
    assert result["backfilled"] == 2
    assert written(result) == [("user", "hi", None), ("assistant", "hello", FABLE),
                               ("user", "why?", None), ("assistant", "Because.", FABLE)]


def test_from_start_dates_the_record_at_the_first_prompt(chat):
    chat.session_file(SO_FAR)
    result = chat.start("--from-start", transcript=chat.transcript)
    first_prompt = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc).astimezone()
    meta = frontmatter.read(Path(result["path"]).read_text())
    assert meta["date"] == first_prompt.isoformat(timespec="seconds")


def test_from_start_goes_on_with_the_live_turns_and_repeats_nothing(chat):
    chat.session_file(SO_FAR)
    result = chat.start("--from-start", transcript=chat.transcript)
    chat.submit("and now?", pid="p4")
    chat.reply("Now we wait.", pid="p4")
    chat.session_file(SO_FAR + [user_row("and now?", "p4", ts="2026-11-29T10:03:00Z"),
                                model_row("Now we wait.")])
    ended = chat.end()
    assert (ended["backfilled"], ended["turns"]) == (0, 3)
    assert [content for _r, content, _m in written(result)] == [
        "hi", "hello", "why?", "Because.", "and now?", "Now we wait."]


def test_from_start_in_a_user_only_mode_writes_the_messages_alone(chat):
    chat.session_file(SO_FAR)
    result = chat.start("--from-start", mode="all", transcript=chat.transcript)
    assert prose(result) == "hi\n\nwhy?"


def test_from_start_without_a_session_file_creates_nothing(chat):
    with pytest.raises(ValueError, match="session file"):
        chat.start("--from-start")
    assert not chat.records.exists()


def test_from_start_is_a_flag_only_as_the_first_word(chat):
    result = chat.start("Notes --from-start")
    assert frontmatter.read(Path(result["path"]).read_text())["title"] == "Notes --from-start"


# --- finding the session file ---------------------------------------------------------------------

def test_the_hooks_remember_where_the_session_file_is(chat):
    result = chat.start(now=NINE)  # setup could not find it
    transcript = str(chat.session_file([user_row("hi", "p1"), model_row("hello")]))
    chat.submit("hi", pid="p1", transcript_path=transcript)
    chat.reply("hello", pid="p1", transcript_path=transcript)
    chat.session_file([user_row("hi", "p1"), model_row("hello"),
                       user_row("still there?", "p2"), model_row("Yes.")])
    assert chat.end()["backfilled"] == 1
    assert len(written(result)) == 4


def test_stop_can_be_told_where_the_session_file_is(chat):
    result = chat.start(now=NINE)
    chat.session_file([user_row("hi", "p1"), model_row("hello")])
    assert chat.end(transcript=chat.transcript)["backfilled"] == 1
    assert written(result) == [("user", "hi", None), ("assistant", "hello", FABLE)]


def test_find_transcript_looks_through_claude_codes_projects(tmp_path):
    session = tmp_path / "projects" / "-home-x-repo" / "sess-1.jsonl"
    session.parent.mkdir(parents=True)
    session.write_text("")
    assert recording.find_transcript("sess-1", home=tmp_path) == session
    assert recording.find_transcript("sess-2", home=tmp_path) is None


def test_find_transcript_follows_claude_config_dir(tmp_path, monkeypatch):
    session = tmp_path / "projects" / "p" / "sess-1.jsonl"
    session.parent.mkdir(parents=True)
    session.write_text("")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    assert recording.find_transcript("sess-1") == session


def test_markers_live_where_the_environment_says(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDS_STATE_DIR", str(tmp_path / "state"))
    recording.start("sess-9", records_dir=tmp_path / "records")
    assert (tmp_path / "state" / "recording" / "sess-9.json").is_file()


def test_markers_default_to_the_xdg_state_home(tmp_path, monkeypatch):
    monkeypatch.delenv("RECORDS_STATE_DIR", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert recording.state_dir() == tmp_path / "records"


# --- a record that went away ------------------------------------------------------------------------

def test_a_turn_for_a_deleted_record_is_an_error_not_a_new_file(chat):
    result = chat.start()
    Path(result["path"]).unlink()
    chat.submit("hi")
    with pytest.raises(RuntimeError, match="record is gone"):
        chat.reply("hello")
    assert not Path(result["path"]).exists()


def test_stop_ends_a_recording_whose_record_is_gone(chat):
    result = chat.start(transcript=chat.transcript, now=NINE)
    chat.session_file([user_row("hi", "p1"), model_row("hello")])
    Path(result["path"]).unlink()
    assert chat.end()["stopped"] is True
    assert chat.end() == {"stopped": False}


# --- `records hook`: the command Claude Code runs --------------------------------------------------

class Stdin:
    def __init__(self, text):
        self._text = text

    def read(self):
        return self._text


def run_hook(monkeypatch, capsys, state, payload):
    monkeypatch.setenv("RECORDS_STATE_DIR", str(state))
    monkeypatch.setattr(recording.sys, "stdin",
                        Stdin(payload if isinstance(payload, str) else json.dumps(payload)))
    code = recording.main([])
    return code, capsys.readouterr()


def test_hook_command_reads_the_event_from_stdin_and_prints_nothing(chat, monkeypatch, capsys):
    result = chat.start()
    chat.submit("hi")
    code, output = run_hook(monkeypatch, capsys, chat.state, {
        "hook_event_name": "Stop", "session_id": chat.id, "prompt_id": "p1",
        "last_assistant_message": "hello"})
    assert (code, output.out, output.err) == (0, "", "")  # stdout would be fed to the model
    assert written(result) == [("user", "hi", None), ("assistant", "hello", None)]


def test_hook_command_is_quiet_in_a_session_that_is_not_recording(chat, monkeypatch, capsys):
    code, output = run_hook(monkeypatch, capsys, chat.state, {
        "hook_event_name": "UserPromptSubmit", "session_id": "elsewhere", "prompt": "hi"})
    assert (code, output.out, output.err) == (0, "", "")


def test_hook_command_fails_with_exit_1_and_says_why(chat, monkeypatch, capsys):
    result = chat.start()
    Path(result["path"]).unlink()
    chat.submit("hi")
    code, output = run_hook(monkeypatch, capsys, chat.state, {
        "hook_event_name": "Stop", "session_id": chat.id, "prompt_id": "p1",
        "last_assistant_message": "hello"})
    assert code == 1  # never 2: on UserPromptSubmit that would block the prompt
    assert output.out == "" and "record is gone" in output.err


def test_hook_command_survives_input_that_is_not_an_event(chat, monkeypatch, capsys):
    code, output = run_hook(monkeypatch, capsys, chat.state, "not json")
    assert code == 1 and output.out == "" and output.err.startswith("records hook:")


def test_start_takes_arguments_typed_over_several_lines(chat):
    result = chat.start("#talk Small\ntalk")
    assert frontmatter.read(Path(result["path"]).read_text())["title"] == "Small talk"


def test_paths_are_reported_relative_to_the_working_directory(chat, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    started = chat.start("Short path")
    assert started["path"] == "records/short-path.md"
    assert chat.start()["path"] == "records/short-path.md"  # reattached
    assert chat.end()["path"] == "records/short-path.md"


def test_a_from_start_that_fails_leaves_the_running_recording_alone(chat):
    running = chat.start("Running")
    with pytest.raises(ValueError, match="session file"):
        chat.start("--from-start Other")
    chat.submit("hi")
    chat.reply("hello")
    assert written(running) == [("user", "hi", None), ("assistant", "hello", None)]
