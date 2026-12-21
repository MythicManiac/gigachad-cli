# Gigachad CLI

`gigachad` turns a vague description of what you want to do in your terminal
into a concrete shell command, shows it to you, and runs it only after you
confirm.

```
$ gigachad disable gpg signing for current repo

  git config --local commit.gpgsign false

  Configures the current repository to not invoke gpg signing on commits.

  [Enter] run   [e] edit   [Esc] cancel
```

This file is the **master specification** of the project. Everything else in
the repository (technical design, tests, the script itself) is derived from it.
When the desired behaviour changes, change it here first.

- [DESIGN.md](DESIGN.md) — project structure and technical specification
  (how the behaviour below is realised; changes more often than this file).
- [AGENTS.md](AGENTS.md) — how work on this project is done and where things
  are documented.

## What the user gets

### The command

- Prefix: `gigachad`. Everything after it is the request, written in plain
  language, no quoting required: `gigachad list files larger than 100MB here`.
- The request is sent to an LLM through [omp](https://github.com/can1357/oh-my-pi)
  (the user's agent harness). Every invocation is a **fresh session**: no
  memory of earlier requests, nothing saved.
- The model never executes anything. The **only** thing it can do is answer
  through the protocol defined by this project: propose one or more commands,
  or ask one clarifying question. It has no file, shell, web, or other tools,
  and no project context files, skills, rules, or extensions are loaded.

### The proposal

- The script presents one proposal, or up to three when the request is
  genuinely ambiguous (the model may offer several so the user does not need
  another round-trip).
- Each proposal has two clearly separated parts: the **command** (exactly what
  will run) and a one-line **explanation** (what it does, in plain words).
- The output is formatted to the width of the terminal, with the command
  visually distinct from the explanation.

### Confirming

- Nothing runs automatically.
- Single proposal: `Enter` runs it. Multiple proposals: the first is
  highlighted; arrow keys or the proposal number move the highlight; `Enter`
  runs the highlighted one.
- `e` opens the highlighted command for editing on the current line before
  running it.
- `Esc`, `Ctrl+C`, `Backspace`, `q`, `n`, or any other unrecognised key cancels.
  Cancelling never runs anything and exits with a non-zero status.
- When the terminal does not support single-key input (for example when
  output is piped), the same choices are offered as a one-line text prompt
  (`Enter` = run, number = pick, `e` = edit, anything else = cancel).

### Running

- A confirmed command is executed by the script in the user's shell
  (`bash` on Git Bash / Linux / macOS) from the current directory, with the
  command's output going straight to the terminal. The script exits with the
  command's exit status.
- Because the command runs in a child shell, changes to shell state
  (`cd`, `export`, aliases) do not persist in the calling shell. The script
  will say so when a proposed command only makes sense in the current shell.

### Asking back

- If the request is too vague to propose anything sensible, the model may ask
  **one** question. The user answers on the command line; the answer together
  with the original request and the question are sent again in a new fresh
  session.
- At most three question rounds per invocation; after that the model must
  propose or give up with a short reason.
- Asking back is a last resort, not a habit: the model is instructed to prefer
  offering alternatives over asking.

### Context given to the model

Only these facts about the environment accompany the request:

- operating system (e.g. Windows 11, Linux),
- shell in use (e.g. Git Bash / MINGW64, bash, zsh),
- current working directory path,
- the user's persistent notes (see below), verbatim.

Nothing else is read from the machine. The model therefore reasons about the
project only from the directory path, the notes, and the request itself.

### Persistent notes

The user can tell gigachad things worth remembering across invocations, such
as tools that are installed system-wide:

```
$ gigachad --note tokei is available for counting lines of code
$ gigachad --note ffmpeg is available
```

- Notes are short free-text lines, written by the user only; gigachad never
  adds notes on its own.
- They are stored in `~/.gigachad/notes` (one note per line, plain text,
  editable by hand) and sent with every request under a heading that marks
  them as background that may or may not be relevant.
- `gigachad --notes` lists them numbered; `gigachad --forget N` removes
  note N.
- `GIGACHAD_HOME` overrides the `~/.gigachad` directory.

### Options

- `gigachad -n <request>` / `--dry-run`: print the proposal(s) and exit without
  prompting or running anything.
- `gigachad --model <id-or-role> <request>`: choose the omp model; defaults to
  omp's configured default model. The environment variable `GIGACHAD_MODEL`
  sets the same thing.
- `gigachad --help`, `gigachad --version`.

### Installation

- Requirements: Python 3.12 or newer, `omp` installed and authenticated.
- The script is a single file with no dependencies beyond the Python standard
  library. Download `gigachad.py` from the latest
  [GitHub release](https://github.com/MythicManiac/gigachad-cli/releases)
  (or clone the repository), put it anywhere, and alias it in your shell rc:

  ```sh
  alias gigachad='python /path/to/gigachad.py'
  ```

- Or let it do that for you:

  ```
  $ python /path/to/gigachad.py --install
  ```

  `--install` works from any directory: it resolves the absolute paths of the
  Python interpreter running it and of the script itself, builds the alias
  line, and offers to add it to a shell rc file. It looks for the usual
  files (`~/.bashrc`, `~/.bash_profile`, `~/.profile`, `~/.zshrc`,
  `~/.bash_aliases`); when several exist they are offered through the same
  menu as command proposals, the one with the most content preselected. If
  none exist, `~/.bashrc` is created. The exact line and the exact edit
  (append, or replace an existing `gigachad` alias) are shown before
  anything is written; nothing is written without confirmation. `e` lets
  the user type a different rc file path.

## Non-goals

- No persistent history, learning, or memory between invocations beyond the
  notes the user writes explicitly.
- No automatic execution of anything.
- No reading of files, git state, or environment variables beyond those listed
  under *Context given to the model*.
- No support for Python older than 3.12.
