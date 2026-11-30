"""The MIDI menu, Play/Stop on the edit bar, step entry from a keyboard and
the playback cursor in the score."""
from __future__ import annotations

import re
from fractions import Fraction

import os
import sys
import threading

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QActionGroup, QIcon, QKeySequence
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QMessageBox, QProgressDialog, QSlider,
                             QSizePolicy, QSpinBox, QStyle, QStyleOptionSlider, QToolButton, QWidget,
                             QWidgetAction)

from .record import Recorder
from .service import BUILTIN, MidiService
from .smf import MidiFile

_DUR = re.compile(r"^(\d+|breve|longa|maxima)(\.*)(?:\*(\d+)(?:/(\d+))?)?")


def duration_length(s: str | None) -> Fraction | None:
    """LilyPond's duration string ("4.", "8*2/3", "breve") in whole notes."""
    if not s:
        return None
    m = _DUR.match(s.strip())
    if not m:
        return None
    base = {"breve": Fraction(2), "longa": Fraction(4), "maxima": Fraction(8)}.get(m.group(1))
    if base is None:
        base = Fraction(1, int(m.group(1)))
    total, add = base, base
    for _ in m.group(2):
        add /= 2
        total += add
    if m.group(3):
        total *= Fraction(int(m.group(3)), int(m.group(4) or 1))
    return total


class JumpSlider(QSlider):
    """A slider that goes where it is clicked (not a page at a time)."""

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            groove = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, opt,
                                                 QStyle.SubControl.SC_SliderGroove, self)
            handle = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, opt,
                                                 QStyle.SubControl.SC_SliderHandle, self)
            if not handle.contains(ev.position().toPoint()):
                x = int(ev.position().x()) - groove.x() - handle.width() // 2
                v = QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), x,
                                                   groove.width() - handle.width())
                self.setValue(v)
                self.sliderMoved.emit(v)
                self.sliderReleased.emit()
                ev.accept()
                return
        super().mousePressEvent(ev)


def _clock(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 60}:{s % 60:02d}"


def _keyboard_icon(palette) -> QIcon:
    """A few piano keys: the MIDI keyboard input button."""
    from PyQt6.QtCore import QRectF
    from PyQt6.QtGui import QPainter, QPen, QPixmap
    icon = QIcon()
    fg = palette.windowText().color()
    for size in (16, 22, 32, 48):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(size / 24, size / 24)
        p.setPen(QPen(fg, 1.3))
        p.setBrush(palette.base().color())
        p.drawRoundedRect(QRectF(2, 5, 20, 15), 1.5, 1.5)
        for x in (7, 12, 17):
            p.drawLine(QRectF(x, 5, 0, 15).topLeft(), QRectF(x, 5, 0, 15).bottomLeft())
        p.setBrush(fg)
        for x in (5.5, 10.5, 15.5):
            p.drawRect(QRectF(x, 5, 3, 8.5))
        p.end()
        icon.addPixmap(pm)
    return icon


