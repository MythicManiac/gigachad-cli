#!/usr/bin/env python3
"""Gigachad CLI: turn a plain-language request into a confirmed shell command.

Single file, standard library only, Python 3.12+. See README.md (behaviour)
and DESIGN.md (how it works).
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import textwrap
from dataclasses import dataclass
from pathlib import Path

MAJOR = 0  # bump by hand; a new major means backwards-incompatible changes
VERSION = f"{MAJOR}.0-dev"  # the release workflow replaces this line with the released version
MAX_ROUNDS = 3
MAX_PROPOSALS = 3
MIN_WIDTH = 20

OMP_ISOLATION_FLAGS = (
    "--no-tools",
    "--no-extensions",
    "--no-skills",
    "--no-rules",
    "--no-lsp",
    "--no-session",
    "--no-title",
)


class UsageError(Exception):
    pass


class OmpError(Exception):
    pass


class ProtocolError(Exception):
    def __init__(self, reason: str, raw: str) -> None:
        super().__init__(reason)
        self.raw = raw


@dataclass(frozen=True)
class Context:
    os: str
    shell: str
    shell_argv: tuple[str, ...]
    cwd: str


@dataclass(frozen=True)
class Proposal:
    command: str
    explanation: str
    needs_current_shell: bool = False


@dataclass(frozen=True)
class Proposals:
    items: tuple[Proposal, ...]


@dataclass(frozen=True)
class Question:
    text: str


@dataclass(frozen=True)
class Refusal:
    text: str


Reply = Proposals | Question | Refusal


@dataclass(frozen=True)
class Exchange:
    question: str
    answer: str


# --------------------------------------------------------------------------- context


def describe_os() -> str:
    system = platform.system()
    if system == "Windows":
        version = platform.version()
        try:
            build = int(version.split(".")[-1])
        except ValueError:
            build = 0
        name = "Windows 11" if build >= 22000 else f"Windows {platform.release()}"
        return f"{name} ({version})"
    if system == "Darwin":
        return f"macOS {platform.mac_ver()[0]}"
    if system == "Linux":
        return f"Linux {platform.release()}"
    return f"{system} {platform.release()}".strip()


def detect_shell(env: dict[str, str] | os._Environ[str], which=shutil.which) -> tuple[str, tuple[str, ...]]:
    """Return (label for the model, argv prefix used to execute a command)."""
    msystem = env.get("MSYSTEM")
    if msystem:
        return f"Git Bash ({msystem}), bash", (which("bash") or "bash", "-c")
    shell = env.get("SHELL")
    if shell:
        name = os.path.basename(shell)
        exe = shell if os.path.isfile(shell) else which(name) or shell
        return name, (exe, "-c")
    for candidate in ("bash", "sh"):
        exe = which(candidate)
        if exe:
            return candidate, (exe, "-c")
    if os.name == "nt":
        return "cmd", ("cmd", "/c")
    return "sh", ("/bin/sh", "-c")


def collect_context(env: dict[str, str] | os._Environ[str] = os.environ) -> Context:
    label, argv = detect_shell(env)
    cwd = os.getcwd()
    if os.name == "nt":
        cwd = cwd.replace("\\", "/")
    return Context(os=describe_os(), shell=label, shell_argv=argv, cwd=cwd)


# --------------------------------------------------------------------------- notes


def notes_path(env: dict[str, str] | os._Environ[str] = os.environ) -> Path:
    home = env.get("GIGACHAD_HOME")
    base = Path(home) if home else Path.home() / ".gigachad"
    return base / "notes"


def read_notes(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    return [line.strip() for line in text.splitlines() if line.strip()]


def append_note(path: Path, text: str) -> int:
    note = " ".join(text.split())
    if not note:
        raise UsageError("note text is empty")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(note + "\n")
    return len(read_notes(path))


def forget_note(path: Path, index: int) -> str:
    notes = read_notes(path)
    if not 1 <= index <= len(notes):
        raise UsageError(f"no note {index} (there are {len(notes)})")
    removed = notes.pop(index - 1)
    path.write_text("".join(note + "\n" for note in notes), encoding="utf-8")
    return removed


# --------------------------------------------------------------------------- prompts

SYSTEM_PROMPT = """\
You translate a plain-language request into a shell command for the user's
operating system and shell. You cannot run anything and have no tools: the
user reviews what you propose and decides whether to run it.

