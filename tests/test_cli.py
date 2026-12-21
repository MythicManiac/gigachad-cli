"""End-to-end through gigachad.main() with tests/fake_omp.py standing in for omp."""

import os

import pytest

import gigachad


def run(capsys, stdin, argv, feed=""):
    stdin(feed)
    code = gigachad.main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_dry_run_prints_proposal_to_stdout(fake_omp, capsys, stdin):
    code, out, err = run(capsys, stdin, ["-n", "[scenario:proposals] disable gpg signing"])
    assert code == 0
    assert out == (
        "  git config --local --get commit.gpgsign\n"
        "  Shows whether the current repository signs commits.\n"
    )
    assert "asking the model" in err


def test_dry_run_multi_numbers_and_drops_fourth(fake_omp, capsys, stdin):
    code, out, _ = run(capsys, stdin, ["--dry-run", "[scenario:multi] list stuff"])
    assert code == 0
    assert "  1  ls -la\n" in out
    assert "  3  cd ..\n" in out
    assert "note: changes shell state" in out
    assert "ignored fourth" not in out


def test_prompt_carries_environment_and_notes(fake_omp, capsys, stdin, home):
    gigachad.append_note(home, "tokei is available")
    code, out, _ = run(capsys, stdin, ["-n", "[scenario:echo]", "count", "lines"])
    assert code == 0
    flat = " ".join(out.split())
    assert "os: " in flat and "shell: " in flat and "cwd: " in flat
    assert "- tokei is available" in flat
    assert "Request: [scenario:echo] count lines" in flat


def test_model_flag_and_env(fake_omp, capsys, stdin, monkeypatch):
    # The fake does not care about --model; this guards the wiring from CLI/env to argv.
    seen = {}
    real = gigachad.omp_argv

    def spy(binary, system_prompt, model, scratch):
        seen["model"] = model
        return real(binary, system_prompt, model, scratch)

    monkeypatch.setattr(gigachad, "omp_argv", spy)
    run(capsys, stdin, ["-n", "--model", "@smol", "[scenario:proposals] x"])
    assert seen["model"] == "@smol"
    monkeypatch.setenv("GIGACHAD_MODEL", "opus")
    run(capsys, stdin, ["-n", "[scenario:proposals] x"])
    assert seen["model"] == "opus"
    run(capsys, stdin, ["-n", "--model", "gpt", "[scenario:proposals] x"])
    assert seen["model"] == "gpt"


def test_question_round_trip_in_fresh_sessions(fake_omp, capsys, stdin):
    code, out, err = run(capsys, stdin, ["-n", "--no-raw", "[scenario:question] set up the thing"], feed="a venv\n")
    assert code == 0
    assert "? Which thing: a venv or a repo?" in err
    assert "echo answered:a venv" in out


def test_question_empty_answer_cancels(fake_omp, capsys, stdin):
    code, _, err = run(capsys, stdin, ["-n", "--no-raw", "[scenario:question] set up"], feed="\n")
    assert code == 1
    assert "cancelled" in err


def test_question_on_final_round_is_rejected(fake_omp, capsys, stdin, monkeypatch):
    monkeypatch.setattr(gigachad, "MAX_ROUNDS", 1)
    code, _, err = run(capsys, stdin, ["-n", "--no-raw", "[scenario:question] set up"], feed="never read\n")
    assert code == 2
    assert "asked instead of proposing: still asking on the final round" in err


@pytest.mark.parametrize(
    "scenario, fragment",
    [
        ("refusal", "no proposal: No single command does that."),
        ("garbage", "could not understand the model's reply"),
        ("tools", "offered tools to the model (bash)"),
        ("crash", "omp exited with status 3"),
        ("silent", "no assistant message"),
    ],
)
def test_failures_exit_2_with_reason(fake_omp, capsys, stdin, scenario, fragment):
    code, out, err = run(capsys, stdin, ["-n", f"[scenario:{scenario}] whatever"])
    assert code == 2
    assert fragment in err
    assert out == ""


def test_crash_shows_omp_stderr_tail(fake_omp, capsys, stdin):
    _, _, err = run(capsys, stdin, ["-n", "[scenario:crash] x"])
    assert "provider exploded" in err


