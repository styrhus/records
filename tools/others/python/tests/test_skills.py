# SPDX-FileCopyrightText: 2026 tb4
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The recording skills and the engine have to agree, and nothing else checks that they do.

The skills are prose plus two mechanical parts Claude Code runs itself: the hooks in the
frontmatter and the block that calls the engine before the model reads the skill. A changed
flag or hook line on one side only would leave /record silently writing nothing.
"""

import re

import pytest

from conftest import REPO_ROOT
from recordkit import cli, recording

SKILLS = REPO_ROOT / ".ai" / "skills"
EVENTS = ("UserPromptSubmit", "UserPromptExpansion", "Stop")


def skill(name):
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def frontmatter_of(text):
    return text.split("\n---\n", 1)[0]


def injected(text):
    """The commands Claude Code runs while it loads the skill: every ```! block."""
    return re.findall(r"^```!\n(.*?)^```$", text, re.MULTILINE | re.DOTALL)


@pytest.mark.parametrize("mode", recording.MODES)
def test_a_recording_skill_registers_the_engines_hook_for_all_three_events(mode):
    head = frontmatter_of(skill(mode))
    assert head.count(f"command: '{recording.HOOK_COMMAND}'") == len(EVENTS)
    for event in EVENTS:
        assert f"\n  {event}:\n" in head


@pytest.mark.parametrize("mode", recording.MODES)
def test_a_recording_skill_starts_the_engine_in_its_own_mode(mode, capsys):
    block, = [b for b in injected(skill(mode)) if b.startswith("records ")]
    command = block.splitlines()[0]
    assert f"--session ${{CLAUDE_SESSION_ID}} --mode {mode} " in command
    args = cli._build_parser().parse_args(command.split()[1:-1])  # up to the heredoc
    assert (args.cmd, args.action, args.arguments) == ("recording", "start", "-")


def test_esc_stops_the_engine():
    block, = [b for b in injected(skill("esc")) if b.startswith("records ")]
    args = cli._build_parser().parse_args(block.splitlines()[0].split()[1:-1])
    assert (args.cmd, args.action, args.only) == ("recording", "stop", "-")


@pytest.mark.parametrize("name", recording.MODES + ("esc",))
def test_an_engine_block_passes_claude_codes_permission_check(name):
    """Claude Code refuses a heredoc with text after its start, and aborts the skill when a
    block exits non-zero — so the arguments go in on stdin and the block ends in `true`."""
    block, = [b for b in injected(skill(name)) if b.startswith("records ")]
    lines = block.splitlines()
    assert lines[0].endswith("<<'RECORDS_ARGUMENTS_EOF'")
    assert lines[1:] == ["$ARGUMENTS", "RECORDS_ARGUMENTS_EOF", "true"]
    assert "Bash(records *)" in frontmatter_of(skill(name))


def test_the_install_guide_gives_the_same_hook_for_settings():
    guide = (REPO_ROOT / "docs" / "install.md").read_text(encoding="utf-8")
    assert guide.count(recording.HOOK_COMMAND) == len(EVENTS)