Reply with exactly one JSON object and nothing else (no prose, no code fence).
One of these shapes:

{"proposals": [{"command": "...", "explanation": "...", "needs_current_shell": false}]}
{"question": "..."}
{"refusal": "..."}

Rules:
- Prefer a single best proposal. Offer two or three (ordered by likelihood)
  only when the request has distinct, equally plausible readings.
- "command" is one line, ready to run as-is in the stated shell. Join several
  steps with &&. Do not use placeholders like <file> when the request gives the
  value; if a placeholder is unavoidable, say so in the explanation.
- "explanation" is one short sentence saying what the command does.
- "needs_current_shell" is true only when the command changes the calling
  shell's state (cd, export, source, alias, ...), which will not persist
  because the user runs it in a child shell.
- Use the syntax of the stated shell. Git Bash is POSIX bash, not PowerShell
  or cmd.
- The user's notes are background facts; use them only when relevant.
- Ask a question only when no reasonable proposal is possible. One short
  question. Prefer offering alternative proposals over asking.
- Use "refusal" when no sensible command exists; keep the reason short.
"""

FINAL_ROUND_SUFFIX = """
This is the final round: do not ask a question. Propose or refuse.
"""


def build_system_prompt(final_round: bool) -> str:
    return SYSTEM_PROMPT + FINAL_ROUND_SUFFIX if final_round else SYSTEM_PROMPT


def build_user_prompt(ctx: Context, notes: list[str], request: str, history: list[Exchange]) -> str:
    parts = [
        "Environment:",
        f"  os: {ctx.os}",
        f"  shell: {ctx.shell}",
        f"  cwd: {ctx.cwd}",
        "",
    ]
    if notes:
        parts.append("User notes (background the user saved earlier; use only if relevant):")
        parts.extend(f"- {note}" for note in notes)
        parts.append("")
    parts.append(f"Request: {request}")
    for exchange in history:
        parts.append(f"Your question: {exchange.question}")
        parts.append(f"Answer: {exchange.answer}")
    return "\n".join(parts) + "\n"


# --------------------------------------------------------------------------- omp


def omp_argv(binary: list[str], system_prompt: str, model: str | None, scratch_dir: str) -> list[str]:
    argv = [*binary, "-p", "--mode", "json", *OMP_ISOLATION_FLAGS]
    argv += ["--thinking", "off", "--cwd", scratch_dir, "--system-prompt", system_prompt]
    if model:
        argv += ["--model", model]
    return argv


def resolve_omp_binary(env: dict[str, str] | os._Environ[str] = os.environ) -> list[str]:
    """Executable prefix for omp. A .py path runs under the current interpreter."""
    configured = env.get("GIGACHAD_OMP_BIN", "omp")
    if configured.endswith(".py"):
        return [sys.executable, configured]
    return [shutil.which(configured) or configured]


def run_omp(system_prompt: str, user_prompt: str, model: str | None) -> str:
    binary = resolve_omp_binary()
    with tempfile.TemporaryDirectory(prefix="gigachad-") as scratch:
        argv = omp_argv(binary, system_prompt, model, scratch)
        try:
            proc = subprocess.run(
                argv,
                input=user_prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except FileNotFoundError:
            raise OmpError(f"omp not found: {binary[-1]}") from None
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-10:])
        raise OmpError(f"omp exited with status {proc.returncode}\n{tail}".rstrip())
    return extract_assistant_text(proc.stdout.splitlines())


def extract_assistant_text(lines: list[str]) -> str:
    """Last assistant message text from omp's --mode json event stream."""
    text: str | None = None
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") != "message_end":
            continue
        message = event.get("message") or {}
        if message.get("role") != "assistant":
            continue
        declared = ((message.get("requestControls") or {}).get("tools") or {}).get("declared") or []
        if declared:
            names = ", ".join(d if isinstance(d, str) else str(d.get("name", d)) for d in declared)
            raise OmpError(f"omp offered tools to the model ({names}); refusing to continue")
        text = "".join(
            part.get("text", "") for part in message.get("content", []) if part.get("type") == "text"
        )
    if text is None:
        raise OmpError("omp produced no assistant message")
    return text


# --------------------------------------------------------------------------- protocol


