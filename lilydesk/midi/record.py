"""Recording in real time (AndroLily's Recorder): a bar of metronome clicks
to count in, then a click on every beat while the notes played are taken
down, each with its onset and release in quarter notes from the first beat
after the count-in. lilyedit.record then rounds them to the grid and writes
them as notes, chords, rests and ties."""
from __future__ import annotations

import threading
import time

from PyQt6.QtCore import QObject, pyqtSignal


class Recorder(QObject):
    beat = pyqtSignal(int)          # -beats … -1 counting in, then 0, 1, 2…

    def __init__(self, send, bpm: float, beats_per_bar: int = 4, clock=time.monotonic, parent=None):
        super().__init__(parent)
        self.send = send                     # MIDI bytes to the playback output (the clicks)
        self.bpm = bpm
        self.beats_per_bar = max(1, beats_per_bar)
        self.beat_s = 60.0 / bpm
        self.clock = clock
        self.t0 = 0.0
        self.played: list[tuple[float, float, int]] = []
        self.held: dict[int, float] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def quarters(self, t: float) -> float:
        return (t - self.t0) / self.beat_s

    def start(self, clicks: bool = True) -> None:
        self.t0 = self.clock() + self.beats_per_bar * self.beat_s
        if clicks:
            self._thread = threading.Thread(target=self._click_loop, daemon=True, name="lilydesk-metronome")
            self._thread.start()

    def _click_loop(self) -> None:
        b = -self.beats_per_bar
        while not self._stop.is_set():
            wait = self.t0 + b * self.beat_s - self.clock()
            if wait > 0 and self._stop.wait(wait):
                return
            accent = b % self.beats_per_bar == 0
            note = 76 if accent else 77          # high and low woodblock (General MIDI drums)
            self.send(bytes([0x99, note, 110 if accent else 80]))
            self.beat.emit(b)
            if self._stop.wait(0.05):
                self.send(bytes([0x89, note, 0]))
                return
            self.send(bytes([0x89, note, 0]))
            b += 1

    # -- what is played (any thread) ------------------------------------------
    def note_on(self, key: int, t: float | None = None) -> None:
        with self._lock:
            self.held[key] = self.quarters(self.clock() if t is None else t)

    def note_off(self, key: int, t: float | None = None) -> None:
        with self._lock:
            on = self.held.pop(key, None)
            if on is not None:
                self.played.append((on, self.quarters(self.clock() if t is None else t), key))

    def feed(self, data: bytes, t: float | None = None) -> None:
        """A MIDI message from a keyboard."""
        if len(data) < 3:
            return
        kind = data[0] & 0xF0
        if kind == 0x90 and data[2] > 0:
            self.note_on(data[1], t)
        elif kind == 0x80 or (kind == 0x90 and data[2] == 0):
            self.note_off(data[1], t)

    def stop(self) -> list[tuple[float, float, int]]:
        """Stops; what was played (keys still down end now), from the first beat."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1.0)
        now = self.quarters(self.clock())
        with self._lock:
            for key, on in self.held.items():
                self.played.append((on, now, key))
            self.held.clear()
            # Played during the count-in, just before the first beat, still counts from it.
            out = [(max(on, 0.0), off, k) for on, off, k in self.played if off > -0.25]
        return sorted(out)
