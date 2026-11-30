"""lilydesk as installed on Windows: frozen by PyInstaller, with Neovim and
LilyPond beside it (packaging/windows). Elsewhere these find nothing."""
from __future__ import annotations

import os
import sys

FROZEN = bool(getattr(sys, "frozen", False))


def app_dir() -> str:
    return os.path.dirname(os.path.abspath(sys.executable))


def bundled(*parts: str) -> str | None:
    """A file shipped beside the frozen app, if this is one and it's there."""
    if not FROZEN:
        return None
    p = os.path.join(app_dir(), *parts)
    return p if os.path.exists(p) else None


def restore_child_env() -> None:
    """Programs lilydesk starts (LilyPond, Neovim, Vim) get the library path
    as it was before PyInstaller pointed it at the frozen app's own
    libraries, which break them (Linux; Windows has no such variable)."""
    if not FROZEN:
        return
    for var in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        orig = os.environ.get(var + "_ORIG")
        if orig is not None:
            os.environ[var] = orig
        else:
            os.environ.pop(var, None)
