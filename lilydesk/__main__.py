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
    opts = ap.parse_args()

    app = QApplication(sys.argv[:1])
    app.setApplicationName("lilydesk")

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


if __name__ == "__main__":
    main()
