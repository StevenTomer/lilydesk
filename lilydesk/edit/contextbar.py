"""The context bar: buttons for what the cursor is on. Every button runs a
`:Lily …` command (shown in its tooltip, so it can be mapped in a vimrc)."""
from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QAction, QActionGroup
from PyQt6.QtWidgets import QInputDialog, QMenu, QToolBar, QToolButton, QWidget

from .ops import CLEFS, DYNAMICS, Context

DURATIONS = [("1", "Whole"), ("2", "Half"), ("4", "Quarter"), ("8", "Eighth"),
             ("16", "16th"), ("32", "32nd")]
ARTIC = [("staccato", "·", "Staccato"), ("tenuto", "–", "Tenuto"), ("accent", ">", "Accent"),
         ("marcato", "^", "Marcato"), ("staccatissimo", "▾", "Staccatissimo"),
         ("fermata", "ferm", "Fermata"), ("trill", "tr", "Trill")]
KEYS_MAJOR = ["c", "g", "d", "a", "e", "b", "fis", "cis", "f", "bes", "es", "as", "des", "ges", "ces"]
KEYS_MINOR = ["a", "e", "b", "fis", "cis", "gis", "dis", "d", "g", "c", "f", "bes", "es"]
TIMES = ["4/4", "3/4", "2/4", "6/8", "2/2", "3/8", "9/8", "12/8", "5/4"]
BARS = [("|.", "Final"), ("||", "Double"), (".|:", "Start repeat"), (":|.", "End repeat"),
        (":..:", "Double repeat"), ("|", "Normal")]


