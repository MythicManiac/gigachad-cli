import re
from pathlib import Path

import pytest

import gigachad
from gigachad import UsageError


def test_alias_line_resolves_absolute_slashed_paths(tmp_path):
    script = tmp_path / "dir" / "gigachad.py"
    script.parent.mkdir()
    script.write_text("")
    line = gigachad.alias_line(r"C:\Program Files\Python312\python.exe", str(script.parent / ".." / "dir" / "gigachad.py"))
    expected_script = str(script.resolve()).replace("\\", "/")
    assert line == f"alias gigachad='\"C:/Program Files/Python312/python.exe\" \"{expected_script}\"'"


def test_alias_line_refuses_unquotable_paths(tmp_path):
    with pytest.raises(UsageError, match="cannot quote"):
        gigachad.alias_line("/usr/bin/python3", str(tmp_path / "it's.py"))


def test_rc_candidates_existing_largest_first_or_bashrc(tmp_path):
    assert gigachad.rc_candidates(tmp_path) == [tmp_path / ".bashrc"]
    (tmp_path / ".profile").write_text("x" * 50)
    (tmp_path / ".bashrc").write_text("x" * 10)
    (tmp_path / ".zshrc").write_text("x" * 30)
    (tmp_path / ".bash_history").write_text("x" * 999)  # not a candidate
    assert gigachad.rc_candidates(tmp_path) == [tmp_path / ".profile", tmp_path / ".zshrc", tmp_path / ".bashrc"]


LINE = "alias gigachad='\"/py\" \"/g.py\"'"


def test_install_plan_create_append_replace(tmp_path):
    missing = tmp_path / ".bashrc"
    plan = gigachad.install_plan(missing, LINE, tmp_path)
    assert (plan.content, plan.description) == (LINE + "\n", "create ~/.bashrc with this line")

    rc = tmp_path / ".profile"
    rc.write_text("export A=1\n", encoding="utf-8")
    plan = gigachad.install_plan(rc, LINE, tmp_path)
    assert plan.content == "export A=1\n\n" + LINE + "\n"
    assert re.fullmatch(r"append to ~/\.profile \(\d+ bytes, 1 lines\)", plan.description)

    rc.write_text("export A=1", encoding="utf-8")  # no trailing newline
    assert gigachad.install_plan(rc, LINE, tmp_path).content == "export A=1\n\n" + LINE + "\n"

    rc.write_text("a\nalias gigachad='python old.py'\nb\n", encoding="utf-8")
    plan = gigachad.install_plan(rc, LINE, tmp_path)
    assert plan.content == "a\n" + LINE + "\nb\n"
    assert plan.description == "replace line 2 of ~/.profile: alias gigachad='python old.py'"

    rc.write_text(plan.content, encoding="utf-8")
    plan = gigachad.install_plan(rc, LINE, tmp_path)
    assert plan.content == rc.read_text(encoding="utf-8")
    assert plan.description.startswith("already up to date in ~/.profile (line 2)")


def test_run_install_appends_to_chosen_file(tmp_path, scripted, monkeypatch):
    monkeypatch.setattr(gigachad, "alias_line", lambda: LINE)
    (tmp_path / ".bashrc").write_text("small\n", encoding="utf-8")
    (tmp_path / ".profile").write_text("much larger content\n", encoding="utf-8")
    io = scripted(keys=["down", "enter"])  # default is .profile (largest); move to .bashrc
    assert gigachad.run_install(io, tmp_path) == 0
    assert (tmp_path / ".bashrc").read_text(encoding="utf-8") == "small\n\n" + LINE + "\n"
    assert (tmp_path / ".bashrc").read_bytes() == b"small\n\n" + LINE.encode() + b"\n"  # LF only: bash rejects CR
    assert (tmp_path / ".profile").read_text(encoding="utf-8") == "much larger content\n"
    assert f"  {LINE}\n" in io.output
    assert "> 2  ~/.bashrc" in io.output
    assert "installed: ~/.bashrc" in io.output


def test_run_install_creates_bashrc_when_nothing_exists(tmp_path, scripted, monkeypatch):
    monkeypatch.setattr(gigachad, "alias_line", lambda: LINE)
    io = scripted(keys=["enter"])
    assert gigachad.run_install(io, tmp_path) == 0
    assert (tmp_path / ".bashrc").read_text(encoding="utf-8") == LINE + "\n"
    assert "create ~/.bashrc with this line" in io.output


def test_run_install_custom_path_is_previewed_then_applied(tmp_path, scripted, monkeypatch):
    monkeypatch.setattr(gigachad, "alias_line", lambda: LINE)
    custom = tmp_path / "dots" / "aliases.sh"
    io = scripted(keys=["e", "enter"], lines=[str(custom)])
    assert gigachad.run_install(io, tmp_path) == 0
    assert custom.read_text(encoding="utf-8") == LINE + "\n"
    assert "create ~/dots/aliases.sh with this line" in io.output
    assert not (tmp_path / ".bashrc").exists()


def test_run_install_cancel_writes_nothing(tmp_path, scripted, monkeypatch):
    monkeypatch.setattr(gigachad, "alias_line", lambda: LINE)
    (tmp_path / ".bashrc").write_text("keep\n", encoding="utf-8")
    io = scripted(keys=["esc"])
    assert gigachad.run_install(io, tmp_path) == 1
    assert (tmp_path / ".bashrc").read_text(encoding="utf-8") == "keep\n"
    assert "cancelled" in io.output


def test_install_flag_is_exclusive(capsys):
    assert gigachad.main(["--install", "--notes"]) == 2
    assert gigachad.main(["--install", "some request"]) == 2
    assert "usage: gigachad" in capsys.readouterr().err
