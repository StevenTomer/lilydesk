"""MIDI for lilydesk: a keyboard's notes in (step entry: each chord played
becomes notes at the cursor) and the score's MIDI out (playback, with the
place it has reached), to a MIDI port or the built-in synth: FluidSynth,
on Linux as its own program with a sequencer port, on Windows inside
lilydesk (fluid.py), else Windows' own GS synth.
"""
from __future__ import annotations

import glob
import os
import shutil
import sys
import threading
import time
from fractions import Fraction

from PyQt6.QtCore import QObject, QProcess, QSettings, QTimer, pyqtSignal

from .fluid import FluidSynth, data_dir, find_library
from .smf import ChordCollector, MidiFile

BUILTIN = "builtin"          # the output id of the built-in synth


def _backend():
    if sys.platform == "win32":
        from . import winmm
        return winmm.WinMidi() if winmm.available() else None
    from . import alsa
    try:
        return alsa.AlsaMidi() if alsa.available() else None
    except OSError:
        return None


def find_soundfont(setting: str = "") -> str | None:
    if setting and os.path.isfile(setting):
        return setting
    for pat in ("/usr/share/soundfonts/FluidR3_GM.sf2", "/usr/share/soundfonts/default.sf2",
                "/usr/share/sounds/sf2/FluidR3_GM.sf2", "/usr/share/sounds/sf2/default-GM.sf2",
                "/usr/share/sounds/sf2/*.sf2", "/usr/share/soundfonts/*.sf2",
                os.path.expanduser("~/.local/share/soundfonts/*.sf2"),
                os.path.join(data_dir(), "soundfonts", "*.sf[23]"),
                r"C:\soundfonts\*.sf[23]", r"C:\SoundFonts\*.sf[23]"):
        for f in sorted(glob.glob(pat)):
            if os.path.isfile(f):
                return f
    return None


class Synth(QObject):
    """FluidSynth as a sequencer client ("FLUID Synth (lilydesk)") while
    lilydesk runs: it lives as long as its standard input is open."""
    ready = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc: QProcess | None = None
        self.log = ""

    @staticmethod
    def exe() -> str | None:
        return shutil.which("fluidsynth")

    def start(self, soundfont: str | None, audio: str = "") -> bool:
        if self.running():
            return True
        exe = self.exe()
        if not exe:
            self.failed.emit("FluidSynth isn't installed (dnf/apt install fluidsynth)")
            return False
        if not soundfont:
            self.failed.emit("no General MIDI soundfont found (install fluid-soundfont-gm)")
            return False
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.proc.readyRead.connect(lambda: self._read())
        args = ["-m", "alsa_seq", "-o", "midi.alsa_seq.id=lilydesk", "-g", "0.7",
                "-o", "synth.cpu-cores=2"]
        if audio:
            args += ["-a", audio]
        self.proc.start(exe, args + [soundfont])
        return self.proc.waitForStarted(3000)

    def _read(self):
        if self.proc is not None:
            self.log = (self.log + bytes(self.proc.readAll()).decode(errors="replace"))[-4000:]

    def running(self) -> bool:
        return self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning

    def stop(self) -> None:
        if self.proc is not None:
            self.proc.closeWriteChannel()        # its shell reads EOF and quits
            if not self.proc.waitForFinished(1500):
                self.proc.kill()
                self.proc.waitForFinished(500)
            self.proc = None


