"""Links the rendered score and the live text (Frescobaldi's point-and-click
and cursor sync), across edits made since the render."""
from __future__ import annotations

import re

from .document import DocumentMirror
from .render import RenderResult
from .score.scoremap import Grob, ScoreMap

# The extent of the token a grob points at: a note/rest with octave marks,
# accidental marks, duration, dots and multiplier; or a command/word.
_TOKEN = re.compile(r"\\?[A-Za-z]+(?:[',]*[!?]?(?:\d+\.*(?:\*\d+(?:/\d+)?)*)?)?|\S")


class ScoreLink:
    def __init__(self, result: RenderResult, smap: ScoreMap):
        self.result = result
        self.map = smap
        starts = [0]
        for line in result.text.split("\n"):
            starts.append(starts[-1] + len(line) + 1)
        self.entries: list[tuple[Grob, int, int]] = []   # grob, offset, length
        for g in smap.objects_from(result.source):
            if g.line - 1 >= len(starts) - 1:
                continue
            off = starts[g.line - 1] + g.char
            m = _TOKEN.match(result.text, off)
            self.entries.append((g, off, len(m.group(0)) if m else 1))
        self._cache_tick = None
        self._current: list[tuple[Grob, int, int]] = []

    def _live(self, mirror: DocumentMirror):
        if self._cache_tick != mirror.tick:
            cur = []
            for g, off, n in self.entries:
                new = mirror.map_offset(off, self.result.tick)
                if new is not None:
                    cur.append((g, new, n))
            self._current = cur
            self._cache_tick = mirror.tick
        return self._current

    def text_position(self, grob: Grob, mirror: DocumentMirror) -> tuple[int, int] | None:
        for g, off, _n in self._live(mirror):
            if g is grob:
                return mirror.position(off)
        return None

    def grobs_at(self, mirror: DocumentMirror, line: int, col: int) -> list[Grob]:
        cur = mirror.offset(line, col)
        return [g for g, off, n in self._live(mirror) if off <= cur < off + n]

    def grobs_in(self, mirror: DocumentMirror, a: tuple[int, int], b: tuple[int, int]) -> list[Grob]:
        lo, hi = mirror.offset(*a), mirror.offset(*b)
        return [g for g, off, n in self._live(mirror) if off <= hi and off + n > lo]
