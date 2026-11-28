"""Forms for the parts of a score that aren't notes: the score settings
(header, paper, staff size) and the lyrics of a melody as plain text.
Both write through lilyedit as one undo step, like every other edit."""
from __future__ import annotations

import os
import re
from typing import Callable

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                             QDockWidget, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
                             QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                             QSpinBox, QTabWidget, QVBoxLayout, QWidget)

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


# -- new scores -----------------------------------------------------------------------

def templates_dir() -> str:
    """Your own templates: ~/.local/share/lilydesk/templates (any .ly there)."""
    from PyQt6.QtCore import QStandardPaths
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    d = os.path.join(base, "lilydesk", "templates")
    os.makedirs(d, exist_ok=True)
    return d


def user_templates() -> list[tuple[str, str]]:
    """(name, path) of your templates, by name."""
    d = templates_dir()
    return sorted((os.path.splitext(f)[0], os.path.join(d, f))
                  for f in os.listdir(d) if f.endswith((".ly", ".ily")))


TONICS = ["c", "g", "d", "a", "e", "b", "fis", "cis", "f", "bes", "es", "as", "des", "ges",
          "ces", "gis", "dis", "ais"]


class NewScoreDialog(QDialog):
    """File ▸ New: a template (built in, or one of yours), the title and
    composer, and for the built-in ones the key, time, tempo and length;
    then where to save it (beside your other scores, so their \\include
    files are found)."""

    def __init__(self, start_dir: str, version: str | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New score")
        self.start_dir = start_dir
        self.version = version
        self.path = ""
        self.text = ""
        form = QFormLayout(self)
        self.template = QComboBox()
        for key, name in le.TEMPLATES.items():
            self.template.addItem(name, f"builtin:{key}")
        mine = user_templates()
        if mine:
            self.template.insertSeparator(self.template.count())
            for name, path in mine:
                self.template.addItem(f"{name} (yours)", f"user:{path}")
        form.addRow("Template", self.template)
        self.title = QLineEdit()
        form.addRow("Title", self.title)
        self.composer = QLineEdit()
        form.addRow("Composer", self.composer)
        key_row = QHBoxLayout()
        self.tonic = QComboBox()
        self.tonic.addItems(TONICS)
        self.mode = QComboBox()
        self.mode.addItems(["major", "minor"])
        key_row.addWidget(self.tonic)
        key_row.addWidget(self.mode)
        self.key_box = QWidget()
        self.key_box.setLayout(key_row)
        key_row.setContentsMargins(0, 0, 0, 0)
        form.addRow("Key", self.key_box)
        self.time = QComboBox()
        self.time.setEditable(True)
        self.time.addItems(["4/4", "3/4", "2/4", "6/8", "2/2", "6/4", "3/8", "9/8", "12/8"])
        form.addRow("Time", self.time)
        self.tempo = QSpinBox(minimum=0, maximum=300, value=0, specialValueText="none")
        form.addRow("Tempo (quarter = )", self.tempo)
        self.bars = QSpinBox(minimum=0, maximum=200, value=8, specialValueText="none")
        self.bars.setToolTip("Empty bars to click in and write into (no rests: invisible "
                             "spacers, \\emptyBars, that the music grows past)")
        form.addRow("Empty bars", self.bars)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        form.addRow(self.hint)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Create…")
        bb.accepted.connect(self._create)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        self.template.currentIndexChanged.connect(self._kind_changed)
        self._kind_changed()

    def _kind_changed(self):
        builtin = (self.template.currentData() or "builtin:").startswith("builtin:")
        for w in (self.key_box, self.time, self.tempo, self.bars):
            w.setEnabled(builtin)
        self.hint.setText("" if builtin else
                          "Your template is copied as it is, with this title and composer. "
                          "Save it beside the files it \\includes.")

    def _make_text(self) -> str:
        kind, what = (self.template.currentData() or "builtin:melody").split(":", 1)
        if kind == "builtin":
            text = le.new_score(what, self.title.text().strip(), self.composer.text().strip(),
                                self.tonic.currentText(), self.mode.currentText(),
                                self.time.currentText().strip() or "4/4",
                                self.tempo.value() or None, self.bars.value())
            if self.version:
                text = re.sub(r'\\version\s+"[^"]*"', f'\\\\version "{self.version}"', text, count=1)
            return text
        with open(what, encoding="utf-8") as f:
            text = f.read()
        values = {k: v for k, v in (("title", self.title.text().strip()),
                                    ("composer", self.composer.text().strip())) if v}
        return le.set_settings(text, values) if values else text

    def _create(self):
        try:
            text = self._make_text()
        except Exception as e:  # a bad time signature, an unreadable template
            QMessageBox.warning(self, "New score", f"Can't make it: {e}")
            return
        name = re.sub(r"[^\w\- ]+", "", self.title.text().strip()) or "untitled"
        path, _f = QFileDialog.getSaveFileName(self, "Save the new score as",
                                               os.path.join(self.start_dir, name + ".ly"),
                                               "LilyPond (*.ly)")
        if not path:
            return
        if not path.endswith((".ly", ".ily")):
            path += ".ly"
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        self.path, self.text = path, text
        self.accept()
