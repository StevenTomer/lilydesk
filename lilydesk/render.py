"""Runs LilyPond on the editor's text (not the file on disk), producing a PDF,
a score map and MIDI. One job at a time; a new request cancels the old one.

The text is written to a private temp directory. LilyPond runs in the
source file's directory with that directory on the include path, so
relative \\include paths behave as if the real file were compiled.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, pyqtSignal

from .editor.backend import Diagnostic

LYFILES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lyfiles")
_MSG = re.compile(r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+): (?P<sev>error|warning|"
                  r"programming error|fatal error): (?P<msg>.*)$")


@dataclass
class RenderResult:
    ok: bool
    tick: int                # changedtick of the text that was rendered
    text: str                # the exact text rendered (for position mapping)
    source: str              # the temp .ly path LilyPond compiled
    pdf: str | None
    scoremap: str | None
    midi: list[str]
    log: str
    seconds: float
    diagnostics: list[Diagnostic] = field(default_factory=list)
    window: tuple | None = None   # (start, end) whole notes for a preview


def find_lilypond() -> str:
    """$LILYPOND, then PATH, then (Windows) the usual install folders. On
    Windows LilyPond's bin folder holds its own python.exe, so it is better
    left off PATH."""
    env = os.environ.get("LILYPOND")
    if env and os.path.exists(env):
        return env
    exe = "lilypond.exe" if os.name == "nt" else "lilypond"
    found = shutil.which(exe)
    if found:
        return found
    from .frozen import bundled
    found = bundled("lilypond", "bin", exe)       # the installer's own LilyPond
    if found:
        return found
    if os.name == "nt":  # pragma: no cover
        import glob
        roots = [os.environ.get(v, "") for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        hits = sorted(h for r in roots if r
                      for h in glob.glob(os.path.join(r, "*lilypond*", "bin", exe)))
        if hits:
            return hits[-1]
    return exe


def lilypond_vim_dir(lilypond: str) -> str | None:
    """LilyPond ships Vim syntax/indent files: <prefix>/share/lilypond/<ver>/vim."""
    path = shutil.which(lilypond) or lilypond
    prefix = os.path.dirname(os.path.dirname(os.path.realpath(path)))
    base = os.path.join(prefix, "share", "lilypond")
    if not os.path.isdir(base):
        return None
    for ver in sorted(os.listdir(base), reverse=True):
        d = os.path.join(base, ver, "vim")
        if os.path.isdir(d):
            return d
    return None


class RenderService(QObject):
    started = pyqtSignal()
    finished = pyqtSignal(object)   # RenderResult

    def __init__(self, lilypond: str | None = None, parent=None):
        super().__init__(parent)
        self.lilypond = lilypond or find_lilypond()
        self.workdir = tempfile.mkdtemp(prefix="lilydesk-")
        self.proc: QProcess | None = None
        self._job = None
        self._serial = 0
        from PyQt6.QtCore import QCoreApplication
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.cancel)

    def busy(self) -> bool:
        return self.proc is not None

    def cancel(self) -> None:
        if self.proc is not None:
            p, self.proc = self.proc, None
            p.finished.disconnect()
            p.kill()
            p.waitForFinished(2000)
            p.deleteLater()

    def render(self, text: str, tick: int, source_path: str = "", window=None) -> None:
        """Engrave the text; with window=(start, end) in whole notes, only
        that stretch of the music (a fast preview, no MIDI)."""
        self.cancel()
        self._serial += 1
        job_dir = os.path.join(self.workdir, f"job{self._serial}")
        os.makedirs(job_dir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(source_path))[0] if source_path else "untitled"
        ly = os.path.join(job_dir, stem + ".ly")
        with open(ly, "w", encoding="utf-8") as f:
            f.write(text)
        out = os.path.join(job_dir, stem)
        smap = out + ".scoremap.json"
        src_dir = os.path.dirname(os.path.abspath(source_path)) if source_path else job_dir

        # One settings file including the others: LilyPond 2.24 keeps only the
        # last -dinclude-settings option.
        settings = os.path.join(job_dir, "lilydesk-settings.ly")
        # midi.ly: MIDI for every score, also without a \midi block (for
        # Play), as in AndroLily; not for a quick preview of a few bars.
        parts = ([] if window else ["midi.ly"]) + ["scoremap.ly"] + (["window.ly"] if window else [])
        with open(settings, "w", encoding="utf-8") as f:
            for name in parts:
                path = os.path.join(LYFILES, name).replace("\\", "/")
                f.write(f'\\include "{path}"\n')

        env = QProcessEnvironment.systemEnvironment()
        env.insert("LILYENGINE_SCOREMAP", smap)
        if window:
            env.insert("LILYENGINE_WINDOW", f"{window[0]} {window[1]}")
        else:
            env.remove("LILYENGINE_WINDOW")
        p = QProcess(self)
        p.setProcessEnvironment(env)
        p.setWorkingDirectory(src_dir)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        args = ["-dpoint-and-click", "-ddelete-intermediate-files",
                f"-dinclude-settings={settings}",
                "-I", src_dir, "-o", out, ly]
        self._job = (tick, text, ly, out, smap, source_path, time.monotonic(), window)
        p.finished.connect(lambda code, _st, p=p: self._done(p, code))
        self.proc = p
        self.started.emit()
        p.start(self.lilypond, args)

    def _done(self, p: QProcess, code: int) -> None:
        if p is not self.proc:
            return
        self.proc = None
        log = bytes(p.readAll()).decode("utf-8", errors="replace")
        p.deleteLater()
        tick, text, ly, out, smap, source_path, t0, window = self._job
        pdf = out + ".pdf"
        folder = os.path.dirname(out)
        midi = sorted(os.path.join(folder, f) for f in os.listdir(folder)
                      if f.endswith((".mid", ".midi")))
        res = RenderResult(
            ok=code == 0 and os.path.exists(pdf), tick=tick, text=text, source=ly,
            pdf=pdf if os.path.exists(pdf) else None,
            scoremap=smap if os.path.exists(smap) else None,
            midi=midi, log=log, seconds=time.monotonic() - t0,
            diagnostics=self.parse_log(log, ly), window=window)
        self.finished.emit(res)

    @staticmethod
    def parse_log(log: str, ly: str) -> list[Diagnostic]:
        """Messages about the rendered file (not included files), 0-based."""
        want = os.path.normcase(os.path.abspath(ly))
        out = []
        for line in log.splitlines():
            m = _MSG.match(line)
            if not m:
                continue
            f = m.group("file")
            if os.path.normcase(os.path.abspath(f)) != want and os.path.basename(f) != os.path.basename(ly):
                continue
            sev = "warning" if m.group("sev") == "warning" else "error"
            out.append(Diagnostic(int(m.group("line")) - 1, int(m.group("col")), m.group("msg"), sev))
        return out


_versions: dict[str, str | None] = {}


def lilypond_version(lilypond: str) -> str | None:
    """The installed LilyPond's version, e.g. "2.24.4" (for \\version in new files)."""
    if lilypond not in _versions:
        import re
        import subprocess
        try:
            out = subprocess.run([lilypond, "--version"], capture_output=True, text=True,
                                 timeout=20).stdout
            m = re.search(r"LilyPond (\d+\.\d+\.\d+)", out)
            _versions[lilypond] = m.group(1) if m else None
        except (OSError, subprocess.SubprocessError):
            _versions[lilypond] = None
    return _versions[lilypond]
