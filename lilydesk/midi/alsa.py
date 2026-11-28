"""MIDI ports on Linux through the ALSA sequencer (libasound, by ctypes:
no compiled module, so it works on any Python). One client, "lilydesk",
with an input port and an output port connected to whatever is chosen.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import select
import threading

SND_SEQ_OPEN_DUPLEX = 3
SND_SEQ_NONBLOCK = 1
CAP_READ, CAP_WRITE = 1 << 0, 1 << 1
CAP_SUBS_READ, CAP_SUBS_WRITE = 1 << 5, 1 << 6
CAP_NO_EXPORT = 1 << 7
TYPE_MIDI_GENERIC, TYPE_SOFTWARE, TYPE_SYNTHESIZER = 1 << 1, 1 << 16, 1 << 17
TYPE_APPLICATION = 1 << 20
QUEUE_DIRECT = 253
ADDRESS_SUBSCRIBERS = 254
ADDRESS_UNKNOWN = 253
POLLIN = 1


class _Event(ctypes.Structure):
    """snd_seq_event_t (28 bytes)."""
    _fields_ = [("type", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("tag", ctypes.c_ubyte),
                ("queue", ctypes.c_ubyte), ("time", ctypes.c_ubyte * 8),
                ("src_client", ctypes.c_ubyte), ("src_port", ctypes.c_ubyte),
                ("dest_client", ctypes.c_ubyte), ("dest_port", ctypes.c_ubyte),
                ("data", ctypes.c_ubyte * 12)]


class _PollFd(ctypes.Structure):
    _fields_ = [("fd", ctypes.c_int), ("events", ctypes.c_short), ("revents", ctypes.c_short)]


_lib = None


def lib():
    global _lib
    if _lib is None:
        name = ctypes.util.find_library("asound") or "libasound.so.2"
        _lib = ctypes.CDLL(name)
        v = ctypes.c_void_p
        for fn, res, args in [
            ("snd_seq_open", ctypes.c_int, [ctypes.POINTER(v), ctypes.c_char_p, ctypes.c_int, ctypes.c_int]),
            ("snd_seq_close", ctypes.c_int, [v]),
            ("snd_seq_set_client_name", ctypes.c_int, [v, ctypes.c_char_p]),
            ("snd_seq_client_id", ctypes.c_int, [v]),
            ("snd_seq_create_simple_port", ctypes.c_int, [v, ctypes.c_char_p, ctypes.c_uint, ctypes.c_uint]),
            ("snd_seq_connect_from", ctypes.c_int, [v, ctypes.c_int, ctypes.c_int, ctypes.c_int]),
            ("snd_seq_connect_to", ctypes.c_int, [v, ctypes.c_int, ctypes.c_int, ctypes.c_int]),
            ("snd_seq_disconnect_from", ctypes.c_int, [v, ctypes.c_int, ctypes.c_int, ctypes.c_int]),
            ("snd_seq_disconnect_to", ctypes.c_int, [v, ctypes.c_int, ctypes.c_int, ctypes.c_int]),
            ("snd_seq_event_output_direct", ctypes.c_int, [v, ctypes.POINTER(_Event)]),
            ("snd_seq_event_input", ctypes.c_int, [v, ctypes.POINTER(ctypes.POINTER(_Event))]),
            ("snd_seq_event_input_pending", ctypes.c_int, [v, ctypes.c_int]),
            ("snd_seq_nonblock", ctypes.c_int, [v, ctypes.c_int]),
            ("snd_seq_poll_descriptors_count", ctypes.c_int, [v, ctypes.c_short]),
            ("snd_seq_poll_descriptors", ctypes.c_int, [v, ctypes.POINTER(_PollFd), ctypes.c_uint, ctypes.c_short]),
            ("snd_seq_client_info_malloc", ctypes.c_int, [ctypes.POINTER(v)]),
            ("snd_seq_client_info_free", None, [v]),
            ("snd_seq_client_info_set_client", None, [v, ctypes.c_int]),
            ("snd_seq_client_info_get_client", ctypes.c_int, [v]),
            ("snd_seq_client_info_get_name", ctypes.c_char_p, [v]),
            ("snd_seq_query_next_client", ctypes.c_int, [v, v]),
            ("snd_seq_port_info_malloc", ctypes.c_int, [ctypes.POINTER(v)]),
            ("snd_seq_port_info_free", None, [v]),
            ("snd_seq_port_info_set_client", None, [v, ctypes.c_int]),
            ("snd_seq_port_info_set_port", None, [v, ctypes.c_int]),
            ("snd_seq_port_info_get_port", ctypes.c_int, [v]),
            ("snd_seq_port_info_get_name", ctypes.c_char_p, [v]),
            ("snd_seq_port_info_get_capability", ctypes.c_uint, [v]),
            ("snd_seq_port_info_get_type", ctypes.c_uint, [v]),
            ("snd_seq_query_next_port", ctypes.c_int, [v, v]),
            ("snd_midi_event_new", ctypes.c_int, [ctypes.c_size_t, ctypes.POINTER(v)]),
            ("snd_midi_event_free", None, [v]),
            ("snd_midi_event_no_status", None, [v, ctypes.c_int]),
            ("snd_midi_event_reset_encode", None, [v]),
            ("snd_midi_event_encode", ctypes.c_long, [v, ctypes.c_char_p, ctypes.c_long, ctypes.POINTER(_Event)]),
            ("snd_midi_event_decode", ctypes.c_long, [v, ctypes.c_char_p, ctypes.c_long, ctypes.POINTER(_Event)]),
        ]:
            f = getattr(_lib, fn)
            f.restype = res
            f.argtypes = args
    return _lib


def available() -> bool:
    try:
        lib()
    except OSError:
        return False
    h = ctypes.c_void_p()
    if lib().snd_seq_open(ctypes.byref(h), b"default", SND_SEQ_OPEN_DUPLEX, 0) < 0:
        return False
    lib().snd_seq_close(h)
    return True


class AlsaMidi:
    """The lilydesk sequencer client. Port ids are "client:port"."""

    def __init__(self, name: str = "lilydesk"):
        L = lib()
        self._h = ctypes.c_void_p()
        err = L.snd_seq_open(ctypes.byref(self._h), b"default", SND_SEQ_OPEN_DUPLEX, 0)
        if err < 0:
            raise OSError(f"can't open the ALSA sequencer ({err})")
        L.snd_seq_set_client_name(self._h, name.encode())
        self.client = L.snd_seq_client_id(self._h)
        self.in_port = L.snd_seq_create_simple_port(
            self._h, b"in", CAP_WRITE | CAP_SUBS_WRITE, TYPE_MIDI_GENERIC | TYPE_APPLICATION)
        self.out_port = L.snd_seq_create_simple_port(
            self._h, b"out", CAP_READ | CAP_SUBS_READ, TYPE_MIDI_GENERIC | TYPE_APPLICATION)
        self._enc = ctypes.c_void_p()
        L.snd_midi_event_new(256, ctypes.byref(self._enc))
        self._dec = ctypes.c_void_p()
        L.snd_midi_event_new(256, ctypes.byref(self._dec))
        L.snd_midi_event_no_status(self._dec, 1)       # every message with its status byte
        self._lock = threading.Lock()
        self._in_from: str | None = None
        self._out_to: str | None = None
        self._callback = None
        self._thread: threading.Thread | None = None
        self._stop = False

    # -- ports ---------------------------------------------------------------
    def _ports(self, want_caps: int):
        L = lib()
        out = []
        ci, pi = ctypes.c_void_p(), ctypes.c_void_p()
        L.snd_seq_client_info_malloc(ctypes.byref(ci))
        L.snd_seq_port_info_malloc(ctypes.byref(pi))
        try:
            L.snd_seq_client_info_set_client(ci, -1)
            while L.snd_seq_query_next_client(self._h, ci) >= 0:
                c = L.snd_seq_client_info_get_client(ci)
                if c in (0, self.client):          # System; ourselves
                    continue
                cname = (L.snd_seq_client_info_get_name(ci) or b"").decode(errors="replace")
                L.snd_seq_port_info_set_client(pi, c)
                L.snd_seq_port_info_set_port(pi, -1)
                while L.snd_seq_query_next_port(self._h, pi) >= 0:
                    caps = L.snd_seq_port_info_get_capability(pi)
                    if caps & want_caps != want_caps or caps & CAP_NO_EXPORT:
                        continue
                    if not L.snd_seq_port_info_get_type(pi) & (TYPE_MIDI_GENERIC | TYPE_SYNTHESIZER
                                                               | TYPE_SOFTWARE | TYPE_APPLICATION):
                        continue
                    p = L.snd_seq_port_info_get_port(pi)
                    pname = (L.snd_seq_port_info_get_name(pi) or b"").decode(errors="replace")
                    if cname.startswith(("Midi Through", "PipeWire-")):
                        continue
                    label = cname if pname.startswith(cname) or len(pname) < 2 else f"{cname}: {pname}"
                    out.append((f"{c}:{p}", label))
        finally:
            L.snd_seq_client_info_free(ci)
            L.snd_seq_port_info_free(pi)
        return out

    def inputs(self) -> list[tuple[str, str]]:
        """Ports that send MIDI (keyboards): (id, name)."""
        return self._ports(CAP_READ | CAP_SUBS_READ)

    def outputs(self) -> list[tuple[str, str]]:
        """Ports that take MIDI (synths, keyboards' sound): (id, name)."""
        return self._ports(CAP_WRITE | CAP_SUBS_WRITE)

    @staticmethod
    def _addr(pid: str) -> tuple[int, int]:
        c, p = pid.split(":")
        return int(c), int(p)

    # -- output --------------------------------------------------------------
    def connect_output(self, pid: str | None) -> None:
        L = lib()
        if self._out_to:
            L.snd_seq_disconnect_to(self._h, self.out_port, *self._addr(self._out_to))
        self._out_to = None
        if pid:
            if L.snd_seq_connect_to(self._h, self.out_port, *self._addr(pid)) < 0:
                raise OSError(f"can't connect to {pid}")
            self._out_to = pid

    def send(self, data: bytes) -> None:
        L = lib()
        ev = _Event()
        with self._lock:
            L.snd_midi_event_reset_encode(self._enc)
            if L.snd_midi_event_encode(self._enc, bytes(data), len(data), ctypes.byref(ev)) <= 0 or ev.type == 0:
                return
            ev.queue = QUEUE_DIRECT
            ev.src_port = self.out_port
            ev.dest_client = ADDRESS_SUBSCRIBERS
            ev.dest_port = ADDRESS_UNKNOWN
            L.snd_seq_event_output_direct(self._h, ctypes.byref(ev))

    # -- input ---------------------------------------------------------------
    def connect_input(self, pid: str | None, callback=None) -> None:
        """Receive from pid: callback(bytes) for each message, on a thread."""
        L = lib()
        if self._in_from:
            L.snd_seq_disconnect_from(self._h, self.in_port, *self._addr(self._in_from))
        self._in_from = None
        if callback is not None:
            self._callback = callback
        if pid:
            if L.snd_seq_connect_from(self._h, self.in_port, *self._addr(pid)) < 0:
                raise OSError(f"can't connect from {pid}")
            self._in_from = pid
            self._start_reader()

    def _start_reader(self) -> None:
        if self._thread is not None:
            return
        self._stop = False
        self._thread = threading.Thread(target=self._read, name="lilydesk-midi-in", daemon=True)
        self._thread.start()

    def _read(self) -> None:
        L = lib()
        n = L.snd_seq_poll_descriptors_count(self._h, POLLIN)
        fds = (_PollFd * max(1, n))()
        L.snd_seq_poll_descriptors(self._h, fds, n, POLLIN)
        poller = select.poll()
        for i in range(n):
            poller.register(fds[i].fd, select.POLLIN)
        L.snd_seq_nonblock(self._h, 1)
        buf = ctypes.create_string_buffer(64)
        while not self._stop:
            if not poller.poll(200):
                continue
            while not self._stop:
                evp = ctypes.POINTER(_Event)()
                with self._lock:
                    r = L.snd_seq_event_input(self._h, ctypes.byref(evp))
                if r < 0 or not evp:
                    break
                ev = evp.contents
                if (ev.src_client, ev.src_port) == (self.client, self.out_port):
                    continue
                with self._lock:
                    k = L.snd_midi_event_decode(self._dec, buf, 64, evp)
                if k > 0 and self._callback is not None:
                    try:
                        self._callback(buf.raw[:k])
                    except Exception:
                        pass

    def close(self) -> None:
        self._stop = True
        if self._thread is not None:
            self._thread.join(1.0)
            self._thread = None
        L = lib()
        if self._h:
            L.snd_midi_event_free(self._enc)
            L.snd_midi_event_free(self._dec)
            L.snd_seq_close(self._h)
            self._h = ctypes.c_void_p()