def _first_json_object(text: str) -> dict:
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            value, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            start = text.find("{", start + 1)
            continue
        if isinstance(value, dict):
            return value
        start = text.find("{", start + 1)
    raise ProtocolError("no JSON object in reply", text)


def _single_line(command: str) -> str:
    return " ".join(line.strip() for line in command.strip().splitlines() if line.strip())


def parse_reply(text: str) -> Reply:
    obj = _first_json_object(text)
    keys = [key for key in ("proposals", "question", "refusal") if key in obj]
    if len(keys) != 1:
        raise ProtocolError(f"expected exactly one of proposals/question/refusal, got {keys}", text)
    key = keys[0]
    if key in ("question", "refusal"):
        value = obj[key]
        if not isinstance(value, str) or not value.strip():
            raise ProtocolError(f"{key} must be a non-empty string", text)
        return Question(value.strip()) if key == "question" else Refusal(value.strip())
    raw_items = obj["proposals"]
    if not isinstance(raw_items, list) or not raw_items:
        raise ProtocolError("proposals must be a non-empty list", text)
    items: list[Proposal] = []
    for raw in raw_items[:MAX_PROPOSALS]:
        if not isinstance(raw, dict):
            raise ProtocolError("each proposal must be an object", text)
        command = raw.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ProtocolError("proposal command must be a non-empty string", text)
        explanation = raw.get("explanation", "")
        if not isinstance(explanation, str):
            explanation = str(explanation)
        items.append(
            Proposal(
                command=_single_line(command),
                explanation=" ".join(explanation.split()),
                needs_current_shell=bool(raw.get("needs_current_shell", False)),
            )
        )
    return Proposals(tuple(items))


# --------------------------------------------------------------------------- rendering

BOLD, DIM, CYAN, YELLOW, RESET = "\x1b[1m", "\x1b[2m", "\x1b[36m", "\x1b[33m", "\x1b[0m"
SHELL_STATE_NOTE = "note: changes shell state; runs in a child shell, so the effect will not persist"


def _wrap(text: str, width: int, first: str, rest: str) -> list[str]:
    return textwrap.wrap(
        text,
        width=max(width, MIN_WIDTH),
        initial_indent=first,
        subsequent_indent=rest,
        break_long_words=True,
        break_on_hyphens=False,
    ) or [first.rstrip()]


def _style(lines: list[str], prefix_len: int, code: str, color: bool) -> list[str]:
    if not color:
        return lines
    return [line[:prefix_len] + code + line[prefix_len:] + RESET for line in lines]


def render_proposals(
    proposals: tuple[Proposal, ...] | list[Proposal],
    selected: int,
    width: int,
    color: bool,
    marker: str = "▸",
) -> list[str]:
    """Lines for the proposal block. `selected == -1` draws no marker (dry run)."""
    width = max(width, MIN_WIDTH) - 1  # never touch the last column: avoids auto-wrap drift
    multi = len(proposals) > 1
    out: list[str] = []
    for index, proposal in enumerate(proposals):
        mark = marker if index == selected else " "
        prefix = f"{mark} {index + 1}  " if multi else f"{mark} "
        indent = " " * len(prefix)
        command_code = BOLD + CYAN if index == selected else BOLD
        out += _style(_wrap(proposal.command, width, prefix, indent), len(prefix), command_code, color)
        if proposal.explanation:
            out += _style(_wrap(proposal.explanation, width, indent, indent), len(indent), DIM, color)
        if proposal.needs_current_shell:
            out += _style(_wrap(SHELL_STATE_NOTE, width, indent, indent), len(indent), YELLOW, color)
        if index < len(proposals) - 1:
            out.append("")
    return out


def footer_line(count: int, color: bool) -> str:
    keys = [("Enter", "run"), ("e", "edit")]
    if count > 1:
        keys.append((f"↑↓/1-{count}", "choose"))
    keys.append(("Esc", "cancel"))
    if color:
        return "  ".join(f"{DIM}[{BOLD}{key}{RESET}{DIM}] {label}{RESET}" for key, label in keys)
    return "  ".join(f"[{key}] {label}" for key, label in keys)


# --------------------------------------------------------------------------- terminal


def terminal_width(env: dict[str, str] | os._Environ[str] = os.environ) -> int:
    for stream in (sys.stderr, sys.stdout):
        try:
            return os.get_terminal_size(stream.fileno()).columns
        except (OSError, ValueError, AttributeError):
            continue
    try:
        return int(env.get("COLUMNS", ""))
    except ValueError:
        return 80


