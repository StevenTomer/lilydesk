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

# Marks: what a click selects by itself (not its note).
MARK_TYPES = ("Script", "DynamicText", "Hairpin", "Slur", "PhrasingSlur", "Tie",
              "TextScript", "MetronomeMark", "RehearsalMark", "TextSpanner",
              "DynamicTextSpanner", "TrillSpanner", "Fingering", "BreathingSign",
              "SustainPedal", "OttavaBracket")
SELECTABLE = ("NoteHead", "Rest", "MultiMeasureRest", "Accidental", "Clef",
              "KeySignature", "TimeSignature", "LyricText", "ChordName", "BarLine",
              "Dots", "Stem", "Beam", "TupletNumber") + MARK_TYPES
# When boxes overlap, prefer the more specific object.
_PRIORITY = {t: i for i, t in enumerate(
    ("NoteHead", "Rest", "Accidental", "Dots", "Script", "Fingering", "DynamicText",
     "TextScript", "LyricText", "ChordName", "MetronomeMark", "RehearsalMark",
     "BreathingSign", "MultiMeasureRest", "Clef", "KeySignature", "TimeSignature",
     "TupletNumber", "Tie", "Slur", "PhrasingSlur", "Hairpin", "DynamicTextSpanner",
     "TextSpanner", "TrillSpanner", "SustainPedal", "OttavaBracket", "Stem", "Beam",
     "BarLine"))}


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


# -- staff geometry (a port of AndroLily's ScoreLookup) -------------------------

OPEN_END = Fraction(1000000)


def pitch_name(step: int, alter: float, octave: int) -> str:
    """Absolute LilyPond name: step 0 = c, octave 0 = from middle C up."""
    suffix = {2: "isis", 1: "is", -1: "es", -2: "eses"}.get(round(alter * 2), "")
    letter = "cdefgab"[step]
    name = {("e", "es"): "es", ("a", "es"): "as", ("e", "eses"): "eses",
            ("a", "eses"): "asas"}.get((letter, suffix), letter + suffix)
    return name + ("'" * (octave + 1) if octave >= 0 else "," * (-octave - 1))


def _staff_space(st: Grob) -> float:
    return st.raw.get("staffSpace") or 1.0


def _top_line(st: Grob) -> float:
    lp = st.raw.get("linePositions")
    return max(lp) if lp else 4.0


def half_space(smap: ScoreMap, st: Grob) -> float:
    """Half a staff space (one line or space) in points."""
    return _staff_space(st) * smap.k / 2


def staff_of(smap: ScoreMap, h: Grob) -> Grob | None:
    """The staff a note head is drawn on: the one that puts its staff position
    where it is (not simply the nearest; ledger lines can be closer to the
    other staff)."""
    x0, y0, x1, y1 = smap.page_rect(h)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    best, best_d = None, None
    for st in smap.by_page.get((h.book, h.page), ()):
        if st.type != "StaffSymbol":
            continue
        sx0, sy0, sx1, sy1 = smap.page_rect(st)
        if not (sx0 <= cx <= sx1):
            continue
        if h.staff_position is None:
            d = sy0 - cy if cy < sy0 else cy - sy1 if cy > sy1 else 0.0
        else:
            d = abs(sy0 + (_top_line(st) - h.staff_position) * half_space(smap, st) - cy)
        if best_d is None or d < best_d:
            best, best_d = st, d
    return best


def key_at(smap: ScoreMap, st: Grob, x: float) -> dict[int, float]:
    """step -> alteration (whole tones) of the key signature in effect at x."""
    _sx0, sy0, _sx1, sy1 = smap.page_rect(st)
    best, best_x = None, None
    for g in smap.by_page.get((st.book, st.page), ()):
        if g.type != "KeySignature" or g.raw.get("keyAlterations") is None:
            continue
        kx0, ky0, _kx1, ky1 = smap.page_rect(g)
        if kx0 <= x and sy0 - 1 <= (ky0 + ky1) / 2 <= sy1 + 1 and (best_x is None or kx0 > best_x):
            best, best_x = g, kx0
    if best is None:
        return {}
    return {a["step"]: float(Fraction(a["alteration"])) for a in best.raw["keyAlterations"]}


def _middle_c(smap: ScoreMap, st: Grob, x: float) -> int:
    """The staff position of middle C under the clef in effect at x (a
    treble clef when there is none)."""
    _sx0, sy0, _sx1, sy1 = smap.page_rect(st)
    best, best_x = None, None
    mods = []
    for g in smap.by_page.get((st.book, st.page), ()):
        if g.type not in ("Clef", "ClefModifier"):
            continue
        gx0, gy0, gx1, gy1 = smap.page_rect(g)
        if gx0 > x or not (sy0 - 3 <= (gy0 + gy1) / 2 <= sy1 + 3):
            continue
        if g.type == "ClefModifier":
            mods.append(g)
        elif g.raw.get("clefGlyph") and (best_x is None or gx0 > best_x):
            best, best_x = g, gx0
    if best is None:
        return -6
    glyph, p = best.raw["clefGlyph"], best.staff_position or 0
    c = p - 4 if glyph.startswith("clefs.G") else p + 4 if glyph.startswith("clefs.F") else \
        p if glyph.startswith("clefs.C") else -6
    bx0, _by0, bx1, _by1 = smap.page_rect(best)
    for m in mods:
        mx0, _my0, mx1, _my1 = smap.page_rect(m)
        if mx0 <= bx1 and mx1 >= bx0 and m.raw.get("clefOctave"):
            c -= 7 * m.raw["clefOctave"]       # treble_8: the notes sound lower
            break
    return c


