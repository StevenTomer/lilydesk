"""The Patterns pad: the file's rhythm patterns (\\music_pattern), each shown
as its rhythm engraved by LilyPond, in the score's time signature (so the
beams are the ones it will print). Click one to put the selected notes in
that rhythm; "New pattern" makes one from the rhythm of selected notes.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile

from PyQt6.QtCore import QObject, QProcess, QSize, QStandardPaths, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QImage, QPalette, QPixmap
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QDockWidget,
                             QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListView,
                             QListWidget, QListWidgetItem, QMenu, QToolButton, QVBoxLayout, QWidget)

from .patterns import Pattern

_LY = r"""\version "2.24.0"
#(ly:set-option 'crop #t)
\paper { indent = 0 tagline = ##f }
\layout {
  \context { \RhythmicStaff
    \remove Time_signature_engraver \remove Clef_engraver \remove Bar_engraver
    \override StaffSymbol.line-count = #0 }
}
"""


def _cache_dir() -> str:
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation) \
        or tempfile.gettempdir()
    d = os.path.join(base, "patterns")
    os.makedirs(d, exist_ok=True)
    return d


def _key(p: Pattern, time: str) -> str:
    return hashlib.sha1(f"{time}|{p.music}".encode()).hexdigest()[:16]


class PatternImages(QObject):
    """Engraves patterns' rhythms to cropped PNGs (one LilyPond run for all
    that aren't cached yet). `ready` fires when new ones are there."""
    ready = pyqtSignal()

    def __init__(self, lilypond: str, parent=None):
        super().__init__(parent)
        self.lilypond = lilypond
        self._proc: QProcess | None = None
        self._queued: tuple[list[Pattern], str] | None = None

    def path(self, p: Pattern, time: str) -> str | None:
        f = os.path.join(_cache_dir(), _key(p, time) + ".png")
        return f if os.path.exists(f) else None

    def request(self, patterns: list[Pattern], time: str) -> None:
        missing = [p for p in patterns if not self.path(p, time)]
        if not missing:
            return
        if self._proc is not None:
            self._queued = (patterns, time)
            return
        d = tempfile.mkdtemp(prefix="lilydesk-pat-")
        books = []
        for p in missing:
            books.append(f'\\book {{ \\bookOutputName "{_key(p, time)}" '
                         f'\\score {{ \\new RhythmicStaff {{ \\time {time} {p.music} }} }} }}')
        src = os.path.join(d, "patterns.ly")
        with open(src, "w", encoding="utf-8") as f:
            f.write(_LY + "\n".join(books) + "\n")
        self._dir = d
        self._time = time
        self._missing = missing
        self._proc = QProcess(self)
        self._proc.setWorkingDirectory(d)
        self._proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._proc.finished.connect(self._done)
        self._proc.start(self.lilypond, ["-s", "-dcrop", "-fpng", "-dresolution=200", src])

    def _done(self, *_):
        self._proc = None
        made = False
        for p in self._missing:
            k = _key(p, self._time)
            out = os.path.join(self._dir, k + ".cropped.png")
            if os.path.exists(out):
                shutil.move(out, os.path.join(_cache_dir(), k + ".png"))
                made = True
        for name in os.listdir(self._dir):
            try:
                os.unlink(os.path.join(self._dir, name))
            except OSError:
                pass
        try:
            os.rmdir(self._dir)
        except OSError:
            pass
        if made:
            self.ready.emit()
        if self._queued:
            q, self._queued = self._queued, None
            self.request(*q)


def ink_icon(png: str, height: int, color: QColor) -> QIcon:
    """A black-on-white engraving as an icon in `color` on transparency."""
    img = QImage(png).convertToFormat(QImage.Format.Format_ARGB32)
    out = QImage(img.size(), QImage.Format.Format_ARGB32)
    r, g, b = color.red(), color.green(), color.blue()
    for y in range(img.height()):
        for x in range(img.width()):
            gray = QColor(img.pixel(x, y)).lightness()
            out.setPixelColor(x, y, QColor(r, g, b, 255 - gray))
    pm = QPixmap.fromImage(out)
    if pm.height() > height:
        pm = pm.scaledToHeight(height, Qt.TransformationMode.SmoothTransformation)
    return QIcon(pm)


class PatternPad(QDockWidget):
    """A keypad page of the file's patterns, as their rhythms."""
    command = pyqtSignal(str)      # a :Lily command line
    newRequested = pyqtSignal()
    editRequested = pyqtSignal(str)
    removeRequested = pyqtSignal(str)

    HEIGHT = 40

    def __init__(self, lilypond: str, parent=None):
        super().__init__("Patterns", parent)
        self.setObjectName("keypad-patterns")
        self.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable
                         | QDockWidget.DockWidgetFeature.DockWidgetFloatable
                         | QDockWidget.DockWidgetFeature.DockWidgetClosable)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.images = PatternImages(lilypond, self)
        self.images.ready.connect(self._fill)
        self.patterns: list[Pattern] = []
        self.time = "4/4"
        self.has_function = True

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(2, 2, 2, 2)
        row = QHBoxLayout()
        new = QToolButton()
        new.setText("+ New pattern")
        new.setToolTip("A new pattern: the rhythm of the selected notes (which then use it)\n"
                       ":Lily newpattern")
        new.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        new.clicked.connect(self.newRequested.emit)
        row.addWidget(new)
        row.addStretch(1)
        lay.addLayout(row)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: palette(mid);")
        lay.addWidget(self.note)
        self.list = QListWidget()
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setFlow(QListView.Flow.LeftToRight)
        self.list.setWrapping(True)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setSpacing(4)
        self.list.setIconSize(QSize(220, self.HEIGHT))
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.itemClicked.connect(self._clicked)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.list, 1)
        self.setWidget(w)

    def set_patterns(self, patterns: list[Pattern], time: str, has_function: bool) -> None:
        if (patterns, time, has_function) == (self.patterns, self.time, self.has_function):
            return
        self.patterns, self.time, self.has_function = patterns, time, has_function
        self.images.request(patterns, time)
        self._fill()

    def _fill(self) -> None:
        self.list.clear()
        color = QApplication.palette().color(QPalette.ColorRole.Text)
        widest = 0
        for p in self.patterns:
            png = self.images.path(p, self.time)
            item = QListWidgetItem()
            if png:
                icon = ink_icon(png, self.HEIGHT, color)
                item.setIcon(icon)
                sz = icon.availableSizes()[0] if icon.availableSizes() else QSize(80, self.HEIGHT)
                widest = max(widest, sz.width())
                item.setSizeHint(QSize(sz.width() + 12, self.HEIGHT + 10))
            else:
                item.setText(p.music)      # until LilyPond has drawn it
            where = f" (from {os.path.basename(p.source)})" if p.source else ""
            item.setToolTip(f"\\{p.name} = \\music_pattern {p.music}{where}\n"
                            f"Click: the selected notes in this rhythm (\\{p.name} {{ pitches }}),\n"
                            f"or, with nothing selected, \\{p.name} {{  }} after the cursor\n"
                            f"Right-click: edit or remove it\n"
                            f":Lily pattern {p.name}")
            item.setData(Qt.ItemDataRole.UserRole, p.name)
            self.list.addItem(item)
        if widest:
            self.list.setIconSize(QSize(widest, self.HEIGHT))
        if not self.has_function:
            self.note.setText("This file has no \\music_pattern (it comes from changepitch.ly). "
                              "A new pattern includes it (copying lilydesk's next to the score if there is none).")
        elif not self.patterns:
            self.note.setText("No patterns yet: select notes with a rhythm you use often, "
                              "then + New pattern.")
        else:
            self.note.setText("")
        self.note.setVisible(bool(self.note.text()))

    def _menu(self, pos) -> None:
        item = self.list.itemAt(pos)
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        p = next((p for p in self.patterns if p.name == name), None)
        if p is None:
            return
        menu = QMenu(self)
        use = menu.addAction(f"Use \\{name}")
        edit = menu.addAction("Edit…")
        rm = menu.addAction("Remove…")
        if p.source:
            for a in (edit, rm):
                a.setEnabled(False)
            menu.addSeparator()
            menu.addAction(f"(defined in {os.path.basename(p.source)})").setEnabled(False)
        a = menu.exec(self.list.viewport().mapToGlobal(pos))
        if a is use:
            self.command.emit(f"pattern {name}")
        elif a is edit:
            self.editRequested.emit(name)
        elif a is rm:
            self.removeRequested.emit(name)

    def _clicked(self, item) -> None:
        name = item.data(Qt.ItemDataRole.UserRole)
        if name:
            self.command.emit(f"pattern {name}")


