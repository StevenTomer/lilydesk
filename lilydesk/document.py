"""DocumentMirror: the app's copy of the editor buffer.

Kept in sync from EditorBackend.on_lines events. It also keeps an edit log so
positions taken from a score map rendered at an older tick can be moved
forward to the current text, and it turns whole-text results (from lilyedit
ops) into minimal hunks.
"""
from __future__ import annotations

import difflib

from .editor.backend import Hunk


class DocumentMirror:
    def __init__(self, text: str = "") -> None:
        self.lines: list[str] = text.split("\n")
        self.tick = 0
        # (tick_after, offset, removed_len, inserted_len)
        self._log: list[tuple[int, int, int, int]] = []

    # -- text access --------------------------------------------------------
    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def offset(self, line: int, col: int) -> int:
        line = max(0, min(line, len(self.lines) - 1))
        return sum(len(l) + 1 for l in self.lines[:line]) + min(col, len(self.lines[line]))

    def position(self, offset: int) -> tuple[int, int]:
        for i, l in enumerate(self.lines):
            if offset <= len(l):
                return i, offset
            offset -= len(l) + 1
        return len(self.lines) - 1, len(self.lines[-1])

    # -- sync -------------------------------------------------------------------
    def on_lines(self, first: int, last: int, new_lines: list[str], tick: int) -> None:
        """Lines [first, last) were replaced by new_lines (Neovim on_lines semantics)."""
        n = len(self.lines)
        first = min(first, n)
        last = min(max(last, first), n)
        start = self.offset(first, 0) if first < n else len(self.text) + 1
        removed = "\n".join(self.lines[first:last])
        inserted = "\n".join(new_lines)
        if first < last and new_lines:
            rem, ins = len(removed), len(inserted)
        elif first < last:   # pure deletion of whole lines (+ their newline)
            rem, ins = len(removed) + 1, 0
        else:                # pure insertion of whole lines (+ a newline)
            rem, ins = 0, len(inserted) + 1
        if start > len(self.text):  # appended past the last line
            start = len(self.text)
        if first < last and new_lines:
            # Editors report whole lines; log only the characters that
            # changed, so positions elsewhere on an edited line survive.
            p, m = 0, min(len(removed), len(inserted))
            while p < m and removed[p] == inserted[p]:
                p += 1
            s = 0
            while s < m - p and removed[-1 - s] == inserted[-1 - s]:
                s += 1
            start, rem, ins = start + p, rem - p - s, ins - p - s
        self.lines[first:last] = new_lines
        if not self.lines:
            self.lines = [""]
        self.tick = tick
        self._log.append((tick, start, rem, ins))

    def map_offset(self, offset: int, since_tick: int) -> int | None:
        """Move an offset taken at since_tick to the current text.
        Returns None if the text at that offset was deleted."""
        for tick, start, rem, ins in self._log:
            if tick <= since_tick:
                continue
            if offset < start:
                continue
            if offset >= start + rem:
                offset += ins - rem
            else:
                return None
        return offset

    # -- diffs --------------------------------------------------------------
    @staticmethod
    def hunks(old: str, new: str) -> list[Hunk]:
        """Minimal character hunks turning old into new (offsets into old)."""
        if old == new:
            return []
        # Trim the common prefix/suffix first: lilyedit ops change small regions.
        p = 0
        m = min(len(old), len(new))
        while p < m and old[p] == new[p]:
            p += 1
        s = 0
        while s < m - p and old[-1 - s] == new[-1 - s]:
            s += 1
        a, b = old[p:len(old) - s], new[p:len(new) - s]
        out: list[Hunk] = []
        sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag != "equal":
                out.append(Hunk(p + i1, p + i2, b[j1:j2]))
        return out

    @staticmethod
    def apply_hunks(text: str, hunks: list[Hunk]) -> str:
        for h in sorted(hunks, key=lambda h: h.start, reverse=True):
            text = text[:h.start] + h.text + text[h.end:]
        return text
