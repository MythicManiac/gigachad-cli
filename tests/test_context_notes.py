import pytest

import gigachad
from gigachad import Context, Exchange, UsageError


def _which(table):
    return lambda name: table.get(name)


def test_detect_shell_prefers_msystem():
    label, argv = gigachad.detect_shell({"MSYSTEM": "MINGW64", "SHELL": "/usr/bin/zsh"}, _which({"bash": "C:/git/bash.exe"}))
    assert label == "Git Bash (MINGW64), bash"
    assert argv == ("C:/git/bash.exe", "-c")


def test_detect_shell_uses_shell_env_resolving_unusable_paths(tmp_path):
    real = tmp_path / "zsh"
    real.write_text("")
    label, argv = gigachad.detect_shell({"SHELL": str(real)}, _which({}))
    assert (label, argv) == ("zsh", (str(real), "-c"))
    label, argv = gigachad.detect_shell({"SHELL": "/usr/bin/zsh"}, _which({"zsh": "/opt/zsh"}))
    assert (label, argv) == ("zsh", ("/opt/zsh", "-c"))


def test_detect_shell_falls_back_to_path_lookup():
    assert gigachad.detect_shell({}, _which({"sh": "/bin/sh"})) == ("sh", ("/bin/sh", "-c"))
    assert gigachad.detect_shell({}, _which({"bash": "/bin/bash", "sh": "/bin/sh"})) == ("bash", ("/bin/bash", "-c"))


def test_notes_roundtrip(home):
    assert gigachad.read_notes(home) == []
    assert gigachad.append_note(home, "  tokei   is\navailable ") == 1
    assert gigachad.append_note(home, "ffmpeg is available") == 2
    home.write_text(home.read_text(encoding="utf-8") + "\n\n   hand edited   \n", encoding="utf-8")
    assert gigachad.read_notes(home) == ["tokei is available", "ffmpeg is available", "hand edited"]
    assert gigachad.forget_note(home, 2) == "ffmpeg is available"
    assert gigachad.read_notes(home) == ["tokei is available", "hand edited"]
    assert home.read_text(encoding="utf-8") == "tokei is available\nhand edited\n"


def test_notes_errors(home):
    with pytest.raises(UsageError):
        gigachad.append_note(home, "   ")
    gigachad.append_note(home, "one")
    for bad in (0, 2, -1):
        with pytest.raises(UsageError, match="no note"):
            gigachad.forget_note(home, bad)
    assert gigachad.read_notes(home) == ["one"]


def test_notes_path_default_and_override(monkeypatch, tmp_path):
    monkeypatch.delenv("GIGACHAD_HOME", raising=False)
    assert gigachad.notes_path() == gigachad.Path.home() / ".gigachad" / "notes"
    assert gigachad.notes_path({"GIGACHAD_HOME": str(tmp_path)}) == tmp_path / "notes"


CTX = Context(os="Linux 6.1", shell="bash", shell_argv=("/bin/bash", "-c"), cwd="/home/u/proj")


def test_user_prompt_without_notes_or_history():
    prompt = gigachad.build_user_prompt(CTX, [], "disable gpg signing", [])
    assert prompt == (
        "Environment:\n  os: Linux 6.1\n  shell: bash\n  cwd: /home/u/proj\n\nRequest: disable gpg signing\n"
    )


def test_user_prompt_with_notes_and_history():
    prompt = gigachad.build_user_prompt(
        CTX, ["tokei is available"], "set up the thing", [Exchange("Which thing?", "a venv")]
    )
    assert "User notes (background the user saved earlier; use only if relevant):\n- tokei is available\n" in prompt
    assert prompt.endswith("Request: set up the thing\nYour question: Which thing?\nAnswer: a venv\n")


def test_system_prompt_final_round_suffix():
    base = gigachad.build_system_prompt(False)
    final = gigachad.build_system_prompt(True)
    assert "final round" not in base
    assert final.startswith(base) and "do not ask a question" in final
