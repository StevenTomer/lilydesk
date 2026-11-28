"""A Standard MIDI File (format 0 or 1, as LilyPond writes) read into one
time-ordered list of channel messages, with the tempo map to turn ticks
into time. (A port of AndroLily's MidiFile.kt.)
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction


class FormatError(Exception):
    pass


@dataclass(frozen=True)
class Event:
    tick: int
    data: bytes          # status + data bytes, ready to send

    @property
    def status(self) -> int:
        return self.data[0]

    @property
    def is_note_on(self) -> bool:
        return self.status & 0xF0 == 0x90 and len(self.data) > 2 and self.data[2] > 0


@dataclass(frozen=True)
class Tempo:
    tick: int
    us_per_quarter: int


class MidiFile:
    def __init__(self, division: int, events: list[Event], tempos: list[Tempo]):
        self.division = division          # ticks per quarter note
        self.events = events
        self.tempos = tempos              # the first at tick 0
        self.last_tick = max((e.tick for e in events), default=0)
        self._ticks = [e.tick for e in events]

    @classmethod
    def read(cls, path: str) -> "MidiFile":
        with open(path, "rb") as f:
            return cls.parse(f.read())

    @classmethod
    def parse(cls, data: bytes) -> "MidiFile":
        r = _Reader(data)
        if r.ascii(4) != "MThd":
            raise FormatError("not a MIDI file")
        hlen = r.u32()
        r.u16()                      # format
        tracks = r.u16()
        division = r.u16()
        if division & 0x8000:
            raise FormatError("SMPTE time is not supported")
        r.skip(hlen - 6)
        events: list[Event] = []
        tempos: list[Tempo] = []
        for _ in range(tracks):
            while r.remaining() >= 8:
                tag = r.ascii(4)
                if tag == "MTrk":
                    break
                r.skip(r.u32())      # an unknown chunk
            else:
                break
            length = r.u32()
            end = r.pos + length
            tick, running = 0, 0
            while r.pos < end:
                tick += r.varlen()
                status = r.u8()
                if status < 0x80:
                    r.pos -= 1
                    status = running
                elif status < 0xF0:
                    running = status
                if status == 0xFF:
                    kind, n = r.u8(), r.varlen()
                    if kind == 0x51 and n == 3:
                        tempos.append(Tempo(tick, (r.u8() << 16) | (r.u8() << 8) | r.u8()))
                    else:
                        r.skip(n)
                elif status in (0xF0, 0xF7):
                    r.skip(r.varlen())
                else:
                    if status < 0x80:
                        raise FormatError(f"data without a status at {r.pos}")
                    n = 1 if status & 0xF0 in (0xC0, 0xD0) else 2
                    events.append(Event(tick, bytes([status] + [r.u8() for _ in range(n)])))
            r.pos = end
        # Stable: at one tick, a note off written before a note on stays first.
        events.sort(key=lambda e: e.tick)
        tempos.sort(key=lambda t: t.tick)
        if not tempos or tempos[0].tick != 0:
            tempos.insert(0, Tempo(0, 500_000))      # 120 a minute
        seen, uniq = set(), []
        for t in reversed(tempos):                    # the last at a tick wins
            if t.tick not in seen:
                seen.add(t.tick)
                uniq.append(t)
        return cls(division, events, list(reversed(uniq)))

    # -- time ----------------------------------------------------------------
    def seconds(self, tick: int) -> float:
        us = 0.0
        for i, t in enumerate(self.tempos):
            if t.tick >= tick:
                break
            end = min(tick, self.tempos[i + 1].tick if i + 1 < len(self.tempos) else tick)
            us += (end - t.tick) * t.us_per_quarter / self.division
        return us / 1e6

    def tick_at(self, seconds: float) -> int:
        us = seconds * 1e6
        acc = 0.0
        for i, t in enumerate(self.tempos):
            nxt = self.tempos[i + 1] if i + 1 < len(self.tempos) else None
            span = (nxt.tick - t.tick) * t.us_per_quarter / self.division if nxt else None
            if span is None or acc + span > us:
                return t.tick + int((us - acc) * self.division / t.us_per_quarter)
            acc += span
        return 0

    def moment(self, tick: int) -> Fraction:
        """Whole notes from the start: LilyPond's moment (for music without
        unfolded repeats or grace notes)."""
        return Fraction(tick, 4 * self.division)

    def tick_of(self, moment: Fraction) -> int:
        return int(moment * 4 * self.division)

    def index_at(self, tick: int) -> int:
        """The first event at or after tick."""
        return bisect_right(self._ticks, tick - 1)

    @property
    def length(self) -> float:
        return self.seconds(self.last_tick)


class _Reader:
    def __init__(self, data: bytes):
        self.data, self.pos = data, 0

    def remaining(self) -> int:
        return len(self.data) - self.pos

    def u8(self) -> int:
        if self.pos >= len(self.data):
            raise FormatError("the file ends early")
        b = self.data[self.pos]
        self.pos += 1
        return b

    def u16(self) -> int:
        return (self.u8() << 8) | self.u8()

    def u32(self) -> int:
        return (self.u16() << 16) | self.u16()

    def ascii(self, n: int) -> str:
        return "".join(chr(self.u8()) for _ in range(n))

    def skip(self, n: int) -> None:
        self.pos += n

    def varlen(self) -> int:
        v = 0
        while True:
            b = self.u8()
            v = (v << 7) | (b & 0x7F)
            if not b & 0x80:
                return v


class ChordCollector:
    """Groups played keys into chords for step entry: keys pressed while
    another is still held belong together, and the chord is done when every
    key is up again (so a chord may be played a little spread, and a single
    note comes when its key is let go). From AndroLily."""

    def __init__(self, on_chord):
        self.on_chord = on_chord
        self.held: set[int] = set()
        self.chord: set[int] = set()

    def note_on(self, key: int) -> None:
        self.held.add(key)
        self.chord.add(key)

    def note_off(self, key: int) -> None:
        if key not in self.held:
            return
        self.held.discard(key)
        if not self.held and self.chord:
            keys = sorted(self.chord)
            self.chord.clear()
            self.on_chord(keys)

    def reset(self) -> None:
        self.held.clear()
        self.chord.clear()