def _enable_windows_vt(stream) -> bool:
    if os.name != "nt":
        return True
    try:
        import ctypes
        import msvcrt

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = msvcrt.get_osfhandle(stream.fileno())
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def _read_key_posix() -> str:
    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = os.read(fd, 1)
        if ch == b"\x1b":
            if select.select([fd], [], [], 0.05)[0]:
                seq = os.read(fd, 2)
                return {b"[A": "up", b"[B": "down"}.get(seq, "esc")
            return "esc"
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    return {b"\r": "enter", b"\n": "enter", b"\x03": "ctrl-c", b"\x7f": "backspace", b"\x08": "backspace"}.get(
        ch, ch.decode("utf-8", errors="replace")
    )


def _read_key_windows() -> str:
    import msvcrt

    ch = msvcrt.getwch()
    if ch in ("\x00", "\xe0"):
        return {"H": "up", "P": "down"}.get(msvcrt.getwch(), "other")
    return {"\r": "enter", "\n": "enter", "\x03": "ctrl-c", "\x1b": "esc", "\x08": "backspace"}.get(ch, ch)


class TerminalIO:
    """Everything the menu needs from the terminal; tests substitute a scripted one."""

    def __init__(self, out=None, raw: bool | None = None, env: dict[str, str] | os._Environ[str] = os.environ) -> None:
        self.out = out or sys.stderr
        out_tty = bool(getattr(self.out, "isatty", lambda: False)())
        in_tty = bool(getattr(sys.stdin, "isatty", lambda: False)())
        self.ansi = out_tty and _enable_windows_vt(self.out)
        self.color = self.ansi and not env.get("NO_COLOR")
        self.raw = (raw is None or raw) and in_tty and out_tty and (os.name == "nt" or _has_termios())
        self.marker = "▸"
        encoding = getattr(self.out, "encoding", None) or "ascii"
        try:
            "▸↑↓".encode(encoding)
        except (UnicodeEncodeError, LookupError):
            self.marker = ">"

    def width(self) -> int:
        return terminal_width()

    def write(self, text: str) -> None:
        self.out.write(text)
        self.out.flush()

    def read_key(self) -> str:
        return _read_key_windows() if os.name == "nt" else _read_key_posix()

    def read_line(self) -> str | None:
        try:
            return input()
        except EOFError:
            return None

    def edit(self, initial: str) -> str:
        try:
            import readline  # type: ignore[import-not-found]
        except ImportError:
            readline = None
        if readline is not None:
            readline.set_startup_hook(lambda: readline.insert_text(initial))
            try:
                self.write("edit> ")
                line = self.read_line()
            finally:
                readline.set_startup_hook()
            return (line or "").strip()
        self.write(f"current: {initial}\nedit (empty keeps current)> ")
        line = self.read_line()
        if line is None:
            return ""
        return line.strip() or initial

    def clear_status(self) -> None:
        self.write("\r\x1b[K" if self.ansi else "\n")


def _has_termios() -> bool:
    try:
        import termios  # noqa: F401
    except ImportError:
        return False
    return True


# --------------------------------------------------------------------------- menu


def choose(proposals: tuple[Proposal, ...], io: TerminalIO) -> str | None:
    """Return the command to run, or None when the user cancelled."""
    if not io.raw:
        return _choose_line_mode(proposals, io)
    count = len(proposals)
    selected = 0
    rendered = 0
    while True:
        lines = render_proposals(proposals, selected, io.width(), io.color, io.marker)
        lines += ["", footer_line(count, io.color)]
        if rendered and io.ansi:
            io.write(f"\x1b[{rendered}A\x1b[J")
        io.write("\n".join(lines) + "\n")
        rendered = len(lines)
        key = io.read_key()
        if key == "enter":
            return proposals[selected].command
        if key == "up":
            selected = (selected - 1) % count
        elif key == "down":
            selected = (selected + 1) % count
        elif key == "e":
            return io.edit(proposals[selected].command) or None
        elif key == "ctrl-c":
            raise KeyboardInterrupt
        elif key.isdigit() and 1 <= int(key) <= count:
            selected = int(key) - 1
        else:
            return None


