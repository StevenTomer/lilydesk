"""Links the rendered score and the live text (Frescobaldi's point-and-click
and cursor sync), across edits made since the render."""
from __future__ import annotations

import re

from .document import DocumentMirror
from .render import RenderResult
from .edit.marks import mark_from
from .score.scoremap import ITEM_TYPES, MARK_TYPES, Grob, ScoreMap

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
            mark = mark_from(result.text, off) if g.type in MARK_TYPES else None
            if mark is not None:   # all of "^\markup { \italic rit. }", "\tempo 4 = 60"
                self.entries.append((g, off, mark.end - mark.start))
                continue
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
        found = [g for g, off, n in self._live(mirror) if off <= cur < off + n]
        if not found:
            # On a chord's '<' or '>' (or its duration): every note of the chord.
            text = mirror.text
            back = cur
            while back > 0 and text[back:back + 1] in "0123456789.*/" and text[back]:
                back -= 1   # on a chord's duration: step back to its '>'
            if text[back:back + 1] == ">":
                cur = back
            lo = text.rfind("<", 0, cur + 1)
            hi = text.find(">", cur)
            if lo != -1 and hi != -1 and "\n" not in text[lo:hi] and text.find(">", lo) == hi \
                    and text[lo + 1:lo + 2] != "<" and text[lo - 1:lo] != "<":
                found = [g for g, off, n in self._live(mirror) if lo < off < hi]
        return found

    def grobs_in(self, mirror: DocumentMirror, a: tuple[int, int], b: tuple[int, int]) -> list[Grob]:
        lo, hi = mirror.offset(*a), mirror.offset(*b)
        return [g for g, off, n in self._live(mirror) if off <= hi and off + n > lo]

    def spans(self, grobs: list[Grob], mirror: DocumentMirror) -> list[tuple[int, int]]:
        """Live text spans [start, end) of these grobs."""
        want = {id(g) for g in grobs}
        return [(off, off + n) for g, off, n in self._live(mirror) if id(g) in want]

    # A variable assignment starting a line (SopMusic = …): music on either
    # side of one is not one stretch of text.
    _ASSIGNMENT = re.compile(r"\n\s*[A-Za-z][\w-]*\s*=")

    def range_for(self, grobs: list[Grob], mirror: DocumentMirror,
                  anchor: Grob | None = None) -> tuple[int, int] | None:
        """The text to select for a box dragged on the score: [start, end).
        The editor's selection is one stretch of text, but a box over a
        staff can hold several voices written in different variables, and a
        key or time signature from a shared one; so it is the notes of one
        voice (the anchor's: nearest where the drag began), from the one
        stretch of text the anchor is in."""
        live = {id(g): (off, n) for g, off, n in self._live(mirror)}
        items = [g for g in grobs if g.type in ITEM_TYPES and id(g) in live] or \
            [g for g in grobs if id(g) in live]
        if not items:
            return None
        if anchor is None or id(anchor) not in live or anchor not in items:
            anchor = items[0]
        voice = [g for g in items if g.voice == anchor.voice and g.staff == anchor.staff] or [anchor]
        spans = sorted({live[id(g)] for g in voice})
        text = mirror.text
        clusters, cur = [], [spans[0]]
        for prev, nxt in zip(spans, spans[1:]):
            if self._ASSIGNMENT.search(text, prev[0] + prev[1], max(prev[0] + prev[1], nxt[0])):
                clusters.append(cur)
                cur = []
            cur.append(nxt)
        clusters.append(cur)
        at = live[id(anchor)][0]
        chosen = next((c for c in clusters if c[0][0] <= at <= c[-1][0]), clusters[0])
        return chosen[0][0], max(o + n for o, n in chosen)

    def caret(self, mirror: DocumentMirror, line: int, col: int) -> tuple[Grob, bool] | None:
        """The score cursor for a text cursor: (item, after). Typed notes go
        after the item the cursor is on (or last passed), so the caret is
        drawn after it; before the first item, it is drawn before that."""
        cur = mirror.offset(line, col)
        # Only the music the cursor is in (a part's variable): in a part with
        # nothing in it yet, not after another part's last note.
        from .edit.ops import _top_block
        lo, hi = _top_block(mirror.text, cur)
        items = sorted(((off, g) for g, off, _n in self._live(mirror)
                        if g.type in ITEM_TYPES and lo <= off < hi), key=lambda e: e[0])
        if not items:
            return None
        before = [e for e in items if e[0] <= cur]
        if not before:
            return items[0][1], False
        return before[-1][1], True

    def moment_near(self, mirror: DocumentMirror, line: int, col: int):
        """The musical moment of the item at (or last before) the cursor."""
        cur = mirror.offset(line, col)
        best = None
        for g, off, _n in self._live(mirror):
            if g.moment is not None and off <= cur and (best is None or off > best[0]):
                best = (off, g.moment)
        if best is None:
            firsts = [g.moment for g, _o, _n in self._live(mirror) if g.moment is not None]
            return min(firsts) if firsts else None
        return best[1]
