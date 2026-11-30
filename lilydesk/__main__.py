"""lilydesk [files...] — LilyPond editing in your own Vim, beside the score."""
import argparse
import os
import sys

from PyQt6.QtWidgets import QApplication


def main():
    ap = argparse.ArgumentParser(prog="lilydesk")
    ap.add_argument("files", nargs="*")
    ap.add_argument("--vimrc", help="vimrc to load instead of ~/.vimrc")
    ap.add_argument("--lilypond", help="LilyPond executable")
    ap.add_argument("--editor", choices=EDITORS,
                    help="nvim: embedded Neovim with your vimrc; vim: your own Vim 9 in a terminal; "
                         "qt: a standard (Frescobaldi-style) editor, no Vim. Default: as chosen in "
                         "View ▸ Editor (Neovim at first)")
    ap.add_argument("--install-desktop", action="store_true",
                    help="add lilydesk to the desktop's application menu (Linux) and exit")
    ap.add_argument("--check", metavar="REPORT", help=argparse.SUPPRESS)   # the installer's self-test
    opts = ap.parse_args()
    from .frozen import restore_child_env
    restore_child_env()
    if opts.check:
        sys.exit(self_check(opts.check))
    if opts.install_desktop:
        install_desktop(opts.editor or "nvim")
        return

    # PyQt6 aborts the process on an exception escaping a slot unless an
    # excepthook is set: report it and keep the editor (and unsaved work) alive.
    def excepthook(kind, value, tb):
        import traceback
        traceback.print_exception(kind, value, tb)
    sys.excepthook = excepthook

    app = QApplication(sys.argv[:1])
    app.setApplicationName("lilydesk")
    app.setOrganizationName("lilydesk")

    from .mainwindow import MainWindow
    from .render import RenderService, lilypond_vim_dir

    render = RenderService(opts.lilypond)
    from PyQt6.QtCore import QSettings
    editor = opts.editor or QSettings().value("editor", "nvim", type=str)
    if editor not in EDITORS:
        editor = "nvim"
    fallback = None
    if editor in ("nvim", "vim") and not editor_available(editor):
        fallback = (f"{'Neovim' if editor == 'nvim' else 'Vim 9'} isn't installed, so this is the "
                    "standard editor (View ▸ Editor)")
        editor = "qt"
    if editor == "vim":
        from .editor.vimterm import VimTermBackend
        backend = VimTermBackend([os.path.abspath(f) for f in opts.files], vimrc=opts.vimrc,
                                 lilypond_vim_dir=lilypond_vim_dir(render.lilypond))
    elif opts.editor == "qt":
        from .editor.qttext import QtTextBackend
        backend = QtTextBackend(os.path.abspath(opts.files[0]) if opts.files else None)
    else:
        from .editor.nvimbackend import NvimBackend
        backend = NvimBackend([os.path.abspath(f) for f in opts.files], vimrc=opts.vimrc,
                              lilypond_vim_dir=lilypond_vim_dir(render.lilypond))
    win = MainWindow(backend, render)
    win.editor_kind = editor
    win.mark_editor()
    win.show()
    if fallback:
        win.status.setText(fallback)
    code = app.exec()
    restart = getattr(win, "restart_args", None)
    if restart is not None:
        from PyQt6.QtCore import QProcess
        from .frozen import FROZEN
        prog, args = (sys.executable, restart) if FROZEN else (sys.executable, ["-m", "lilydesk", *restart])
        QProcess.startDetached(prog, args)
    sys.exit(code)


EDITORS = ["nvim", "vim", "qt"]
EDITOR_NAMES = {"nvim": "Neovim", "vim": "Vim 9 (in a terminal)", "qt": "Standard editor (no Vim)"}


def editor_available(editor: str) -> bool:
    import shutil
    if editor == "nvim":
        from .editor.nvimrpc import find_nvim
        exe = find_nvim()
    elif editor == "vim":
        from .editor.vimterm import find_vim
        exe = find_vim()
    else:
        return True
    return os.path.isfile(exe) or shutil.which(exe) is not None