class NewPatternDialog(QDialog):
    """Name a new pattern; its rhythm (from the selection) can be changed."""

    def __init__(self, name: str, rhythm: str, has_selection: bool, parent=None,
                 edit: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Edit pattern" if edit else "New pattern")
        form = QFormLayout(self)
        self.name = QLineEdit(name)
        form.addRow("Name", self.name)
        self.rhythm = QLineEdit(rhythm)
        self.rhythm.setToolTip("LilyPond durations; the pitches don't matter (c8. c16 c8 c4.)")
        form.addRow("Rhythm", self.rhythm)
        self.use = QCheckBox("Use it for the selected notes")
        self.use.setChecked(has_selection)
        self.use.setEnabled(has_selection)
        if not edit:
            form.addRow("", self.use)
        else:
            self.use.hide()
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def values(self) -> tuple[str, str]:
        """(name, "{ rhythm }"), or blanks if not valid."""
        name = self.name.text().strip()
        rhythm = self.rhythm.text().strip()
        if not name.isalpha() or not rhythm:
            return "", ""
        return name, rhythm if rhythm.startswith("{") else "{ " + rhythm + " }"

    def command(self) -> str | None:
        """newpattern NAME { RHYTHM } [apply]"""
        name = self.name.text().strip()
        rhythm = self.rhythm.text().strip()
        if not name.isalpha() or not rhythm:
            return None
        if not rhythm.startswith("{"):
            rhythm = "{ " + rhythm + " }"
        return f"newpattern {name} {rhythm}" + (" apply" if self.use.isChecked() else "")
