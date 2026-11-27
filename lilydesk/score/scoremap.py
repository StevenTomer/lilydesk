"""The score map written by lyfiles/scoremap.ly (a port of AndroLily's
ScoreMap.kt / ScoreLookup.kt, the parts the desktop needs so far).

Coordinates: the JSON boxes are in staff-space units relative to the page's
top-left corner, y pointing up. page_rect() gives PDF points, y down.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from fractions import Fraction

SELECTABLE = ("NoteHead", "Rest", "MultiMeasureRest", "Accidental", "Script",
              "DynamicText", "Hairpin", "Slur", "PhrasingSlur", "Tie", "Clef",
              "KeySignature", "TimeSignature", "LyricText", "ChordName", "BarLine",
              "Dots", "Stem", "Beam")
# When boxes overlap, prefer the more specific object.
_PRIORITY = {t: i for i, t in enumerate(
    ("NoteHead", "Rest", "Accidental", "Dots", "Script", "DynamicText", "LyricText",
     "ChordName", "MultiMeasureRest", "Clef", "KeySignature", "TimeSignature",
     "Tie", "Slur", "PhrasingSlur", "Hairpin", "Stem", "Beam", "BarLine"))}


@dataclass
class Grob:
    book: int
    page: int          # 1-based
    type: str
    bbox: tuple[float, float, float, float]
    voice: int | None
    staff: int | None
    moment: Fraction | None
    file: str | None
    line: int | None   # 1-based, as LilyPond reports it
    char: int | None   # 0-based character index in the line
    pitch: str | None
    duration: str | None
    staff_position: int | None
    raw: dict


def _rational(s) -> Fraction | None:
    try:
        return Fraction(s)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


class ScoreMap:
    def __init__(self, data: dict):
        self.output_scale = data.get("outputScale", 1.7573)
        self.paper_width = data.get("paperWidth", 210.0)
        self.paper_height = data.get("paperHeight", 297.0)
        self.grobs: list[Grob] = []
        for g in data.get("grobs", []):
            o = g.get("origin") or {}
            m = g.get("moment") or {}
            p = g.get("pitch") or {}
            self.grobs.append(Grob(
                book=g.get("book", 1), page=g.get("page", 1), type=g["type"],
                bbox=tuple(g["bbox"]), voice=g.get("voice"), staff=g.get("staff"),
                moment=_rational(m.get("main")) if m else None,
                file=o.get("file"), line=o.get("line"), char=o.get("char"),
                pitch=p.get("name"), duration=g.get("duration"),
                staff_position=g.get("staffPosition"), raw=g))
        self.by_page: dict[tuple[int, int], list[Grob]] = {}
        for g in self.grobs:
            self.by_page.setdefault((g.book, g.page), []).append(g)

    @classmethod
    def read(cls, path: str) -> "ScoreMap":
        with open(path, encoding="utf-8") as f:
            return cls(json.load(f))

    # -- geometry ----------------------------------------------------------
    @property
    def k(self) -> float:
        """Staff-space units -> PDF points."""
        return self.output_scale * 72.0 / 25.4

    def page_rect(self, g: Grob) -> tuple[float, float, float, float]:
        """(x0, y0, x1, y1) in PDF points from the top-left corner."""
        k = self.k
        x1, y1, x2, y2 = g.bbox
        return x1 * k, -y2 * k, x2 * k, -y1 * k

    def object_at(self, page: int, x: float, y: float, book: int = 1,
                  slop: float = 2.0, types=SELECTABLE) -> Grob | None:
        """The most specific object under (x, y) points on a 1-based page."""
        best, best_key = None, None
        for g in self.by_page.get((book, page), ()):
            if g.type not in types or g.line is None:
                continue
            x0, y0, x1, y1 = self.page_rect(g)
            if x0 - slop <= x <= x1 + slop and y0 - slop <= y <= y1 + slop:
                inside = x0 <= x <= x1 and y0 <= y <= y1
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                key = (not inside, _PRIORITY.get(g.type, 99), (cx - x) ** 2 + (cy - y) ** 2)
                if best_key is None or key < best_key:
                    best, best_key = g, key
        return best

    def objects_from(self, file: str) -> list[Grob]:
        """Grobs whose source is `file` (compared by absolute path)."""
        want = os.path.normcase(os.path.abspath(file))
        out = []
        for g in self.grobs:
            if g.file and g.line is not None and \
                    os.path.normcase(os.path.abspath(g.file)) == want:
                out.append(g)
        return out
