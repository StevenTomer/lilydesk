"""The keypad: pages of picture buttons for editing the music (a port of
AndroLily's keypad). Every button runs a `:Lily …` command, shown in its
tooltip, so anything on the keypad can also be mapped in a vimrc.

- Each page is a dock window: dock it beside the score, tab pages together,
  or drag one out to float on its own.
- Pages, their buttons and the button size are the user's to arrange
  (right-click a button, or View ▸ Customize keypad…), and are saved.
- Buttons dim when they don't apply to what the cursor is on, and show
  what is set (the note value, its articulations, the selected mark's).
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Callable

from PyQt6.QtCore import QObject, QSettings, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QDialog,
                             QDialogButtonBox, QDockWidget, QGridLayout, QHBoxLayout,
                             QInputDialog, QLabel, QListWidget, QListWidgetItem, QMainWindow,
                             QMenu, QPushButton, QSpinBox, QToolButton, QTreeWidget,
                             QTreeWidgetItem, QVBoxLayout, QWidget)

from .glyphs import GlyphPainter, MusicFont
from .ops import CLEFS, Context

# -- the commands ----------------------------------------------------------------


@dataclass
class Cmd:
    id: str
    name: str                  # the tooltip
    group: str                 # where it's listed when arranging
    glyph: tuple
    lily: str | None = None    # the :Lily command it runs
    when: str = "any"          # see _applies
    checked: Callable[[Context], bool] | None = None
    ask: tuple | None = None   # (title, prompt, template with {}, quote?)
    menu: list | None = None   # [(label, lily command)] — a button with a menu
    initial: Callable[[Context], str] | None = None   # the ask's starting text


def _dur(d):
    return lambda c: c.kind in ("note", "chord", "rest") and (c.duration or "").rstrip(".") == d


def _has(what):
    return lambda c: what in c.marks or (c.mark is not None and c.mark.value == what)


def _dir(d):
    return lambda c: c.mark is not None and c.mark.direction == d


DURATION_NAMES = {"1": "Whole note", "2": "Half note", "4": "Quarter note", "8": "Eighth note",
                  "16": "16th note", "32": "32nd note", "64": "64th note"}
ARTICULATIONS = [
    ("staccato", "scripts.staccato", "Staccato"), ("accent", "scripts.sforzato", "Accent"),
    ("tenuto", "scripts.tenuto", "Tenuto"), ("marcato", "scripts.umarcato", "Marcato"),
    ("staccatissimo", "scripts.ustaccatissimo", "Staccatissimo"),
    ("portato", "scripts.uportato", "Portato"), ("fermata", "scripts.ufermata", "Fermata"),
    ("trill", "scripts.trill", "Trill"), ("turn", "scripts.turn", "Turn"),
    ("prall", "scripts.prall", "Prall (short trill)"), ("mordent", "scripts.mordent", "Mordent"),
    ("upbow", "scripts.upbow", "Up-bow"), ("downbow", "scripts.downbow", "Down-bow"),
]
DYNAMICS = ["ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "fp", "sf", "sfz"]
KEYS_MAJOR = ["c", "g", "d", "a", "e", "b", "fis", "cis", "f", "bes", "es", "as", "des", "ges", "ces"]
KEYS_MINOR = ["a", "e", "b", "fis", "cis", "gis", "dis", "d", "g", "c", "f", "bes", "es"]
TIMES = ["4/4", "3/4", "2/4", "6/8", "2/2", "3/8", "9/8", "12/8", "5/4"]
BARS = [("|.", "Final"), ("||", "Double"), (".|:", "Start repeat"), (":|.", "End repeat"),
        (":..:", "Double repeat"), ("|", "Normal")]


def catalog() -> dict[str, Cmd]:
    cmds: list[Cmd] = []
    add = cmds.append
    for d in ("1", "2", "4", "8", "16", "32", "64"):
        add(Cmd(f"dur.{d}", f"{DURATION_NAMES[d]} (this note, and the notes you enter next)",
                "Note values", ("note", d), f"dur {d}", "item", _dur(d)))
    add(Cmd("dot", "Dotted (again: not dotted)", "Note values", ("note", "4", True), "dot", "item",
            lambda c: c.kind in ("note", "chord", "rest") and (c.duration or "").endswith(".")))
    add(Cmd("rest", "Rest (after this)", "Note values", ("g", "rests.2"), "rest"))
    add(Cmd("step.up", "Up a step (in the key)", "Pitch", ("seq", [("t", "▲", {"size": 0.8}), ("g", "noteheads.s2")]),
            "step 1", "pitched"))
    add(Cmd("step.down", "Down a step (in the key)", "Pitch", ("seq", [("t", "▼", {"size": 0.8}), ("g", "noteheads.s2")]),
            "step -1", "pitched"))
    add(Cmd("octave.up", "Up an octave", "Pitch", ("seq", [("t", "8", {"italic": 1, "bold": 1}), ("t", "▲", {"size": 0.8})]),
            "octave 1", "pitched"))
    add(Cmd("octave.down", "Down an octave", "Pitch", ("seq", [("t", "8", {"italic": 1, "bold": 1}), ("t", "▼", {"size": 0.8})]),
            "octave -1", "pitched"))
    add(Cmd("acc.sharp", "Sharp (a semitone up)", "Pitch", ("g", "accidentals.sharp"), "sharp", "pitched"))
    add(Cmd("acc.flat", "Flat (a semitone down)", "Pitch", ("g", "accidentals.flat"), "flat", "pitched"))
    add(Cmd("acc.natural", "Natural", "Pitch", ("g", "accidentals.natural"), "natural", "pitched"))
    add(Cmd("respell", "Other spelling, same pitch (C♯ ⇄ D♭)", "Pitch",
            ("seq", [("g", "accidentals.sharp"), ("t", "⇄", {"size": 0.8}), ("g", "accidentals.flat")]),
            "respell", "pitched"))
    add(Cmd("transpose", "Transpose… (the selection, or the whole file)", "Pitch",
            ("seq", [("g", "noteheads.s2"), ("t", "⇅", {"size": 0.9})]), None, "any",
            ask=("Transpose", "From → to (e.g. 'c d' or 'c bes,')", "transpose {}", False)))
    add(Cmd("edit.undo", "Undo (Ctrl+Z in the score)", "Edit", ("draw", "undo"), "undo"))
    add(Cmd("edit.redo", "Redo (Ctrl+Y)", "Edit", ("draw", "redo"), "redo"))
    add(Cmd("edit.selectall", "Select all the music of this passage (Ctrl+A)", "Edit",
            ("draw", "selectall"), "selectall"))
    add(Cmd("edit.cut", "Cut (Ctrl+X): the rest keeps its pitches", "Edit", ("draw", "cut"), "cut",
            "item"))
    add(Cmd("edit.copy", "Copy (Ctrl+C)", "Edit", ("draw", "copy"), "copy", "item"))
    add(Cmd("edit.paste", "Paste after this (Ctrl+V): copied notes keep their pitches", "Edit",
            ("draw", "paste"), "paste", "item"))
    add(Cmd("prev", "Previous note", "Move", ("t", "◀"), "prev"))
    add(Cmd("next", "Next note", "Move", ("t", "▶"), "next"))
    add(Cmd("delete", "Delete (the mark the cursor is on, or the note)", "Edit", ("t", "✕"), "delete",
            "item_or_mark"))

    for what, glyph, name in ARTICULATIONS:
        add(Cmd(f"mark.{what}", name, "Articulations", ("g", glyph), f"mark {what}", "item_or_mark",
                _has(what)))
    for d in DYNAMICS:
        add(Cmd(f"mark.{d}", f"{d} (dynamic; on a dynamic: change it)", "Dynamics", ("dyn", d),
                f"mark {d}", "item_or_mark", _has(d)))

    add(Cmd("span.slur", "Slur over the selected notes", "Lines", ("draw", "slur"), "slur", "sel"))
    add(Cmd("mark.slur-start", "A slur starts here", "Lines", ("draw", "slur-start"),
            "mark slur-start", "item", _has("slur-start")))
    add(Cmd("mark.slur-end", "A slur ends here", "Lines", ("draw", "slur-end"),
            "mark slur-end", "item", _has("slur-end")))
    add(Cmd("mark.tie", "Tie to the next note", "Lines", ("draw", "tie"), "tie", "item", _has("tie")))
    add(Cmd("span.cresc", "Crescendo over the selected notes (no selection: starts here)", "Lines",
            ("draw", "cresc"), "cresc", "item"))
    add(Cmd("span.decresc", "Diminuendo over the selected notes (no selection: starts here)", "Lines",
            ("draw", "decresc"), "decresc", "item"))
    add(Cmd("mark.hairpin-end", "The crescendo or diminuendo ends here", "Lines", ("draw", "cresc.end"),
            "mark hairpin-end", "item", _has("hairpin-end")))

    add(Cmd("wrap.triplet", "Triplet (the selected notes)", "Groups", ("draw", "triplet"), "tuplet 3/2", "item"))
    add(Cmd("wrap.tuplet", "Tuplet… (e.g. 5/4: five in the time of four)", "Groups",
            ("t", "n:m", {"italic": 1, "bold": 1}), None, "item",
            ask=("Tuplet", "Fraction (e.g. 5/4, 2/3)", "tuplet {}", False)))
    add(Cmd("wrap.grace", "Grace notes (the selected notes)", "Groups", ("draw", "grace"), "grace", "item"))
    add(Cmd("wrap.8va", "8va: an octave higher (the selected notes)", "Groups", ("draw", "8va"), "ottava 1", "item"))
    add(Cmd("wrap.8vb", "8vb: an octave lower (the selected notes)", "Groups", ("draw", "8vb"), "ottava -1", "item"))

    add(Cmd("bar.double", "Double bar line after this", "Bars", ("draw", "bar.double"), 'bar "||"', "item"))
    add(Cmd("bar.final", "Final bar line after this", "Bars", ("draw", "bar.final"), 'bar "|."', "item"))
    add(Cmd("bar.repeat-start", "Start of a repeat, after this", "Bars", ("draw", "bar.repeat-start"),
            'bar ".|:"', "item"))
    add(Cmd("bar.repeat-end", "End of a repeat, after this", "Bars", ("draw", "bar.repeat-end"),
            'bar ":|."', "item"))
    add(Cmd("add.bar", "Bar line after this…", "Bars", ("draw", "bar"), None, "item",
            menu=[(f"{b}   {n}", f'bar "{b}"') for b, n in BARS]))

    add(Cmd("add.clef", "Clef change here…", "Insert", ("g", "clefs.G"), None, "item",
            menu=[(c, f"clef {c}") for c in CLEFS]))
    add(Cmd("add.key", "Key change here…", "Insert", ("draw", "key"), None, "item",
            menu=[(f"{k} major", f"key {k} major") for k in KEYS_MAJOR] + [None] +
                 [(f"{k} minor", f"key {k} minor") for k in KEYS_MINOR]))
    add(Cmd("add.time", "Time signature here…", "Insert", ("draw", "time"), None, "item",
            menu=[(t, f"time {t}") for t in TIMES] + [None, ("Other…", "?time")]))
    add(Cmd("add.tempo", "Tempo mark here…", "Insert", ("draw", "tempo"), None, "item",
            ask=("Tempo", 'Tempo (e.g. 4=96, or "Allegro" 4=120)', "tempo {}", False)))
    add(Cmd("add.text", "Text at the note… (dolce, rit.): above or below, bold or italic", "Insert",
            ("t", "Abc", {"italic": 1}), None, "item", ask=("Text", "Text at the note", "text {}", True)))

    # The mark the cursor is on (click "mf" or "rit." in the score).
    add(Cmd("dir.up", "Put the mark above the staff", "Selected mark",
            ("seq", [("t", "▲", {"size": 0.8}), ("g", "scripts.staccato")]), "markdir up", "flip", _dir("^")))
    add(Cmd("dir.down", "Put the mark below the staff", "Selected mark",
            ("seq", [("t", "▼", {"size": 0.8}), ("g", "scripts.staccato")]), "markdir down", "flip", _dir("_")))
    add(Cmd("dir.auto", "Let LilyPond place the mark", "Selected mark",
            ("seq", [("t", "↕", {"size": 0.9}), ("g", "scripts.staccato")]), "markdir auto", "flip",
            lambda c: c.mark is not None and c.mark.direction in ("", "-")))
    add(Cmd("mark.edit-text", "Change the words of the text mark…", "Selected mark",
            ("seq", [("t", "✎", {"size": 0.9}), ("t", "Abc", {"italic": 1, "size": 0.8})]), None, "textmark",
            ask=("Text", "New words", "text {}", True), initial=lambda c: c.mark.value if c.mark else ""))

    add(Cmd("score.settings", "Score settings (title, composer, paper, staff size)…", "Score",
            ("seq", [("g", "clefs.G", 0.8), ("t", "⚙", {"size": 0.9})]), "settings"))
    add(Cmd("score.lyrics", "Lyrics of the melody at the cursor…", "Score", ("t", "♪la", {"italic": 1}), "lyrics"))
    add(Cmd("score.format", "Reformat the file (indent, spacing)", "Score", ("t", "{⇥}"), "format"))
    return {c.id: c for c in cmds}


def _applies(c: Cmd, ctx: Context | None) -> bool:
    if ctx is None:
        return c.when == "any"
    item = ctx.kind in ("note", "chord", "rest") or ctx.selection >= 2
    mark = ctx.kind == "mark"
    return {
        "any": True,
        "item": item,
        "pitched": ctx.kind in ("note", "chord") or ctx.selection >= 2,
        "sel": ctx.selection >= 2,
        "item_or_mark": item or mark,
        "flip": mark and ctx.mark is not None and ctx.mark.can_flip,
        "textmark": mark and ctx.mark is not None and ctx.mark.kind == "text",
    }.get(c.when, True)


# -- the layout ---------------------------------------------------------------------


@dataclass
class Page:
    id: str
    name: str
    slots: list[str | None]


@dataclass
class Config:
    columns: int = 5
    cell: int = 40
    follow: bool = False
    pages: list[Page] = field(default_factory=list)

    VERSION = 1

    def to_json(self) -> str:
        return json.dumps({"version": self.VERSION, "columns": self.columns, "cell": self.cell,
                           "follow": self.follow,
                           "pages": [{"id": p.id, "name": p.name, "slots": p.slots} for p in self.pages]})

    @classmethod
    def from_json(cls, s: str | None) -> "Config":
        try:
            o = json.loads(s) if s else None
            if not o or o.get("version") != cls.VERSION:
                return cls.default()
            return cls(int(o.get("columns", 5)), int(o.get("cell", 40)), bool(o.get("follow", False)),
                       [Page(p["id"], p["name"], list(p["slots"])) for p in o["pages"]])
        except (ValueError, KeyError, TypeError):
            return cls.default()

    @classmethod
    def default(cls) -> "Config":
        return cls(pages=[
            Page("notes", "Notes", [
                "dur.1", "dur.2", "dur.4", "dur.8", "dur.16",
                "dur.32", "dot", "rest", "mark.tie", "delete",
                "step.up", "step.down", "acc.sharp", "acc.flat", "acc.natural",
                "octave.up", "octave.down", "respell", "prev", "next",
            ]),
            Page("marks", "Marks", [
                "mark.staccato", "mark.accent", "mark.tenuto", "mark.marcato", "mark.staccatissimo",
                "mark.fermata", "mark.trill", "mark.turn", "mark.prall", "mark.mordent",
                "mark.pp", "mark.p", "mark.mp", "mark.mf", "mark.f",
                "mark.ff", "mark.sfz", "mark.fp", "mark.upbow", "mark.downbow",
                "dir.up", "dir.down", "dir.auto", "mark.edit-text", "delete",
            ]),
            Page("lines", "Lines", [
                "span.slur", "mark.slur-start", "mark.slur-end", "mark.tie", "mark.portato",
                "span.cresc", "span.decresc", "mark.hairpin-end", "add.text", "add.tempo",
                "wrap.triplet", "wrap.tuplet", "wrap.grace", "wrap.8va", "wrap.8vb",
            ]),
            Page("score", "Score", [
                "add.clef", "add.key", "add.time", "add.tempo", "transpose",
                "bar.double", "bar.final", "bar.repeat-start", "bar.repeat-end", "add.bar",
                "score.settings", "score.lyrics", "score.format", None, None,
            ]),
        ])

    @staticmethod
    def load() -> "Config":
        return Config.from_json(QSettings().value("keypad/config", None, str))

    def save(self) -> None:
        QSettings().setValue("keypad/config", self.to_json())


# Which page fits what the cursor is on (when following).
FOLLOW = {"mark": "marks", "note": "notes", "chord": "notes", "rest": "notes"}


# -- the widgets ------------------------------------------------------------------------


class KeyGrid(QWidget):
    """One page's buttons."""

    def __init__(self, keypad: "Keypad", page: Page):
        super().__init__()
        self.keypad = keypad
        self.page = page
        self.buttons: dict[int, QToolButton] = {}
        lay = QGridLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        cols = max(1, keypad.config.columns)
        cell = keypad.config.cell
        for i, cid in enumerate(page.slots):
            b = QToolButton(self)
            b.setFixedSize(cell, cell)
            b.setIconSize(QSize(cell - 6, cell - 6))
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setAutoRaise(True)
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda _p, i=i, b=b: keypad.slot_menu(self.page, i, b))
            cmd = keypad.commands.get(cid) if cid else None
            if cmd is not None:
                b.setIcon(keypad.icon(cmd))
                tip = cmd.name + (f"\n:Lily {cmd.lily}" if cmd.lily else "")
                b.setToolTip(tip)
                b.setCheckable(cmd.checked is not None)
                if cmd.menu:
                    b.setMenu(keypad.command_menu(cmd, b))
                    b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
                else:
                    b.clicked.connect(lambda _c=False, cmd=cmd: keypad.run(cmd))
            else:
                b.setEnabled(True)
                b.setToolTip("Empty: right-click to put a button here")
                b.setStyleSheet("QToolButton { border: 1px dashed palette(mid); border-radius: 4px; }")
            self.buttons[i] = b
            lay.addWidget(b, i // cols, i % cols)
        lay.setRowStretch(lay.rowCount(), 1)
        lay.setColumnStretch(cols, 1)

    def update_context(self, ctx: Context | None) -> None:
        for i, cid in enumerate(self.page.slots):
            cmd = self.keypad.commands.get(cid) if cid else None
            b = self.buttons.get(i)
            if cmd is None or b is None:
                continue
            on = _applies(cmd, ctx)
            b.setEnabled(on)
            if cmd.checked is not None:
                b.setChecked(bool(on and ctx is not None and ctx.selection < 2 and cmd.checked(ctx)))


class Keypad(QObject):
    """The pages, as dock windows of a main window."""
    command = pyqtSignal(str)        # a :Lily command line
    changed = pyqtSignal()           # pages rebuilt (menus listing them update)

    def __init__(self, window: QMainWindow, lilypond: str):
        super().__init__(window)
        self.window = window
        self.commands = catalog()
        self.config = Config.load()
        self.music = MusicFont(lilypond, self)
        self.glyphs = GlyphPainter(self.music)
        self.music.ready.connect(self.rebuild)
        self.docks: list[QDockWidget] = []
        self.grids: list[KeyGrid] = []
        self.ctx: Context | None = None
        self._icons: dict[tuple, object] = {}
        self.build()

    # -- building ------------------------------------------------------------
    def icon(self, cmd: Cmd, px: int | None = None):
        px = px or self.config.cell - 6
        key = (cmd.id, px, self.music.ok)
        if key not in self._icons:
            g = cmd.glyph
            if g[0] == "theme":      # the desktop's own icon, else a drawn one
                self._icons[key] = QIcon.fromTheme(g[1]) if QIcon.hasThemeIcon(g[1]) else \
                    self.glyphs.icon(("t", g[2]), px)
            else:
                self._icons[key] = self.glyphs.icon(g, px)
        return self._icons[key]

    def _new_dock(self, page: Page) -> QDockWidget:
        dock = QDockWidget(page.name, self.window)
        dock.setObjectName(f"keypad-{page.id}")
        dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable
                         | QDockWidget.DockWidgetFeature.DockWidgetFloatable
                         | QDockWidget.DockWidgetFeature.DockWidgetClosable)
        dock.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # By default two pages show at once, one above the other (Notes over
        # Marks), and the rest are tabs behind them.
        n = len(self.docks)
        if n == 0:
            self.window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        elif n == 1:
            self.window.splitDockWidget(self.docks[0], dock, Qt.Orientation.Vertical)
        else:
            self.window.tabifyDockWidget(self.docks[n % 2], dock)
        return dock

    def build(self) -> None:
        """Make the docks match the pages: new pages get a dock (tabbed with
        the others), removed pages lose theirs, and every page's buttons are
        made afresh. Docks the user moved stay where they are."""
        by_id = {d.objectName(): d for d in self.docks}
        docks, grids = [], []
        for page in self.config.pages:
            dock = by_id.pop(f"keypad-{page.id}", None)
            if dock is None:
                dock = self._new_dock(page)
                self.docks.append(dock)
            dock.setWindowTitle(page.name)
            old = dock.widget()
            grid = KeyGrid(self, page)
            dock.setWidget(grid)
            if old is not None:
                old.deleteLater()
            docks.append(dock)
            grids.append(grid)
        for gone in by_id.values():
            self.window.removeDockWidget(gone)
            gone.setObjectName("")
            gone.deleteLater()
        first_time = not self.grids
        self.docks, self.grids = docks, grids
        if first_time:
            for d in docks[:2]:
                d.raise_()
        self.update_context(self.ctx)

    def rebuild(self) -> None:
        """After the layout or the music font changed."""
        self._icons.clear()
        self.build()
        self.changed.emit()

    # -- running ---------------------------------------------------------------
    def run(self, cmd: Cmd) -> None:
        if cmd.id == "add.text":
            dlg = TextDialog(self.window)
            if dlg.exec():
                line = dlg.command()
                if line:
                    self.command.emit(line)
            return
        if cmd.ask:
            title, prompt, template, quote = cmd.ask
            start = cmd.initial(self.ctx) if (cmd.initial and self.ctx) else ""
            s, ok = QInputDialog.getText(self.window, title, prompt, text=start)
            if not ok or not s.strip():
                return
            arg = s.strip()
            if quote and not arg.startswith('"'):
                arg = '"' + arg.replace("\\", "\\\\").replace('"', '\\"') + '"'
            self.command.emit(template.format(arg))
        elif cmd.lily:
            self.command.emit(cmd.lily)

    def command_menu(self, cmd: Cmd, parent) -> QMenu:
        m = QMenu(parent)
        for entry in cmd.menu:
            if entry is None:
                m.addSeparator()
                continue
            label, line = entry
            if line == "?time":
                m.addAction(label, lambda: self._ask_time())
            else:
                m.addAction(label, lambda line=line: self.command.emit(line))
        return m

    def _ask_time(self):
        s, ok = QInputDialog.getText(self.window, "Time signature", "Time signature (e.g. 7/8)")
        if ok and s.strip():
            self.command.emit(f"time {s.strip()}")

    def update_context(self, ctx: Context | None) -> None:
        self.ctx = ctx
        for g in self.grids:
            g.update_context(ctx)
        if ctx is not None and self.config.follow:
            want = FOLLOW.get(ctx.kind)
            for d, g in zip(self.docks, self.grids):
                if g.page.id == want and d.isVisible():
                    d.raise_()

    # -- arranging -------------------------------------------------------------------
    def slot_menu(self, page: Page, i: int, button) -> None:
        m = QMenu(button)
        cid = page.slots[i]
        put = m.addMenu("Put here" if cid is None else "Replace with")
        self._catalog_menu(put, lambda new: self._set_slot(page, i, new))
        if cid is not None:
            m.addAction("Remove this button", lambda: self._set_slot(page, i, None))
        m.addSeparator()
        m.addAction("Add a row of empty slots", lambda: self._add_row(page))
        m.addAction("Customize keypad…", self.customize)
        m.exec(button.mapToGlobal(button.rect().bottomLeft()))

    def _catalog_menu(self, menu: QMenu, choose) -> None:
        groups: dict[str, QMenu] = {}
        for c in self.commands.values():
            sub = groups.get(c.group)
            if sub is None:
                sub = groups[c.group] = menu.addMenu(c.group)
            a = sub.addAction(self.icon(c), c.name)
            a.triggered.connect(lambda _=False, cid=c.id: choose(cid))

    def _set_slot(self, page: Page, i: int, cid: str | None) -> None:
        page.slots[i] = cid
        self.config.save()
        self.rebuild()

    def _add_row(self, page: Page) -> None:
        page.slots.extend([None] * max(1, self.config.columns))
        self.config.save()
        self.rebuild()

    def customize(self) -> None:
        dlg = KeypadDialog(self, self.window)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.config = dlg.config
            self.config.save()
            self.rebuild()

    def reset(self) -> None:
        self.config = Config.default()
        self.config.save()
        self.rebuild()

    def toggle_actions(self) -> list[QAction]:
        acts = []
        for d in self.docks:
            a = d.toggleViewAction()
            a.setText(f"Keypad: {d.windowTitle()}")
            acts.append(a)
        return acts


