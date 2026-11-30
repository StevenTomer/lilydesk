"""WYSIWYG edits as commands.

Every operation works on the text through lilyedit (AndroLily's python-ly
based edits) and reaches the buffer as minimal hunks in ONE undo step. Each
one is registered as `:Lily <name> [args]`, so it can be mapped, recorded in
a macro and repeated; the context bar and the score pane call the same names.

Target: the note/chord/rest under the cursor, or every item in the visual
selection when there is one.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from typing import Callable

from ..document import DocumentMirror
from ..editor.backend import EditorBackend, Hunk
from . import lilyedit as le
from . import marks as mk
from . import patterns as pt

NOTE_NAMES = "cdefgab"
# Denemo's digits: 0 = whole note … 6 = 64th.
DENEMO_DURATIONS = ["1", "2", "4", "8", "16", "32", "64"]
ARTICULATIONS = ["staccato", "accent", "tenuto", "marcato", "staccatissimo", "portato",
                 "fermata", "trill", "turn", "prall", "mordent", "upbow", "downbow"]
DYNAMICS = ["ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "sf", "sfz", "fp"]
CLEFS = ["treble", "bass", "alto", "tenor", "treble_8", "bass_8", "soprano", "percussion"]


class EditError(Exception):
    pass


@dataclass
class Context:
    """What the cursor is on, for the context bar."""
    kind: str                 # "note" | "chord" | "rest" | "mark" | "none"
    selection: int = 0        # number of items selected
    marks: frozenset = frozenset()
    duration: str | None = None
    mark: "mk.Mark | None" = None   # the mark the cursor is on (kind "mark")


def map_through(hunks: list[Hunk], pos: int) -> int:
    """Where an offset in the old text ends up after the hunks."""
    shift = 0
    for h in sorted(hunks, key=lambda h: h.start):
        if h.end <= pos:
            shift += len(h.text) - (h.end - h.start)
        elif h.start <= pos:
            return h.start + shift
    return pos + shift


class EditOps:
    def __init__(self, backend: EditorBackend, notify: Callable[[str], None] = lambda s: None):
        self.backend = backend
        self.notify = notify
        self.entry_duration: str | None = None   # None: keep the prevailing one
        # Called when a duration was chosen with no note to change (an empty
        # part): it is for the notes entered next.
        self.entry_duration_chosen: Callable[[str], None] = lambda d: None
        # True while the score is entering notes (Enter notes): a duration
        # chosen then is for the next note, not the one just entered.
        self.entering: Callable[[], bool] = lambda: False
        # The system clipboard (the app connects Qt's): copied music goes
        # there as text; pasting it back keeps every pitch.
        self.clipboard_get: Callable[[], str] = lambda: ""
        self.clipboard_set: Callable[[str], None] = lambda s: None
        self._clip: tuple[str, list] | None = None   # (fragment, absolute pitches)
        self.before_op: Callable[[], None] = lambda: None
        self.after_op: Callable[[bool], None] = lambda ok: None   # ok: it succeeded
        self.ops: dict[str, Callable[[list[str]], object]] = {
            "note": self.op_note, "chord": self.op_chord, "rest": self.op_rest,
            "pitch": self.op_pitch, "step": self.op_step, "octave": self.op_octave,
            "dur": self.op_dur, "dot": self.op_dot,
            "sharp": lambda a: self.op_alter(["+"]), "flat": lambda a: self.op_alter(["-"]),
            "natural": lambda a: self.op_alter(["0"]), "alter": self.op_alter,
            "respell": self.op_respell, "delete": self.op_delete,
            "mark": self.op_mark, "tie": lambda a: self.op_mark(["tie"]),
            "slur": self.op_slur, "cresc": lambda a: self.op_hairpin("cresc"),
            "decresc": lambda a: self.op_hairpin("decresc"),
            "tuplet": self.op_tuplet, "grace": self.op_grace, "ottava": self.op_ottava,
            "key": self.op_key, "time": self.op_time, "clef": self.op_clef,
            "bar": self.op_bar, "tempo": self.op_tempo, "text": self.op_text,
            "transpose": self.op_transpose, "rel2abs": self.op_rel2abs,
            "format": self.op_format, "indent": self.op_indent,
            "undo": lambda a: self.backend.undo(), "redo": lambda a: self.backend.redo(),
            "selectall": self.op_selectall, "copy": self.op_copy, "cut": self.op_cut,
            "paste": self.op_paste,
            "keys": self.op_keys,
            "pattern": self.op_pattern, "newpattern": self.op_newpattern,
            "editpattern": self.op_editpattern, "removepattern": self.op_removepattern,
            "markdir": self.op_markdir, "up": lambda a: self.op_markdir(["up"]),
            "down": lambda a: self.op_markdir(["down"]),
            "next": lambda a: self.move(1), "prev": lambda a: self.move(-1),
            "extend": lambda a: self.extend(int(a[0]) if a else 1),
            "repitch": self.op_repitch, "addkeys": self.op_addkeys,
            "header": self.op_header, "paper": self.op_paper, "staffsize": self.op_staffsize,
        }

    def register(self) -> None:
        for name, fn in self.ops.items():
            self.backend.register_command(name, self._guard(fn))

    def _guard(self, fn):
        def run(args):
            self.before_op()
            ok = False
            try:
                result = fn(args)
                ok = True
                return result
            except (EditError, ValueError) as e:
                self.notify(str(e))
                raise EditError(str(e)) from None
            finally:
                self.after_op(ok)
        return run

    def run(self, line: str):
        """Run 'name args…' as typed after :Lily."""
        name, *args = shlex.split(line)
        return self._guard(self.ops[name])(args)

    # -- text, cursor, targets ----------------------------------------------
    def _text_and_cursor(self) -> tuple[str, int, DocumentMirror]:
        text = self.backend.text()
        m = DocumentMirror(text)
        return text, m.offset(*self.backend.cursor()), m

    @staticmethod
    def items(text: str):
        return le._items(text)

    def _items_here(self, text: str, off: int) -> list:
        """The items of the music the cursor is in (a part's variable, say),
        up to it: a note typed in an empty part goes there, not after
        another part's last note."""
        lo, hi = _top_block(text, off)
        if (lo, hi) == (0, len(text)):
            lo = 0
        return [x for x in self.items(text) if lo <= le._item_start(text, x[0]) <= off]

    def _item_at(self, text: str, off: int, items=None):
        """The item under (or, between items, just before) the offset."""
        items = items if items is not None else self.items(text)
        try:
            return items[le._item_index(text, items, off)][0]
        except ValueError:
            before = [it for it, _, _ in items if it.pos <= off]
            if before:
                return before[-1]
            raise EditError("no note, chord or rest here") from None

    def _selected(self, text: str, m: DocumentMirror, items=None) -> list[int] | None:
        sel = self.backend.selection()
        if not sel:
            return None
        a, b = m.offset(*sel[0]), m.offset(*sel[1]) + 1
        items = items if items is not None else self.items(text)
        pos = [it.pos for it, _, _ in items if a <= it.pos < b or (it.pos < a < it.end)]
        if not pos:
            return None
        # Pitch edits (step, alter) act on notes: add every note in range,
        # including notes inside chords (a chord item itself starts at '>').
        notes_in = [n.pos for n in le.notes(text) if a <= n.pos < b]
        return sorted(set(pos) | set(notes_in))

    def apply(self, old: str, new: str, cursor: int | None = None,
              select: tuple[int, int] | None = None) -> None:
        hunks = DocumentMirror.hunks(old, new)
        if hunks:
            self.backend.apply_edits(hunks)
        nm = DocumentMirror(new)
        if select is not None:
            self.backend.set_selection(nm.position(select[0]), nm.position(select[1]))
        elif cursor is not None:
            self.backend.set_cursor(*nm.position(cursor))

    def _item_end(self, text: str, pos: int) -> int:
        """Last character of the item starting at pos (for re-selecting)."""
        for it, _, _ in self.items(text):
            if it.pos == pos:
                return max(it.pos, it.end - 1)
        return pos

    def _single_or_multi(self, single: Callable[[str, int], str], multi_op: str, arg=None) -> None:
        text, off, m = self._text_and_cursor()
        items = self.items(text)
        sel = self._selected(text, m, items)
        if sel:
            new, positions = le.multi(text, sel, multi_op, arg)
            if positions:
                self.apply(text, new, select=(positions[0], self._item_end(new, positions[-1])))
            else:
                self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), sel[0]))
            return
        # Only the music the cursor is in: in a part with nothing in it yet,
        # an edit never reaches into another variable (the empty bars, say).
        lo, hi = _top_block(text, off)
        block = [x for x in items if lo <= le._item_start(text, x[0]) < hi]
        if not block:
            raise EditError("no note, chord or rest here")
        it = self._item_at(text, off, block)
        on_note = any(n.pos <= off < max(n.end, n.pos + 1) for n in le.notes(text))
        if on_note or single is None:
            new = single(text, off) if single else le.multi(text, [it.pos], multi_op, arg)[0]
        else:
            # On a chord's brackets, a rest, or between items: the whole item,
            # with every note of a chord.
            lo = text.rfind("<", 0, it.pos) if text[it.pos] == ">" else it.pos
            inside = [n.pos for n in le.notes(text) if lo <= n.pos <= it.pos]
            new, _ = le.multi(text, sorted({it.pos, *inside}), multi_op, arg)
        start = it.pos if text[it.pos] != ">" else text.rfind("<", 0, it.pos)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), start))

    # -- context ----------------------------------------------------------
    def context(self) -> Context:
        text, off, m = self._text_and_cursor()
        try:
            items = self.items(text)
        except Exception:
            return Context("none")
        sel = self._selected(text, m, items)
        mark = mk.mark_at(text, off)
        if mark is not None and not sel:
            return Context("mark", 0, frozenset(), None, mark)
        try:
            k = le._item_index(text, items, off)
        except ValueError:
            # Between items: the one before, which is what the ops act on.
            before = [i for i, (it, _w, _c) in enumerate(items) if it.pos <= off]
            if not before:
                return Context("none", len(sel or ()))
            k = before[-1]
        it, _written, current = items[k]
        src = text[it.pos:it.end]
        if text[it.pos] == ">" or src.startswith("<"):
            kind = "chord"
        elif src[:1] in ("r", "R", "s") and (len(src) == 1 or not src[1].isalpha()):
            kind = "rest"
        else:
            kind = "note"
        try:
            marks = frozenset(le.marks(text, it.pos))
        except Exception:
            marks = frozenset()
        return Context(kind, len(sel or ()), marks, current)

    def _mark_here(self, text: str, off: int, m: DocumentMirror) -> "mk.Mark | None":
        """The mark under the cursor, unless there's a selection (that wins)."""
        if self.backend.selection():
            return None
        return mk.mark_at(text, off)

    # -- clipboard ------------------------------------------------------------
    def _targets(self, text: str, off: int, m: DocumentMirror) -> list[int]:
        """The selected items, or the one at the cursor."""
        items = self.items(text)
        sel = self._selected(text, m, items)
        if sel:
            return sel
        return [self._item_at(text, off, items).pos]

    def op_copy(self, args):
        """:Lily copy — the selected music (one voice) to the clipboard."""
        text, off, m = self._text_and_cursor()
        try:
            fragment, pitches = le.copy(text, self._targets(text, off, m))
        except ValueError as e:
            raise EditError(str(e)) from None
        self._clip = (fragment, pitches)
        self.clipboard_set(fragment)
        self.notify(f"Copied: {fragment if len(fragment) < 50 else fragment[:47] + '…'}")

    def op_cut(self, args):
        """:Lily cut — copy, then delete (the rest of the music keeps its pitches)."""
        text, off, m = self._text_and_cursor()
        targets = self._targets(text, off, m)
        self.op_copy(args)
        new, _ = le.multi(text, targets, "delete")
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), targets[0]))

    def op_paste(self, args):
        """:Lily paste — after the item at the cursor; music copied here keeps
        its pitches whatever the octave marks around it."""
        text, off, _m = self._text_and_cursor()
        board = self.clipboard_get()
        if self._clip and (not board or board == self._clip[0]):
            fragment, pitches = self._clip
        elif board.strip():
            fragment, pitches = board.strip(), None
        else:
            raise EditError("nothing to paste")
        items = self.items(text)
        if pitches is not None and items:
            it = self._item_at(text, off, items)
            new, start, end = le.paste(text, it.pos, fragment, pitches)
        else:   # text from elsewhere: as it is, after the item
            at = le._item_end(text, self._item_at(text, off, items)) if items else off
            pre = "" if at == 0 or text[at - 1].isspace() else " "
            new = text[:at] + pre + fragment + text[at:]
            start, end = at + len(pre), at + len(pre) + len(fragment)
        self.apply(text, new, select=(start, max(start, end - 1)))

    def op_selectall(self, args):
        """:Lily selectall — the music of the passage the cursor is in (the
        braces it is inside at the top level, e.g. the soprano's variable)."""
        text, off, _m = self._text_and_cursor()
        lo, hi = _top_block(text, off)
        items = [it for it, _w, _c in self.items(text) if lo <= it.pos < hi]
        if not items:
            lo, hi = 0, len(text)
            items = [it for it, _w, _c in self.items(text)]
        if not items:
            raise EditError("no music here")
        a = items[0].pos if text[items[0].pos] != ">" else text.rfind("<", 0, items[0].pos)
        b = max(items[-1].pos, items[-1].end - 1)
        nm = DocumentMirror(text)
        self.backend.set_selection(nm.position(a), nm.position(b))

    # -- rhythm patterns (\music_pattern) -----------------------------------
    def patterns(self, text: str | None = None) -> tuple[list, bool]:
        """The patterns this file can use, and whether \\music_pattern exists."""
        text = self.backend.text() if text is None else text
        return pt.find(text, self.backend.path())

    def op_pattern(self, args):
        """:Lily pattern pa — the selected notes in that rhythm (\\pa { pitches });
        no selection: \\pa {  } after the cursor, to type pitches into."""
        if not args:
            raise EditError("which pattern? e.g. :Lily pattern pa")
        name = args[0]
        text, off, m = self._text_and_cursor()
        sel = self._selected(text, m)
        try:
            if sel:
                new, start, end = pt.apply(text, sel, name)
                self.apply(text, new, select=(start, end - 1))
            else:
                new, at = pt.insert_empty(text, off, name)
                self.apply(text, new, cursor=at)
        except ValueError as e:
            raise EditError(str(e)) from None

    def op_newpattern(self, args):
        """:Lily newpattern [name] [{ c8. c16 c8 }] [apply] — a new pattern.
        Without a rhythm it is the rhythm of the selected notes (or the one
        at the cursor), and those notes then use it; with one, `apply` puts
        the selected notes in it too."""
        args = list(args)
        use = bool(args) and args[-1] == "apply"
        if use:
            args.pop()
        text, off, m = self._text_and_cursor()
        pats, has_function = self.patterns(text)
        name = args.pop(0) if args and not args[0].startswith("{") else \
            self.suggest_pattern_name(text)
        if not name.isalpha():
            raise EditError("a pattern's name is letters only (e.g. pf)")
        if name in pt.taken_names(text, self.backend.path()):
            raise EditError(f"\\{name} is already defined: choose another name")
        rest = " ".join(args).strip()
        targets: list[int] = []
        if use or not rest:
            try:
                targets = self._targets(text, off, m)
            except Exception:
                if not rest:
                    raise EditError("select the notes whose rhythm the pattern is") from None
                use = False
        if rest:
            music = rest if rest.startswith("{") else "{ " + rest + " }"
        else:
            music, use = pt.rhythm_of(text, targets), True
        new = text
        if use:
            try:
                new, _s, _e = pt.apply(text, targets, name)
            except ValueError:
                pass      # rests only: just define it
        if not has_function:
            new = self._include_changepitch(new)
        new, _at = pt.add_definition(new, name, music)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), off))
        self.notify(f"New pattern \\{name} = {music}")

    def suggest_pattern_name(self, text: str | None = None) -> str:
        text = self.backend.text() if text is None else text
        return pt.suggest_name(sorted(pt.taken_names(text, self.backend.path())))

    def _own_pattern(self, text: str, name: str):
        pats, _has = self.patterns(text)
        p = next((p for p in pats if p.name == name), None)
        if p is None:
            raise EditError(f"no pattern \\{name}")
        if p.source:
            raise EditError(f"\\{name} is defined in {p.source}: edit it there")
        return p

    def op_editpattern(self, args):
        """:Lily editpattern pa [newname] { c4. c8 } — a pattern's rhythm
        and/or name (its uses follow a new name)."""
        if not args:
            raise EditError("e.g. :Lily editpattern pa { c4. c8 }")
        args = list(args)
        name = args.pop(0)
        new_name = args.pop(0) if args and not args[0].startswith("{") else name
        text, off, _m = self._text_and_cursor()
        p = self._own_pattern(text, name)
        if not new_name.isalpha():
            raise EditError("a pattern's name is letters only (e.g. pf)")
        if new_name != name and new_name in pt.taken_names(text, self.backend.path()):
            raise EditError(f"\\{new_name} is already defined: choose another name")
        rest = " ".join(args).strip() or p.music
        music = rest if rest.startswith("{") else "{ " + rest + " }"
        try:
            new = pt.redefine(text, name, new_name, music)
        except ValueError as e:
            raise EditError(str(e)) from None
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), off))
        self.notify(f"\\{new_name} = {music}")

    def op_removepattern(self, args):
        """:Lily removepattern pa — the pattern gone; where it was used, the
        notes it played are written out instead (the music doesn't change)."""
        if not args:
            raise EditError("which pattern? e.g. :Lily removepattern pa")
        text, off, _m = self._text_and_cursor()
        p = self._own_pattern(text, args[0])
        new = pt.remove(text, p.name, p.music)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), off))
        self.notify(f"Removed \\{p.name}")

    def _include_changepitch(self, text: str) -> str:
        """\\music_pattern comes from changepitch.ly: include it, first putting
        lilydesk's copy next to the score if there is none (so the score
        still engraves on its own)."""
        import os
        import shutil
        path = self.backend.path()
        here = os.path.dirname(os.path.abspath(path)) if path else ""
        if not here:
            raise EditError("save the score first: a pattern needs changepitch.ly next to it")
        mine = os.path.join(here, "changepitch.ly")
        if not os.path.isfile(mine):
            bundled = os.path.join(os.path.dirname(os.path.dirname(__file__)), "lyfiles", "changepitch.ly")
            try:
                shutil.copyfile(bundled, mine)
            except OSError as e:
                raise EditError(f"can't put changepitch.ly next to the score: {e}") from None
            self.notify(f"Put changepitch.ly (\\music_pattern) in {here}")
        m = re.search(r'(?m)^\\version.*$', text)
        at = m.end() + 1 if m else 0
        return text[:at] + '\\include "changepitch.ly"\n' + text[at:]

    def op_markdir(self, args):
        """:Lily markdir up|down|auto — put the mark at the cursor above or
        below the staff (or let LilyPond choose)."""
        where = args[0] if args else "auto"
        if where not in ("up", "down", "auto"):
            raise EditError("e.g. :Lily markdir up (up, down or auto)")
        text, off, m = self._text_and_cursor()
        mark = mk.mark_at(text, off)
        if mark is None:
            raise EditError("the cursor isn't on a mark (a dynamic, articulation, text…)")
        try:
            new = mk.set_direction(text, mark, where)
        except ValueError as e:
            raise EditError(str(e)) from None
        self.apply(text, new, cursor=mark.start)

    # -- entry --------------------------------------------------------------
    def _nearest_keys(self, text: str, pos: int, letter: str, octave_shift: int = 0) -> list[int]:
        """MIDI key for a note name, in the octave nearest the previous note
        (the \\relative rule), with the key signature's accidental."""
        if letter not in NOTE_NAMES:
            raise EditError(f"not a note name: {letter}")
        n = NOTE_NAMES.index(letter)
        prev = [x for x in le.notes(text) if x.pos <= pos]
        pn, po = (prev[-1].note, prev[-1].octave) if prev else (0, 1)
        ref = po * 7 + pn
        o = min(range(po - 1, po + 2), key=lambda o: abs(o * 7 + n - ref))
        return le.keys_for_steps(text, pos, [(n, o - 1 + octave_shift)])

    def _parse_note(self, args: list[str]) -> tuple[str, int]:
        if not args:
            raise EditError("which note? e.g. :Lily note g")
        word = args[0]
        shift = word.count("'") - word.count(",")
        return word.strip("',"), shift

    def op_note(self, args):
        """Insert a note after the item at the cursor: :Lily note g [8]."""
        letter, shift = self._parse_note(args)
        dur = args[1] if len(args) > 1 else self.entry_duration
        text, off, _m = self._text_and_cursor()
        items = self._items_here(text, off)
        if items:
            it = self._item_at(text, off, items)
            keys = self._nearest_keys(text, it.pos, letter, shift)
            new, start = le.insert(text, it.pos, keys, dur, after=True)
        else:
            keys = self._nearest_keys(text, off, letter, shift)
            new, start = le.insert(text, off, keys, dur or "4", after=False)
        self.apply(text, new, cursor=start)

    def op_keys(self, args):
        """:Lily keys 60 64 67 — a note (one MIDI key) or chord played on a
        MIDI keyboard, entered after the cursor at the entry duration,
        spelled for the key signature, sounding at the pitch played."""
        try:
            keys = sorted({int(a) for a in args})
        except ValueError:
            raise EditError("e.g. :Lily keys 60 64 67 (MIDI key numbers)") from None
        if not keys or not all(0 <= k < 128 for k in keys):
            raise EditError("e.g. :Lily keys 60 64 67 (MIDI key numbers)")
        text, off, _m = self._text_and_cursor()
        items = self._items_here(text, off)
        if items:
            it = self._item_at(text, off, items)
            new, start = le.insert(text, it.pos, keys, self.entry_duration, after=True)
        else:
            new, start = le.insert(text, off, keys, self.entry_duration or "4", after=False)
        self.apply(text, new, cursor=start)

    def record_place(self, text: str, off: int) -> tuple[int, bool]:
        """Where music played in at the cursor goes: (offset, after the item
        there), or in a part with nothing in it yet, (the cursor, False)."""
        items = self._items_here(text, off)
        if items:
            return self._item_at(text, off, items).pos, True
        return off, False

    def write_recording(self, played, start, grid: str = "16",
                        lower: tuple[int, bool] | None = None, split: int = 60) -> int:
        """Music played in real time (onset, release, key in quarter notes),
        written at the cursor, from the moment `start` (whole notes, for the
        bar lines), rounded to `grid`; with `lower` (a place in the staff
        below, as record_place gives), keys below `split` go there: two
        hands. One undo step. Returns how many notes were written."""
        text, off, _m = self._text_and_cursor()
        up = self.record_place(text, off)
        if lower is None:
            parts = [(up, list(played))]
        else:
            parts = [(up, [p for p in played if p[2] >= split]), (lower, [p for p in played if p[2] < split])]
        parts = [(place, notes) for place, notes in parts if notes]
        if not parts:
            raise EditError("nothing was played")
        new, span = text, None
        # The later place first: writing there leaves the earlier offset as it was.
        for (pos, after), notes in sorted(parts, key=lambda x: -x[0][0]):
            try:
                new, b, e = le.record(new, pos, notes, start, grid, after=after)
            except ValueError as ex:
                raise EditError(str(ex)) from None
            if (pos, after) == up:
                span = (b, e)
        self.apply(text, new, cursor=span[1] - 1 if span else off)
        return sum(len(n) for _p, n in parts)

    @staticmethod
    def _parse_keys(args) -> list[int]:
        try:
            keys = sorted({int(a) for a in args})
        except ValueError:
            keys = []
        if not keys or not all(0 <= k < 128 for k in keys):
            raise EditError("e.g. :Lily repitch 60 64 67 (MIDI key numbers)")
        return keys

    def item_at_cursor(self) -> bool:
        """Is the cursor on a note, chord or rest (not between them)?"""
        text, off, _m = self._text_and_cursor()
        lo, hi = _top_block(text, off)
        for it, _w, _e in self.items(text):
            s = le._item_start(text, it)
            if lo <= s < hi and s <= off < le._item_end(text, it):
                return True
        return False

    def op_repitch(self, args):
        """:Lily repitch 60 64 — the note, chord or rest at the cursor takes
        these pitches (its duration and marks stay); then on to the next, so
        a passage can be played over note by note."""
        keys = self._parse_keys(args)
        text, off, _m = self._text_and_cursor()
        lo, hi = _top_block(text, off)
        items = [x for x in self.items(text) if lo <= le._item_start(text, x[0]) < hi]
        it = self._item_at(text, off, items)
        try:
            new, start = le.replace_pitches(text, it.pos, keys)
        except ValueError as e:
            raise EditError(str(e)) from None
        # The cursor goes on to the next item of this music.
        hunks = DocumentMirror.hunks(text, new)
        start = map_through(hunks, le._item_start(text, it))
        nlo, nhi = _top_block(new, start)
        nexts = [le._item_start(new, x[0]) for x in self.items(new)
                 if start < le._item_start(new, x[0]) < nhi]
        self.apply(text, new, cursor=nexts[0] if nexts else start)

    def op_addkeys(self, args):
        """:Lily addkeys 64 — add notes (MIDI keys) to the note or chord at
        the cursor."""
        keys = self._parse_keys(args)
        text, off, _m = self._text_and_cursor()
        it = self._item_at(text, off)
        try:
            new, start = le.add_to_chord(text, it.pos, keys)
        except ValueError as e:
            raise EditError(str(e)) from None
        self.apply(text, new, cursor=start)

    def op_rest(self, args):
        dur = args[0] if args else self.entry_duration
        text, off, _m = self._text_and_cursor()
        items = self._items_here(text, off)
        if items:
            it = self._item_at(text, off, items)
            new, start = le.insert(text, it.pos, [], dur, after=True)
        else:
            new, start = le.insert(text, off, [], dur or "4", after=False)
        self.apply(text, new, cursor=start)

    def op_chord(self, args):
        """Add a note to the note/chord at the cursor: :Lily chord e."""
        letter, shift = self._parse_note(args)
        text, off, _m = self._text_and_cursor()
        it = self._item_at(text, off)
        n = NOTE_NAMES.index(letter)
        # Above the chord's top note (or the note itself).
        here = [x for x in le.notes(text) if it.pos <= x.pos < it.end
                or (text[it.pos] == ">" and text.rfind("<", 0, it.pos) <= x.pos < it.pos)]
        top = max(here, key=lambda x: x.octave * 7 + x.note) if here else None
        o = top.octave if top else 1
        if top and n <= top.note:
            o += 1
        keys = le.keys_for_steps(text, it.pos, [(n, o - 1 + shift)])
        new, start = le.add_to_chord(text, it.pos, keys)
        self.apply(text, new, cursor=start)

    def op_pitch(self, args):
        """Change the note at the cursor to another name, nearest octave."""
        letter, shift = self._parse_note(args)
        n = NOTE_NAMES.index(letter)
        text, off, _m = self._text_and_cursor()
        ns = le.notes(text)
        cur = ns[le._note_index(ns, off)] if any(x.pos <= off < max(x.end, x.pos + 1) for x in ns) else None
        if cur is None:
            it = self._item_at(text, off)
            cur = next((x for x in ns if x.pos >= it.pos), None)
            if cur is None:
                raise EditError("no note here")
        ref = cur.octave * 7 + cur.note
        o = min(range(cur.octave - 1, cur.octave + 2), key=lambda o: abs(o * 7 + n - ref)) + shift
        alter = le.scale_alter(le.key_at(text, cur.pos), n)
        new = le.set_pitch(text, cur.pos, n, alter, o)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), cur.pos))

    # -- changes to existing items ---------------------------------------------
    def op_step(self, args):
        by = int(args[0]) if args else 1
        self._single_or_multi(lambda t, p: le.step(t, p, by), "step", by)

    def op_octave(self, args):
        by = int(args[0]) if args else 1
        self._single_or_multi(lambda t, p: le.step(t, p, 7 * by), "step", 7 * by)

    def op_dur(self, args):
        if not args:
            raise EditError("which duration? e.g. :Lily dur 8.")
        d = args[0]
        self.entry_duration = d
        text, off, m = self._text_and_cursor()
        lo, hi = _top_block(text, off)
        if not self._selected(text, m) and (self.entering() or
                not any(lo <= le._item_start(text, x[0]) < hi for x in self.items(text))):
            self.notify(f"New notes: {d}")
            self.entry_duration_chosen(d)
            return
        self._single_or_multi(lambda t, p: le.set_duration(t, p, d), "duration", d)

    def op_dot(self, args):
        if self.entering():
            text, _off, m = self._text_and_cursor()
            if not self._selected(text, m):
                d = self.entry_duration or "4"
                self.entry_duration = d[:-1] if d.endswith(".") else d + "."
                self.notify(f"New notes: {self.entry_duration}")
                return
        def single(t, p):
            items = self.items(t)
            _it, _w, current = items[le._item_index(t, items, p)]
            d = current[:-1] if current.endswith(".") else current + "."
            return le.set_duration(t, p, d)
        self._single_or_multi(single, "dot")

    def op_alter(self, args):
        """:Lily alter + | - | 0 | <whole tones, e.g. 0.5>"""
        a = args[0] if args else "+"
        text, off, m = self._text_and_cursor()
        if self._selected(text, m):
            if a in ("+", "-"):
                self._single_or_multi(None, "alter", 0.5 if a == "+" else -0.5)
                return
        ns = le.notes(text)
        it = self._item_at(text, off)
        cur = next((x for x in ns if x.pos <= off < max(x.end, x.pos + 1)), None) \
            or next((x for x in ns if x.pos >= it.pos), None)
        if cur is None:
            raise EditError("no note here")
        if a == "+":
            alter = cur.alter + le.Fraction(1, 2)
        elif a == "-":
            alter = cur.alter - le.Fraction(1, 2)
        else:
            alter = le.Fraction(a).limit_denominator(4)
        new = le.set_alter(text, cur.pos, alter)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), cur.pos))

    def op_respell(self, args):
        text, off, _m = self._text_and_cursor()
        ns = le.notes(text)
        it = self._item_at(text, off)
        cur = next((x for x in ns if x.pos <= off < max(x.end, x.pos + 1)), None) \
            or next((x for x in ns if x.pos >= it.pos), None)
        if cur is None:
            raise EditError("no note here")
        new = le.respell(text, cur.pos)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), cur.pos))

    def op_delete(self, args):
        text, off, m = self._text_and_cursor()
        mark = self._mark_here(text, off, m)
        if mark is not None:   # just the mark, not its note
            new, at = mk.remove(text, mark)
            self.apply(text, new, cursor=max(0, min(at, len(new)) - (1 if at >= len(new) else 0)))
            return
        sel = self._selected(text, m)
        if sel:
            new, _ = le.multi(text, sel, "delete")
            self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), sel[0]))
            return
        it = self._item_at(text, off)
        new = le.delete(text, off if it.pos <= off < it.end else it.pos)
        # Land on the previous item, Denemo-style (backspace feel).
        prev = [i.pos for i, _, _ in self.items(new) if i.pos < map_through(DocumentMirror.hunks(text, new), it.pos)]
        self.apply(text, new, cursor=prev[-1] if prev else map_through(DocumentMirror.hunks(text, new), it.pos))

    def op_mark(self, args):
        """Toggle an articulation, dynamic, tie, slur-start/-end, hairpin."""
        if not args:
            raise EditError("which mark? e.g. :Lily mark staccato")
        what = args[0]
        text, off, m = self._text_and_cursor()
        mark = self._mark_here(text, off, m)
        if mark is not None and mark.kind == "dynamic" and what in mk.DYNAMICS:
            if what == mark.value:          # the same again: remove it
                new, at = mk.remove(text, mark)
            else:
                new, at = mk.replace_value(text, mark, what), mark.start
            self.apply(text, new, cursor=at)
            return
        if mark is not None:   # on a mark: toggle on the note it belongs to
            self._on_owner(text, mark, lambda t, p: le.toggle(t, p, what))
            return
        self._single_or_multi(lambda t, p: le.toggle(t, p, what), "toggle", what)

    def _on_owner(self, text: str, mark, edit) -> None:
        """Edit the note a mark is attached to (the item just before it)."""
        it = self._item_at(text, mark.start)
        new = edit(text, it.pos)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), mark.start))

    def _span(self, kind: str):
        text, off, m = self._text_and_cursor()
        sel = self._selected(text, m)
        if not sel or len(sel) < 2:
            raise EditError(f"select the notes for the {kind} first (visual mode)")
        new, _ = le.span(text, [(sel[0], sel[-1])], kind, sel)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), sel[0]))

    def op_slur(self, args):
        text, off, m = self._text_and_cursor()
        if self._selected(text, m):
            self._span("slur")
        else:   # no selection: toggle a slur start / end on this note
            self.op_mark([args[0] if args else "slur-start"])

    def op_hairpin(self, kind):
        text, off, m = self._text_and_cursor()
        if self._selected(text, m):
            self._span(kind)
        else:
            self.op_mark([kind])

    def _wrap(self, before: str, after: str):
        text, off, m = self._text_and_cursor()
        sel = self._selected(text, m)
        if not sel:
            sel = [self._item_at(text, off).pos]
        new = le.wrap(text, sel, before, after)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), sel[0]))

    def op_tuplet(self, args):
        frac = args[0] if args else "3/2"
        self._wrap(f"\\tuplet {frac} {{", "}")

    def op_grace(self, args):
        self._wrap("\\grace {", "}")

    def op_ottava(self, args):
        n = args[0] if args else "1"
        self._wrap(f"\\ottava #{n}", "\\ottava #0")

    def _change(self, kind: str, written: str):
        text, off, _m = self._text_and_cursor()
        it = self._item_at(text, off)
        new = le.change(text, it.pos, kind, written)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), it.pos))

    def op_key(self, args):
        if not args:
            raise EditError("e.g. :Lily key d major")
        mode = args[1] if len(args) > 1 else "major"
        self._change("key", f"\\key {args[0]} \\{mode}")

    def op_time(self, args):
        if not args:
            raise EditError("e.g. :Lily time 3/4")
        self._change("time", f"\\time {args[0]}")

    def op_clef(self, args):
        if not args:
            raise EditError("e.g. :Lily clef bass")
        c = args[0]
        self._change("clef", f"\\clef {c}" if c.isidentifier() else f'\\clef "{c}"')

    def op_bar(self, args):
        b = args[0] if args else "|."
        text, off, _m = self._text_and_cursor()
        it = self._item_at(text, off)
        new = le.change(text, it.pos, "bar", f'\\bar "{b}"', after=True)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), it.pos))

    def op_tempo(self, args):
        if not args:
            raise EditError('e.g. :Lily tempo 4=96 or :Lily tempo "Allegro" 4=120')
        self._change("tempo", "\\tempo " + " ".join(
            a if "=" in a or a.startswith('"') else f'"{a}"' for a in args))

    def op_text(self, args):
        if not args:
            raise EditError('e.g. :Lily text "dolce" [below] [bold] [italic]')
        words, flags = args[0], set(args[1:])
        text, off, _m = self._text_and_cursor()
        mark = self._mark_here(text, off, _m)
        if mark is not None and mark.kind == "text":   # on a text mark: new words
            new = mk.replace_value(text, mark, words)
            if flags & {"above", "below"}:
                new = mk.set_direction(new, mk.mark_at(new, mark.start), "up" if "above" in flags else "down")
            self.apply(text, new, cursor=mark.start)
            return
        it = self._item_at(text, off)
        new = le.add_text(text, it.pos, words, "below" not in flags, "bold" in flags, "italic" in flags)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), it.pos))

    def op_transpose(self, args):
        """:Lily transpose c d — the selection, or the whole file."""
        if len(args) != 2:
            raise EditError("e.g. :Lily transpose c d")
        text, off, m = self._text_and_cursor()
        sel = self.backend.selection()
        start, end = (m.offset(*sel[0]), m.offset(*sel[1]) + 1) if sel else (0, -1)
        new = le.transpose(text, start, end, args[0], args[1])
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), off))

    def op_rel2abs(self, args):
        text, off, _m = self._text_and_cursor()
        new = le.rel2abs(text)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), off))

    def _ly_edit(self, run, width: int = 2, tabs: bool = False):
        """Run a python-ly whole-document edit; only the changed text is replaced."""
        import ly.document
        import ly.indent
        text, off, _m = self._text_and_cursor()
        doc = ly.document.Document(text)
        ind = ly.indent.Indenter()
        ind.indent_width = width
        ind.indent_tabs = tabs
        run(ly.document.Cursor(doc), ind)
        new = doc.plaintext()
        if new != text:
            self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), off))

    def op_format(self, args):
        """:Lily format [width] — reformat like Frescobaldi (indent, spacing, braces)."""
        import ly.reformat
        self._ly_edit(lambda c, ind: ly.reformat.reformat(c, ind), int(args[0]) if args else 2)

    def op_indent(self, args):
        """:Lily indent [width] — re-indent the whole file."""
        self._ly_edit(lambda c, ind: ind.indent(c), int(args[0]) if args else 2)

    # -- score settings ------------------------------------------------------
    def set_settings(self, values: dict) -> None:
        text, off, _m = self._text_and_cursor()
        new = le.set_settings(text, values)
        self.apply(text, new, cursor=map_through(DocumentMirror.hunks(text, new), off))

    def op_header(self, args):
        """:Lily header title "Minuet in G" — an empty value removes the field."""
        if not args or args[0] not in le.HEADER_FIELDS:
            raise EditError("e.g. :Lily header title \"Minuet\" (fields: "
                            + ", ".join(le.HEADER_FIELDS) + ")")
        self.set_settings({args[0]: " ".join(args[1:])})

    def op_paper(self, args):
        """:Lily paper a4 [landscape] — no size: LilyPond's default."""
        self.set_settings({"paper": args[0] if args else None,
                           "landscape": len(args) > 1 and args[1] == "landscape"})

    def op_staffsize(self, args):
        """:Lily staffsize 18 — no size: the default."""
        self.set_settings({"staff_size": float(args[0]) if args else None})

    # -- navigation ------------------------------------------------------------
    def extend(self, by: int) -> None:
        """Shift+arrow: grow or shrink the selection by one item at its moving
        end (from the item at the cursor when nothing is selected)."""
        text, off, m = self._text_and_cursor()
        sel = self.backend.selection()
        probe = m.offset(*sel[0]) if sel else off
        lo, hi = _top_block(text, probe)
        items = [x for x in self.items(text) if lo <= le._item_start(text, x[0]) < hi]
        if not items:
            return
        starts = [le._item_start(text, it) for it, _, _ in items]

        def index(o):
            at = [i for i, s in enumerate(starts) if s <= o]
            return at[-1] if at else -1
        state = getattr(self, "_extend_state", None)
        if sel and state and state[2] == (m.offset(*sel[0]), m.offset(*sel[1])):
            anchor, head = state[0], state[1]
        elif sel:
            anchor, head = index(m.offset(*sel[0])), index(m.offset(*sel[1]))
            if by < 0:
                anchor, head = head, anchor
        else:
            anchor = head = index(off)
            if anchor < 0:                  # before the first item
                anchor, head = 0, -1
        head = max(0, min(len(items) - 1, head + by))
        if anchor < 0:
            anchor = 0
        a, b = min(anchor, head), max(anchor, head)
        end = le._item_end(text, items[b][0]) - 1
        while end > starts[b] and text[end].isspace():
            end -= 1
        self.backend.set_selection(m.position(starts[a]), m.position(end))
        self._extend_state = (anchor, head, (starts[a], end))

    def move(self, by: int) -> None:
        """To the next or previous item of the music the cursor is in; back
        from the first, to before it (where a note entered goes first)."""
        text, off, m = self._text_and_cursor()
        lo, hi = _top_block(text, off)
        items = [x for x in self.items(text) if lo <= le._item_start(text, x[0]) < hi]
        starts = [le._item_start(text, it) for it, _, _ in items]
        if not starts:
            return
        if off < starts[0]:                       # before the first
            if by > 0:
                self.backend.set_cursor(*m.position(starts[0]))
            return
        k = max(i for i, s in enumerate(starts) if s <= off)
        if by > 0:
            target = starts[min(k + 1, len(starts) - 1)]
        elif k == 0:
            target = before_item(text, starts[0])
        else:
            target = starts[k - 1]
        self.backend.set_cursor(*m.position(target))


def before_item(text: str, start: int) -> int:
    """A cursor position just before the item starting at `start` (in the
    space or brace before it): the caret is drawn before the item and a
    note entered there goes in front of it."""
    return max(0, start - 1)


def _top_block(text: str, off: int) -> tuple[int, int]:
    """The outermost { … } around off (strings and comments skipped);
    the whole text if there is none."""
    stack: list[int] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "%":
            if text.startswith("%{", i):
                j = text.find("%}", i + 2)
                i = n if j < 0 else j + 2
            else:
                j = text.find("\n", i)
                i = n if j < 0 else j
            continue
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "{":
            stack.append(i)
        elif c == "}" and stack:
            s = stack.pop()
            if not stack and s <= off <= i:
                return s, i + 1
        i += 1
    return 0, n