def self_check(report: str) -> int:
    """Checks an installed lilydesk without a window (CI runs it on the
    Windows installer's result): its files, the bundled LilyPond (engraving
    a note), Neovim, python-ly, and the modules it needs. Writes one line
    per check to `report`; 0 if all passed."""
    import subprocess
    import tempfile
    lines, failed = [], 0

    def check(name, fn):
        nonlocal failed
        try:
            lines.append(f"ok   {name}: {fn()}")
        except Exception as e:
            failed += 1
            lines.append(f"FAIL {name}: {type(e).__name__}: {e}")

    def run(cmd, **kw):
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **kw)
        if r.returncode != 0:
            raise RuntimeError((r.stdout + r.stderr).strip()[-400:])
        return (r.stdout + r.stderr).strip()

    from . import frozen
    from .render import find_lilypond
    check("frozen", lambda: f"{frozen.FROZEN} in {frozen.app_dir()}")

    def files():
        from .editor.backend import VIM_DIR
        here = os.path.dirname(os.path.abspath(__file__))
        need = [os.path.join(VIM_DIR, "lilydesk_vim.vim"), os.path.join(VIM_DIR, "bootstrap.vim"),
                os.path.join(here, "lyfiles", "changepitch.ly")]
        missing = [p for p in need if not os.path.isfile(p)]
        if missing:
            raise FileNotFoundError(", ".join(missing))
        return f"{len(need)} found"
    check("data files", files)
    lp = find_lilypond()
    check("LilyPond", lambda: lp + ": " + run([lp, "--version"]).splitlines()[0])

    def engrave():
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "t.ly"), "w") as f:
            f.write("\\relative c' { c4 d e f }\n")
        run([lp, "-s", "-o", os.path.join(d, "t"), os.path.join(d, "t.ly")], cwd=d)
        if not os.path.isfile(os.path.join(d, "t.pdf")):
            raise FileNotFoundError("no PDF")
        return "a PDF"
    check("engraving", engrave)

    def importer():
        from .edit.importer import tool
        return " ".join(tool(lp, "midi2ly"))
    check("midi2ly", importer)

    def nvim():
        from .editor.nvimrpc import find_nvim
        exe = find_nvim()
        return exe + ": " + run([exe, "--version"]).splitlines()[0]
    check("Neovim", nvim)

    def ly():
        from .editor.backend import ly_command
        return " ".join(ly_command()) + ": " + run(ly_command() + ["--version"]).splitlines()[0]
    check("python-ly (ly)", ly)

    def modules():
        import fitz  # noqa: F401
        import qpageview  # noqa: F401
        from PyQt6 import QtWidgets  # noqa: F401
        names = ["fitz", "qpageview", "PyQt6"]
        if os.name == "nt":
            import winpty  # noqa: F401
            names.append("winpty")
        return ", ".join(names)
    check("modules", modules)

    def vim():
        from .editor.vimterm import find_vim
        exe = find_vim()
        return exe + (" (found)" if os.path.isfile(exe) else " (not installed: optional)")
    check("Vim 9", vim)
    with open(report, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return 1 if failed else 0


def install_desktop(editor: str) -> None:
    """Write ~/.local/share/applications/lilydesk.desktop (freedesktop menus)."""
    import shlex
    folder = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")),
                          "applications")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "lilydesk.desktop")
    cmd = " ".join(shlex.quote(a) for a in (sys.executable, "-m", "lilydesk", "--editor", editor))
    with open(path, "w", encoding="utf-8") as f:
        f.write("[Desktop Entry]\nType=Application\nName=lilydesk\n"
                "Comment=LilyPond in your own Vim, beside the score\n"
                f"Exec={cmd} %F\nIcon=accessories-text-editor\nTerminal=false\n"
                "Categories=AudioVideo;Audio;Music;\n"
                "MimeType=text/x-lilypond;\n")
    print(f"Wrote {path}")


if __name__ == "__main__":
    main()