STEP_SEMITONES = (0, 2, 4, 5, 7, 9, 11)


def pitch_at(smap: ScoreMap, st: Grob, x: float, y: float) -> tuple[int, float, int, int]:
    """The note on the line or space of staff st at (x, y), page points:
    (step, alteration from the key signature, octave with 0 = from middle C
    up, MIDI key)."""
    _sx0, sy0, _sx1, _sy1 = smap.page_rect(st)
    pos = round(_top_line(st) - (y - sy0) / half_space(smap, st))
    d = pos - _middle_c(smap, st, x)
    step, octave = d % 7, d // 7
    alter = key_at(smap, st, x).get(step, 0.0)
    key = 60 + 12 * octave + STEP_SEMITONES[step] + round(alter * 2)
    return step, alter, octave, key


def name_after_steps(smap: ScoreMap, g: Grob, steps: int) -> str | None:
    """The note `steps` scale steps above head g, spelled for the key there."""
    p = g.raw.get("pitch")
    if not p:
        return None
    diatonic = p["octave"] * 7 + p["notename"] + steps
    step, octave = diatonic % 7, diatonic // 7
    st = staff_of(smap, g)
    alter = key_at(smap, st, smap.page_rect(g)[0]).get(step, 0.0) if st else 0.0
    return pitch_name(step, alter, octave)


def window_around(smap: ScoreMap, moment: Fraction, before: int = 1,
                  after: int = 2) -> tuple[Fraction, Fraction]:
    """From `before` bars before the bar holding `moment` to `after` bars after
    it, on the bar lines LilyPond printed; open-ended past the last one."""
    bars = sorted({Fraction(0)} | {g.moment for g in smap.grobs
                                   if g.type == "BarLine" and g.moment is not None})
    i = max([k for k, b in enumerate(bars) if b <= moment] or [0])
    start = bars[max(0, i - before)]
    end = bars[i + 1 + after] if i + 1 + after < len(bars) else OPEN_END
    return start, end


# -- the score cursor -----------------------------------------------------------

ITEM_TYPES = ("NoteHead", "Rest", "MultiMeasureRest")


def staff_order(smap: ScoreMap) -> list:
    """The staff numbers top to bottom, where each staff is first drawn
    (LilyPond's numbers aren't in score order)."""
    first = {}
    for g in smap.grobs:
        if g.type == "StaffSymbol" and g.staff is not None:
            k = (g.book, g.page, smap.page_rect(g)[1])
            if g.staff not in first or k < first[g.staff]:
                first[g.staff] = k
    return sorted(first, key=first.get)


def staff_start(smap: ScoreMap, staff) -> tuple[Grob, float] | None:
    """The first StaffSymbol of a staff and the x just after its clef, key
    and time signature there: where its music begins."""
    sts = [g for g in smap.grobs if g.type == "StaffSymbol" and g.staff == staff]
    if not sts:
        return None
    st = min(sts, key=lambda g: (g.book, g.page, smap.page_rect(g)[1]))
    sx0, sy0, sx1, sy1 = smap.page_rect(st)
    x = sx0
    for g in smap.by_page.get((st.book, st.page), ()):
        if g.type in ("Clef", "KeySignature", "TimeSignature"):
            gx0, gy0, gx1, gy1 = smap.page_rect(g)
            if sy0 - 2 <= (gy0 + gy1) / 2 <= sy1 + 2 and gx0 < sx0 + (sx1 - sx0) / 4:
                x = max(x, gx1)
    return st, x + _staff_space(st) * smap.k


def caret_line(smap: ScoreMap, anchor: Grob, after: bool = True):
    """Where the score's insertion cursor goes for an item: (page, x, y0, y1)
    in page points — a vertical line across the item's staff, just after it
    (between it and the next item on that staff) or, after=False, just
    before it. None without a staff to put it on."""
    if isinstance(anchor, tuple):      # (StaffSymbol, x): an empty staff
        st, x = anchor
        sx0, sy0, sx1, sy1 = smap.page_rect(st)
        space = _staff_space(st) * smap.k
        return st.page, x, sy0 - space, sy1 + space
    st = staff_of(smap, anchor)
    if st is None:
        return None
    sx0, sy0, sx1, sy1 = smap.page_rect(st)
    space = _staff_space(st) * smap.k
    # The item: every head (a chord), rest and dot of its moment on its staff.
    group = [g for g in smap.by_page.get((anchor.book, anchor.page), ())
             if g.type in ITEM_TYPES + ("Dots",) and g.moment == anchor.moment
             and g.staff == anchor.staff and staff_of(smap, g) is st]
    rects = [smap.page_rect(g) for g in group] or [smap.page_rect(anchor)]
    x0 = min(r[0] for r in rects)
    x1 = max(r[2] for r in rects)
    if after:
        nxt = [smap.page_rect(g)[0] for g in smap.by_page.get((anchor.book, anchor.page), ())
               if g.type in ITEM_TYPES and g.staff == anchor.staff
               and g.moment is not None and anchor.moment is not None and g.moment > anchor.moment
               and staff_of(smap, g) is st]
        nxt = [x for x in nxt if x > x1]
        if nxt and min(nxt) - x1 < 8 * space:
            x = (x1 + min(nxt)) / 2
        else:
            x = min(x1 + 0.8 * space, sx1)
    else:
        x = max(x0 - 0.8 * space, sx0)
    return anchor.page, x, sy0 - space, sy1 + space
