# Gigachad CLI — design and technical specification

Downstream of [README.md](README.md) (the master spec). This file describes
*how* the behaviour in the README is realised and is expected to change more
often than the README. If something here contradicts the README, the README
wins and this file is wrong.

## Repository layout

```
gigachad.py        the whole tool: single file, stdlib only, Python >= 3.12
tests/             pytest suite; never invokes the real omp binary
  conftest.py      shared fixtures (fake omp, captured terminal, scripted keys)
  fake_omp.py      stand-in for `omp` that emits omp's `--mode json` event stream
  test_*.py
pyproject.toml     poetry project; no runtime dependencies, pytest as dev dependency
.github/workflows/
  test.yml         pytest on ubuntu/windows/macos x Python 3.12/3.13 (PRs; reused by release)
  release.yml      every push to master: run test.yml, then tag v<MAJOR>.<N> and publish gigachad.py
README.md          master spec (end-user behaviour)
DESIGN.md          this file
AGENTS.md          how work on this repository is done
```

The script stays a single file because the interactive surface is small
(one menu, one line editor, one confirmation), and the stdlib covers it:
`termios`/`tty` on POSIX, `msvcrt` on Windows, `shutil.get_terminal_size`,
`subprocess`, `json`, `argparse`. Re-evaluate if the UI grows beyond one
screen of state.

## Runtime flow

```mermaid
flowchart TD
  A[argv → request text] --> B[collect context: OS, shell, cwd]
  B --> C[build system prompt + user prompt]
  C --> D[spawn omp headless, fresh session, no tools]
  D --> E[parse JSON event stream → assistant text]
  E --> F[parse protocol JSON]
  F -->|proposals| G[render menu, wait for key]
  F -->|question| H[print question, read answer]
  H -->|round < 3| C
  H -->|round == 3 exhausted| X[exit 2]
  F -->|refusal / unparsable| X
  G -->|Enter| I[run command in shell, exit with its status]
  G -->|e| J[edit line] --> I
  G -->|Esc / other| K[exit 1]
```

## Invoking omp

Verified against omp 18.6.0 (`omp launch --help`, live probe of the JSON
stream). Command line:

```
omp -p --mode json
    --no-tools --no-extensions --no-skills --no-rules --no-lsp
    --no-session --no-title
    --thinking off
    --cwd <empty temp dir>
    --system-prompt <multi-line literal>
    [--model <id-or-role>]
```

- `-p --mode json`: headless, newline-delimited JSON events on stdout; the
  assistant reply is the `message_end` event whose `message.role` is
  `assistant`. Terminal failures give a non-zero exit status.
- `--no-tools` removes every built-in tool. The live probe shows
  `requestControls.tools.declared: []` in the assistant message, i.e. no MCP
  or extension tools are offered either. The script additionally asserts
  that `declared` is empty when the field is present and aborts otherwise
  (defense in depth; the model must only ever have the text protocol).
- `--no-extensions --no-skills --no-rules --no-lsp`: nothing discovered from
  the user's omp config or the project reaches the model.
- `--no-session --no-title`: ephemeral; nothing written to session storage,
  no title-generation call.
- `--thinking off`: latency; the task is a lookup, not a proof.
- `--cwd <empty temp dir>`: omp is pointed away from the user's project so
  that project-level config (`.omp/`, `mcp.json`, context files) is never
  discovered. The real cwd is passed to the model as text in the prompt.
- `--system-prompt`: a multi-line literal is used verbatim (omp only tries a
  file read for single-line values).
- The user prompt is written to omp's stdin (non-TTY stdin is read to EOF as
  prompt text). This avoids argv quoting/length limits on Windows.
- `--model` is added only when `--model` was given on the gigachad command
  line or `GIGACHAD_MODEL` is set.

The omp binary is `omp` on `PATH` (resolved with `shutil.which`, so the
`.exe` shim on Windows is found); `GIGACHAD_OMP_BIN` overrides it. A value
ending in `.py` is run under the current interpreter, which is how the tests
substitute `tests/fake_omp.py` portably.

A missing binary, non-zero exit, or a stream without an assistant message is
reported on stderr with omp's stderr tail and exits with status 2.

## The protocol

