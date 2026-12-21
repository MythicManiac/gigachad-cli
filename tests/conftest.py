import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import gigachad  # noqa: E402

FAKE_OMP = Path(__file__).resolve().parent / "fake_omp.py"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Isolated GIGACHAD_HOME; returns the notes path."""
    monkeypatch.setenv("GIGACHAD_HOME", str(tmp_path / "gigahome"))
    return gigachad.notes_path()


@pytest.fixture
def fake_omp(monkeypatch, home):
    monkeypatch.setenv("GIGACHAD_OMP_BIN", str(FAKE_OMP))
    monkeypatch.delenv("GIGACHAD_MODEL", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    return FAKE_OMP


@pytest.fixture
def stdin(monkeypatch):
    """Feed text to input()."""

    def feed(text: str) -> None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(text))

    return feed


class ScriptedIO:
    """Terminal double for the menu: scripted keys/lines, captured output."""

    def __init__(self, keys=(), lines=(), width=80, raw=True, ansi=False, color=False):
        self.keys = list(keys)
        self.lines = list(lines)
        self._width = width
        self.raw = raw
        self.ansi = ansi
        self.color = color
        self.marker = ">"
        self.buffer = io.StringIO()
        self.edits: list[str] = []

    def width(self):
        return self._width

    def write(self, text):
        self.buffer.write(text)

    def read_key(self):
        if not self.keys:
            raise AssertionError("menu asked for a key but the script is exhausted")
        return self.keys.pop(0)

    def read_line(self):
        return self.lines.pop(0) if self.lines else None

    def edit(self, initial):
        self.edits.append(initial)
        line = self.read_line()
        return initial if line is None else line.strip()

    @property
    def output(self):
        return self.buffer.getvalue()


@pytest.fixture
def scripted():
    return ScriptedIO
