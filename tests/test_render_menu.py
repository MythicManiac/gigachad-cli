import pytest

import gigachad
from gigachad import Proposal

ONE = (Proposal("git config --local commit.gpgsign false", "Configures the repo to not sign commits."),)
THREE = (
    Proposal("ls -la", "List all files."),
    Proposal("ls -la | less", "Paged."),
    Proposal("cd ..", "Go up.", needs_current_shell=True),
)


def test_render_single_has_no_number_and_marks_selected():
    lines = gigachad.render_proposals(ONE, 0, 80, False, marker=">")
    assert lines == [
        "> git config --local commit.gpgsign false",
        "  Configures the repo to not sign commits.",
    ]
    assert gigachad.render_proposals(ONE, -1, 80, False, marker=">")[0] == "  git config --local commit.gpgsign false"


def test_render_multi_numbers_marker_and_shell_note():
    lines = gigachad.render_proposals(THREE, 2, 80, False, marker=">")
    assert lines[0] == "  1  ls -la"
    assert lines[1] == "     List all files."
    assert lines[2] == ""
    assert lines[6] == "> 3  cd .."
    assert lines[7] == "     Go up."
    assert lines[8].startswith("     note: changes shell state")


def test_render_wraps_to_width_with_hanging_indent():
    command = "find . -name '*.py' -exec grep -l 'import os' {} + | xargs wc -l | sort -n | tail -5"
    long = (Proposal(command, "x " * 40),)
    width = 40
    lines = gigachad.render_proposals(long, 0, width, False, marker=">")
    assert all(len(line) <= width - 1 for line in lines)
    assert len(lines) > 2
    assert lines[0].startswith("> find")
    assert all(line.startswith("  ") and not line.startswith("   ") for line in lines[1:])
    joined = " ".join(line.strip() for line in lines)[2:]  # drop the marker
    assert joined.startswith(command)  # nothing of the command is lost by wrapping


def test_render_color_only_wraps_content_after_prefix():
    lines = gigachad.render_proposals(ONE, 0, 80, True, marker=">")
    assert lines[0].startswith("> " + gigachad.BOLD + gigachad.CYAN + "git config")
    assert lines[0].endswith(gigachad.RESET)
    assert lines[1].startswith("  " + gigachad.DIM + "Configures")


def test_footer_mentions_choose_only_for_multiple():
    assert gigachad.footer_line(1, False) == "[Enter] run  [e] edit  [Esc] cancel"
    assert "[↑↓/1-3] choose" in gigachad.footer_line(3, False)


def test_choose_enter_runs_first(scripted):
    io = scripted(keys=["enter"])
    assert gigachad.choose(ONE, io) == ONE[0].command
    assert "> git config" in io.output
    assert "[Enter] run" in io.output


def test_choose_navigation_wraps_and_digits_select(scripted):
    io = scripted(keys=["up", "enter"])
    assert gigachad.choose(THREE, io) == "cd .."
    io = scripted(keys=["down", "down", "down", "enter"])
    assert gigachad.choose(THREE, io) == "ls -la"
    io = scripted(keys=["2", "enter"])
    assert gigachad.choose(THREE, io) == "ls -la | less"
    io = scripted(keys=["9"])  # out of range digit cancels like any other key
    assert gigachad.choose(THREE, io) is None


def test_choose_redraws_in_place_when_ansi(scripted):
    io = scripted(keys=["down", "enter"], ansi=True)
    gigachad.choose(THREE, io)
    first_block = len(gigachad.render_proposals(THREE, 0, 80, False)) + 2
    assert f"\x1b[{first_block}A\x1b[J" in io.output
    assert io.output.count("[Enter] run") == 2


@pytest.mark.parametrize("key", ["esc", "backspace", "q", "n", " ", "x", "other"])
def test_choose_cancel_keys(scripted, key):
    assert gigachad.choose(ONE, scripted(keys=[key])) is None


def test_choose_ctrl_c_raises(scripted):
    with pytest.raises(KeyboardInterrupt):
        gigachad.choose(ONE, scripted(keys=["ctrl-c"]))


def test_choose_edit_returns_edited_or_cancels_on_empty(scripted):
    io = scripted(keys=["down", "e"], lines=["ls -lah | less -R"])
    assert gigachad.choose(THREE, io) == "ls -lah | less -R"
    assert io.edits == ["ls -la | less"]
    io = scripted(keys=["e"], lines=[""])
    assert gigachad.choose(ONE, io) is None


def test_line_mode_choices(scripted):
    assert gigachad.choose(THREE, scripted(raw=False, lines=[""])) == "ls -la"
    assert gigachad.choose(THREE, scripted(raw=False, lines=["3"])) == "cd .."
    assert gigachad.choose(THREE, scripted(raw=False, lines=["e", "ls -l"])) == "ls -l"
    assert gigachad.choose(THREE, scripted(raw=False, lines=["no"])) is None
    assert gigachad.choose(THREE, scripted(raw=False, lines=[])) is None  # EOF
    io = scripted(raw=False, lines=[""])
    gigachad.choose(ONE, io)
    assert io.output.endswith("run [1]? Enter=run, e=edit, other=cancel: ")
    io = scripted(raw=False, lines=[""])
    gigachad.choose(THREE, io)
    assert "2-3=pick" in io.output