def _choose_line_mode(proposals: tuple[Proposal, ...], io: TerminalIO) -> str | None:
    count = len(proposals)
    lines = render_proposals(proposals, 0, io.width(), io.color, io.marker)
    io.write("\n".join(lines) + "\n\n")
    pick = f", 2-{count}=pick" if count > 1 else ""
    io.write(f"run [1]? Enter=run{pick}, e=edit, other=cancel: ")
    answer = io.read_line()
    if answer is None:
        return None
    answer = answer.strip()
    if answer == "":
        return proposals[0].command
    if answer == "e":
        return io.edit(proposals[0].command) or None
    if answer.isdigit() and 1 <= int(answer) <= count:
        return proposals[int(answer) - 1].command
    return None


# --------------------------------------------------------------------------- execution


def execute(command: str, ctx: Context) -> int:
    try:
        return subprocess.run([*ctx.shell_argv, command]).returncode
    except KeyboardInterrupt:
        return 130


# --------------------------------------------------------------------------- install

RC_CANDIDATES = (".bashrc", ".bash_profile", ".profile", ".zshrc", ".bash_aliases")
ALIAS_PREFIX = "alias gigachad="


@dataclass(frozen=True)
class InstallPlan:
    path: Path
    content: str  # full new file content
    description: str  # what will happen, for the menu


def _slash(path: str) -> str:
    return path.replace("\\", "/")


def alias_line(python: str = sys.executable, script: str = __file__) -> str:
    python, script = _slash(python), _slash(str(Path(script).resolve()))
    for value in (python, script):
        if any(ch in value for ch in "\"'$`"):
            raise UsageError(f"cannot quote path for an alias: {value}")
    return f"{ALIAS_PREFIX}'\"{python}\" \"{script}\"'"


def rc_candidates(home: Path) -> list[Path]:
    """Existing rc files, largest first; `~/.bashrc` (to be created) when none exist."""
    existing = [home / name for name in RC_CANDIDATES if (home / name).is_file()]
    existing.sort(key=lambda path: path.stat().st_size, reverse=True)
    return existing or [home / ".bashrc"]


def _display_path(path: Path, home: Path) -> str:
    try:
        return "~/" + _slash(str(path.relative_to(home)))
    except ValueError:
        return _slash(str(path))


def install_plan(path: Path, line: str, home: Path) -> InstallPlan:
    shown = _display_path(path, home)
    if not path.is_file():
        return InstallPlan(path, line + "\n", f"create {shown} with this line")
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    for index, existing in enumerate(lines):
        if existing.startswith(ALIAS_PREFIX):
            if existing == line:
                return InstallPlan(path, text, f"already up to date in {shown} (line {index + 1}); nothing to write")
            lines[index] = line
            content = "\n".join(lines) + "\n"
            return InstallPlan(path, content, f"replace line {index + 1} of {shown}: {existing}")
    size = f"{path.stat().st_size} bytes, {len(lines)} lines"
    separator = "" if text == "" or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
    return InstallPlan(path, text + separator + line + "\n", f"append to {shown} ({size})")


def run_install(io: TerminalIO, home: Path) -> int:
    line = alias_line()
    io.write(f"gigachad --install will add this line to a shell rc file:\n\n  {line}\n\n")
    candidates = rc_candidates(home)
    while True:
        plans = [install_plan(path, line, home) for path in candidates]
        proposals = tuple(Proposal(_display_path(plan.path, home), plan.description) for plan in plans)
        picked = choose(proposals, io)
        if picked is None:
            io.write("cancelled\n")
            return 1
        chosen = next((plan for plan, proposal in zip(plans, proposals) if proposal.command == picked), None)
        if chosen is None:  # edited: a custom path, go through the preview again
            candidates = [Path(os.path.expanduser(picked)).resolve()]
            continue
        if chosen.content != (chosen.path.read_text(encoding="utf-8") if chosen.path.is_file() else None):
            chosen.path.parent.mkdir(parents=True, exist_ok=True)
            with chosen.path.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(chosen.content)
        shown = _display_path(chosen.path, home)
        io.write(f"installed: {shown}\nrun `source {shown}` or open a new terminal\n")
        return 0


