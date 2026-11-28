"""Rhythm patterns: `pa = \\music_pattern { c8. c16 c8 c4. }`, then
`\\pa { es f g f }` plays those pitches in that rhythm (changePitch.ly).

Finds the patterns a file can use (its own and its includes'), makes a new
one from the rhythm of selected notes, and applies one to selected notes.
Text in, text out, like lilyedit.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from . import lilyedit as le


@dataclass(frozen=True)
class Pattern:
    name: str
    music: str        # the braces and what's in them: "{ c8. c16 c8 c4. }"
    source: str       # the file it's defined in ("" for the text itself)


_DEF = re.compile(r"(?m)^[ \t]*([A-Za-z]+)[ \t]*=[ \t]*\\music_pattern\s*(?=\{)")
_INCLUDE = re.compile(r'\\include\s+"([^"]+)"')
_FUNCTION = re.compile(r"(?m)^[ \t]*music_pattern[ \t]*=")
_TIME = re.compile(r"\\time\s+(\d+/\d+)")


def strip_comments(text: str) -> str:
    """Comments blanked out (same length, so offsets stay)."""
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
            i += 1
            continue
        if c == "%":
            if text.startswith("%{", i):
                j = text.find("%}", i + 2)
                j = n if j < 0 else j + 2
            else:
                j = text.find("\n", i)
                j = n if j < 0 else j
            for k in range(i, j):
                if out[k] != "\n":
                    out[k] = " "
            i = j
            continue
        i += 1
    return "".join(out)


def _braces(text: str, i: int) -> int:
    """text[i] == '{': the index after its partner."""
    depth = 0
    while i < len(text):
        c = text[i]
        if c == '"':
            i += 1
            while i < len(text) and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def _resolve(name: str, here: str, include_dirs: list[str]) -> str | None:
    for d in [here, *include_dirs]:
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return p
    return None


def find(text: str, path: str = "", include_dirs: list[str] | None = None) -> tuple[list[Pattern], bool]:
    """The patterns defined for this text, in order, a later definition of
    a name replacing an earlier one (as in LilyPond); and whether
    \\music_pattern itself is defined (in the text or an include)."""
    include_dirs = include_dirs or []
    found: dict[str, Pattern] = {}
    has_function = [False]
    seen: set[str] = set()

    def scan(src: str, origin: str, here: str):
        clean = strip_comments(src)
        if _FUNCTION.search(clean):
            has_function[0] = True
        events = [(m.start(), "inc", m) for m in _INCLUDE.finditer(clean)] + \
                 [(m.start(), "def", m) for m in _DEF.finditer(clean)]
        for _pos, kind, m in sorted(events, key=lambda e: e[0]):
            if kind == "inc":
                p = _resolve(m.group(1), here, include_dirs)
                if p and os.path.realpath(p) not in seen:
                    seen.add(os.path.realpath(p))
                    try:
                        with open(p, encoding="utf-8", errors="replace") as f:
                            scan(f.read(), p, os.path.dirname(p))
                    except OSError:
                        pass
            else:
                end = _braces(clean, m.end())
                music = " ".join(src[m.end():end].split())
                found.pop(m.group(1), None)      # keep the order of the last definition
                found[m.group(1)] = Pattern(m.group(1), music, origin)

    scan(text, "", os.path.dirname(path) if path else os.getcwd())
    return list(found.values()), has_function[0]


_ASSIGN = re.compile(r"(?m)^[ \t]*([A-Za-z]+)[ \t]*=")


def taken_names(text: str, path: str = "", include_dirs: list[str] | None = None) -> set[str]:
    """Every name the text (and its includes) defines: a new pattern must
    not take one (O Master's own `pa` is a music function)."""
    include_dirs = include_dirs or []
    names: set[str] = set()
    seen: set[str] = set()

    def scan(src: str, here: str):
        clean = strip_comments(src)
        names.update(m.group(1) for m in _ASSIGN.finditer(clean))
        for m in _INCLUDE.finditer(clean):
            p = _resolve(m.group(1), here, include_dirs)
            if p and os.path.realpath(p) not in seen:
                seen.add(os.path.realpath(p))
                try:
                    with open(p, encoding="utf-8", errors="replace") as f:
                        scan(f.read(), os.path.dirname(p))
                except OSError:
                    pass

    scan(text, os.path.dirname(path) if path else os.getcwd())
    return names


def time_signature(text: str) -> str:
    m = _TIME.search(strip_comments(text))
    return m.group(1) if m else "4/4"


def suggest_name(existing: list[str]) -> str:
    """The first free pa, pb, … pz, then pza…"""
    taken = set(existing)
    for c in "abcdefghijklmnopqrstuvwxyz":
        if "p" + c not in taken:
            return "p" + c
    n = 1
    while f"pz{'a' * n}" in taken:
        n += 1
    return f"pz{'a' * n}"


# -- from selected music -----------------------------------------------------------

def _selected_items(text: str, positions: list[int]):
    items = le._items(text)
    ks = sorted({le._item_index(text, items, p) for p in positions})
    return items, ks


def rhythm_of(text: str, positions: list[int]) -> str:
    """The rhythm of the items at positions, as a pattern: "c8. c16 c8 c4."
    (rests stay rests, ties stay ties)."""
    items, ks = _selected_items(text, positions)
    out = []
    for k in ks:
        it, _written, dur = items[k]
        src = text[le._item_start(text, it):it.end]
        rest = src[:1] in ("r", "R") and (len(src) == 1 or not src[1].isalpha())
        word = ("r" if src[:1] == "r" else "R") + dur if rest else "c" + dur
        try:
            if not rest and "tie" in le.marks(text, it.pos):
                word += "~"
        except Exception:
            pass
        out.append(word)
    return "{ " + " ".join(out) + " }"


_PITCH = re.compile(r"[a-z]+[',]*[!?]?")


def _has_tie(text: str, it) -> bool:
    try:
        return "tie" in le.marks(text, it.pos)
    except Exception:
        return False


def pitches_of(text: str, positions: list[int]) -> list[str]:
    """The pitches (notes and chords, without durations or marks) of the
    items at positions, as written; rests are left out."""
    items, ks = _selected_items(text, positions)
    out = []
    tied = False
    for k in ks:
        it = items[k][0]
        start = le._item_start(text, it)
        # A note tied from the one before shares its pitch: changePitch
        # gives a tied pair in a pattern one pitch.
        was_tied, tied = tied, _has_tie(text, it)
        if was_tied:
            continue
        src = text[start:it.end]
        if src.startswith("<"):
            close = text.find(">", start)
            out.append(" ".join(text[start:close + 1].split()))
            continue
        m = _PITCH.match(src)
        if m and not (src[:1] in ("r", "R", "s") and (len(src) == 1 or not src[1].isalpha())):
            out.append(m.group(0))
    return out


def apply(text: str, positions: list[int], name: str) -> tuple[str, int, int]:
    """The selected notes, played in pattern `name`: they become
    \\name { their pitches }. Returns (text, start, end) of the new music."""
    items, ks = _selected_items(text, positions)
    pitches = pitches_of(text, positions)
    if not pitches:
        raise ValueError("select some notes to put in the pattern")
    start = le._item_start(text, items[ks[0]][0])
    end = le._item_end(text, items[ks[-1]][0])
    # The notes inside lose their durations, so the next note would take
    # the last one written before them: write its own out.
    if ks[-1] + 1 < len(items):
        nxt, written, eff = items[ks[-1] + 1]
        if written is None and nxt.insert_pos >= end:
            text = text[:nxt.insert_pos] + eff + text[nxt.insert_pos:]
    new = f"\\{name} {{ {' '.join(pitches)} }}"
    return text[:start] + new + text[end:], start, start + len(new)


def insert_empty(text: str, pos: int, name: str) -> tuple[str, int]:
    """\\name {  } after the item at pos (or at pos); returns the text and
    where to type the pitches (between the braces)."""
    items = le._items(text)
    try:
        at = le._item_end(text, items[le._item_index(text, items, pos)][0])
    except ValueError:
        before = [it for it, _w, _c in items if it.pos <= pos]
        at = le._item_end(text, before[-1]) if before else pos
    pre = "" if at == 0 or text[at - 1].isspace() else " "
    new = f"{pre}\\{name} {{  }}"
    return text[:at] + new + text[at:], at + len(new) - 2


def add_definition(text: str, name: str, music: str) -> tuple[str, int]:
    """`name = \\music_pattern music` in the text: after its last pattern
    definition, else after its \\include and \\version lines. Returns the
    text and where the definition starts."""
    line = f"{name} = \\music_pattern {music}\n"
    clean = strip_comments(text)
    defs = list(_DEF.finditer(clean))
    if defs:
        end = _braces(clean, defs[-1].end())
        nl = text.find("\n", end)
        at = len(text) if nl < 0 else nl + 1
        return text[:at] + line + text[at:], at
    # After the \include and \version lines, and after \music_pattern
    # itself if the file defines it (it must exist before it is used).
    ends = [m.end() for m in re.finditer(r'(?m)^[ \t]*\\(include|version)\b.*$', clean)]
    f = _FUNCTION.search(clean)
    if f:
        j = clean.find("#(", f.end())
        if j >= 0:
            depth, k = 0, j + 1
            while k < len(clean):
                depth += {"(": 1, ")": -1}.get(clean[k], 0)
                k += 1
                if depth == 0:
                    break
            ends.append(k)
    if ends:
        nl = text.find("\n", max(ends))
        at = len(text) if nl < 0 else nl + 1
        return text[:at] + "\n" + line + text[at:], at + 1
    return line + "\n" + text, 0


# -- editing and removing ------------------------------------------------------

def _definition(text: str, name: str) -> tuple[int, int, int] | None:
    """(line start, music start, end of its line) of `name = \\music_pattern {…}`."""
    clean = strip_comments(text)
    last = None
    for m in _DEF.finditer(clean):
        if m.group(1) == name:
            last = m
    if last is None:
        return None
    end = _braces(clean, last.end())
    nl = text.find("\n", end)
    return last.start(), last.end(), (len(text) if nl < 0 else nl + 1)


def _uses(text: str, name: str) -> list[tuple[int, int, int]]:
    """Each `\\name { pitches }` as (start, inner start, end)."""
    clean = strip_comments(text)
    out = []
    for m in re.finditer(r"\\" + re.escape(name) + r"(?![A-Za-z])\s*(?=\{)", clean):
        end = _braces(clean, m.end())
        out.append((m.start(), m.end(), end))
    return out


def expand(pattern_music: str, pitches: list[str]) -> str:
    """The notes `\\pat { pitches }` plays, written out: each pattern note
    takes the next pitch (a tied note keeps the one before), rests stay,
    the pattern repeats while pitches remain; every duration written."""
    body = pattern_music.strip()
    if not body.startswith("{"):
        body = "{ " + body + " }"
    items = le._items(body)
    if not items or not pitches:
        return " ".join(pitches)
    out: list[str] = []
    k, tied, pitch = 0, False, None
    left = list(pitches)
    guard = 0
    while guard < 10000:
        guard += 1
        it, written, eff = items[k % len(items)]
        start = le._item_start(body, it)
        src = body[start:le._item_end(body, it)]
        rest = src[:1] in ("r", "R", "s") and (len(src) == 1 or not src[1].isalpha())
        if not rest and not tied:
            if not left:
                break
            pitch = left.pop(0)
        if rest and not left:
            break
        if not rest:
            if src.startswith("<"):
                close = src.find(">")
                tail = src[close + 1:]
            else:
                m = _PITCH.match(src)
                tail = src[m.end():] if m else src
            if written is None:
                tail = eff + tail
            word = pitch + tail
        else:
            word = src if written else src[:1] + eff + src[1:]
        was_tie = not rest and "~" in src
        tied = was_tie
        out.append(word)
        k += 1
        if not left and not tied and k % len(items) == 0:
            break
    return " ".join(out)


def remove(text: str, name: str, music: str) -> str:
    """The pattern gone: its uses written out as plain notes, then its
    definition deleted (the music sounds the same)."""
    for start, inner, end in reversed(_uses(text, name)):
        sub = text[inner:end]
        pos = [it.pos for it, _w, _e in le._items(sub)]
        pitches = pitches_of(sub, pos) if pos else []
        text = text[:start] + expand(music, pitches) + text[end:]
    d = _definition(text, name)
    if d:
        text = text[:d[0]] + text[d[2]:]
    return text


def redefine(text: str, name: str, new_name: str, music: str) -> str:
    """A new rhythm and/or name for a pattern defined in the text; its uses
    follow a new name."""
    d = _definition(text, name)
    if d is None:
        raise ValueError(f"\\{name} isn't defined in this file")
    line_end = d[2]
    text = text[:d[0]] + f"{new_name} = \\music_pattern {music}\n" + text[line_end:]
    if new_name != name:
        for start, _inner, _end in reversed(_uses(text, name)):
            text = text[:start] + "\\" + new_name + text[start + 1 + len(name):]
    return text
