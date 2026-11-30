"""The editor abstraction.

Every editor (embedded Neovim, a Frescobaldi-like Qt text editor, real Vim 9
in a terminal) implements EditorBackend. The rest of the app only ever talks
to this interface, and the editor's buffer is the single source of truth for
the LilyPond text.

Positions are (line, col): 0-based lines, 0-based columns counted in
characters (not bytes; backends convert).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Hunk:
    """Replace text[start:end] (character offsets in the *original* text)."""
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class Diagnostic:
    line: int
    col: int
    message: str
    severity: str = "error"  # "error" | "warning"


class EditorBackend(ABC):
    """Listeners are plain callables so the core stays free of Qt.

    on_lines(first, last, new_lines, tick): lines [first, last) of the old
        buffer were replaced by new_lines; tick increases on every change.
    on_cursor(line, col), on_mode(mode), on_saved(path).
    """

    def __init__(self) -> None:
        self.on_lines: list[Callable[[int, int, list[str], int], None]] = []
        self.on_cursor: list[Callable[[int, int], None]] = []
        self.on_mode: list[Callable[[str], None]] = []
        self.on_saved: list[Callable[[str], None]] = []

    # -- content -------------------------------------------------------
    @abstractmethod
    def text(self) -> str: ...

    @abstractmethod
    def apply_edits(self, hunks: list[Hunk], undo_label: str = "") -> None:
        """Apply all hunks (offsets into the current text) as ONE undo step."""

    # -- cursor / selection ---------------------------------------------
    @abstractmethod
    def cursor(self) -> tuple[int, int]: ...

    @abstractmethod
    def set_cursor(self, line: int, col: int) -> None: ...

    @abstractmethod
    def selection(self) -> tuple[tuple[int, int], tuple[int, int]] | None: ...

    @abstractmethod
    def set_selection(self, a: tuple[int, int], b: tuple[int, int]) -> None: ...

    # -- decorations -----------------------------------------------------
    @abstractmethod
    def highlight(self, ns: str, ranges: list[tuple[tuple[int, int], tuple[int, int]]],
                  style: str) -> None: ...

    @abstractmethod
    def clear(self, ns: str) -> None: ...

    @abstractmethod
    def show_diagnostics(self, diagnostics: list[Diagnostic]) -> None: ...

    # -- commands --------------------------------------------------------
    @abstractmethod
    def register_command(self, name: str, callback: Callable[[list[str]], None]) -> None:
        """Expose an app action as an editor command (`:Lily <name> args...`
        in Vim), so it can be mapped and recorded in macros."""

    def open_file(self, path: str) -> None:
        """Edit another file (File ▸ New / Open): :edit in Vim."""

    # -- undo ------------------------------------------------------------
    def undo(self) -> None:
        """The editor's own undo (from the score: Ctrl+Z)."""

    def redo(self) -> None:
        """The editor's own redo (from the score: Ctrl+Y)."""

    # -- Qt ----------------------------------------------------------------
    def widget(self):  # pragma: no cover - UI backends override
        return None

    def focus(self) -> None:  # pragma: no cover
        pass

    def request_close(self) -> bool:
        """May the window close now? (Ask about unsaved work.)"""
        return True

    def path(self) -> str:
        """The file of the current music buffer ('' if unsaved)."""
        return ""

    # -- helpers for subclasses ---------------------------------------------
    def _emit_lines(self, first: int, last: int, new_lines: list[str], tick: int) -> None:
        for f in self.on_lines:
            f(first, last, new_lines, tick)

    def _emit_cursor(self, line: int, col: int) -> None:
        for f in self.on_cursor:
            f(line, col)


# -- shared by the Vim backends -------------------------------------------------
import os as _os
import sys as _sys

VIM_DIR = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "vim")
# The lilypond-format Vim plugin (:LilyFormat, :LilyIndent, gq), which also
# works on its own in any Vim.
FORMAT_PLUGIN_DIR = _os.path.join(VIM_DIR, "lilypond-format")


def ly_command() -> list[str]:
    """python-ly's `ly`, from the Python lilydesk runs in (always present);
    installed on Windows, the lilydesk-ly.exe beside lilydesk.exe."""
    from ..frozen import FROZEN, app_dir
    if FROZEN:
        import os
        return [os.path.join(app_dir(), "lilydesk-ly" + (".exe" if os.name == "nt" else ""))]
    return [_sys.executable, "-m", "ly"]


def vim_string(s: str) -> str:
    """A Vim single-quoted string literal (no backslash escapes: Windows paths)."""
    return "'" + s.replace("'", "''") + "'"


def vim_list(items: list[str]) -> str:
    return "[" + ", ".join(vim_string(i) for i in items) + "]"