class ContextBar(QToolBar):
    command = pyqtSignal(str)   # a :Lily command line, e.g. "dur 8"

    def __init__(self, parent: QWidget | None = None):
        super().__init__("Edit", parent)
        self.setObjectName("contextbar")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.groups: dict[str, list[QAction]] = {}
        self.dur_actions: dict[str, QAction] = {}
        self.mark_actions: dict[str, QAction] = {}

        self.kind_label = self.addAction("—")
        self.kind_label.setEnabled(False)
        self._sep()

        # Durations (also set the duration for new notes) and entry.
        g = QActionGroup(self)
        g.setExclusionPolicy(QActionGroup.ExclusionPolicy.ExclusiveOptional)
        for d, name in DURATIONS:
            a = self._act(d, f"dur {d}", f"{name} note", checkable=True, group="items")
            g.addAction(a)
            self.dur_actions[d] = a
        self._act("•", "dot", "Dotted (toggle)", group="items")
        self._act("rest", "rest", "Insert a rest after this", group="any")
        self._sep()
        self._act("♭", "flat", "Flat (lower a semitone)", group="notes")
        self._act("♮", "natural", "Natural", group="notes")
        self._act("♯", "sharp", "Sharp (raise a semitone)", group="notes")
        self._act("▲", "step 1", "Up a step (key-aware)", group="notes")
        self._act("▼", "step -1", "Down a step", group="notes")
        self._act("8va▲", "octave 1", "Up an octave", group="notes")
        self._act("8va▼", "octave -1", "Down an octave", group="notes")
        self._act("respell", "respell", "Other spelling (cis ↔ des)", group="notes")
        self._act("✕", "delete", "Delete", group="items")
        self._sep()

        for what, label, name in ARTIC:
            self.mark_actions[what] = self._act(label, f"mark {what}", name, checkable=True, group="items")
        self._menu("dyn", "Dynamics", [(d, f"mark {d}") for d in DYNAMICS] +
                   [("cresc <", "cresc"), ("decresc >", "decresc"), ("end hairpin", "mark hairpin-end")],
                   group="items")
        self.mark_actions["tie"] = self._act("~", "tie", "Tie to the next note", checkable=True, group="items")
        self._act("(", "mark slur-start", "Start a slur here (or select notes, then slur)", group="items")
        self._act(")", "mark slur-end", "End a slur here", group="items")
        self._sep()

        # Only with a selection.
        self._act("slur", "slur", "Slur over the selection", group="sel")
        self._act("cresc", "cresc", "Crescendo over the selection", group="sel")
        self._act("dim", "decresc", "Decrescendo over the selection", group="sel")
        self._act("3:2", "tuplet 3/2", "Triplet", group="sel")
        self._act("grace", "grace", "Make grace notes", group="sel")
        self._act("8va", "ottava 1", "Ottava", group="sel")
        self._ask("transpose…", "transpose", "Transpose (selection, or everything)",
                  "Transpose from → to (e.g. 'c d' or 'c bes,')", group="any")
        self._sep()

        # Changes at this point.
        self._menu("clef", "Clef", [(c, f"clef {c}") for c in CLEFS], group="any")
        keys = [(f"{k} major", f"key {k} major") for k in KEYS_MAJOR] + \
               [(f"{k} minor", f"key {k} minor") for k in KEYS_MINOR]
        self._menu("key", "Key signature", keys, group="any")
        self._menu("time", "Time signature", [(t, f"time {t}") for t in TIMES], group="any",
                   ask=("Time signature (e.g. 7/8)", "time"))
        self._menu("bar", "Bar line after this", [(f"{b}  {n}", f'bar "{b}"') for b, n in BARS], group="any")
        self._ask("tempo…", "tempo", "Tempo mark", 'Tempo (e.g. 4=96 or "Allegro" 4=120)', group="any")
        self._ask("text…", "text", "Text above the note", 'Text above the note',
                  group="items", quote=True)

    # -- building --------------------------------------------------------------
    def _sep(self):
        self.addSeparator()

    def _remember(self, a: QAction, group: str):
        self.groups.setdefault(group, []).append(a)

    def _act(self, label, cmd, tip, checkable=False, group="any") -> QAction:
        a = QAction(label, self)
        a.setToolTip(f"{tip}\n:Lily {cmd}")
        a.setCheckable(checkable)
        a.triggered.connect(lambda _=False, c=cmd: self.command.emit(c))
        self.addAction(a)
        self._remember(a, group)
        return a

    def _ask(self, label, cmd, tip, prompt, group="any", quote=False) -> QAction:
        a = QAction(label, self)
        a.setToolTip(f"{tip}\n:Lily {cmd} …")

        def run():
            s, ok = QInputDialog.getText(self, tip, prompt)
            if ok and s.strip():
                arg = s.strip()
                if quote and not arg.startswith('"'):
                    arg = '"' + arg.replace('"', '\\"') + '"'
                self.command.emit(f"{cmd} {arg}")
        a.triggered.connect(run)
        self.addAction(a)
        self._remember(a, group)
        return a

    def _menu(self, label, tip, entries, group="any", ask=None) -> QAction:
        m = QMenu(self)
        for text, cmd in entries:
            m.addAction(text, lambda c=cmd: self.command.emit(c))
        if ask:
            prompt, cmd = ask
            m.addSeparator()

            def other():
                s, ok = QInputDialog.getText(self, tip, prompt)
                if ok and s.strip():
                    self.command.emit(f"{cmd} {s.strip()}")
            m.addAction("Other…", other)
        b = QToolButton(self)
        b.setText(label + " ▾")
        b.setToolTip(tip)
        b.setMenu(m)
        b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        a = self.addWidget(b)
        self._remember(a, group)
        return a

    # -- state ------------------------------------------------------------------
    def update_context(self, ctx: Context) -> None:
        on_item = ctx.kind in ("note", "chord", "rest")
        sel = ctx.selection >= 2
        vis = {"any": True, "items": on_item or sel, "notes": ctx.kind in ("note", "chord") or sel,
               "sel": sel}
        for group, actions in self.groups.items():
            for a in actions:
                a.setVisible(vis.get(group, True))
        label = {"note": "Note", "chord": "Chord", "rest": "Rest", "none": "—"}[ctx.kind]
        if sel:
            label = f"{ctx.selection} selected"
        self.kind_label.setText(label)
        base = (ctx.duration or "").rstrip(".")
        for d, a in self.dur_actions.items():
            a.setChecked(on_item and d == base and not sel)
        for what, a in self.mark_actions.items():
            a.setChecked(what in ctx.marks and not sel)
