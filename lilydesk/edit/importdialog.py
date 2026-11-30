"""File ▸ Import MIDI… / Import MusicXML…: the options (as in AndroLily's
import dialog), the conversion on a thread, and the result saved as a .ly
file and opened."""
from __future__ import annotations

import os
import threading

from PyQt6.QtCore import QObject, QSettings, Qt, pyqtSignal
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                             QFormLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QProgressDialog,
                             QVBoxLayout)

from . import importer as im

_MAJOR = ["ces", "ges", "des", "as", "es", "bes", "f", "c", "g", "d", "a", "e", "b", "fis", "cis"]
_MINOR = ["as", "es", "bes", "f", "c", "g", "d", "a", "e", "b", "fis", "cis", "gis", "dis", "ais"]


def _name(n: str) -> str:
    if n.endswith("is"):
        return n[0].upper() + "♯"
    return n[0].upper() + ("♭" if len(n) > 1 and n.endswith("s") else "")


class MidiDialog(QDialog):
    """Rhythm grid, triplets, key, absolute pitches and the tracks to import."""

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Import MIDI: " + os.path.basename(path))
        self.settings = QSettings()
        lay = QVBoxLayout(self)
        form = QFormLayout()
        lay.addLayout(form)
        self.grid = QComboBox()
        for label, v in (("Sixteenth notes", "16"), ("Eighth notes", "8"), ("Thirty-second notes", "32"),
                         ("Quarter notes", "4"), ("As played (no rounding)", "")):
            self.grid.addItem(label, v)
        self.grid.setCurrentIndex(max(0, self.grid.findData(self.settings.value("import/grid", "16", type=str))))
        form.addRow("Round rhythms to", self.grid)
        self.triplets = QCheckBox("Allow eighth- and quarter-note triplets")
        self.triplets.setChecked(self.settings.value("import/triplets", False, type=bool))
        form.addRow("", self.triplets)
        self.key = QComboBox()
        self.key.addItem("From the file", None)
        for sharps in range(-7, 8):
            self.key.addItem(f"{_name(_MAJOR[sharps + 7])} major", (sharps, False))
        for sharps in range(-7, 8):
            self.key.addItem(f"{_name(_MINOR[sharps + 7])} minor", (sharps, True))
        form.addRow("Key", self.key)
        self.absolute = QCheckBox("Absolute pitches (not \\relative)")
        self.absolute.setChecked(self.settings.value("import/absolute", False, type=bool))
        form.addRow("", self.absolute)
        try:
            tracks = im.midi_tracks(path)
        except (OSError, im.ImportError_) as e:
            tracks = []
            lay.addWidget(QLabel(f"Can't read its tracks: {e}"))
        self.tracks = QListWidget()
        for t in tracks:
            what = ", ".join(x for x in (t.instrument, f"{t.notes} notes") if x)
            item = QListWidgetItem(f"{t.name} ({what})")
            item.setData(Qt.ItemDataRole.UserRole, t.index)
            item.setCheckState(Qt.CheckState.Unchecked if t.drums else Qt.CheckState.Checked)
            if t.drums:
                item.setToolTip("Drums: midi2ly writes them as pitched notes")
            self.tracks.addItem(item)
        if tracks:
            lay.addWidget(QLabel("Tracks (one staff each):"))
            lay.addWidget(self.tracks)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Import")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def options(self) -> im.MidiOptions:
        grid = self.grid.currentData() or None
        self.settings.setValue("import/grid", grid or "")
        self.settings.setValue("import/triplets", self.triplets.isChecked())
        self.settings.setValue("import/absolute", self.absolute.isChecked())
        tracks = None
        if self.tracks.count():
            tracks = [self.tracks.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.tracks.count())
                      if self.tracks.item(i).checkState() == Qt.CheckState.Checked]
        return im.MidiOptions(grid=grid, tuplets=["8*2/3", "4*2/3"] if self.triplets.isChecked() else [],
                              key=self.key.currentData(), absolute=self.absolute.isChecked(), tracks=tracks)


class MusicXmlDialog(QDialog):
    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Import MusicXML: " + os.path.basename(path))
        s = QSettings()
        lay = QVBoxLayout(self)
        self.absolute = QCheckBox("Absolute pitches (not \\relative)")
        self.absolute.setChecked(s.value("import/absolute", False, type=bool))
        self.layout_ = QCheckBox("Keep its page size, margins and line and page breaks")
        self.layout_.setToolTip("They were made for another program's page; LilyPond lays out well by itself")
        lay.addWidget(QLabel("Voices stay voices, and parts become staves."))
        lay.addWidget(self.absolute)
        lay.addWidget(self.layout_)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Import")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)


class _Job(QObject):
    done = pyqtSignal(object, str)        # (text or None, log or error)

    def run(self, fn):
        try:
            text, log = fn()
            self.done.emit(text, log)
        except Exception as e:             # the tools' failures, unreadable files
            self.done.emit(None, str(e) or type(e).__name__)


def import_file(win, kind: str) -> None:
    """kind: "midi" or "musicxml". Asks for the file and options, converts,
    asks where to save the .ly, and opens it."""
    s = QSettings()
    start = s.value("import/dir", "", type=str) or win._start_dir()
    filt = ("MIDI files (*.mid *.midi *.MID *.MIDI)" if kind == "midi"
            else "MusicXML (*.musicxml *.xml *.mxl *.MXL)") + ";;All files (*)"
    path, _f = QFileDialog.getOpenFileName(win, "Import MIDI" if kind == "midi" else "Import MusicXML", start, filt)
    if not path:
        return
    s.setValue("import/dir", os.path.dirname(path))
    lilypond = win.render.lilypond
    if kind == "midi":
        dlg = MidiDialog(path, win)
        if not dlg.exec():
            return
        opts = dlg.options()
        if opts.tracks == []:
            QMessageBox.information(win, "Import MIDI", "No tracks chosen.")
            return
        fn = lambda: im.import_midi(lilypond, path, opts)
    else:
        dlg = MusicXmlDialog(path, win)
        if not dlg.exec():
            return
        s.setValue("import/absolute", dlg.absolute.isChecked())
        absolute, keep = dlg.absolute.isChecked(), dlg.layout_.isChecked()
        fn = lambda: im.import_musicxml(lilypond, path, absolute, keep)

    progress = QProgressDialog(f"Converting {os.path.basename(path)}…", "", 0, 0, win)
    progress.setCancelButton(None)
    progress.setWindowTitle("Import")
    progress.setMinimumDuration(300)
    job = _Job(win)

    def done(text, log):
        progress.close()
        job.deleteLater()
        if text is None:
            QMessageBox.warning(win, "Import", f"Can't import {os.path.basename(path)}:\n\n{log}")
            return
        target = os.path.splitext(path)[0] + ".ly"
        target, _f = QFileDialog.getSaveFileName(win, "Save the imported score as", target,
                                                 "LilyPond (*.ly);;All files (*)")
        if not target:
            return
        with open(target, "w", encoding="utf-8") as f:
            f.write(text)
        win.backend.open_file(target)
        win.backend.focus()
        win.status.setText(f"Imported {os.path.basename(path)} as {os.path.basename(target)}")
    job.done.connect(done)
    progress.show()
    QApplication.processEvents()
    threading.Thread(target=job.run, args=(fn,), daemon=True, name="lilydesk-import").start()
