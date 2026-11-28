"""In-memory EditorBackend for headless tests. Emits Neovim-style on_lines events."""
from __future__ import annotations

from typing import Callable

from ..document import DocumentMirror
from .backend import Diagnostic, EditorBackend, Hunk


class FakeBackend(EditorBackend):
    def __init__(self, text: str = "") -> None:
        super().__init__()
        self._text = text
        self._tick = 0
        self._cursor = (0, 0)
        self._sel = None
        self.undo_stack: list[str] = []
        self.highlights: dict[str, list] = {}
        self.diagnostics: list[Diagnostic] = []
        self.commands: dict[str, Callable[[list[str]], None]] = {}

    def text(self) -> str:
        return self._text

    def _set_text(self, new: str) -> None:
        old_lines, new_lines = self._text.split("\n"), new.split("\n")
        # Report the changed line span (common prefix/suffix lines trimmed).
        p = 0
        while p < min(len(old_lines), len(new_lines)) and old_lines[p] == new_lines[p]:
            p += 1
        s = 0
        while (s < min(len(old_lines), len(new_lines)) - p
               and old_lines[-1 - s] == new_lines[-1 - s]):
            s += 1
        self._text = new
        self._tick += 1
        self._emit_lines(p, len(old_lines) - s, new_lines[p:len(new_lines) - s], self._tick)

    def apply_edits(self, hunks: list[Hunk], undo_label: str = "") -> None:
        if not hunks:
            return
        self.undo_stack.append(self._text)
        self.redo_stack = []
        self._set_text(DocumentMirror.apply_hunks(self._text, hunks))

    def undo(self) -> None:
        if self.undo_stack:
            self.redo_stack = getattr(self, "redo_stack", []) + [self._text]
            self._set_text(self.undo_stack.pop())

    def redo(self) -> None:
        if getattr(self, "redo_stack", None):
            self.undo_stack.append(self._text)
            self._set_text(self.redo_stack.pop())

    def cursor(self):
        return self._cursor

    def set_cursor(self, line: int, col: int) -> None:
        self._sel = None          # like Vim leaving visual mode
        self._cursor = (line, col)
        self._emit_cursor(line, col)

    def selection(self):
        return self._sel

    def set_selection(self, a, b) -> None:
        self._sel = (a, b)

    def highlight(self, ns, ranges, style) -> None:
        self.highlights[ns] = list(ranges)

    def clear(self, ns) -> None:
        self.highlights.pop(ns, None)

    def show_diagnostics(self, diagnostics) -> None:
        self.diagnostics = list(diagnostics)

    def register_command(self, name, callback) -> None:
        self.commands[name] = callback

    def run_command(self, line: str) -> None:
        """Simulate typing `:Lily name args...`."""
        name, *args = line.split()
        self.commands[name](args)
