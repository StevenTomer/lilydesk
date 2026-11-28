"""Which music each staff of the \\score shows, read from the text: for a
click on a staff that has no notes yet (nothing in the score to link to),
so the cursor can go to the end of that staff's part.
"""
from __future__ import annotations

import re

from . import lilyedit as le
from .patterns import _braces, strip_comments

STAFF_TYPES = {"Staff", "TabStaff", "RhythmicStaff", "DrumStaff", "MensuralStaff",
               "VaticanaStaff", "PetrucciStaff", "KievanStaff", "GregorianTranscriptionStaff"}
_ASSIGN = re.compile(r"(?m)^([A-Za-z]+)[ \t]*=[ \t]*")
_NOT_PARTS = ("\\lyricmode", "\\lyrics", "\\chordmode", "\\chords", "\\figuremode",
              "\\figures", "\\markup", "#", '"', "\\drummode")


def definitions(text: str) -> dict[str, tuple[int, int]]:
    """Top-level `name = …` whose value has braces: name -> (start, end)
    of the value (a later one replaces an earlier one)."""
    clean = strip_comments(text)
    out = {}
    for m in _ASSIGN.finditer(clean):
        b = clean.find("{", m.end())
        nxt = _ASSIGN.search(clean, m.end())
        if b < 0 or (nxt and nxt.start() < b):
            continue
        out[m.group(1)] = (m.end(), _braces(clean, b))
    return out


def _is_part(text: str, name: str, span: tuple[int, int], used_inside: set[str]) -> bool:
    body = text[span[0]:span[1]].strip()
    if body.startswith(_NOT_PARTS) or name in used_inside:
        return False
    if body.startswith(("\\relative", "\\fixed", "\\absolute")):
        return True
    wrapped = body if body.startswith("{") else "{ " + body + " }"
    try:
        items = le._items(wrapped)
    except Exception:
        return False
    # Notes or rests (not only spacers like the empty bars' s1*8, nor
    # only \key c \major's "c").
    for it, _w, _e in items:
        skip = not it.tokens and wrapped[it.pos - 1:it.pos] == "s"
        if not skip and not re.search(r"\\key\s*$", wrapped[:it.pos]):
            return True
    return False


def staff_parts(text: str) -> list[list[str]]:
    """For each staff of the (last) \\score, in order, the parts (variable
    names) put on it."""
    clean = strip_comments(text)
    m = None
    for m in re.finditer(r"\\score\s*\{", clean):
        pass
    if m is None:
        return []
    lo, hi = m.end() - 1, _braces(clean, m.end() - 1)
    defs = definitions(text)
    used_inside = set()
    for name, (a, b) in defs.items():
        used_inside.update(n for n in re.findall(r"\\([A-Za-z]+)", clean[a:b]) if n in defs)
    staves: list[list[str]] = []
    for t in re.finditer(r"\\new\s+([A-Za-z]+)|\\context\s+([A-Za-z]+)|\\([A-Za-z]+)", clean[lo:hi]):
        ctx = t.group(1) or t.group(2)
        if ctx:
            if ctx in STAFF_TYPES:
                staves.append([])
            continue
        name = t.group(3)
        if staves and name in defs and _is_part(text, name, defs[name], used_inside) \
                and name not in staves[-1]:
            staves[-1].append(name)
    return staves


def part_at(text: str, off: int) -> str | None:
    """The variable whose music holds offset off, if any."""
    for name, (a, b) in definitions(text).items():
        if a <= off <= b:
            return name
    return None


def end_of(text: str, name: str) -> int | None:
    """Where to write more music in a part: at its end, before the closing
    brace (on the blank line a new score leaves there)."""
    span = definitions(text).get(name)
    if span is None:
        return None
    close = span[1] - 1
    if text[close] != "}":
        return None
    j = close
    while j > 0 and text[j - 1] in " \t":
        j -= 1
    if text[j - 1] == "\n":       # "}" on its own line: the end of the line before
        j -= 1
    return j
