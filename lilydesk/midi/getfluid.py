"""Fetching the built-in synth for Windows, once, into lilydesk's data
folder: FluidSynth's own release build (LGPL-2.1) and the GeneralUser GS
soundfont (S. Christian Collins, free to use and pass on), each pinned to
a version and checked against its SHA-256.
"""
from __future__ import annotations

import hashlib
import io
import os
import platform
import shutil
import urllib.request
import zipfile

from .fluid import data_dir

FLUID_VERSION = "2.6.3"
_FLUID = "https://github.com/FluidSynth/fluidsynth/releases/download/v{v}/fluidsynth-v{v}-{a}-cpp11.zip"
FLUID_BUILDS = {      # Windows' machine name → (release build, SHA-256)
    "AMD64": ("win10-x64", "5522023a247de0e7d27c7678733d5abe7a591ef3b5fa400a520b8b50e0ae3791"),
    "x86": ("win10-x86", "912af7a33b132bb5c3d213f41050bbb4a3ce3637b8853e3ffd6304020137e1b5"),
    "ARM64": ("win11-arm64", "6e43f8cf3733551a104b6deb36fc8cc4b99e7fbf913ed1ae4142ea82d22bfb90"),
}
_GU = "https://raw.githubusercontent.com/mrbumpy409/GeneralUser-GS/684543d5e5efaef08d02be50dcda8d552478fa60/"
SOUNDFONT = (_GU + "GeneralUser-GS.sf2", "GeneralUser-GS.sf2",
             "9575028c7a1f589f5770fccc8cff2734566af40cd26ed836944e9a5152688cfe")
SOUNDFONT_LICENSE = _GU + "documentation/LICENSE.txt"
SIZES = "about 3 MB and 31 MB"


def fluid_dir() -> str:
    return os.path.join(data_dir(), "fluidsynth")


def soundfont_path() -> str:
    return os.path.join(data_dir(), "soundfonts", SOUNDFONT[1])


def _build() -> tuple[str, str]:
    m = platform.machine().upper()
    m = {"X86_64": "AMD64", "I386": "x86", "I686": "x86", "X86": "x86", "AARCH64": "ARM64"}.get(m, m)
    if m not in FLUID_BUILDS:
        raise OSError(f"no FluidSynth build for this machine ({platform.machine()})")
    return FLUID_BUILDS[m]


def _fetch(url: str, sha: str | None, progress=None, cancelled=None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "lilydesk"})
    out = io.BytesIO()
    with urllib.request.urlopen(req, timeout=30) as r:
        total = int(r.headers.get("Content-Length") or 0)
        while True:
            if cancelled is not None and cancelled():
                raise InterruptedError("cancelled")
            chunk = r.read(1 << 16)
            if not chunk:
                break
            out.write(chunk)
            if progress is not None:
                progress(out.tell(), total)
    data = out.getvalue()
    if sha and hashlib.sha256(data).hexdigest() != sha:
        raise OSError(f"{url.rsplit('/', 1)[-1]} isn't the expected file (its checksum differs)")
    return data


def install(progress=None, cancelled=None) -> tuple[str, str]:
    """Download what's missing; (FluidSynth's folder, the soundfont).
    progress(what, done, total) is called as it goes."""
    lib_dir, sf = fluid_dir(), soundfont_path()
    if not os.path.isfile(os.path.join(lib_dir, "libfluidsynth-3.dll")):
        build, sha = _build()
        url = _FLUID.format(v=FLUID_VERSION, a=build)
        data = _fetch(url, sha, progress and (lambda d, t: progress("FluidSynth", d, t)), cancelled)
        tmp = lib_dir + ".part"
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in z.namelist():
                base = os.path.basename(name)
                if "/bin/" in name and base.lower().endswith((".dll", ".exe")):
                    with open(os.path.join(tmp, base), "wb") as f:
                        f.write(z.read(name))
        shutil.rmtree(lib_dir, ignore_errors=True)
        os.replace(tmp, lib_dir)
    if not os.path.isfile(sf):
        url, _name, sha = SOUNDFONT
        data = _fetch(url, sha, progress and (lambda d, t: progress("the soundfont", d, t)), cancelled)
        os.makedirs(os.path.dirname(sf), exist_ok=True)
        try:
            lic = _fetch(SOUNDFONT_LICENSE, None)
            with open(os.path.join(os.path.dirname(sf), "GeneralUser-GS LICENSE.txt"), "wb") as f:
                f.write(lic)
        except OSError:
            pass
        with open(sf + ".part", "wb") as f:
            f.write(data)
        os.replace(sf + ".part", sf)
    return lib_dir, sf