class KeypadDialog(QDialog):
    """Arrange the keypad: its pages, the buttons on them, their size."""

    def __init__(self, keypad: Keypad, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Customize keypad")
        self.keypad = keypad
        self.config = copy.deepcopy(keypad.config)
        self.slot = 0

        outer = QVBoxLayout(self)
        top = QHBoxLayout()
        outer.addLayout(top, 1)

        # Pages.
        left = QVBoxLayout()
        left.addWidget(QLabel("Pages (double-click to rename)"))
        self.pages = QListWidget()
        self.pages.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.pages.model().rowsMoved.connect(self._pages_moved)
        self.pages.currentRowChanged.connect(lambda _r: self._show_page())
        self.pages.itemChanged.connect(self._renamed)
        left.addWidget(self.pages, 1)
        row = QHBoxLayout()
        for text, fn in (("Add", self._add_page), ("Remove", self._remove_page)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        left.addLayout(row)
        top.addLayout(left)

        # The page's slots.
        mid = QVBoxLayout()
        mid.addWidget(QLabel("Buttons (pick a slot, then double-click a command)"))
        self.grid_box = QWidget()
        self.grid = QGridLayout(self.grid_box)
        self.grid.setSpacing(2)
        mid.addWidget(self.grid_box, 1)
        row = QHBoxLayout()
        b = QPushButton("Clear slot")
        b.clicked.connect(lambda: self._put(None))
        row.addWidget(b)
        b = QPushButton("Add row")
        b.clicked.connect(self._add_row)
        row.addWidget(b)
        b = QPushButton("Remove last row")
        b.clicked.connect(self._remove_row)
        row.addWidget(b)
        mid.addLayout(row)
        top.addLayout(mid, 1)

        # All the commands.
        right = QVBoxLayout()
        right.addWidget(QLabel("Commands"))
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIconSize(QSize(28, 28))
        groups: dict[str, QTreeWidgetItem] = {}
        for c in keypad.commands.values():
            g = groups.get(c.group)
            if g is None:
                g = groups[c.group] = QTreeWidgetItem(self.tree, [c.group])
                g.setFlags(g.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            it = QTreeWidgetItem(g, [c.name])
            it.setIcon(0, keypad.icon(c))
            it.setData(0, Qt.ItemDataRole.UserRole, c.id)
        self.tree.expandAll()
        self.tree.itemDoubleClicked.connect(self._tree_put)
        right.addWidget(self.tree, 1)
        top.addLayout(right, 1)

        # Size and behaviour.
        opts = QHBoxLayout()
        opts.addWidget(QLabel("Columns"))
        self.columns = QSpinBox(minimum=1, maximum=12, value=self.config.columns)
        self.columns.valueChanged.connect(self._columns_changed)
        opts.addWidget(self.columns)
        opts.addWidget(QLabel("Button size"))
        self.cell = QSpinBox(minimum=24, maximum=80, value=self.config.cell, suffix=" px")
        opts.addWidget(self.cell)
        self.follow = QCheckBox("Show the page that fits what the cursor is on")
        self.follow.setChecked(self.config.follow)
        opts.addWidget(self.follow)
        opts.addStretch(1)
        b = QPushButton("Restore defaults")
        b.clicked.connect(self._defaults)
        opts.addWidget(b)
        outer.addLayout(opts)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        outer.addWidget(bb)

        self._fill_pages()
        self.resize(980, 560)

    # -- pages -----------------------------------------------------------------
    def _fill_pages(self, row: int = 0):
        self.pages.blockSignals(True)
        self.pages.clear()
        for p in self.config.pages:
            it = QListWidgetItem(p.name)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsEditable)
            self.pages.addItem(it)
        self.pages.blockSignals(False)
        if self.config.pages:
            self.pages.setCurrentRow(min(row, len(self.config.pages) - 1))
        self._show_page()

    def _page(self) -> Page | None:
        r = self.pages.currentRow()
        return self.config.pages[r] if 0 <= r < len(self.config.pages) else None

    def _renamed(self, item):
        r = self.pages.row(item)
        if 0 <= r < len(self.config.pages) and item.text().strip():
            self.config.pages[r].name = item.text().strip()

    def _pages_moved(self, *_):
        names = [self.pages.item(i).text() for i in range(self.pages.count())]
        by_name = {}
        for p in self.config.pages:
            by_name.setdefault(p.name, []).append(p)
        self.config.pages = [by_name[n].pop(0) for n in names]

    def _add_page(self):
        name, ok = QInputDialog.getText(self, "New page", "Name")
        if ok and name.strip():
            ids = {p.id for p in self.config.pages}
            n = 1
            while f"page{n}" in ids:
                n += 1
            self.config.pages.append(Page(f"page{n}", name.strip(), [None] * self.config.columns * 2))
            self._fill_pages(len(self.config.pages) - 1)

    def _remove_page(self):
        r = self.pages.currentRow()
        if 0 <= r < len(self.config.pages) and len(self.config.pages) > 1:
            del self.config.pages[r]
            self._fill_pages(r)

    # -- slots -----------------------------------------------------------------
    def _show_page(self):
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        page = self._page()
        if page is None:
            return
        self.slot = min(self.slot, max(0, len(page.slots) - 1))
        group = QButtonGroup(self.grid_box)
        group.setExclusive(True)
        cols = self.config.columns
        for i, cid in enumerate(page.slots):
            b = QToolButton()
            b.setFixedSize(44, 44)
            b.setIconSize(QSize(36, 36))
            b.setCheckable(True)
            cmd = self.keypad.commands.get(cid) if cid else None
            if cmd:
                b.setIcon(self.keypad.icon(cmd))
                b.setToolTip(cmd.name)
            else:
                b.setText("+")
            b.setChecked(i == self.slot)
            b.clicked.connect(lambda _c=False, i=i: setattr(self, "slot", i))
            group.addButton(b)
            self.grid.addWidget(b, i // cols, i % cols)

    def _put(self, cid: str | None):
        page = self._page()
        if page is None or not page.slots:
            return
        page.slots[self.slot] = cid
        if cid is not None and self.slot + 1 < len(page.slots):
            self.slot += 1
        self._show_page()

    def _tree_put(self, item, _col):
        cid = item.data(0, Qt.ItemDataRole.UserRole)
        if cid:
            self._put(cid)

    def _add_row(self):
        page = self._page()
        if page:
            page.slots.extend([None] * self.config.columns)
            self._show_page()

    def _remove_row(self):
        page = self._page()
        if page and len(page.slots) > self.config.columns:
            del page.slots[-self.config.columns:]
            self._show_page()

    def _columns_changed(self, n: int):
        self.config.columns = n
        for p in self.config.pages:   # keep whole rows
            extra = (-len(p.slots)) % n
            p.slots.extend([None] * extra)
        self._show_page()

    def _defaults(self):
        self.config = Config.default()
        self.columns.setValue(self.config.columns)
        self.cell.setValue(self.config.cell)
        self.follow.setChecked(self.config.follow)
        self._fill_pages()

    def _accept(self):
        self.config.cell = self.cell.value()
        self.config.follow = self.follow.isChecked()
        self.accept()


class TextDialog(QDialog):
    """Words at a note: above or below the staff, bold and/or italic (the
    choices are kept for next time)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from PyQt6.QtWidgets import QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit, QRadioButton
        self.setWindowTitle("Text at the note")
        st = QSettings()
        self.words = QLineEdit()
        self.words.setPlaceholderText("dolce, rit., a tempo…")
        self.above = QRadioButton("Above")
        self.below = QRadioButton("Below")
        (self.below if st.value("text/below", False, bool) else self.above).setChecked(True)
        self.bold = QCheckBox("Bold")
        self.italic = QCheckBox("Italic")
        self.bold.setChecked(st.value("text/bold", False, bool))
        self.italic.setChecked(st.value("text/italic", True, bool))
        where = QHBoxLayout()
        where.addWidget(self.above)
        where.addWidget(self.below)
        where.addStretch(1)
        style = QHBoxLayout()
        style.addWidget(self.bold)
        style.addWidget(self.italic)
        style.addStretch(1)
        form = QFormLayout(self)
        form.addRow("Words", self.words)
        form.addRow("Where", where)
        form.addRow("Style", style)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.words.setFocus()

    def command(self) -> str | None:
        words = self.words.text().strip()
        if not words:
            return None
        st = QSettings()
        st.setValue("text/below", self.below.isChecked())
        st.setValue("text/bold", self.bold.isChecked())
        st.setValue("text/italic", self.italic.isChecked())
        quoted = '"' + words.replace("\\", "\\\\").replace('"', '\\"') + '"'
        flags = ["below" if self.below.isChecked() else "above"]
        flags += ["bold"] if self.bold.isChecked() else []
        flags += ["italic"] if self.italic.isChecked() else []
        return "text " + quoted + " " + " ".join(flags)
