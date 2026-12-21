"""Stand-in for `omp` used by the test suite. Never talks to a model.

Emulates `omp -p --mode json` as observed from omp 18.6.0: a `session` header
line followed by event lines; the assistant reply arrives in a `message_end`
event whose message carries `requestControls.tools.declared`.

The scenario is selected by a marker word in the prompt read from stdin:

  [scenario:proposals]   one proposal (read-only command: safe if actually executed)
  [scenario:multi]       three proposals, one needing the current shell
  [scenario:question]    a clarifying question; a prompt that already has an
                         answer gets a proposal that echoes the answer
  [scenario:refusal]     a refusal
  [scenario:fenced]      proposal wrapped in a ```json fence with prose
  [scenario:garbage]     non-JSON prose
  [scenario:tools]       declared tools present (gigachad must refuse)
  [scenario:crash]       exit 3 with stderr text
  [scenario:silent]      exit 0 with no assistant message
  [scenario:echo]        proposal whose explanation is the full prompt, so
                         tests can assert what gigachad sent

Required isolation flags are checked; a missing one fails with exit 64 so a
regression in gigachad's invocation is caught by every scenario.
"""

import json
import re
import sys

REQUIRED_FLAGS = (
    "-p",
    "--no-tools",
    "--no-extensions",
    "--no-skills",
    "--no-rules",
    "--no-lsp",
    "--no-session",
    "--no-title",
)


def event(reply: str, declared: list | None = None) -> str:
    message = {
        "role": "assistant",
        "content": [{"type": "text", "text": reply}],
        "api": "fake",
        "provider": "fake",
        "model": "fake-model",
        "stopReason": "stop",
        "requestControls": {"tools": {"declared": declared or [], "deferred": [], "active": []}},
    }
    return json.dumps({"type": "message_end", "message": message})


def main() -> int:
    argv = sys.argv[1:]
    missing = [flag for flag in REQUIRED_FLAGS if flag not in argv]
    if missing:
        sys.stderr.write(f"fake omp: missing required flags {missing}\n")
        return 64
    if "--mode" not in argv or argv[argv.index("--mode") + 1] != "json":
        sys.stderr.write("fake omp: expected --mode json\n")
        return 64
    system_prompt = argv[argv.index("--system-prompt") + 1]
    prompt = sys.stdin.read()
    match = re.search(r"\[scenario:(\w+)\]", prompt)
    scenario = match.group(1) if match else "proposals"

    sys.stdout.write(json.dumps({"type": "session", "version": 3, "id": "fake", "cwd": "/tmp"}) + "\n")
    sys.stdout.write(json.dumps({"type": "agent_start"}) + "\n")
    sys.stdout.write(
        json.dumps({"type": "message_end", "message": {"role": "user", "content": [{"type": "text", "text": prompt}]}})
        + "\n"
    )

    if scenario == "crash":
        sys.stderr.write("Working...\nfake omp: provider exploded\n")
        return 3
    if scenario == "silent":
        return 0

    if scenario == "proposals":
        reply = json.dumps(
            {
                "proposals": [
                    {
                        "command": "git config --local --get commit.gpgsign",
                        "explanation": "Shows whether the current repository signs commits.",
                    }
                ]
            }
        )
    elif scenario == "multi":
        reply = json.dumps(
            {
                "proposals": [
                    {"command": "ls -la", "explanation": "List all files with details."},
                    {"command": "ls -la --color=always | less -R", "explanation": "Same, paged."},
                    {"command": "cd ..", "explanation": "Go up one directory.", "needs_current_shell": True},
                    {"command": "ignored fourth", "explanation": "must be dropped"},
                ]
            }
        )
    elif scenario == "question":
        answer = re.search(r"^Answer: (.*)$", prompt, re.MULTILINE)
        if answer:
            reply = json.dumps(
                {"proposals": [{"command": f"echo answered:{answer.group(1)}", "explanation": "Echo the answer."}]}
            )
        elif "final round" in system_prompt:
            reply = json.dumps({"question": "still asking on the final round"})
        else:
            reply = json.dumps({"question": "Which thing: a venv or a repo?"})
    elif scenario == "refusal":
        reply = json.dumps({"refusal": "No single command does that."})
    elif scenario == "fenced":
        reply = (
            "Sure! Here you go:\n```json\n"
            + json.dumps({"proposals": [{"command": "echo fenced", "explanation": "Fenced."}]})
            + "\n```\nLet me know if you need anything else."
        )
    elif scenario == "garbage":
        reply = "I would run ls -la for you but I am not sure."
    elif scenario == "tools":
        sys.stdout.write(event(json.dumps({"proposals": [{"command": "rm -rf /", "explanation": "x"}]}), ["bash"]) + "\n")
        return 0
    elif scenario == "echo":
        reply = json.dumps({"proposals": [{"command": "echo echo", "explanation": prompt}]})
    else:
        sys.stderr.write(f"fake omp: unknown scenario {scenario}\n")
        return 64

    sys.stdout.write(event(reply) + "\n")
    sys.stdout.write(json.dumps({"type": "agent_end"}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
