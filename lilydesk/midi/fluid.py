"""FluidSynth inside lilydesk, played live: libfluidsynth by ctypes, taking
MIDI messages one at a time and sounding them through the system's audio
(PipeWire, PulseAudio or ALSA on Linux, WASAPI or DirectSound on Windows).
On Linux the library and a General MIDI soundfont are the distribution's;
on Windows FluidSynth's own release and GeneralUser GS (getfluid.py), or the
user's own.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import glob
import os
import sys

FLUID_FAILED = -1


def data_dir() -> str:
    """Where lilydesk keeps what it downloads (FluidSynth, a soundfont)."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "lilydesk")


def _lib_names() -> list[str]:
    if sys.platform == "win32":
        return ["libfluidsynth-3.dll", "libfluidsynth-2.dll", "fluidsynth.dll"]
    if sys.platform == "darwin":
        return ["libfluidsynth.3.dylib", "libfluidsynth.dylib"]
    return ["libfluidsynth.so.3", "libfluidsynth.so.2", "libfluidsynth.so"]


def library_dirs(setting: str = "") -> list[str]:
    """Folders that may hold libfluidsynth: the one chosen, lilydesk's own
    download, $FLUIDSYNTH_DIR, the usual install places, then PATH."""
    dirs = []
    for d in (setting, os.environ.get("FLUIDSYNTH_DIR", ""), os.path.join(data_dir(), "fluidsynth")):
        if d:
            dirs += [d, os.path.join(d, "bin")]
    if sys.platform == "win32":
        for root in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
            dirs += glob.glob(os.path.join(root, "[Ff]luid[Ss]ynth*", "bin"))
        dirs += glob.glob(os.path.expanduser(r"~\scoop\apps\fluidsynth\current\bin"))
        dirs += glob.glob(r"C:\ProgramData\chocolatey\lib\fluidsynth\tools\*\bin")
        dirs += [d for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    return [d for d in dirs if os.path.isdir(d)]


def find_library(setting: str = "") -> str | None:
    for d in library_dirs(setting):
        for n in _lib_names():
            p = os.path.join(d, n)
            if os.path.isfile(p):
                return p
    if sys.platform != "win32":
        for n in _lib_names():
            try:
                ctypes.CDLL(n)
                return n
            except OSError:
                pass
        return ctypes.util.find_library("fluidsynth")
    return None


def _load(path: str):
    if sys.platform == "win32":
        folder = os.path.dirname(os.path.abspath(path))
        # Its SDL3, sndfile and glib DLLs lie beside it.
        os.add_dll_directory(folder)          # type: ignore[attr-defined]
        os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
    lib = ctypes.CDLL(path)
    vp, ci, cc = ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p
    sigs = {
        "new_fluid_settings": ([], vp), "delete_fluid_settings": ([vp], None),
        "fluid_settings_setstr": ([vp, cc, cc], ci), "fluid_settings_setint": ([vp, cc, ci], ci),
        "fluid_settings_setnum": ([vp, cc, ctypes.c_double], ci),
        "new_fluid_synth": ([vp], vp), "delete_fluid_synth": ([vp], None),
        "fluid_synth_sfload": ([vp, cc, ci], ci),
        "new_fluid_audio_driver": ([vp, vp], vp), "delete_fluid_audio_driver": ([vp], None),
        "fluid_synth_noteon": ([vp, ci, ci, ci], ci), "fluid_synth_noteoff": ([vp, ci, ci], ci),
        "fluid_synth_cc": ([vp, ci, ci, ci], ci), "fluid_synth_program_change": ([vp, ci, ci], ci),
        "fluid_synth_pitch_bend": ([vp, ci, ci], ci), "fluid_synth_channel_pressure": ([vp, ci, ci], ci),
        "fluid_synth_key_pressure": ([vp, ci, ci, ci], ci), "fluid_synth_all_notes_off": ([vp, ci], ci),
        "fluid_version_str": ([], cc),
    }
    for name, (args, res) in sigs.items():
        f = getattr(lib, name)
        f.argtypes, f.restype = args, res
    return lib


def check_soundfont(library: str | None, path: str) -> str:
    """"" if FluidSynth can load the soundfont at path, else why not (it is
    loaded into a synth of its own, with no sound, and let go)."""
    name = os.path.basename(path)
    try:
        with open(path, "rb") as f:
            head = f.read(12)
    except OSError as e:
        return f"can't read {name}: {e.strerror or e}"
    if head[:4] != b"RIFF" or head[8:12] != b"sfbk":
        return f"{name} isn't a SoundFont (.sf2 or .sf3)"
    if not library:
        return ""                     # nothing to try it with: taken on trust
    try:
        lib = _load(library)
    except (OSError, AttributeError) as e:
        return f"can't load {library}: {e}"
    s = lib.new_fluid_settings()
    sy = lib.new_fluid_synth(s)
    try:
        if not sy or lib.fluid_synth_sfload(sy, os.fsencode(path), 0) == FLUID_FAILED:
            return f"FluidSynth can't load {name}"
        return ""
    finally:
        if sy:
            lib.delete_fluid_synth(sy)
        lib.delete_fluid_settings(s)


class FluidSynth:
    """One synth with one soundfont and an audio driver, while started.
    send() takes complete channel messages; libfluidsynth is thread-safe,
    so the player's thread and the GUI's may both send."""

    def __init__(self):
        self.lib = None
        self.settings = self.synth = self.driver = None
        self.error = ""
        self.version = ""
        self.soundfont = ""           # the one loaded

    @property
    def ready(self) -> bool:
        return self.driver is not None

    def start(self, library: str | None, soundfont: str | None, audio: str = "",
              options: dict | None = None) -> bool:
        """audio: an audio driver ("wasapi", "dsound", "pulseaudio", "file", …;
        FluidSynth's own choice if empty). options: more settings."""
        if self.ready:
            return True
        if not library:
            self.error = "FluidSynth isn't installed"
            return False
        if not soundfont or not os.path.isfile(soundfont):
            self.error = "no General MIDI soundfont found"
            return False
        try:
            self.lib = lib = _load(library)
        except (OSError, AttributeError) as e:
            self.error = f"can't load {library}: {e}"
            return False
        self.version = (lib.fluid_version_str() or b"").decode()
        s = self.settings = lib.new_fluid_settings()
        opts = {"synth.gain": 0.7, "synth.cpu-cores": 2, "audio.period-size": 256}
        if audio:
            opts["audio.driver"] = audio
        opts.update(options or {})
        for k, v in opts.items():
            key = k.encode()
            if isinstance(v, str):
                lib.fluid_settings_setstr(s, key, v.encode())
            elif isinstance(v, float):
                lib.fluid_settings_setnum(s, key, v)
            else:
                lib.fluid_settings_setint(s, key, int(v))
        self.synth = lib.new_fluid_synth(s)
        if not self.synth:
            self.error = "FluidSynth couldn't make a synth"
            self.stop()
            return False
        if lib.fluid_synth_sfload(self.synth, os.fsencode(soundfont), 1) == FLUID_FAILED:
            self.error = f"FluidSynth can't load the soundfont {soundfont}"
            self.stop()
            return False
        self.driver = lib.new_fluid_audio_driver(s, self.synth)
        if not self.driver:
            self.error = "FluidSynth can't open the sound output" + (f" ({audio})" if audio else "")
            self.stop()
            return False
        self.error = ""
        self.soundfont = soundfont
        return True

    def send(self, data: bytes) -> None:
        if self.synth is None or not data or data[0] < 0x80 or data[0] >= 0xF0:
            return
        lib, sy = self.lib, self.synth
        kind, ch = data[0] & 0xF0, data[0] & 0x0F
        a = data[1] if len(data) > 1 else 0
        b = data[2] if len(data) > 2 else 0
        if kind == 0x90 and b > 0:
            lib.fluid_synth_noteon(sy, ch, a, b)
        elif kind in (0x80, 0x90):
            lib.fluid_synth_noteoff(sy, ch, a)
        elif kind == 0xB0:
            lib.fluid_synth_cc(sy, ch, a, b)
        elif kind == 0xC0:
            lib.fluid_synth_program_change(sy, ch, a)
        elif kind == 0xE0:
            lib.fluid_synth_pitch_bend(sy, ch, a | (b << 7))
        elif kind == 0xD0:
            lib.fluid_synth_channel_pressure(sy, ch, a)
        elif kind == 0xA0:
            lib.fluid_synth_key_pressure(sy, ch, a, b)

    def stop(self) -> None:
        lib = self.lib
        if lib is None:
            return
        if self.driver:
            lib.delete_fluid_audio_driver(self.driver)
        if self.synth:
            lib.delete_fluid_synth(self.synth)
        if self.settings:
            lib.delete_fluid_settings(self.settings)
        self.driver = self.synth = self.settings = None