The model's entire interface is: *reply with one JSON object*. The system
prompt defines the schema; the script parses the first `{ ... }` object in
the reply (a ```json fence around it is tolerated, nothing else).

```json
{"proposals": [
  {"command": "git config --local commit.gpgsign false",
   "explanation": "Configures the current repository to not invoke gpg signing.",
   "needs_current_shell": false}
]}
```

```json
{"question": "Which repository: the current directory is not inside one."}
```

```json
{"refusal": "No portable single command does that; use a script."}
```

Rules enforced by the script (not trusted to the model):

- Exactly one of `proposals`, `question`, `refusal` must be present.
- `proposals`: 1–3 entries; extras are dropped. `command` non-empty
  single line (the model is told multi-command lines must be joined with
  `&&`). `explanation` is clipped to one terminal line when rendered.
  `needs_current_shell` optional, default `false`; when `true` the UI adds a
  note that the effect will not persist in the calling shell.
- `question`: non-empty string. Rejected on the final round (treated as a
  refusal with that text).
- Anything else → "could not understand the model's reply", raw text shown,
  exit 2.

### System prompt

Static text embedded in the script, roughly:

- Role: you translate a plain-language request into a shell command for the
  given OS/shell. You cannot run anything; the user will review and confirm.
- Output: exactly one JSON object matching the schema above, no prose.
- Prefer a single best proposal. Offer 2–3 only when the request has
  distinct, equally plausible readings; order by likelihood.
- Commands must be safe to show as-is: no placeholders like `<file>` when
  the request gives the value; use placeholders only when unavoidable and say
  so in the explanation.
- Use the syntax of the stated shell (Git Bash is POSIX `bash`, not
  PowerShell/cmd).
- Ask a question only when no reasonable proposal is possible; one question,
  short. This paragraph is deliberately brief so it does not invite
  questions.
- On the final round (injected per call): do not ask; propose or refuse.

### User prompt

```
Environment:
  os: Windows 11 (10.0.22631)
  shell: Git Bash (MINGW64), bash
  cwd: E:/Code/foo

User notes (background the user saved earlier; use only if relevant):
- tokei is available for counting lines of code
- ffmpeg is available

Request: disable gpg signing for current repo
```

With clarification history (rounds 2–3):

```
...
Request: set up the thing
Your question: Which "thing": a Python venv, a git repo, or something else?
Answer: a python venv
```

Each round is a brand-new omp process; the history lives only in this text.

## Context collection

- OS: `platform.system()` + `platform.release()`/`platform.version()`
  summarised (Windows build number, Linux kernel, macOS version).
- Shell: `MSYSTEM` set → `Git Bash (<MSYSTEM>)`; else `SHELL` basename; else
  `bash` if found on `PATH`; else `sh`; else (Windows) `cmd`. The same
  detection decides the executable used to run the command.
- cwd: `os.getcwd()` with backslashes normalised to `/` on Windows (Git Bash
  convention).

No git calls. The only file read is the notes file (below).

## Persistent notes

- Location: `$GIGACHAD_HOME/notes`, default `~/.gigachad/notes`
  (`Path.home()`); the directory is created on first `--note`.
- Format: UTF-8 text, one note per line, in insertion order. Blank lines
  and surrounding whitespace are ignored on read, so the file can be edited
  by hand. A note given with embedded newlines is collapsed to one line.
- `--note TEXT...`: joins the arguments with spaces, appends one line, prints
  `noted (N notes)` to stderr, exit 0. Nothing is sent to omp.
- `--notes`: prints `1  text` per note to stdout (`no notes` on stderr when
  empty), exit 0.
- `--forget N`: removes the 1-based note N, rewrites the file, prints
  `forgot: text`; out-of-range N → usage error, exit 2.
- The three note flags are mutually exclusive with each other and with a
  request; mixing them is a usage error.
- On every request, the notes are read once and rendered into the user
  prompt as the `User notes` section shown above; the section is omitted
  when there are no notes. The model never writes notes.

## Terminal UI

All UI goes to **stderr**; stdout carries only `--dry-run` output and the
executed command's own output. This keeps `gigachad ... > file` meaningful.

### Rendering

- Width: `os.get_terminal_size(stderr)`, then stdout, then `COLUMNS`, then 80.
  Queried at every render so a resize between renders is picked up.
- Layout per proposal (number shown only when there are several):

  ```
  ▸ 1  git config --local commit.gpgsign false
       Configures the current repository to not invoke gpg signing.
  ```

  Command in bold (and colour when enabled), explanation dimmed, wrapped to
  width with a hanging indent; long commands wrap with the same indent so the
  full command is always visible.
- Footer line: `[Enter] run  [e] edit  [↑↓/1-3] choose  [Esc] cancel`
  (choose segment only with several proposals).
- Colour: ANSI SGR when stderr is a TTY and `NO_COLOR` is unset. On Windows
  the script enables `ENABLE_VIRTUAL_TERMINAL_PROCESSING` on the stderr
  console handle via `ctypes` (no-op if it fails).
- Highlight change re-renders the block in place: cursor up N lines, clear
  to end of screen, redraw. N is recomputed from the previous render's line
  count, so wraps are handled as long as the width did not change between
  renders (acceptable; a resize mid-menu may leave a stale line).

### Input

Two input modes, chosen at startup:

- **Raw keys** when stdin is a TTY: POSIX uses `termios`/`tty.setraw` on
  stdin with a lone `ESC` distinguished from an `ESC [ A` sequence by a
  50 ms `select` on the fd; Windows uses `msvcrt.getwch()` with the
  `\x00`/`\xe0` prefix for arrows (`H` up, `P` down). Keys: `Enter` run,
  `e` edit, `Up`/`Down`/`1`–`3` move, `Ctrl+C` → exit 130, everything else
  (`Esc`, `Backspace`, `q`, `n`, …) cancel → exit 1.
- **Line mode** otherwise (and selectable with `--no-raw` for debugging):
  one prompt `run [1]? Enter=run, 2-3=pick, e=edit, other=cancel: ` read
  with `input()`.

Git Bash in Windows Terminal runs on ConPTY, so Windows Python sees a real
console and raw mode works. Under mintty the stdin is a pipe and line mode is
used automatically.

### Edit

- POSIX with `readline` importable: `input()` prefilled through
  `readline.set_startup_hook(insert_text)`, so the user edits in place.
- Otherwise (Windows): the current command is printed, then `edit> ` reads a
  full replacement; empty input keeps the original.
- Empty result after stripping cancels.

## Executing the command

`subprocess.run([shell_exe, "-c", command])` with the detected shell, cwd
unchanged, stdio inherited. Exit status of gigachad = exit status of the
command. On Windows `cmd` fallback the argv is `["cmd", "/c", command]`.

## `--install`

- Alias line: `alias gigachad='"<python>" "<script>"'` where `<python>` is
  `sys.executable` and `<script>` is `Path(__file__).resolve()`, both with
  backslashes turned into `/` (Git Bash accepts `C:/...`). Inner double
  quotes handle spaces (`C:/Program Files/...`); a path containing a quote
  character is refused with a usage error rather than mis-quoted.
- Candidates: `~/.bashrc`, `~/.bash_profile`, `~/.profile`, `~/.zshrc`,
  `~/.bash_aliases` (`Path.home()`; on Git Bash this is `%USERPROFILE%`,
  the same directory as bash's `~`). Existing files are offered sorted by
  size descending (largest preselected). With no existing file the single
  candidate is `~/.bashrc` (to be created).
- Plan per candidate: if the file has a line starting with `alias gigachad=`
  the plan is *replace line N* (old line shown), otherwise *append* (a
  leading blank line is added when the file does not end with one).
- UI: the alias line is printed once, then the candidates go through
  `choose()` as `Proposal(command=<~/path>, explanation=<plan>)`; `Enter`
  applies the plan to the highlighted file. `e` returns a custom path,
  which is planned and shown as a single-option menu before applying.
  Cancel → exit 1, file untouched. Success prints
  `installed: <path>` and a reminder to `source` it or open a new
  terminal, exit 0.
- Writes are atomic per file (`write_text` of the full new content); no
  backup is made since the change is a one-line append/replace that was
  previewed.

## Exit codes

| code | meaning |
| --- | --- |
| 0 | command ran and returned 0; or `--dry-run` printed proposals |
| N | the executed command returned N |
| 1 | user cancelled |
| 2 | omp failed, reply not understood, model refused, rounds exhausted, bad usage |
| 130 | Ctrl+C |

## Command-line interface

```
gigachad [-n|--dry-run] [--model ID] [--no-raw] REQUEST...
gigachad --note TEXT... | --notes | --forget N
gigachad --install
gigachad --version | -h
```

`REQUEST...` is joined with single spaces. An empty request prints usage and
exits 2. `GIGACHAD_MODEL`, `GIGACHAD_OMP_BIN`, and `GIGACHAD_HOME` are the
only environment variables read besides shell/OS detection (`MSYSTEM`,
`SHELL`, `NO_COLOR`, `COLUMNS`).

## Code structure inside `gigachad.py`

Top-level functions, no classes beyond small dataclasses, so tests can target
each seam:

- `parse_args(argv) -> Namespace`
- `collect_context() -> Context` (os, shell label, shell argv, cwd)
- `notes_path() -> Path`, `read_notes(path) -> list[str]`,
  `append_note(path, text)`, `forget_note(path, index) -> str`
- `build_system_prompt(final_round: bool) -> str`
- `build_user_prompt(ctx, notes, request, history) -> str`
- `run_omp(system_prompt, user_prompt, model) -> str` — spawns the binary,
  returns assistant text; raises `OmpError`
- `extract_assistant_text(json_lines) -> str` — pure; also checks
  `tools.declared`
- `parse_reply(text) -> Reply` — pure; `Reply` is one of `Proposals`,
  `Question`, `Refusal`
- `render_proposals(proposals, selected, width, color) -> list[str]` — pure
- `choose(proposals, io) -> Choice` — the menu loop over an `io` object that
  bundles `read_key`, `write`, `width`, `edit`; tests inject a scripted one
- `execute(command, ctx) -> int`
- `alias_line() -> str`, `rc_candidates(home) -> list[Path]`,
  `install_plan(path, line) -> InstallPlan` (pure), `run_install(io, home)`
- `main(argv) -> int`

## Testing strategy

- Pure functions (`parse_reply`, `extract_assistant_text`,
  `render_proposals`, prompt builders, context detection with patched
  environment, note file read/append/forget under a `tmp_path`
  `GIGACHAD_HOME`) are unit-tested directly.
- `run_omp` is tested end-to-end through `tests/fake_omp.py`, selected via
  `GIGACHAD_OMP_BIN`. The fake validates the flags gigachad is required to
  pass (fails loudly if `--no-tools` or `--no-session` is missing), reads the
  prompt from stdin, and emits a `session` header plus `message_end` lines in
  the shape observed from omp 18.6.0. Scenarios (proposals, question,
  refusal, garbage, non-zero exit, declared tools present) are selected by a
  marker in the prompt text.
- The menu loop is tested with a scripted `io` (key sequence in, captured
  output) covering: Enter on single, arrow/number selection, edit, cancel
  keys, Ctrl+C, line-mode prompt.
- `execute` is tested with a harmless command (`exit 3` → 3).
- `--install` is tested under a `tmp_path` home: candidate ordering,
  append vs replace plans, custom path via `e`, cancel leaves files
  untouched, and the written alias line resolves to absolute paths.
- Nothing in the suite spawns the real `omp`; live verification is manual.

## Dev environment

```
poetry install --no-root   # creates the venv with pytest
poetry run pytest
python gigachad.py -n "list files"   # manual run against real omp
```

The script is not packaged: always install with `--no-root` (the installed
poetry 1.7 has no `package-mode`).

## CI and releases

- `test.yml` runs the suite on pull requests and as a reusable workflow,
  across Linux, Windows, and macOS with Python 3.12 and 3.13. Windows
  coverage matters: the raw-key and shell-detection paths differ there, and
  the fake-omp `.py` substitution must work under both interpreters.
- `release.yml` runs on every push to `master` (serialised through a
  `concurrency` group): it reuses `test.yml`, and only if that passes it
  1. reads `MAJOR` from `gigachad.py`,
  2. finds the highest existing `v<MAJOR>.<N>` tag (numeric sort) and picks
     `N + 1`, or `1` when the major has no release yet,
  3. stamps `VERSION = "<MAJOR>.<N>"` into its working copy of
     `gigachad.py` (the repository keeps `VERSION = f"{MAJOR}.0-dev"`; no
     commit is made back),
  4. runs `gh release create v<MAJOR>.<N> gigachad.py --target $GITHUB_SHA
     --generate-notes`, which creates the tag and the release with the
     stamped script as the only asset.
- Version scheme: `MAJOR.N`. `MAJOR` is edited by hand and means
  backwards-incompatible change; `N` is a release counter within the major.
  There is no third component because nothing would decide it.
- A downloaded release prints `gigachad <MAJOR>.<N>` for `--version`; a
  checkout prints `<MAJOR>.0-dev`.