class Player(QObject):
    """Plays a MidiFile on a thread through send(bytes); position() is the
    moment reached (for the score's playback cursor)."""
    finished = pyqtSignal()

    def __init__(self, send, parent=None):
        super().__init__(parent)
        self.send = send
        self.midi: MidiFile | None = None
        self.speed = 1.0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        # (clock time, score seconds reached then, speed): replaced whole, so
        # the player thread always reads a consistent one.
        self._anchor = (0.0, 0.0, 1.0)
        self._done = False

    def playing(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def play(self, midi: MidiFile, start: Fraction = Fraction(0)) -> None:
        self.stop()
        self.midi = midi
        tick = min(midi.tick_of(start), midi.last_tick)
        self._stop.clear()
        self._done = False
        self._thread = threading.Thread(target=self._run, args=(midi, tick), daemon=True,
                                        name="lilydesk-player")
        self._anchor = (time.monotonic(), midi.seconds(tick), self.speed)
        self._thread.start()

    def set_speed(self, speed: float) -> None:
        """Faster (>1) or slower, from now on, also while playing."""
        speed = max(0.05, float(speed))
        now = time.monotonic()
        t0, s0, old = self._anchor
        if self.playing():
            self._anchor = (now, s0 + (now - t0) * old, speed)
        self.speed = speed

    def _run(self, midi: MidiFile, tick: int) -> None:
        # The instruments, controllers and tempo of the music before the start.
        i0 = midi.index_at(tick)
        for ev in midi.events[:i0]:
            if ev.status & 0xF0 in (0xB0, 0xC0, 0xE0):
                self.send(ev.data)
        for ev in midi.events[i0:]:
            ev_s = midi.seconds(ev.tick)
            while True:
                t0, s0, speed = self._anchor        # the tempo may change meanwhile
                wait = t0 + (ev_s - s0) / speed - time.monotonic()
                if self._stop.wait(min(wait, 0.05)) if wait > 0 else self._stop.is_set():
                    self._silence()
                    return
                if wait <= 0:
                    break
            self.send(ev.data)
        self._silence()
        self._done = True
        self.finished.emit()

    def _silence(self) -> None:
        for ch in range(16):
            self.send(bytes([0xB0 | ch, 64, 0]))     # sustain off
            self.send(bytes([0xB0 | ch, 123, 0]))    # all notes off

    def stop(self) -> None:
        if self._thread is not None:
            self._stop.set()
            self._thread.join(1.0)
            self._thread = None

    def position(self) -> Fraction | None:
        """The moment playing now."""
        if not self.playing() or self.midi is None:
            return None
        t0, s0, speed = self._anchor
        s = s0 + (time.monotonic() - t0) * speed
        return self.midi.moment(self.midi.tick_at(s))


class MidiService(QObject):
    """The ports chosen (kept in QSettings by name, so a keyboard plugged in
    later is found again), the synth, the player, and step entry."""
    chord = pyqtSignal(list)          # MIDI keys played together: notes to enter
    status = pyqtSignal(str)
    portsChanged = pyqtSignal()
    playingChanged = pyqtSignal(bool)
    _incoming = pyqtSignal(bytes)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = QSettings()
        self.backend = _backend()
        self.synth = Synth(self)
        self.fluid = FluidSynth()          # Windows' built-in synth, in this process
        self._fluid_said = ""
        self.player = Player(self._send, self)
        self.player.finished.connect(lambda: self.playingChanged.emit(False))
        self.collector = ChordCollector(lambda keys: self.chord.emit(keys))
        self._incoming.connect(self._on_message)
        self.input_id: str | None = None
        self.output_id: str | None = None
        self.thru = self.settings.value("midi/thru", False, type=bool)
        self.entry = self.settings.value("midi/entry", True, type=bool)
        self._want_in = self.settings.value("midi/input", "", type=str)     # a port's name
        self._want_out = self.settings.value("midi/output", BUILTIN, type=str)
        self._known: tuple = ()
        self.timer = QTimer(self, interval=2000)
        self.timer.timeout.connect(self._poll)
        if self.backend is not None:
            self.timer.start()
            QTimer.singleShot(0, self._poll)

    # -- ports ---------------------------------------------------------------
    def available(self) -> bool:
        return self.backend is not None

    def inputs(self) -> list[tuple[str, str]]:
        return self.backend.inputs() if self.backend else []

    def outputs(self) -> list[tuple[str, str]]:
        """(id, name), the built-in synth first."""
        outs = [(i, n) for i, n in (self.backend.outputs() if self.backend else [])
                if "FLUID Synth (lilydesk)" not in n]
        return [(BUILTIN, "Built-in synth (FluidSynth)")] + outs

    def input_name(self) -> str:
        return self._want_in

    def output_name(self) -> str:
        return self._want_out

    def _poll(self):
        """Reconnect what was chosen when it (re)appears."""
        try:
            ins, outs = self.inputs(), self.outputs()
        except Exception:
            return
        known = (tuple(ins), tuple(outs))
        if known != self._known:
            self._known = known
            self.portsChanged.emit()
        if self._want_in:
            pid = next((i for i, n in ins if n == self._want_in), None)
            if pid != self.input_id:
                self._connect_in(pid)
        if self._want_out and self._want_out != BUILTIN:
            pid = next((i for i, n in outs if n == self._want_out), None)
            if pid != self.output_id:
                self._connect_out(pid)

    def set_input(self, name: str) -> None:
        self._want_in = name
        self.settings.setValue("midi/input", name)
        if not name:
            self._connect_in(None)
        else:
            self._poll()
            if self.input_id is None:
                self.status.emit(f"MIDI input: {name} isn't connected now (it will be when it is)")

    def set_output(self, name: str) -> None:
        self._want_out = name
        self.settings.setValue("midi/output", name)
        if name != BUILTIN and self.fluid.ready:
            self.fluid.stop()
        if name == BUILTIN:
            self._connect_out(None)
            self.output_id = None
        elif not name:
            self._connect_out(None)
        else:
            self._poll()

    def _connect_in(self, pid):
        try:
            self.backend.connect_input(pid, self._on_bytes)
            self.input_id = pid
            self.collector.reset()
            if pid:
                self.status.emit(f"MIDI input: {self._want_in}")
        except OSError as e:
            self.input_id = None
            self.status.emit(f"MIDI input: {e}")

    def _connect_out(self, pid):
        try:
            self.backend.connect_output(pid)
            self.output_id = pid
        except OSError as e:
            self.output_id = None
            self.status.emit(f"MIDI output: {e}")

    def _ensure_output(self) -> bool:
        """Something to play to: the chosen port, or the built-in synth
        (started the first time it is needed)."""
        if self.backend is None:
            self.status.emit("No MIDI on this system (the ALSA sequencer can't be opened)")
            return False
        if self._want_out == BUILTIN and sys.platform != "win32":
            if not self.synth.running():
                sf = find_soundfont(self.settings.value("midi/soundfont", "", type=str))
                if not self.synth.start(sf, self.settings.value("midi/audio", "", type=str)):
                    return False
                self.status.emit("Starting the built-in synth…")
            # Its port appears a moment after it starts.
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                pid = next((i for i, n in self.backend.outputs() if "FLUID Synth (lilydesk)" in n), None)
                if pid:
                    if pid != self.output_id:
                        self._connect_out(pid)
                    return True
                if not self.synth.running():
                    break
                time.sleep(0.1)
            self.status.emit("The built-in synth didn't start: " + self.synth.log.strip()[-200:])
            return False
        if sys.platform == "win32" and self._want_out == BUILTIN:
            if self.fluid.ready or self.start_fluid():
                return True
        if sys.platform == "win32" and self._want_out in ("", BUILTIN):
            gs = next((i for i, n in self.backend.outputs() if "GS Wavetable" in n), None)
            outs = self.backend.outputs()
            pid = gs or (outs[0][0] if outs else None)
            if pid and pid != self.output_id:
                self._connect_out(pid)
            return pid is not None and self.output_id == pid
        if self.output_id is None:
            self.status.emit(f"MIDI output: {self._want_out or 'none chosen'} isn't connected")
            return False
        return True

    def fluid_missing(self) -> bool:
        """Windows: the built-in synth is chosen but FluidSynth or its
        soundfont isn't there (to offer to fetch them)."""
        s = self.settings
        return (sys.platform == "win32" and self._want_out == BUILTIN and not self.fluid.ready
                and not (find_library(s.value("midi/fluidsynth", "", type=str))
                         and find_soundfont(s.value("midi/soundfont", "", type=str))))

    def start_fluid(self) -> bool:
        """FluidSynth in this process (Windows), as the output."""
        s = self.settings
        lib = find_library(s.value("midi/fluidsynth", "", type=str))
        sf = find_soundfont(s.value("midi/soundfont", "", type=str))
        if not self.fluid.start(lib, sf, s.value("midi/audio", "", type=str)):
            if self.fluid.error == self._fluid_said:
                return False
            self._fluid_said = self.fluid.error
            self.status.emit(f"Built-in synth: {self.fluid.error}; playing through Windows' GS synth "
                             "(MIDI ▸ Get the built-in synth…)")
            return False
        if self.output_id not in (None, BUILTIN):
            self._connect_out(None)
        self.output_id = BUILTIN
        return True

    def _send(self, data: bytes) -> None:
        if self.output_id == BUILTIN and self.fluid.ready:
            self.fluid.send(data)
        elif self.backend is not None:
            self.backend.send(data)

    # -- input ---------------------------------------------------------------
    def _on_bytes(self, data: bytes) -> None:     # on the MIDI thread
        self._incoming.emit(bytes(data))

    def _on_message(self, data: bytes) -> None:
        if self.thru and self.output_id:
            self._send(data)
        if not data:
            return
        kind = data[0] & 0xF0
        if kind == 0x90 and len(data) > 2 and data[2] > 0:
            if self.entry:
                self.collector.note_on(data[1])
        elif kind == 0x80 or (kind == 0x90 and len(data) > 2 and data[2] == 0):
            self.collector.note_off(data[1])

    def set_thru(self, on: bool) -> None:
        self.thru = on
        self.settings.setValue("midi/thru", on)
        if on:
            self._ensure_output()

    def set_entry(self, on: bool) -> None:
        self.entry = on
        self.settings.setValue("midi/entry", on)
        self.collector.reset()

    # -- playback ------------------------------------------------------------
    def play(self, path: str, start: Fraction = Fraction(0)) -> bool:
        try:
            midi = MidiFile.read(path)
        except (OSError, ValueError) as e:
            self.status.emit(f"Can't play: {e}")
            return False
        if not self._ensure_output():
            return False
        if start >= midi.moment(midi.last_tick):
            start = Fraction(0)
        self.player.play(midi, start)
        self.playingChanged.emit(True)
        return True

    def stop(self) -> None:
        was = self.player.playing()
        self.player.stop()
        if was:
            self.playingChanged.emit(False)

    def play_keys(self, keys: list[int], ms: int = 350, ensure: bool = False) -> None:
        """Sound notes briefly (a note just entered), if there's an output
        (ensure: start the chosen one, e.g. the built-in synth, if needed)."""
        if self.player.playing():
            return
        if ensure and not self.output_id:
            self._ensure_output()
        if not self.output_id:
            return
        for k in keys:
            self._send(bytes([0x90, k, 80]))
        QTimer.singleShot(ms, lambda: [self._send(bytes([0x80, k, 0])) for k in keys])

    def close(self) -> None:
        self.player.stop()
        self.timer.stop()
        if self.backend is not None:
            self.backend.close()
        self.synth.stop()
        self.fluid.stop()