def test_garbage_shows_raw_reply(fake_omp, capsys, stdin):
    _, _, err = run(capsys, stdin, ["-n", "[scenario:garbage] x"])
    assert "I would run ls -la for you" in err


def test_missing_omp_binary(fake_omp, capsys, stdin, monkeypatch):
    monkeypatch.setenv("GIGACHAD_OMP_BIN", "definitely-not-omp-xyz")
    code, _, err = run(capsys, stdin, ["-n", "x"])
    assert code == 2
    assert "omp not found" in err


def test_confirm_runs_command_and_returns_its_status(fake_omp, capsys, stdin, monkeypatch):
    calls = []
    monkeypatch.setattr(gigachad, "execute", lambda command, ctx: calls.append((command, ctx.shell_argv)) or 7)
    code, _, _ = run(capsys, stdin, ["--no-raw", "[scenario:proposals] disable signing"], feed="\n")
    assert code == 7
    assert calls == [("git config --local --get commit.gpgsign", gigachad.collect_context().shell_argv)]


def test_cancel_does_not_execute(fake_omp, capsys, stdin, monkeypatch):
    monkeypatch.setattr(gigachad, "execute", lambda *_: pytest.fail("must not execute"))
    code, _, err = run(capsys, stdin, ["--no-raw", "[scenario:proposals] x"], feed="n\n")
    assert code == 1
    assert "cancelled" in err


def test_execute_passes_exit_status_through():
    ctx = gigachad.collect_context()
    assert ctx.shell_argv[-1] in ("-c", "/c")
    assert gigachad.execute("exit 3", ctx) == 3
    assert gigachad.execute("exit 0", ctx) == 0


def test_notes_commands(fake_omp, capsys, stdin, home):
    assert run(capsys, stdin, ["--notes"]) == (0, "", "gigachad: no notes\n")
    code, _, err = run(capsys, stdin, ["--note", "tokei", "is", "available"])
    assert (code, err) == (0, "gigachad: noted (1 note)\n")
    run(capsys, stdin, ["--note", "ffmpeg is available"])
    assert run(capsys, stdin, ["--notes"])[1] == "1  tokei is available\n2  ffmpeg is available\n"
    code, _, err = run(capsys, stdin, ["--forget", "1"])
    assert (code, err) == (0, "gigachad: forgot: tokei is available\n")
    assert gigachad.read_notes(home) == ["ffmpeg is available"]
    code, _, err = run(capsys, stdin, ["--forget", "5"])
    assert code == 2 and "no note 5" in err


@pytest.mark.parametrize(
    "argv",
    [[], ["--note"], ["--notes", "extra"], ["--forget", "1", "extra"], ["--note", "--notes", "x"], ["--forget", "x"]],
)
def test_usage_errors(fake_omp, capsys, stdin, argv):
    code, out, err = run(capsys, stdin, argv)
    assert code == 2
    assert out == ""
    assert "usage: gigachad" in err


def test_version(capsys):
    with pytest.raises(SystemExit) as info:
        gigachad.main(["--version"])
    assert info.value.code == 0
    assert capsys.readouterr().out.strip() == f"gigachad {gigachad.VERSION}"


def test_fake_omp_rejects_missing_isolation_flags(fake_omp, capsys, stdin, monkeypatch):
    """The fake is only useful if it actually enforces the invocation contract."""
    monkeypatch.setattr(gigachad, "OMP_ISOLATION_FLAGS", ("--no-session",))
    code, _, err = run(capsys, stdin, ["-n", "[scenario:proposals] x"])
    assert code == 2
    assert "missing required flags" in err and "--no-tools" in err


def test_scratch_cwd_is_not_the_project(fake_omp, capsys, stdin, monkeypatch):
    seen = {}
    real = gigachad.omp_argv

    def spy(binary, system_prompt, model, scratch):
        seen["scratch"] = scratch
        return real(binary, system_prompt, model, scratch)

    monkeypatch.setattr(gigachad, "omp_argv", spy)
    run(capsys, stdin, ["-n", "[scenario:proposals] x"])
    assert os.path.abspath(seen["scratch"]) != os.path.abspath(os.getcwd())
    assert not os.path.exists(seen["scratch"])  # cleaned up after the call
