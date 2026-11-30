"""Imports from MIDI and MusicXML with LilyPond's own midi2ly and
musicxml2ly (as Frescobaldi does), then convert-ly to the current syntax:
run beside the LilyPond in use (on Windows with LilyPond's own python.exe).
The MIDI track listing and choosing are AndroLily's (lilyimport.py).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field


class ImportError_(Exception):
    pass


def tool(lilypond: str, name: str) -> list[str]:
    """The command that runs LilyPond's script `name` (midi2ly, musicxml2ly,
    convert-ly) belonging to the LilyPond at `lilypond`."""
    lp = shutil.which(lilypond) or lilypond
    d = os.path.dirname(os.path.realpath(lp))
    for cand in (name, name + ".py"):
        p = os.path.join(d, cand)
        if os.path.isfile(p):
            py = os.path.join(d, "python.exe" if os.name == "nt" else "python3")
            if os.name == "nt" or p.endswith(".py"):
                return [py if os.path.isfile(py) else sys.executable, p]
            return [p]
    found = shutil.which(name)
    if found:
        return [found]
    raise ImportError_(f"LilyPond's {name} isn't there (beside {lp})")


def _run(cmd: list[str], timeout: float = 120) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ImportError_(f"{os.path.basename(cmd[-2] if len(cmd) > 1 else cmd[0])}: {e}") from None
    log = (r.stdout + r.stderr).strip()
    if r.returncode != 0:
        raise ImportError_(log[-1500:] or f"{cmd[0]} failed ({r.returncode})")
    return log


# -- MIDI tracks (from AndroLily's lilyimport.py) -----------------------------
_GM_FAMILIES = ["piano", "chromatic percussion", "organ", "guitar", "bass", "strings",
                "ensemble", "brass", "reed", "pipe", "synth lead", "synth pad",
                "synth effects", "ethnic", "percussive", "sound effects"]


def _chunks(data: bytes):
    if data[:4] != b"MThd":
        raise ImportError_("not a MIDI file")
    length = int.from_bytes(data[4:8], "big")
    fmt, _ntracks, division = (int.from_bytes(data[8 + 2 * i:10 + 2 * i], "big") for i in range(3))
    pos, chunks = 8 + length, []
    while pos + 8 <= len(data):
        kind = data[pos:pos + 4]
        n = int.from_bytes(data[pos + 4:pos + 8], "big")
        chunks.append((kind, data[pos + 8:pos + 8 + n]))
        pos += 8 + n
    return fmt, division, chunks


def _varlen(track: bytes, i: int) -> tuple[int, int]:
    n = 0
    while track[i] & 0x80:
        n = (n << 7) | (track[i] & 0x7F)
        i += 1
    return (n << 7) | track[i], i + 1


def _track_info(track: bytes):
    """Name, number of notes, channels and first program of one track."""
    name, notes, channels, program = None, 0, set(), None
    i, running = 0, 0
    try:
        while i < len(track):
            _d, i = _varlen(track, i)
            if i >= len(track):
                break
            status = track[i]
            if status == 0xFF:
                kind = track[i + 1]
                n, i = _varlen(track, i + 2)
                if kind in (0x03, 0x04) and name is None:
                    name = track[i:i + n].decode("latin-1").strip() or None
                i += n
                continue
            if status in (0xF0, 0xF7):
                n, i = _varlen(track, i + 1)
                i += n
                continue
            if status & 0x80:
                running = status
                i += 1
            kind, channel = running & 0xF0, running & 0x0F
            size = 1 if kind in (0xC0, 0xD0) else 2
            data = track[i:i + size]
            i += size
            if kind == 0x90 and len(data) == 2 and data[1] > 0:
                notes += 1
                channels.add(channel)
            elif kind == 0xC0 and program is None and data:
                program = data[0]
    except IndexError:
        pass
    return name, notes, channels, program


@dataclass
class Track:
    index: int
    name: str
    notes: int
    drums: bool
    instrument: str | None


def midi_tracks(path: str) -> list[Track]:
    """The tracks with notes (those without, like the tempo track, are always kept)."""
    with open(path, "rb") as f:
        _, _, chunks = _chunks(f.read())
    out = []
    for index, track in enumerate(c for kind, c in chunks if kind == b"MTrk"):
        name, notes, channels, program = _track_info(track)
        if notes == 0:
            continue
        drums = channels == {9}
        out.append(Track(index, name or f"Track {index}", notes, drums,
                         "drums" if drums else (_GM_FAMILIES[program // 8] if program is not None else None)))
    return out


def _keep_tracks(path: str, keep: set[int], out_path: str) -> None:
    with open(path, "rb") as f:
        fmt, division, chunks = _chunks(f.read())
    tracks = [c for kind, c in chunks if kind == b"MTrk"]
    chosen = [t for i, t in enumerate(tracks) if i in keep or _track_info(t)[1] == 0]
    out = (b"MThd" + (6).to_bytes(4, "big") + (1 if len(chosen) > 1 else fmt).to_bytes(2, "big")
           + len(chosen).to_bytes(2, "big") + division.to_bytes(2, "big"))
    for t in chosen:
        out += b"MTrk" + len(t).to_bytes(4, "big") + t
    with open(out_path, "wb") as f:
        f.write(out)


# -- importing ---------------------------------------------------------------
@dataclass
class MidiOptions:
    grid: str | None = "16"            # durations and starts rounded to this note value; None: as played
    tuplets: list[str] = field(default_factory=list)   # e.g. ["8*2/3"]: eighth-note triplets
    key: tuple[int, bool] | None = None   # (sharps, minor); None: from the file
    absolute: bool = False
    tracks: list[int] | None = None    # Track.index of those to import; None: all


def convert_ly(lilypond: str, text: str) -> tuple[str, str]:
    """The text in the current syntax (convert-ly)."""
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "in.ly")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        log = _run(tool(lilypond, "convert-ly") + ["--edit", p])
        with open(p, encoding="utf-8") as f:
            return f.read(), log


def import_midi(lilypond: str, path: str, opts: MidiOptions = MidiOptions()) -> tuple[str, str]:
    """LilyPond text for a MIDI file, and the tools' messages."""
    with tempfile.TemporaryDirectory() as tmp:
        src = path
        if opts.tracks is not None:
            if not opts.tracks:
                raise ImportError_("no tracks chosen")
            src = os.path.join(tmp, "chosen.mid")
            _keep_tracks(path, set(opts.tracks), src)
        out = os.path.join(tmp, "out.ly")
        args = ["--output", out]
        if opts.grid:
            args += ["--duration-quant", opts.grid, "--start-quant", opts.grid]
        for t in opts.tuplets:
            args += ["--allow-tuplet", t]
        if opts.key is not None:
            args += ["--key", f"{opts.key[0]}:{1 if opts.key[1] else 0}"]
        if opts.absolute:
            args.append("--absolute-pitches")
        log = _run(tool(lilypond, "midi2ly") + args + [src])
        if not os.path.exists(out):
            raise ImportError_("midi2ly wrote nothing: " + log[-800:])
        with open(out, encoding="utf-8") as f:
            text = f.read()
    text, log2 = convert_ly(lilypond, text)
    return text, (log + "\n" + log2).strip()


def _clicks_on(text: str) -> str:
    """musicxml2ly turns point-and-click off; the linked score needs it."""
    import re
    return re.sub(r"(?m)^[ \t]*\\pointAndClickOff[ \t]*\n?", "", text)


def import_musicxml(lilypond: str, path: str, absolute: bool = False,
                    keep_layout: bool = False) -> tuple[str, str]:
    """LilyPond text for a MusicXML file (.musicxml, .xml, or compressed .mxl)."""
    with open(path, "rb") as f:
        compressed = f.read(2) == b"PK"
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "out.ly")
        args = ["--output", out, "--absolute" if absolute else "--relative"]
        if compressed:
            args.append("--compressed")
        if not keep_layout:
            args += ["--no-page-layout", "--no-system-breaks", "--no-page-breaks"]
        log = _run(tool(lilypond, "musicxml2ly") + args + [path])
        if not os.path.exists(out):
            raise ImportError_("musicxml2ly wrote nothing: " + log[-800:])
        with open(out, encoding="utf-8") as f:
            text = f.read()
    text = _clicks_on(text)
    text, log2 = convert_ly(lilypond, text)
    return text, (log + "\n" + log2).strip()
