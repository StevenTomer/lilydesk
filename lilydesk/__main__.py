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
    ap.add_argument("--editor", choices=["nvim", "vim", "qt"], default="nvim",
                    help="nvim: embedded Neovim with your vimrc (default); vim: your own Vim 9 "
                         "in a terminal; qt: a Frescobaldi-style editor")
    ap.add_argument("--install-desktop", action="store_true",
                    help="add lilydesk to the desktop's application menu (Linux) and exit")
    opts = ap.parse_args()
    if opts.install_desktop:
        install_desktop(opts.editor)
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
    if opts.editor == "vim":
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
    win.show()
    sys.exit(app.exec())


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