def _quarter_equals(palette, height: int, dpr: float = 1.0):
    """"♩ =" drawn (fonts that lack ♩ borrow a colour emoji one)."""
    from PyQt6.QtCore import QPointF, QRectF
    from PyQt6.QtGui import QPainter, QPen, QPixmap
    h = max(14, height + 4)
    w = int(h * 1.05)
    pm = QPixmap(int(w * dpr), int(h * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    fg = palette.windowText().color()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(fg)
    head_y = h * 0.78
    p.save()
    p.translate(h * 0.24, head_y)
    p.rotate(-22)
    p.drawEllipse(QPointF(0, 0), h * 0.17, h * 0.12)
    p.restore()
    p.setPen(QPen(fg, max(1.0, h / 14)))
    stem_x = h * 0.24 + h * 0.155
    p.drawLine(QPointF(stem_x, head_y - h * 0.04), QPointF(stem_x, h * 0.12))
    p.drawText(QRectF(h * 0.5, 0, w - h * 0.5, h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "=")
    p.end()
    return pm


def _record_icon() -> QIcon:
    icon = QIcon.fromTheme("media-record")
    if not icon.isNull():
        return icon
    from PyQt6.QtGui import QColor, QPainter, QPixmap
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(200, 40, 40))
    p.drawEllipse(6, 6, 20, 20)
    p.end()
    return QIcon(pm)


SPLIT_KEY = 60        # two hands: middle C and up to the upper staff, below it to the lower


class _Fetch(QObject):
    """getfluid.install on a thread, telling the GUI how it goes."""
    progress = pyqtSignal(str, int, int)
    done = pyqtSignal(str)              # "" or what went wrong

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cancel = False

    def run(self):
        from . import getfluid
        try:
            getfluid.install(lambda w, d, t: self.progress.emit(w, d, t), lambda: self.cancel)
            self.done.emit("")
        except Exception as e:          # network, disk, checksum, cancelled
            self.done.emit(str(e) or type(e).__name__)


class MidiControls(QObject):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.midi = MidiService(self)
        self.midi.status.connect(win.status.setText)
        self.midi.chord.connect(self._on_chord)
        self.midi.playingChanged.connect(self._on_playing)
        self._offered = False            # the built-in synth's download, once a session
        self._fetch: _Fetch | None = None
        self._notes: list = []           # (start, end, grob) of the score playing
        self._file: MidiFile | None = None   # the score's MIDI, for the position bar
        self._file_key = None
        self.resume: Fraction | None = None  # where Play goes on from (paused or sought)
        self._dragging = False
        self._shown: list = []
        self.timer = QTimer(self, interval=40)
        self.timer.timeout.connect(self._tick)

        style = QApplication.style()
        self.act_play = QAction(QIcon.fromTheme("media-playback-start",
                                                style.standardIcon(QStyle.StandardPixmap.SP_MediaPlay)),
                                "Play", win)
        self.act_play.setToolTip("Play the score from the cursor (again: stop)\n"
                                 "Space in the score, Ctrl+Shift+Space anywhere\n:Lily play")
        self.act_play.setShortcut(QKeySequence("Ctrl+Shift+Space"))
        self.act_play.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        self.act_play.triggered.connect(self.toggle)
        self.act_from_start = QAction("Play from the start", win)
        self.act_from_start.triggered.connect(lambda: self.play(from_cursor=False))
        self.act_stop = QAction(QIcon.fromTheme("media-playback-stop",
                                                style.standardIcon(QStyle.StandardPixmap.SP_MediaStop)),
                                "Stop", win)
        self.act_stop.setToolTip("Stop playing\n:Lily stop")
        self.act_stop.triggered.connect(self.stop)
        self.act_stop.setEnabled(False)
        self.recorder: Recorder | None = None
        self.act_record = QAction(_record_icon(), "Record", win, checkable=True)
        self.act_record.setToolTip("Record in real time from a MIDI keyboard or the on-screen piano: a bar of\n"
                                   "clicks to count in, then play to the clicks; Stop writes it after the cursor,\n"
                                   "rhythms rounded, chords and rests found, notes tied across bar lines\n"
                                   "(tempo, rhythm grid and two hands in MIDI ▸ Recording)\n:Lily record")
        self.act_record.triggered.connect(lambda on: self.start_recording() if on else self.stop_recording())
        self.act_entry = QAction(_keyboard_icon(win.palette()), "MIDI keyboard input", win, checkable=True)
        self.act_entry.setChecked(self.midi.entry)
        self.act_entry.setToolTip("MIDI keyboard input (on/off): each note or chord played goes in after\n"
                                  "the cursor at the entry duration; in Select mode with the cursor on a\n"
                                  "note, it replaces that note and moves on to the next\n"
                                  ":Lily keys 60 64 67, :Lily repitch 60")
        self.act_entry.toggled.connect(self.midi.set_entry)
        self.act_thru = QAction(QIcon.fromTheme("audio-volume-high",
                                                style.standardIcon(QStyle.StandardPixmap.SP_MediaVolume)),
                                "Sound the keyboard through the output (MIDI thru)", win, checkable=True)
        self.act_thru.setChecked(self.midi.thru)
        self.act_thru.setToolTip("Sound the keyboard through the output (MIDI thru): notes played on the\n"
                                 "MIDI keyboard sound on MIDI ▸ Output (the built-in synth or a port),\n"
                                 "for a keyboard without its own sound\n:Lily thru [on|off]")
        self.act_thru.toggled.connect(lambda on: (on and self.offer_fluid(), self.midi.set_thru(on)))

        self.act_rewind = QAction(QIcon.fromTheme("media-skip-backward",
                                                  style.standardIcon(QStyle.StandardPixmap.SP_MediaSkipBackward)),
                                  "To the beginning", win)
        self.act_rewind.setToolTip("Back to the beginning (playing on from there if playing)\n:Lily rewind")
        self.act_rewind.triggered.connect(lambda: self.seek(Fraction(0)))
        # The position bar: how far through, click or drag to go there.
        self.slider = JumpSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setMinimumWidth(60)
        self.slider.setMaximumWidth(400)
        self.slider.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.slider.setToolTip("Where playback is: click or drag to go to another place\n:Lily seek <bar>")
        self.slider.sliderPressed.connect(lambda: setattr(self, "_dragging", True))
        self.slider.sliderMoved.connect(self._slider_moved)
        self.slider.sliderReleased.connect(self._slider_released)
        self.time_label = QLabel()
        self.time_label.setMinimumWidth(self.time_label.fontMetrics().horizontalAdvance("00:00 / 00:00 · bar 000"))
        box = QWidget()
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        lay = QHBoxLayout(box)
        lay.setContentsMargins(4, 0, 6, 0)
        lay.setSpacing(6)
        lay.addWidget(self.slider)
        lay.addWidget(self.time_label)
        # The playback tempo: the score's, faster or slower (the whole
        # performance scales, tempo changes and all).
        tempo_label = QLabel()
        tempo_label.setPixmap(_quarter_equals(win.palette(), tempo_label.fontMetrics().height(),
                                              tempo_label.devicePixelRatioF()))
        tempo_label.setToolTip("Playback tempo (quarter notes a minute)")
        self.tempo = QSpinBox()
        self.tempo.setRange(10, 400)
        self.tempo.setAccelerated(True)
        self.tempo.setKeyboardTracking(False)      # typed: applied on Enter or leaving the box
        self.tempo.setToolTip("Playback tempo, quarter notes a minute (the score itself is not changed)\n"
                              ":Lily tempo 80, :Lily tempo score")
        self.tempo.valueChanged.connect(self._tempo_changed)
        self.tempo_reset = QToolButton()
        self.tempo_reset.setText("\u21ba")
        self.tempo_reset.setToolTip("Back to the score's tempo")
        self.tempo_reset.setAutoRaise(True)
        self.tempo_reset.clicked.connect(lambda: self.set_speed(1.0))
        self.tempo_reset.setEnabled(False)
        lay.addSpacing(10)
        tempo_box = QHBoxLayout()
        tempo_box.setSpacing(2)               # "♩ =" right by its number
        tempo_box.addWidget(tempo_label)
        tempo_box.addWidget(self.tempo)
        tempo_box.addWidget(self.tempo_reset)
        lay.addLayout(tempo_box)
        self.act_position = QWidgetAction(win)
        self.act_position.setDefaultWidget(box)
        win.backend.on_cursor.append(self._on_text_cursor)

        self.commands = {"play": self._cmd_play, "stop": lambda _a: self.stop(),
                         "rewind": lambda _a: self.seek(Fraction(0)), "seek": self._cmd_seek,
                         "tempo": self._cmd_tempo, "soundfont": self._cmd_soundfont,
                         "record": self._cmd_record,
                         "thru": lambda a: self.act_thru.setChecked(a[0] == "on" if a and a[0] in ("on", "off")
                                                                    else not self.act_thru.isChecked()),
                         "midiinput": lambda a: self.act_entry.setChecked(
                             a[0] == "on" if a and a[0] in ("on", "off") else not self.act_entry.isChecked())}
        for name, fn in self.commands.items():
            win.backend.register_command(name, fn)

    # -- tempo -----------------------------------------------------------------
    def _score_bpm(self) -> float | None:
        mf = self._midi_file()
        if mf is None or not mf.tempos:
            return None
        return 60_000_000 / mf.tempos[0].us_per_quarter

    def set_speed(self, speed: float):
        self.midi.player.set_speed(speed)
        self._show_tempo()
        self._show_position(self.midi.player.position() or self.resume)

    def _show_tempo(self):
        bpm = self._score_bpm()
        self.tempo.setEnabled(bpm is not None)
        if bpm is None:
            return
        self.tempo.blockSignals(True)
        self.tempo.setValue(round(bpm * self.midi.player.speed))
        self.tempo.blockSignals(False)
        self.tempo_reset.setEnabled(abs(self.midi.player.speed - 1.0) > 1e-6)
        self.tempo_reset.setToolTip(f"Back to the score's tempo (\u2669 = {round(bpm)})")

    def _tempo_changed(self, value: int):
        bpm = self._score_bpm()
        if bpm:
            self.set_speed(1.0 if value == round(bpm) else value / bpm)

    def _cmd_tempo(self, args):
        """:Lily tempo 80 | score — the playback tempo (quarters a minute)."""
        if args and args[0] == "score":
            self.set_speed(1.0)
            return
        try:
            self.tempo.setValue(int(args[0]))
        except (IndexError, ValueError):
            self.win.status.setText("e.g. :Lily tempo 80 (quarter notes a minute), :Lily tempo score")

    def _cmd_seek(self, args):
        """:Lily seek <bar> — playback goes to the start of that bar."""
        try:
            bar = int(args[0])
        except (IndexError, ValueError):
            self.win.status.setText("e.g. :Lily seek 5 (a bar number)")
            return
        bars = self._bar_starts()
        self.seek(bars[max(0, min(bar - 1, len(bars) - 1))] if bars else Fraction(0))

    def _cmd_play(self, args):
        """:Lily play [start] — play from the cursor (or the start); while
        playing, stop."""
        if self.midi.player.playing():
            self.stop()
        else:
            self.play(from_cursor=not (args and args[0] == "start"))

    # -- menu --------------------------------------------------------------
    def build_menu(self, menubar):
        m = menubar.addMenu("MIDI")
        m.addAction(self.act_play)
        m.addAction(self.act_from_start)
        m.addAction(self.act_stop)
        m.addAction(self.act_rewind)
        m.addSeparator()
        self.in_menu = m.addMenu("Input (keyboard)")
        self.out_menu = m.addMenu("Output (sound)")
        self.in_menu.aboutToShow.connect(self._fill_inputs)
        self.out_menu.aboutToShow.connect(self._fill_outputs)
        m.addAction(self.act_entry)
        m.addAction(self.act_thru)
        m.addSeparator()
        m.addAction(self.act_record)
        self._build_record_menu(m.addMenu("Recording"))
        self.sf_menu = m.addMenu("Built-in synth")
        self.sf_menu.aboutToShow.connect(self._fill_soundfonts)
        self.sf_menu.setToolTipsVisible(True)
        if sys.platform == "win32":
            m.addSeparator()
            a = m.addAction("Get the built-in synth…")
            a.setToolTip("Download FluidSynth and the GeneralUser GS soundfont for the built-in synth")
            a.triggered.connect(lambda: self.get_fluid(ask=True))
        if not self.midi.available():
            for a in (self.in_menu.menuAction(), self.out_menu.menuAction()):
                a.setEnabled(False)
                a.setToolTip("No MIDI: the ALSA sequencer can't be opened")
        m.setToolTipsVisible(True)
        return m

    def _fill(self, menu, ports, current, choose, none_label):
        menu.clear()
        group = QActionGroup(menu)
        for pid, name in [("", none_label)] + list(ports):
            a = menu.addAction(name)
            a.setCheckable(True)
            key = "" if pid == "" else (BUILTIN if pid == BUILTIN else name)
            a.setChecked(current == key)
            a.triggered.connect(lambda _c=False, key=key: choose(key))
            group.addAction(a)
        if current and current != BUILTIN and current not in [n for _p, n in ports]:
            a = menu.addAction(f"{current} (not connected)")
            a.setCheckable(True)
            a.setChecked(True)
            a.setEnabled(False)

    # -- the soundfont -----------------------------------------------------------
    def _fill_soundfonts(self):
        m, midi = self.sf_menu, self.midi
        m.clear()
        info = m.addAction(midi.synth_status())
        info.setEnabled(False)
        m.addSeparator()
        chosen = midi.soundfont_choice()
        found = midi.default_soundfont()
        group = QActionGroup(m)
        a = m.addAction("Default soundfont" + (f" ({os.path.basename(found)})" if found else " (none found)"))
        a.setCheckable(True)
        a.setChecked(not chosen)
        a.setToolTip(found or "Install one: fluid-soundfont-gm")
        a.triggered.connect(lambda: self.choose_soundfont(""))
        group.addAction(a)
        if chosen:
            a = m.addAction(os.path.basename(chosen) + ("" if os.path.isfile(chosen) else " (missing)"))
            a.setCheckable(True)
            a.setChecked(True)
            a.setToolTip(chosen)
            group.addAction(a)
        m.addSeparator()
        m.addAction("Choose a soundfont…", lambda: self.choose_soundfont(None))

    def choose_soundfont(self, path: str | None):
        """path: a soundfont, "" for the default, None to ask for one."""
        from PyQt6.QtWidgets import QFileDialog
        if path is None:
            start = os.path.dirname(self.midi.soundfont_choice() or self.midi.default_soundfont() or "") \
                or os.path.expanduser("~")
            path, _f = QFileDialog.getOpenFileName(self.win, "Soundfont for the built-in synth", start,
                                                   "SoundFonts (*.sf2 *.sf3 *.SF2 *.SF3);;All files (*)")
            if not path:
                return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            err = self.midi.set_soundfont(path)
        finally:
            QApplication.restoreOverrideCursor()
        if err:
            QMessageBox.warning(self.win, "Soundfont", f"Not changed: {err}")
            return
        self.win.status.setText("Built-in synth: " + self.midi.synth_status())
        if self.midi.fluid.ready:
            self.midi.play_keys([60, 64, 67], 500)

    def _cmd_soundfont(self, args):
        """:Lily soundfont <file> | default — the built-in synth's soundfont."""
        if not args:
            self.win.status.setText("Built-in synth: " + self.midi.synth_status()
                                    + " (:Lily soundfont <file> | default)")
            return
        arg = " ".join(args)
        self.choose_soundfont("" if arg == "default" else os.path.expanduser(arg))

    def _fill_inputs(self):
        self._fill(self.in_menu, self.midi.inputs(), self.midi.input_name(), self.midi.set_input, "None")

    def _fill_outputs(self):
        self._fill(self.out_menu, self.midi.outputs(), self.midi.output_name(), self.midi.set_output,
                   "None")

    def scorebar_actions(self):
        return [self.act_rewind, self.act_play, self.act_stop, self.act_record, self.act_position, None,
                self.act_entry, self.act_thru]

    # -- recording -------------------------------------------------------------
    def _build_record_menu(self, m):
        from PyQt6.QtCore import QSettings
        s = QSettings()
        self.rec_bpm = s.value("record/bpm", 80, type=int)
        self.rec_grid = s.value("record/grid", "16", type=str)
        self.rec_hands = s.value("record/hands", True, type=bool)
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(24, 2, 8, 2)
        lay.addWidget(QLabel("Tempo  \u2669 ="))
        self.rec_tempo = QSpinBox(minimum=30, maximum=240, singleStep=5, value=self.rec_bpm)
        self.rec_tempo.setToolTip("The clicks' tempo while recording\n:Lily record tempo 90")
        self.rec_tempo.valueChanged.connect(lambda v: self._set_rec("bpm", v))
        lay.addWidget(self.rec_tempo)
        lay.addStretch(1)
        wa = QWidgetAction(m)
        wa.setDefaultWidget(box)
        m.addAction(wa)
        m.addSeparator()
        group = QActionGroup(m)
        self.rec_grid_actions = {}
        for g, label in (("16", "Rhythms to the nearest sixteenth"), ("8", "Rhythms to the nearest eighth")):
            a = m.addAction(label)
            a.setCheckable(True)
            a.setChecked(self.rec_grid == g)
            a.triggered.connect(lambda _c=False, g=g: self._set_rec("grid", g))
            group.addAction(a)
            self.rec_grid_actions[g] = a
        m.addSeparator()
        self.act_hands = m.addAction("Two hands: below middle C into the staff below")
        self.act_hands.setCheckable(True)
        self.act_hands.setChecked(self.rec_hands)
        self.act_hands.setToolTip("With a piano (or any staff with one below it): notes below middle C go into\n"
                                  "the lower staff's part, from the same moment\n:Lily record hands 1|2")
        self.act_hands.toggled.connect(lambda on: self._set_rec("hands", on))

    def _set_rec(self, what, value):
        from PyQt6.QtCore import QSettings
        setattr(self, "rec_" + what, value)
        QSettings().setValue("record/" + what, value)
        if what == "bpm" and self.rec_tempo.value() != value:
            self.rec_tempo.setValue(value)
        elif what == "grid" and value in self.rec_grid_actions:
            self.rec_grid_actions[value].setChecked(True)
        elif what == "hands" and self.act_hands.isChecked() != value:
            self.act_hands.setChecked(value)

    def _cmd_record(self, args):
        """:Lily record [start|stop] | tempo 90 | grid 8|16 | hands 1|2"""
        if args and args[0] == "tempo" and len(args) > 1 and args[1].isdigit():
            self._set_rec("bpm", max(30, min(240, int(args[1]))))
        elif args and args[0] == "grid" and len(args) > 1 and args[1] in ("8", "16"):
            self._set_rec("grid", args[1])
        elif args and args[0] == "hands" and len(args) > 1 and args[1] in ("1", "2"):
            self._set_rec("hands", args[1] == "2")
        elif not args or args[0] in ("start", "stop"):
            want = (self.recorder is None) if not args else args[0] == "start"
            if want and self.recorder is None:
                self.start_recording()
            elif not want and self.recorder is not None:
                self.stop_recording()
            return
        else:
            self.win.status.setText("e.g. :Lily record, :Lily record tempo 90, :Lily record grid 8, "
                                    ":Lily record hands 2")
            return
        self.win.status.setText(f"Recording: \u2669 = {self.rec_bpm}, rhythms to the nearest "
                                f"{'sixteenth' if self.rec_grid == '16' else 'eighth'}, "
                                f"{'two hands' if self.rec_hands else 'one staff'}")

    def recording(self) -> bool:
        return self.recorder is not None

    def start_recording(self):
        win = self.win
        if self.recorder is not None:
            return
        if self.midi.player.playing():
            self.stop()
        self.offer_fluid()
        clicks = self.midi._ensure_output()
        from ..edit import lilyedit as le
        text = win.backend.text()
        try:
            from ..document import DocumentMirror
            off = DocumentMirror(text).offset(*win.backend.cursor())
            bar = le.time_at(text, off)
        except Exception:
            bar = Fraction(1)
        beats = max(1, round(bar * 4))
        rec = Recorder(self.midi._send, self.rec_bpm, beats, parent=self)
        rec.beat.connect(self._on_rec_beat)
        self.recorder = rec
        self.midi.recorder = rec
        rec.start(clicks=clicks)
        self.act_record.setChecked(True)
        self.act_record.setText("Stop recording")
        win.status.setText("● Recording: count-in…" + ("" if clicks else " (no clicks: no MIDI output)"))

    def _on_rec_beat(self, b: int):
        if self.recorder is None:
            return
        n = self.recorder.beats_per_bar
        self.win.status.setText(f"● Recording: count-in {b + n + 1}…" if b < 0 else
                                f"● Recording: bar {b // n + 1}, beat {b % n + 1}   (Record again to stop)")

    def stop_recording(self):
        win = self.win
        rec = self.recorder
        if rec is None:
            return
        self.recorder = None
        self.midi.recorder = None
        played = rec.stop()
        self.act_record.setChecked(False)
        self.act_record.setText("Record")
        if not played:
            win.status.setText("Nothing was played.")
            return
        try:
            start, lower = self._record_places()
            n = win.ops.write_recording(played, start, self.rec_grid, lower, SPLIT_KEY)
        except Exception as e:
            win.status.setText(f"Can't write the recording: {e}")
            return
        win.status.setText(f"Recorded {n} notes" + (", in both hands." if lower is not None else "."))

    def _record_places(self):
        """(the moment the new music starts, the place in the staff below for
        the left hand or None)."""
        from ..document import DocumentMirror
        from ..edit import lilyedit as le
        from ..edit import staves as st
        from ..score.scoremap import ITEM_TYPES
        win = self.win
        text = win.backend.text()
        m = DocumentMirror(text)
        off = m.offset(*win.backend.cursor())
        pos, after = win.ops.record_place(text, off)
        link = win.links.get(win.buf)
        live = link._live(win.mirror) if link is not None and win.mirror is not None \
            and win.mirror.text == text else []

        def ends(g):
            d = duration_length(g.duration)
            return g.moment + d if g.moment is not None and d else None
        all_items = le._items(text)

        def span(it):
            return le._item_start(text, it), le._item_end(text, it)

        def item_holding(o):
            return next((it for it, _w, _e in all_items if span(it)[0] <= o < span(it)[1]), None)
        start = Fraction(0)
        if after:
            here = item_holding(pos)
            lo, hi = span(here) if here is not None else (pos, pos + 1)
            gs = [g for g, o, _n in live if lo <= o < hi and g.type in ITEM_TYPES and ends(g) is not None]
            if not gs:
                raise ValueError("engrave first (the score tells where the cursor's bar is)")
            start = ends(gs[0])
        if not self.rec_hands:
            return start, None
        name = st.part_at(text, off)
        parts = st.staff_parts(text)
        idx = next((i for i, ps in enumerate(parts) if name in ps), None)
        if name is None or idx is None or idx + 1 >= len(parts) or not parts[idx + 1]:
            return start, None                 # no staff below: one hand
        lower = parts[idx + 1][0]
        a, b = st.definitions(text)[lower]
        items = [it for it, _w, _e in all_items if a <= span(it)[0] < b]
        if not items:
            return start, (st.end_of(text, lower), False)
        if start == 0:
            return start, (span(items[0])[0], False)
        for g, o, _n in live:
            if a <= o < b and g.type in ITEM_TYPES and ends(g) == start:
                it = item_holding(o)
                if it is not None:
                    return start, (it.pos, True)
        raise ValueError(f"the staff below ({lower}) doesn't reach the cursor's place; "
                         "record with one hand (MIDI ▸ Recording)")

    # -- step entry ----------------------------------------------------------
    def _on_chord(self, keys):
        piano = getattr(self.win, "piano", None)
        if piano is not None:
            piano.show_keys(keys)
        self.win.enter_keys(keys)

    # -- playback ------------------------------------------------------------
    def toggle(self):
        if self.midi.player.playing():
            self.stop()
        else:
            self.play()

    # -- the built-in synth on Windows -----------------------------------------
    def offer_fluid(self) -> bool:
        """Before the first sound: if the built-in synth is chosen but not
        downloaded yet, offer to fetch it (once a session). True if a
        download has started (the sound waits for it)."""
        if self._offered or self._fetch is not None or not self.midi.fluid_missing():
            return self._fetch is not None
        self._offered = True
        return self.get_fluid(ask=True)

    def get_fluid(self, ask: bool = True) -> bool:
        from . import getfluid
        if self._fetch is not None:
            return True
        if ask:
            box = QMessageBox(QMessageBox.Icon.Question, "Built-in synth",
                              "lilydesk's built-in synth is FluidSynth with a General MIDI soundfont, "
                              "sounding at once (Windows' own GS synth lags).\n\n"
                              f"Download FluidSynth {getfluid.FLUID_VERSION} (LGPL-2.1) and the "
                              f"GeneralUser GS soundfont by S. Christian Collins ({getfluid.SIZES}), "
                              f"into {getfluid.data_dir()}?\n\n"
                              "Until then lilydesk plays through Windows' GS synth.",
                              QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self.win)
            if box.exec() != QMessageBox.StandardButton.Yes:
                return False
        self._fetch = f = _Fetch(self)
        dlg = QProgressDialog("Downloading FluidSynth…", "Cancel", 0, 0, self.win)
        dlg.setWindowTitle("Built-in synth")
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.canceled.connect(lambda: setattr(f, "cancel", True))

        def progress(what, done, total):
            dlg.setLabelText(f"Downloading {what}… {done / 1e6:.1f}" + (f" of {total / 1e6:.1f}" if total else "")
                             + " MB")
            dlg.setMaximum(max(total, 0))
            if total:
                dlg.setValue(min(done, total))

        def finished(err):
            dlg.close()
            self._fetch = None
            if err:
                if err != "cancelled":
                    QMessageBox.warning(self.win, "Built-in synth", f"The download didn't finish: {err}")
                return
            self.midi.fluid.stop()
            if self.midi.start_fluid():
                v = self.midi.fluid.version
                self.win.status.setText(f"Built-in synth: FluidSynth {v} with GeneralUser GS")
                self.midi.play_keys([60, 64, 67], 500)
        f.progress.connect(progress)
        f.done.connect(finished)
        dlg.show()
        threading.Thread(target=f.run, daemon=True, name="lilydesk-getfluid").start()
        return True

    def play(self, from_cursor: bool = True):
        if self.offer_fluid():
            return
        win = self.win
        res = win.results.get(win.buf)
        if not res or not res.midi:
            win.status.setText("Nothing to play yet: engrave first (the MIDI comes with it)")
            return
        start = Fraction(0)
        link = win.links.get(win.buf)
        smap = link.map if link else None
        if from_cursor and self.resume is not None:
            start = self.resume
        elif from_cursor and link is not None and win.mirror is not None:
            try:
                line, col = win.backend.cursor()
                on = [g for g in link.grobs_at(win.mirror, line, col) if g.moment is not None]
                if on:
                    start = min(g.moment for g in on)
            except Exception:
                pass
        self._notes = []
        if smap is not None:
            for g in smap.grobs:
                if g.type == "NoteHead" and g.moment is not None:
                    d = duration_length(g.duration)
                    if d:
                        self._notes.append((g.moment, g.moment + d, g))
        self._notes.sort(key=lambda t: t[0])
        self.resume = None
        if self.midi.play(res.midi[0], start):
            win.status.setText("Playing" + (f" from bar {self._bar_of(start)}" if start else ""))

    def stop(self):
        """Stop (pause): Play goes on from here, until the cursor moves."""
        pos = self.midi.player.position()
        if pos is not None:
            self.resume = pos
        self.midi.stop()
        if pos is not None:
            self._show_position(pos)

    def seek(self, moment: Fraction):
        """Go to a place: playing on from there, or (stopped) starting there."""
        if self.midi.player.playing():
            self.resume = moment
            self.play()
        else:
            self.resume = moment
            self._show_position(moment)
            self._show_notes_at(moment)
            self.win.status.setText(f"Play starts at bar {self._bar_of(moment)}")

    def _on_text_cursor(self, *_a):
        # A cursor moved by hand: Play starts there again.
        if not self.midi.player.playing() and self.resume is not None:
            self.resume = None
            self.win.score.show_playing([])
            self._show_position(None)

    # -- the position bar ------------------------------------------------------
    def _midi_file(self) -> MidiFile | None:
        res = self.win.results.get(self.win.buf)
        if not res or not res.midi:
            return None
        path = res.midi[0]
        try:
            key = (path, os.path.getmtime(path))
        except OSError:
            return None
        if key != self._file_key:
            try:
                self._file = MidiFile.read(path)
            except Exception:
                self._file = None
            self._file_key = key
        return self._file

    def _bar_starts(self) -> list[Fraction]:
        link = self.win.links.get(self.win.buf)
        smap = link.map if link else None
        if smap is None:
            return []
        return sorted({Fraction(0)} | {g.moment for g in smap.grobs
                                       if g.type == "BarLine" and g.moment is not None})

    def _bar_of(self, moment: Fraction) -> int:
        return max(1, sum(1 for b in self._bar_starts() if b <= moment))

    def _show_position(self, moment: Fraction | None):
        mf = self._midi_file()
        if mf is None:
            self.slider.setEnabled(False)
            self.time_label.setText("")
            return
        self.slider.setEnabled(True)
        total = mf.length or 1.0
        if moment is None:
            moment = Fraction(0)
        secs = mf.seconds(min(mf.tick_of(moment), mf.last_tick))
        if not self._dragging:
            self.slider.setValue(int(1000 * secs / total))
        sp = self.midi.player.speed            # times as they sound at this tempo
        self.time_label.setText(f"{_clock(secs / sp)} / {_clock(total / sp)} · bar {self._bar_of(moment)}")

    def _moment_at_slider(self, v: int) -> Fraction | None:
        mf = self._midi_file()
        if mf is None:
            return None
        return mf.moment(mf.tick_at(v / 1000 * mf.length))

    def _slider_moved(self, v: int):
        m = self._moment_at_slider(v)
        if m is not None:
            mf = self._midi_file()
            sp = self.midi.player.speed
            self.time_label.setText(f"{_clock(v / 1000 * mf.length / sp)} / {_clock(mf.length / sp)}"
                                    f" · bar {self._bar_of(m)}")

    def _slider_released(self):
        self._dragging = False
        m = self._moment_at_slider(self.slider.value())
        if m is not None:
            self.seek(m)

    def _show_notes_at(self, moment: Fraction):
        """Stopped at a place: its notes in the playing colour."""
        link = self.win.links.get(self.win.buf)
        smap = link.map if link else None
        if smap is None:
            return
        notes = [(g.moment, g.moment + d, g) for g in smap.grobs
                 if g.type == "NoteHead" and g.moment is not None
                 and (d := duration_length(g.duration))]
        on = [g for s, e, g in notes if s <= moment < e]
        self.win.score.show_playing(on, scroll=bool(on))

    def refresh(self):
        """After an engraving: the bar's length and place."""
        self._show_tempo()
        if not self.midi.player.playing():
            self._show_position(self.resume)

    def _on_playing(self, on: bool):
        self.act_stop.setEnabled(on)
        self.act_play.setText("Pause" if on else "Play")
        if on:
            self.timer.start()
        else:
            self.timer.stop()
            self._shown = []
            self.win.score.show_playing([])
            if self.resume is None:            # played to the end
                mf = self._midi_file()
                self._show_position(mf.moment(mf.last_tick) if mf else None)
            else:
                self._show_notes_at(self.resume)

    def _tick(self):
        pos = self.midi.player.position()
        if pos is None:
            return
        self._show_position(pos)
        on = [g for s, e, g in self._notes if s <= pos < e]
        if [id(g) for g in on] != [id(g) for g in self._shown]:
            scroll = bool(on) and not any(g in self._shown for g in on)
            self._shown = on
            self.win.score.show_playing(on, scroll=scroll)

    def close(self):
        self.midi.close()