# --------------------------------------------------------------------------- cli


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError(message)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = _Parser(
        prog="gigachad",
        description="Turn a plain-language request into a shell command you confirm before it runs.",
        epilog=(
            "environment: GIGACHAD_MODEL (default model), GIGACHAD_OMP_BIN (omp executable), "
            "GIGACHAD_HOME (notes directory, default ~/.gigachad)"
        ),
    )
    parser.add_argument("request", nargs="*", help="what you want to do, in plain words")
    parser.add_argument("-n", "--dry-run", action="store_true", help="print the proposal(s) and exit")
    parser.add_argument("--model", help="omp model id or role (default: omp's default, or $GIGACHAD_MODEL)")
    parser.add_argument("--no-raw", action="store_true", help="use line-based prompts instead of single keys")
    parser.add_argument("--note", action="store_true", help="save the request text as a persistent note")
    parser.add_argument("--notes", action="store_true", help="list persistent notes")
    parser.add_argument("--forget", type=int, metavar="N", help="remove persistent note N")
    parser.add_argument("--install", action="store_true", help="add the gigachad alias to your shell rc file")
    parser.add_argument("--version", action="version", version=f"gigachad {VERSION}")
    args = parser.parse_args(argv)
    modes = [name for name in ("note", "notes", "install") if getattr(args, name)]
    if args.forget is not None:
        modes.append("forget")
    if len(modes) > 1:
        raise UsageError("--note, --notes and --forget are mutually exclusive")
    args.text = " ".join(" ".join(args.request).split())
    if modes and modes[0] != "note" and args.text:
        raise UsageError(f"--{modes[0]} takes no request text")
    if not modes and not args.text:
        raise UsageError("nothing requested")
    return args


def _err(message: str) -> None:
    sys.stderr.write(f"gigachad: {message}\n")
    sys.stderr.flush()


def run_notes_command(args: argparse.Namespace) -> int:
    path = notes_path()
    if args.note:
        count = append_note(path, args.text)
        _err(f"noted ({count} note{'s' if count != 1 else ''})")
        return 0
    if args.notes:
        notes = read_notes(path)
        if not notes:
            _err("no notes")
            return 0
        for index, note in enumerate(notes, start=1):
            sys.stdout.write(f"{index}  {note}\n")
        return 0
    removed = forget_note(path, args.forget)
    _err(f"forgot: {removed}")
    return 0


def run_request(args: argparse.Namespace) -> int:
    io = TerminalIO(raw=not args.no_raw)
    ctx = collect_context()
    notes = read_notes(notes_path())
    model = args.model or os.environ.get("GIGACHAD_MODEL") or None
    history: list[Exchange] = []
    for round_number in range(1, MAX_ROUNDS + 1):
        final = round_number == MAX_ROUNDS
        io.write("gigachad: asking the model...")
        try:
            text = run_omp(build_system_prompt(final), build_user_prompt(ctx, notes, args.text, history), model)
        except OmpError as exc:
            io.clear_status()
            _err(str(exc))
            return 2
        io.clear_status()
        try:
            reply = parse_reply(text)
        except ProtocolError as exc:
            _err(f"could not understand the model's reply ({exc})\n--- reply ---\n{exc.raw.strip()}\n-------------")
            return 2
        match reply:
            case Refusal(reason):
                _err(f"no proposal: {reason}")
                return 2
            case Question(question):
                if final:
                    _err(f"model asked instead of proposing: {question}")
                    return 2
                io.write(f"? {question}\n> ")
                answer = io.read_line()
                if answer is None or not answer.strip():
                    io.write("cancelled\n")
                    return 1
                history.append(Exchange(question, answer.strip()))
            case Proposals(items):
                if args.dry_run:
                    sys.stdout.write("\n".join(render_proposals(items, -1, io.width(), False)) + "\n")
                    return 0
                command = choose(items, io)
                if command is None:
                    io.write("cancelled\n")
                    return 1
                return execute(command, ctx)
    return 2


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse_args(sys.argv[1:] if argv is None else argv)
        if args.install:
            return run_install(TerminalIO(raw=not args.no_raw), Path.home())
        if args.note or args.notes or args.forget is not None:
            return run_notes_command(args)
        return run_request(args)
    except UsageError as exc:
        _err(str(exc))
        sys.stderr.write("usage: gigachad [-n] [--model ID] REQUEST...  |  --note TEXT  |  --notes  |  --forget N\n")
        return 2
    except KeyboardInterrupt:
        sys.stderr.write("\n")
        return 130


if __name__ == "__main__":
    sys.exit(main())
