"""The MIDI menu, Play/Stop on the edit bar, step entry from a keyboard and
the playback cursor in the score."""
from __future__ import annotations

import re
from fractions import Fraction

import os

from PyQt6.QtCore import QObject, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QIcon, QKeySequence
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QSlider, QStyle, QStyleOptionSlider,
                             QWidget, QWidgetAction)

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


class MidiControls(QObject):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.midi = MidiService(self)
        self.midi.status.connect(win.status.setText)
        self.midi.chord.connect(self._on_chord)
        self.midi.playingChanged.connect(self._on_playing)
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
        self.act_entry = QAction("Enter notes from the MIDI keyboard", win, checkable=True)
        self.act_entry.setChecked(self.midi.entry)
        self.act_entry.setToolTip("Each note or chord played goes in after the cursor, at the\n"
                                  "entry duration (in the editor or the score)\n:Lily keys 60 64 67")
        self.act_entry.toggled.connect(self.midi.set_entry)
        self.act_thru = QAction("Play the keyboard through the output (MIDI thru)", win, checkable=True)
        self.act_thru.setChecked(self.midi.thru)
        self.act_thru.setToolTip("For a keyboard without its own sound")
        self.act_thru.toggled.connect(self.midi.set_thru)

        self.act_rewind = QAction(QIcon.fromTheme("media-skip-backward",
                                                  style.standardIcon(QStyle.StandardPixmap.SP_MediaSkipBackward)),
                                  "To the beginning", win)
        self.act_rewind.setToolTip("Back to the beginning (playing on from there if playing)\n:Lily rewind")
        self.act_rewind.triggered.connect(lambda: self.seek(Fraction(0)))
        # The position bar: how far through, click or drag to go there.
        self.slider = JumpSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setFixedWidth(180)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.slider.setToolTip("Where playback is: click or drag to go to another place\n:Lily seek <bar>")
        self.slider.sliderPressed.connect(lambda: setattr(self, "_dragging", True))
        self.slider.sliderMoved.connect(self._slider_moved)
        self.slider.sliderReleased.connect(self._slider_released)
        self.time_label = QLabel()
        self.time_label.setMinimumWidth(150)
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(4, 0, 6, 0)
        lay.setSpacing(6)
        lay.addWidget(self.slider)
        lay.addWidget(self.time_label)
        self.act_position = QWidgetAction(win)
        self.act_position.setDefaultWidget(box)
        win.backend.on_cursor.append(self._on_text_cursor)

        self.commands = {"play": self._cmd_play, "stop": lambda _a: self.stop(),
                         "rewind": lambda _a: self.seek(Fraction(0)), "seek": self._cmd_seek}
        for name, fn in self.commands.items():
            win.backend.register_command(name, fn)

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

    def _fill_inputs(self):
        self._fill(self.in_menu, self.midi.inputs(), self.midi.input_name(), self.midi.set_input, "None")

    def _fill_outputs(self):
        self._fill(self.out_menu, self.midi.outputs(), self.midi.output_name(), self.midi.set_output,
                   "None")

    def scorebar_actions(self):
        return [self.act_rewind, self.act_play, self.act_stop, self.act_position]

    # -- step entry ----------------------------------------------------------
    def _on_chord(self, keys):
        self.win.run_op("keys " + " ".join(str(k) for k in keys))

    # -- playback ------------------------------------------------------------
    def toggle(self):
        if self.midi.player.playing():
            self.stop()
        else:
            self.play()

    def play(self, from_cursor: bool = True):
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
        self.time_label.setText(f"{_clock(secs)} / {_clock(total)} · bar {self._bar_of(moment)}")

    def _moment_at_slider(self, v: int) -> Fraction | None:
        mf = self._midi_file()
        if mf is None:
            return None
        return mf.moment(mf.tick_at(v / 1000 * mf.length))

    def _slider_moved(self, v: int):
        m = self._moment_at_slider(v)
        if m is not None:
            mf = self._midi_file()
            self.time_label.setText(f"{_clock(v / 1000 * mf.length)} / {_clock(mf.length)}"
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
