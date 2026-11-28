"""EditorBackend implemented with an embedded Neovim."""
from __future__ import annotations

import os
import shlex
from typing import Callable

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QGuiApplication

from ..document import DocumentMirror
from .backend import VIM_DIR, Diagnostic, EditorBackend, Hunk, ly_command
from .nvimgrid import NvimGridWidget
from .nvimrpc import NvimClient, NvimError, find_nvim

MUSIC_EXTENSIONS = (".ly", ".ily", ".lyi")


class _Signals(QObject):
    buffer_changed = pyqtSignal(int)     # current music buffer number (0 = none)
    exited = pyqtSignal(int)


class NvimBackend(EditorBackend):
    """Tracks every LilyPond buffer; the 'current' one is the music buffer
    the window shows. All EditorBackend calls act on the current buffer."""

    def __init__(self, files: list[str] | None = None, vimrc: str | None = None,
                 lilypond_vim_dir: str | None = None, cwd: str | None = None) -> None:
        super().__init__()
        self.signals = _Signals()
        self.client = NvimClient()
        self.client.notification.connect(self._on_notification)
        self.client.exited.connect(self.signals.exited.emit)
        self.client.request_handlers.update({
            "lily": self._on_lily,
            "clip_get": self._clip_get,
        })
        self.mirrors: dict[int, DocumentMirror] = {}
        self.names: dict[int, str] = {}
        self.buf = 0
        self._cursor = (0, 0)
        self._mode = "n"
        self._commands: dict[str, Callable[[list[str]], None]] = {}
        self._ns: dict[str, int] = {}

        app = QGuiApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.client.stop)
        self.client.start(find_nvim(), ["-u", os.path.join(VIM_DIR, "bootstrap.vim"),
                                        *(files or [])], cwd=cwd)
        chan, _info = self.client.call("nvim_get_api_info")
        self.client.call("nvim_set_var", "lilydesk_chan", chan)
        if vimrc:
            self.client.call("nvim_set_var", "lilydesk_vimrc", vimrc)
        if lilypond_vim_dir:
            self.client.call("nvim_set_var", "lilydesk_lilypond_vim", lilypond_vim_dir)
        self.client.call("nvim_set_var", "lilydesk_ly", ly_command())
        self.grid = NvimGridWidget(self.client)
        self.grid.attach()   # continues Neovim's startup (sources bootstrap.vim)
        # The file from the command line. Asynchronous: Neovim may be showing
        # a prompt (e.g. "swap file exists") that the user answers in the
        # grid first; until then API requests wait.
        self.client.request("nvim_get_current_buf",
                            callback=lambda err, b: err or self._check_buffer(b))

    # -- music buffers -------------------------------------------------------
    @staticmethod
    def _bufnr(b) -> int:
        # Buffers arrive as msgpack ExtType(code, packed int).
        if isinstance(b, int):
            return b
        return msgpack_ext_int(b)

    def _check_buffer(self, buf, name: str | None = None) -> None:
        buf = self._bufnr(buf)
        try:
            if name is None:
                name = self.client.call("nvim_buf_get_name", buf)
            ft = self.client.call("nvim_get_option_value", "filetype", {"buf": buf})
        except NvimError:
            # Gone already: netrw (:e on a directory) and some plugins make
            # buffers that are wiped before we get to ask about them.
            return
        is_music = ft == "lilypond" or name.lower().endswith(MUSIC_EXTENSIONS)
        if is_music and buf not in self.mirrors:
            self.mirrors[buf] = DocumentMirror("")
            self.client.call("nvim_buf_attach", buf, True, {})
        if buf in self.mirrors:
            self.names[buf] = name
            if buf != self.buf:
                self.buf = buf
                self.signals.buffer_changed.emit(buf)

    @property
    def mirror(self) -> DocumentMirror | None:
        return self.mirrors.get(self.buf)

    def path(self) -> str:
        return self.names.get(self.buf, "")

    # -- notifications ------------------------------------------------------
    def _on_notification(self, method: str, params: list) -> None:
        if method == "redraw":
            self.grid.redraw(params)
        elif method == "nvim_buf_lines_event":
            buf, tick, first, last, lines, _more = params
            buf = self._bufnr(buf)
            m = self.mirrors.get(buf)
            if m is None or tick is None:
                return
            if last == -1:       # initial content / full reload
                m.lines = list(lines) or [""]
                m.tick = tick
                m._log.clear()
            else:
                m.on_lines(first, last, list(lines), tick)
            if buf == self.buf:
                self._emit_lines(first, last, list(lines), tick)
        elif method == "nvim_buf_detach_event":
            buf = self._bufnr(params[0])
            self.mirrors.pop(buf, None)
        elif method == "bufenter":
            self._check_buffer(params[0], params[1])
        elif method == "cursor":
            buf, line, col = params
            if self._bufnr(buf) == self.buf:
                self._cursor = (line, col)
                self._emit_cursor(line, col)
        elif method == "mode":
            self._mode = params[0]
            for f in self.on_mode:
                f(self._mode)
        elif method == "saved":
            buf, path = params
            if self._bufnr(buf) in self.mirrors:
                self.names[self._bufnr(buf)] = path
                for f in self.on_saved:
                    f(path)
        elif method == "clip_set":
            reg, lines, regtype = params
            text = "\n".join(lines) + ("\n" if regtype == "V" else "")
            cb = QGuiApplication.clipboard()
            mode = cb.Mode.Selection if reg == "*" and cb.supportsSelection() else cb.Mode.Clipboard
            cb.setText(text, mode)

    def _clip_get(self, params):
        reg = params[0]
        cb = QGuiApplication.clipboard()
        mode = cb.Mode.Selection if reg == "*" and cb.supportsSelection() else cb.Mode.Clipboard
        text = cb.text(mode)
        if text.endswith("\n"):
            return [text[:-1].split("\n"), "V"]
        return [text.split("\n"), "v"]

    def _on_lily(self, params):
        # The command line as typed (<q-args>), split like a shell would, so
        # :Lily header title "Minuet in G" gives one argument for the title.
        raw = params[0]
        args = shlex.split(raw) if isinstance(raw, str) else [str(a) for a in raw]
        if not args:
            raise ValueError("usage: :Lily <op> [args]")
        name, rest = args[0], args[1:]
        if name not in self._commands:
            raise ValueError(f"unknown :Lily op '{name}'")
        # :'<,'>Lily … — the visual selection it was given.
        sel = params[1] if len(params) > 1 else None
        self._req_sel = (tuple(sel[0]), tuple(sel[1])) if sel else None
        try:
            return self._commands[name](rest)
        finally:
            self._req_sel = None

    # -- EditorBackend --------------------------------------------------------
    def text(self) -> str:
        m = self.mirror
        return m.text if m else ""

    def _bytecol(self, line: int, col: int) -> int:
        m = self.mirror
        if not m or line >= len(m.lines):
            return col
        return len(m.lines[line][:col].encode("utf-8"))

    def _charcol(self, line: int, bcol: int) -> int:
        m = self.mirror
        if not m or line >= len(m.lines):
            return bcol
        return len(m.lines[line].encode("utf-8")[:bcol].decode("utf-8", errors="ignore"))

    def apply_edits(self, hunks: list[Hunk], undo_label: str = "") -> None:
        m = self.mirror
        if not m or not hunks:
            return
        packed = []
        for h in sorted(hunks, key=lambda h: h.start, reverse=True):
            l0, c0 = m.position(h.start)
            l1, c1 = m.position(h.end)
            packed.append([l0, self._bytecol(l0, c0), l1, self._bytecol(l1, c1),
                           h.text.split("\n")])
        self.client.lua("lilydesk_apply(...)", self.buf, packed)

    def open_file(self, path: str) -> None:
        name = self.client.call("nvim_call_function", "fnameescape", [path])
        self.client.request("nvim_command", "confirm edit " + name)

    def undo(self) -> None:
        self.client.call("nvim_command", "undo")

    def redo(self) -> None:
        self.client.call("nvim_command", "redo")

    def cursor(self):
        return self._cursor

    def set_cursor(self, line: int, col: int) -> None:
        # Put the cursor there: in visual mode, moving it would stretch the
        # selection instead (and the next edit would act on all of it).
        if self._mode in ("v", "V", "\x16", "s", "S", "\x13"):
            self.client.call("nvim_command", "normal! \x1b")
            self._mode = "n"
        self.client.call("nvim_win_set_cursor", 0, [line + 1, self._bytecol(line, col)])
        self._cursor = (line, col)
        self._emit_cursor(line, col)

    def selection(self):
        if getattr(self, "_req_sel", None):
            return self._req_sel
        if self._mode not in ("v", "V", "\x16"):
            return None
        a = self.client.call("nvim_call_function", "getcharpos", ["v"])
        b = self.client.call("nvim_call_function", "getcharpos", ["."])
        pa, pb = (a[1] - 1, a[2] - 1), (b[1] - 1, b[2] - 1)
        return (min(pa, pb), max(pa, pb))

    def set_selection(self, a, b) -> None:
        self.client.lua(
            "local a, b = ...\n"
            "vim.cmd('normal! \\27')\n"
            "vim.api.nvim_win_set_cursor(0, {a[1] + 1, a[2]})\n"
            "vim.cmd('normal! v')\n"
            "vim.api.nvim_win_set_cursor(0, {b[1] + 1, b[2]})",
            [a[0], self._bytecol(*a)], [b[0], self._bytecol(*b)])

    def _namespace(self, ns: str) -> int:
        if ns not in self._ns:
            self._ns[ns] = self.client.call("nvim_create_namespace", "lilydesk_" + ns)
        return self._ns[ns]

    def highlight(self, ns, ranges, style) -> None:
        nsid = self._namespace(ns)
        packed = [[a[0], self._bytecol(*a), b[0], self._bytecol(*b)] for a, b in ranges]
        self.client.lua(
            "local buf, ns, ranges, hl = ...\n"
            "vim.api.nvim_buf_clear_namespace(buf, ns, 0, -1)\n"
            "for _, r in ipairs(ranges) do\n"
            "  pcall(vim.api.nvim_buf_set_extmark, buf, ns, r[1], r[2],"
            " {end_row = r[3], end_col = r[4], hl_group = hl, priority = 200})\n"
            "end", self.buf, nsid, packed, style)

    def clear(self, ns) -> None:
        if self.buf:
            self.client.request("nvim_buf_clear_namespace", self.buf, self._namespace(ns), 0, -1)

    def show_diagnostics(self, diagnostics: list[Diagnostic]) -> None:
        items = [{"lnum": d.line, "col": self._bytecol(d.line, d.col), "message": d.message,
                  "severity": 1 if d.severity == "error" else 2} for d in diagnostics]
        self.client.lua(
            "local buf, ns, items = ...\n"
            "vim.diagnostic.set(ns, buf, items)\n"
            "local qf = {}\n"
            "for _, d in ipairs(items) do\n"
            "  qf[#qf + 1] = {bufnr = buf, lnum = d.lnum + 1, col = d.col + 1,"
            " text = d.message, type = d.severity == 1 and 'E' or 'W'}\n"
            "end\n"
            "vim.fn.setqflist({}, 'r', {title = 'LilyPond', items = qf})",
            self.buf, self._namespace("diagnostics"), items)

    def register_command(self, name, callback) -> None:
        self._commands[name] = callback
        self.client.request("nvim_set_var", "lilydesk_ops", sorted(self._commands))

    def widget(self):
        return self.grid

    def focus(self) -> None:
        self.grid.setFocus()

    def command(self, cmd: str) -> None:
        # nvim_input (not nvim_command) so it runs like typed keys, even from
        # insert mode, and any prompt (e.g. :confirm) appears in the grid.
        self.client.request("nvim_input", "<C-\\><C-n>:" + cmd.replace("<", "<lt>") + "<CR>")

    def request_close(self) -> bool:
        # Like gvim: :confirm qa asks about unsaved buffers and removes swap
        # files; the window closes when Neovim exits.
        self.command("confirm qa")
        return False

    def quit(self, timeout_ms: int = 3000) -> None:
        """Ask Neovim to quit (discarding nothing: fails if buffers are modified),
        killing it only if it does not exit in time."""
        if self.client.proc.state() == self.client.proc.ProcessState.NotRunning:
            return
        self.client.request("nvim_command", "qa")
        if not self.client.proc.waitForFinished(timeout_ms):
            self.client.stop()

    def stop(self) -> None:
        """Quit without saving (tests, emergencies): :qa! removes swap files."""
        if self.client.proc.state() != self.client.proc.ProcessState.NotRunning:
            self.client.request("nvim_command", "qa!")
            if not self.client.proc.waitForFinished(3000):
                self.client.stop()


def msgpack_ext_int(ext) -> int:
    import msgpack
    return msgpack.unpackb(ext.data)
