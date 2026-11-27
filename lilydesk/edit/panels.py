"""Forms for the parts of a score that aren't notes: the score settings
(header, paper, staff size) and the lyrics of a melody as plain text.
Both write through lilyedit as one undo step, like every other edit."""
from __future__ import annotations

import re
from typing import Callable

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                             QDockWidget, QDoubleSpinBox, QFormLayout, QHBoxLayout,
                             QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                             QTabWidget, QVBoxLayout, QWidget)

from . import lilyedit as le

PAPERS = ["", "a4", "letter", "legal", "a3", "a5", "b4", "b5", "11x17", "tabloid"]


class SettingsDialog(QDialog):
    """Header fields, paper size and staff size of the score."""

    def __init__(self, current: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Score settings")
        form = QFormLayout(self)
        self.fields: dict[str, QLineEdit] = {}
        for f in le.HEADER_FIELDS:
            e = QLineEdit(current.get(f) or "")
            self.fields[f] = e
            form.addRow(f.capitalize(), e)
        self.paper = QComboBox()
        self.paper.setEditable(True)
        self.paper.addItems(PAPERS)
        self.paper.setCurrentText(current.get("paper") or "")
        self.landscape = QCheckBox("Landscape")
        self.landscape.setChecked(bool(current.get("landscape")))
        row = QHBoxLayout()
        row.addWidget(self.paper)
        row.addWidget(self.landscape)
        form.addRow("Paper (empty: LilyPond's default)", row)
        self.staff = QDoubleSpinBox()
        self.staff.setRange(0, 40)
        self.staff.setDecimals(1)
        self.staff.setSpecialValueText("default (20)")
        self.staff.setValue(current.get("staff_size") or 0)
        form.addRow("Staff size", self.staff)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.current = current

    def values(self) -> dict:
        """Only what changed, as set_settings wants it."""
        out = {}
        for f, e in self.fields.items():
            if e.text() != (self.current.get(f) or ""):
                out[f] = e.text()
        paper = self.paper.currentText().strip() or None
        if paper != self.current.get("paper") or self.landscape.isChecked() != bool(self.current.get("landscape")):
            out["paper"] = paper
            out["landscape"] = self.landscape.isChecked()
        staff = self.staff.value() or None
        if staff != self.current.get("staff_size"):
            out["staff_size"] = staff
        return out


class LyricsPanel(QDockWidget):
    """The verses of one melody as plain text: "Twin-kle star_" for
    "Twin -- kle star __". Apply writes every changed verse back."""

    def __init__(self, get_text: Callable[[], str], apply: Callable[[str, str, int], None],
                 parent=None):
        super().__init__("Lyrics", parent)
        self.setObjectName("lyrics")
        self.get_text = get_text
        self.apply_cb = apply     # apply(old_text, new_text, cursor offset)
        self.anchor: int | None = None   # a position in the melody (text offset)
        self.loaded: list[str] = []

        w = QWidget()
        lay = QVBoxLayout(w)
        self.where = QLabel("Put the cursor on a melody or its lyrics, then :Lily lyrics")
        self.where.setWordWrap(True)
        lay.addWidget(self.where)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self.check = QLabel()
        lay.addWidget(self.check)
        row = QHBoxLayout()
        self.add_btn = QPushButton("+ Verse")
        self.add_btn.clicked.connect(self.add_verse)
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.clicked.connect(self.apply)
        row.addWidget(self.add_btn)
        row.addStretch(1)
        row.addWidget(self.apply_btn)
        lay.addLayout(row)
        hint = QLabel("Hyphens split syllables (Twin-kle), _ holds a syllable over a "
                      "melisma, ~ joins two words on one note.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        lay.addWidget(hint)
        self.setWidget(w)

    # -- loading ----------------------------------------------------------
    def load(self, offset: int) -> bool:
        """Load the melody at a text offset, or the one whose lyrics it is in."""
        text = self.get_text()
        word = None
        verse_index = 0
        found = le.verse_at(text, offset)
        if found is not None:
            anchor, verse_index, word = found
        else:
            anchor = offset
        try:
            verses = le.verses(text, anchor)
        except Exception as e:
            self.where.setText(f"No melody here ({e})")
            return False
        self.anchor = anchor
        self.loaded = list(verses)
        self.tabs.clear()
        for v in verses or [""]:
            self._add_tab(v)
        line = text.count("\n", 0, anchor) + 1
        self.where.setText(f"Lyrics of the melody at line {line}"
                           + ("" if verses else " — none yet: type the first verse"))
        self.tabs.setCurrentIndex(min(verse_index, self.tabs.count() - 1))
        if word is not None:
            self._goto_word(self.tabs.currentWidget(), word)
        self.update_check()
        return True

    def _add_tab(self, plain: str) -> QPlainTextEdit:
        e = QPlainTextEdit(plain)
        e.textChanged.connect(self.update_check)
        self.tabs.addTab(e, f"Verse {self.tabs.count() + 1}")
        return e

    @staticmethod
    def _goto_word(edit: QPlainTextEdit, word: int) -> None:
        starts = [m.start() for m in re.finditer(r"\S+", edit.toPlainText())]
        if word < len(starts):
            c = edit.textCursor()
            c.setPosition(starts[word])
            c.movePosition(QTextCursor.MoveOperation.EndOfWord, QTextCursor.MoveMode.KeepAnchor)
            edit.setTextCursor(c)
        edit.setFocus()

    def add_verse(self):
        e = self._add_tab("")
        self.tabs.setCurrentWidget(e)
        e.setFocus()

    def verses_in_panel(self) -> list[str]:
        return [self.tabs.widget(i).toPlainText() for i in range(self.tabs.count())]

    def update_check(self):
        """Syllables against notes, per verse (counted from the panel's text)."""
        if self.anchor is None:
            return
        try:
            counts = le.verse_check(self.get_text(), self.anchor)
        except Exception:
            counts = []
        # 0 notes: lilyedit can't count a melody in a variable (\\melody).
        notes = counts[0][1] if counts and counts[0][1] else None
        parts = []
        for i, plain in enumerate(self.verses_in_panel()):
            syl = len(le._syllables(le.plain_to_lyrics(plain))) if plain.strip() else 0
            if notes is None:
                parts.append(f"{i + 1}: {syl} syllables")
            else:
                mark = "✓" if syl == notes else ("more" if syl > notes else "fewer")
                parts.append(f"{i + 1}: {syl}/{notes} {mark}")
        self.check.setText("  ·  ".join(parts) + ("  (syllables/notes)" if notes is not None else ""))

    # -- writing ----------------------------------------------------------------
    def apply(self):
        if self.anchor is None:
            return
        text = self.get_text()
        new, anchor = text, self.anchor
        wanted = self.verses_in_panel()
        # Existing verses last to first (emptying one removes it, which would
        # shift the ones after it), then new verses in order.
        for i in reversed(range(min(len(wanted), len(self.loaded)))):
            if wanted[i] != self.loaded[i]:
                new, anchor = le.set_verse(new, anchor, i, wanted[i])
        for plain in wanted[len(self.loaded):]:
            if plain.strip():
                count = len(le.verses(new, anchor))
                new, anchor = le.set_verse(new, anchor, count, plain)
        if new != text:
            self.apply_cb(text, new, anchor)
            self.load(anchor)
