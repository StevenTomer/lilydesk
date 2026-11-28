"""MIDI ports on Windows through WinMM (by ctypes). Port ids are "in:N" and
"out:N" (device numbers); names are the drivers' names (the built-in synth
is "Microsoft GS Wavetable Synth")."""
from __future__ import annotations

import ctypes
import threading

CALLBACK_FUNCTION = 0x00030000
MIM_DATA = 0x3C3


class _InCaps(ctypes.Structure):
    _fields_ = [("wMid", ctypes.c_ushort), ("wPid", ctypes.c_ushort), ("vDriverVersion", ctypes.c_uint),
                ("szPname", ctypes.c_wchar * 32), ("dwSupport", ctypes.c_uint)]


class _OutCaps(ctypes.Structure):
    _fields_ = [("wMid", ctypes.c_ushort), ("wPid", ctypes.c_ushort), ("vDriverVersion", ctypes.c_uint),
                ("szPname", ctypes.c_wchar * 32), ("wTechnology", ctypes.c_ushort),
                ("wVoices", ctypes.c_ushort), ("wNotes", ctypes.c_ushort),
                ("wChannelMask", ctypes.c_ushort), ("dwSupport", ctypes.c_uint)]


def _winmm():
    return ctypes.WinDLL("winmm")      # type: ignore[attr-defined]


def available() -> bool:
    try:
        _winmm()
        return True
    except (OSError, AttributeError):
        return False


_MidiInProc = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p,  # type: ignore[attr-defined]
                                 ctypes.c_size_t, ctypes.c_size_t) if hasattr(ctypes, "WINFUNCTYPE") else None


class WinMidi:
    def __init__(self, name: str = "lilydesk"):
        self.w = _winmm()
        self._out = ctypes.c_void_p()
        self._in = ctypes.c_void_p()
        self._lock = threading.Lock()
        self._callback = None
        self._proc = _MidiInProc(self._on_in) if _MidiInProc else None

    def inputs(self) -> list[tuple[str, str]]:
        out = []
        for i in range(self.w.midiInGetNumDevs()):
            caps = _InCaps()
            if self.w.midiInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                out.append((f"in:{i}", caps.szPname))
        return out

    def outputs(self) -> list[tuple[str, str]]:
        out = []
        for i in range(self.w.midiOutGetNumDevs()):
            caps = _OutCaps()
            if self.w.midiOutGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                out.append((f"out:{i}", caps.szPname))
        return out

    def connect_output(self, pid: str | None) -> None:
        with self._lock:
            if self._out:
                self.w.midiOutReset(self._out)
                self.w.midiOutClose(self._out)
                self._out = ctypes.c_void_p()
            if pid:
                if self.w.midiOutOpen(ctypes.byref(self._out), int(pid.split(":")[1]), None, None, 0):
                    self._out = ctypes.c_void_p()
                    raise OSError(f"can't open {pid}")

    def send(self, data: bytes) -> None:
        if not data or data[0] >= 0xF0:
            return
        msg = data[0] | ((data[1] if len(data) > 1 else 0) << 8) | ((data[2] if len(data) > 2 else 0) << 16)
        with self._lock:
            if self._out:
                self.w.midiOutShortMsg(self._out, msg)

    def connect_input(self, pid: str | None, callback=None) -> None:
        if callback is not None:
            self._callback = callback
        if self._in:
            self.w.midiInStop(self._in)
            self.w.midiInClose(self._in)
            self._in = ctypes.c_void_p()
        if pid:
            if self.w.midiInOpen(ctypes.byref(self._in), int(pid.split(":")[1]), self._proc, None,
                                 CALLBACK_FUNCTION):
                self._in = ctypes.c_void_p()
                raise OSError(f"can't open {pid}")
            self.w.midiInStart(self._in)

    def _on_in(self, _h, msg, _inst, p1, _p2):
        if msg != MIM_DATA or self._callback is None:
            return
        status = p1 & 0xFF
        n = 2 if status & 0xF0 in (0xC0, 0xD0) else 3
        try:
            self._callback(bytes([status, (p1 >> 8) & 0x7F, (p1 >> 16) & 0x7F][:n]))
        except Exception:
            pass

    def close(self) -> None:
        self.connect_input(None)
        self.connect_output(None)
