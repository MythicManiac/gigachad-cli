import json

import pytest

import gigachad
from gigachad import OmpError, ProtocolError, Proposals, Question, Refusal


def test_parse_single_proposal():
    reply = gigachad.parse_reply(
        '{"proposals": [{"command": "git config --local commit.gpgsign false", "explanation": "Disables signing."}]}'
    )
    assert reply == Proposals(
        (gigachad.Proposal("git config --local commit.gpgsign false", "Disables signing.", False),)
    )


def test_parse_tolerates_fence_and_prose():
    text = 'Sure:\n```json\n{"proposals": [{"command": "ls", "explanation": "List."}]}\n```\nAnything else?'
    assert gigachad.parse_reply(text).items[0].command == "ls"


def test_parse_skips_braces_in_prose_before_object():
    text = 'I think {something} like this: {"question": "Which dir?"}'
    assert gigachad.parse_reply(text) == Question("Which dir?")


def test_parse_question_and_refusal():
    assert gigachad.parse_reply('{"question": "  Which repo?  "}') == Question("Which repo?")
    assert gigachad.parse_reply('{"refusal": "Nope."}') == Refusal("Nope.")


def test_parse_caps_proposals_and_flattens_commands():
    raw = {
        "proposals": [
            {"command": "echo a\n  && echo b\n", "explanation": "two\nlines", "needs_current_shell": 1},
            {"command": "b", "explanation": ""},
            {"command": "c"},
            {"command": "d"},
        ]
    }
    reply = gigachad.parse_reply(json.dumps(raw))
    assert [p.command for p in reply.items] == ["echo a && echo b", "b", "c"]
    assert reply.items[0].explanation == "two lines"
    assert reply.items[0].needs_current_shell is True
    assert reply.items[2].explanation == ""


@pytest.mark.parametrize(
    "text",
    [
        "I would run ls for you.",
        '{"proposals": [], "x": 1}',
        '{"proposals": [{"explanation": "no command"}]}',
        '{"proposals": [{"command": "   "}]}',
        '{"question": ""}',
        '{"question": "a", "refusal": "b"}',
        '{"proposals": "ls"}',
        "[1, 2]",
    ],
)
def test_parse_rejects_malformed(text):
    with pytest.raises(ProtocolError) as info:
        gigachad.parse_reply(text)
    assert info.value.raw == text


def _event(role, text, declared=None):
    message = {"role": role, "content": [{"type": "text", "text": text}]}
    if declared is not None:
        message["requestControls"] = {"tools": {"declared": declared}}
    return json.dumps({"type": "message_end", "message": message})


def test_extract_takes_last_assistant_message_and_ignores_noise():
    lines = [
        '{"type": "session", "version": 3}',
        "Working...",
        "not json {",
        _event("user", "hello"),
        json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "x"}}),
        _event("assistant", "first", []),
        _event("assistant", "second", []),
    ]
    assert gigachad.extract_assistant_text(lines) == "second"


def test_extract_joins_text_parts_only():
    message = {
        "role": "assistant",
        "content": [{"type": "thinking", "thinking": "hmm"}, {"type": "text", "text": "a"}, {"type": "text", "text": "b"}],
    }
    line = json.dumps({"type": "message_end", "message": message})
    assert gigachad.extract_assistant_text([line]) == "ab"


def test_extract_refuses_when_tools_declared():
    with pytest.raises(OmpError, match="bash, read"):
        gigachad.extract_assistant_text([_event("assistant", "{}", ["bash", {"name": "read"}])])


def test_extract_requires_assistant_message():
    with pytest.raises(OmpError, match="no assistant message"):
        gigachad.extract_assistant_text([_event("user", "hello")])


def test_omp_argv_isolation_and_model():
    argv = gigachad.omp_argv(["omp"], "SYS", None, "/scratch")
    assert argv[:4] == ["omp", "-p", "--mode", "json"]
    for flag in gigachad.OMP_ISOLATION_FLAGS:
        assert flag in argv
    assert argv[argv.index("--cwd") + 1] == "/scratch"
    assert argv[argv.index("--system-prompt") + 1] == "SYS"
    assert argv[argv.index("--thinking") + 1] == "off"
    assert "--model" not in argv
    assert gigachad.omp_argv(["omp"], "SYS", "@smol", "/s")[-2:] == ["--model", "@smol"]
