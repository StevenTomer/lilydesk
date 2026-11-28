"""The MIDI menu, Play/Stop on the edit bar, step entry from a keyboard and
the playback cursor in the score."""
from __future__ import annotations

import re
from fractions import Fraction

from PyQt6.QtCore import QObject, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QIcon, QKeySequence
from PyQt6.QtWidgets import QApplication, QStyle

from .service import BUILTIN, MidiService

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


class MidiControls(QObject):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.midi = MidiService(self)
        self.midi.status.connect(win.status.setText)
        self.midi.chord.connect(self._on_chord)
        self.midi.playingChanged.connect(self._on_playing)
        self._notes: list = []           # (start, end, grob) of the score playing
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

        for name, fn in (("play", self._cmd_play),
                         ("stop", lambda _a: self.stop())):
            win.backend.register_command(name, fn)
        self.commands = {"play": self._cmd_play, "stop": lambda _a: self.stop()}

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
        return [self.act_play, self.act_stop]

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
        if from_cursor and link is not None and win.mirror is not None:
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
        if self.midi.play(res.midi[0], start):
            win.status.setText("Playing" + (f" from bar position {float(start):g}" if start else ""))

    def stop(self):
        self.midi.stop()

    def _on_playing(self, on: bool):
        self.act_stop.setEnabled(on)
        self.act_play.setText("Pause" if on else "Play")
        if on:
            self.timer.start()
        else:
            self.timer.stop()
            self._shown = []
            self.win.score.show_playing([])

    def _tick(self):
        pos = self.midi.player.position()
        if pos is None:
            return
        on = [g for s, e, g in self._notes if s <= pos < e]
        if [id(g) for g in on] != [id(g) for g in self._shown]:
            scroll = bool(on) and not any(g in self._shown for g in on)
            self._shown = on
            self.win.score.show_playing(on, scroll=scroll)

    def close(self):
        self.midi.close()
