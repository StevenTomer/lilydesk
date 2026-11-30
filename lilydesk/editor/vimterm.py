"""EditorBackend running the user's own Vim (vim / vim.exe) in a terminal.

The terminal is pyte (a VT100/xterm emulator in Python) drawn by a QWidget,
on a pty (ptyprocess on Linux/macOS, pywinpty's ConPTY on Windows). Vim
loads its vimrc untouched; lilydesk_vim.vim (sourced with -S) connects back
over Vim's JSON channel to a local TCP socket guarded by a token.
"""
from __future__ import annotations

import codecs
import json
import os
import secrets
import shlex
import shutil
import threading
from typing import Callable

import pyte
from PyQt6.QtCore import QObject, QPointF, QRectF, QSize, QSocketNotifier, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter
from PyQt6.QtNetwork import QHostAddress, QTcpServer, QTcpSocket
from PyQt6.QtWidgets import QWidget

from ..document import DocumentMirror
from .backend import FORMAT_PLUGIN_DIR, VIM_DIR, Diagnostic, EditorBackend, Hunk, ly_command, vim_list
from .nvimgrid import DEFAULT_FONT


# xterm's palette for the 16 named colours pyte reports.
_NAMED = {
    "black": "000000", "red": "cd0000", "green": "00cd00", "brown": "cdcd00",
    "blue": "0000ee", "magenta": "cd00cd", "cyan": "00cdcd", "white": "e5e5e5",
    "brightblack": "7f7f7f", "brightred": "ff0000", "brightgreen": "00ff00",
    "brightbrown": "ffff00", "brightyellow": "ffff00", "brightblue": "5c5cff",
    "brightmagenta": "ff00ff", "brightcyan": "00ffff", "brightwhite": "ffffff",
    "yellow": "cdcd00",
}
DEFAULT_FG, DEFAULT_BG = "d0d0d0", "000000"


class _Screen(pyte.Screen):
    """pyte screen whose replies (cursor position reports…) go to the pty."""
    reply: Callable[[str], None] = lambda self, s: None

    def write_process_input(self, data):
        self.reply(data)

    def select_graphic_rendition(self, *attrs, private=False):
        # Vim 9 queries the terminal with private CSI … m sequences
        # (modifyOtherKeys); pyte passes private= and then fails on it.
        if not private:
            super().select_graphic_rendition(*attrs)


def find_vim() -> str:
    """Vim 9: on PATH; on Windows the vim.exe of an installed Vim (its
    installer puts only vim.bat, a launcher, on PATH)."""
    if os.name != "nt":
        return shutil.which("vim") or "vim"
    import glob
    hits = []
    for root in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 r"C:\tools", os.path.expanduser(r"~\scoop\apps\vim\current")):
        hits += glob.glob(os.path.join(root, "Vim", "vim[0-9]*", "vim.exe"))
        hits += glob.glob(os.path.join(root, "vim[0-9]*", "vim.exe"))
        hits += glob.glob(os.path.join(root, "vim.exe"))
    exe = shutil.which("vim.exe")
    if exe and not hits:
        return exe
    return sorted(hits)[-1] if hits else (exe or "vim.exe")


# -- the pty ---------------------------------------------------------------------

class _Pty(QObject):
    data = pyqtSignal(bytes)
    exited = pyqtSignal(int)

    def __init__(self, argv: list[str], env: dict, rows: int, cols: int, cwd: str | None):
        super().__init__()
        self._thread = None
        if os.name == "nt":   # pragma: no cover - Windows: ConPTY via pywinpty
            from winpty import PtyProcess
            self.proc = PtyProcess.spawn(argv, env=env, dimensions=(rows, cols), cwd=cwd)
            self._thread = threading.Thread(target=self._pump, daemon=True)
            self._thread.start()
        else:
            from ptyprocess import PtyProcess
            self.proc = PtyProcess.spawn(argv, env=env, dimensions=(rows, cols), cwd=cwd)
            self.notifier = QSocketNotifier(self.proc.fd, QSocketNotifier.Type.Read, self)
            self.notifier.activated.connect(self._read)

    def _read(self):
        try:
            chunk = os.read(self.proc.fd, 65536)
        except OSError:
            chunk = b""
        if chunk:
            self.data.emit(chunk)
        else:
            self.notifier.setEnabled(False)
            QTimer.singleShot(0, lambda: self.exited.emit(0))

    def _pump(self):  # pragma: no cover - Windows
        while True:
            try:
                s = self.proc.read(65536)
            except EOFError:
                break
            if s:
                self.data.emit(s.encode("utf-8") if isinstance(s, str) else s)
        self.exited.emit(0)

    def write(self, b: bytes):
        try:
            if os.name == "nt":  # pragma: no cover
                self.proc.write(b.decode("utf-8", errors="replace"))
            else:
                os.write(self.proc.fd, b)
        except (OSError, EOFError):
            pass   # Vim has exited

    def resize(self, rows: int, cols: int):
        try:
            self.proc.setwinsize(rows, cols)
        except Exception:
            pass

    def alive(self) -> bool:
        return self.proc.isalive()

    def kill(self):
        # Stop watching the fd first: a notifier firing on a closed pty after
        # its owner is gone crashes Qt.
        n = getattr(self, "notifier", None)
        if n is not None:
            n.setEnabled(False)
            n.activated.disconnect()
        try:
            self.proc.close(force=True)
        except Exception:
            pass


# -- the terminal widget ----------------------------------------------------------

_KEYS = {
    Qt.Key.Key_Up: "A", Qt.Key.Key_Down: "B", Qt.Key.Key_Right: "C", Qt.Key.Key_Left: "D",
    Qt.Key.Key_Home: "H", Qt.Key.Key_End: "F",
}
_TILDE = {Qt.Key.Key_Insert: 2, Qt.Key.Key_Delete: 3, Qt.Key.Key_PageUp: 5, Qt.Key.Key_PageDown: 6,
          Qt.Key.Key_F5: 15, Qt.Key.Key_F6: 17, Qt.Key.Key_F7: 18, Qt.Key.Key_F8: 19,
          Qt.Key.Key_F9: 20, Qt.Key.Key_F10: 21, Qt.Key.Key_F11: 23, Qt.Key.Key_F12: 24}
_SS3 = {Qt.Key.Key_F1: "P", Qt.Key.Key_F2: "Q", Qt.Key.Key_F3: "R", Qt.Key.Key_F4: "S"}


def key_to_xterm(ev, app_cursor: bool) -> bytes | None:
    """A Qt key press as the bytes an xterm sends."""
    key = Qt.Key(ev.key())
    m = ev.modifiers()
    shift = bool(m & Qt.KeyboardModifier.ShiftModifier)
    alt = bool(m & Qt.KeyboardModifier.AltModifier)
    ctrl = bool(m & Qt.KeyboardModifier.ControlModifier)
    mod = 1 + shift + 2 * alt + 4 * ctrl
    if key in _KEYS:
        c = _KEYS[key]
        if mod > 1:
            return f"\x1b[1;{mod}{c}".encode()
        return (f"\x1bO{c}" if app_cursor and key not in (Qt.Key.Key_Home, Qt.Key.Key_End)
                else f"\x1b[{c}").encode()
    if key in _TILDE:
        n = _TILDE[key]
        return (f"\x1b[{n};{mod}~" if mod > 1 else f"\x1b[{n}~").encode()
    if key in _SS3:
        return (f"\x1b[1;{mod}{_SS3[key]}" if mod > 1 else f"\x1bO{_SS3[key]}").encode()
    if key == Qt.Key.Key_Backtab or (key == Qt.Key.Key_Tab and shift):
        return b"\x1b[Z"
    simple = {Qt.Key.Key_Return: b"\r", Qt.Key.Key_Enter: b"\r", Qt.Key.Key_Backspace: b"\x7f",
              Qt.Key.Key_Tab: b"\t", Qt.Key.Key_Escape: b"\x1b"}
    if key in simple:
        return (b"\x1b" if alt else b"") + simple[key]
    text = ev.text()
    if ctrl:
        if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            b = bytes([key - Qt.Key.Key_A + 1])
        elif key == Qt.Key.Key_Space or key == Qt.Key.Key_2:
            b = b"\x00"
        elif key == Qt.Key.Key_BracketLeft:
            b = b"\x1b"
        elif key == Qt.Key.Key_Backslash:
            b = b"\x1c"
        elif key == Qt.Key.Key_BracketRight:
            b = b"\x1d"
        elif key == Qt.Key.Key_6:
            b = b"\x1e"
        elif key in (Qt.Key.Key_Minus, Qt.Key.Key_Underscore):
            b = b"\x1f"
        else:
            b = text.encode() if text else None
        return (b"\x1b" + b) if (b and alt) else b
    if text:
        return (b"\x1b" if alt else b"") + text.encode("utf-8")
    return None


class TerminalWidget(QWidget):
    exited = pyqtSignal(int)

    def __init__(self, argv: list[str], env: dict, cwd: str | None = None, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.insert_mode = False
        f = QFont(DEFAULT_FONT[0])
        f.setPointSizeF(DEFAULT_FONT[1])
        f.setStyleHint(QFont.StyleHint.TypeWriter)
        f.setFixedPitch(True)
        self.font_ = f
        fm = QFontMetricsF(f)
        self.cw, self.ch, self.ascent = fm.horizontalAdvance("M"), max(1.0, round(fm.height())), fm.ascent()
        self.bold_font = QFont(f)
        self.bold_font.setBold(True)
        rows, cols = 40, 100
        self.screen = _Screen(cols, rows)
        self.screen.reply = lambda s: self.pty.write(s.encode())
        self.stream = pyte.Stream(self.screen)
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.pty = _Pty(argv, env, rows, cols, cwd)
        self.pty.data.connect(self._feed)
        self.pty.exited.connect(self.exited.emit)
        self._mouse_btn = None
        self._resize_timer = QTimer(self, singleShot=True, interval=30)
        self._resize_timer.timeout.connect(self._apply_resize)
        self._paint_timer = QTimer(self, singleShot=True, interval=8)
        self._paint_timer.timeout.connect(self.update)

    def sizeHint(self):
        return QSize(int(self.cw * 90), int(self.ch * 40))

    def _feed(self, data: bytes):
        try:
            self.stream.feed(self.decoder.decode(data))
        except Exception as e:  # an escape sequence pyte can't handle: skip it, keep going
            import sys
            print(f"[terminal] {type(e).__name__}: {e}", file=sys.stderr)
        if not self._paint_timer.isActive():
            self._paint_timer.start()

    def resizeEvent(self, ev):
        self._resize_timer.start()
        super().resizeEvent(ev)

    def _apply_resize(self):
        rows = max(2, int(self.height() // self.ch))
        cols = max(10, int(self.width() // self.cw))
        if (rows, cols) != (self.screen.lines, self.screen.columns):
            self.screen.resize(rows, cols)
            self.pty.resize(rows, cols)

    # -- painting ----------------------------------------------------------------
    @staticmethod
    def _color(c: str, default: str) -> QColor:
        if c == "default":
            c = default
        return QColor("#" + _NAMED.get(c, c if len(c) == 6 else default))

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), self._color("default", DEFAULT_BG))
        cw, ch = self.cw, self.ch
        buf = self.screen.buffer
        for r in range(self.screen.lines):
            line = buf[r]
            y = r * ch
            c = 0
            cols = self.screen.columns
            while c < cols:
                ch0 = line[c]
                key = (ch0.fg, ch0.bg, ch0.bold, ch0.reverse, ch0.underscore, ch0.italics)
                start = c
                text = []
                while c < cols:
                    x = line[c]
                    if (x.fg, x.bg, x.bold, x.reverse, x.underscore, x.italics) != key:
                        break
                    text.append(x.data or " ")
                    c += 1
                fg, bg = self._color(ch0.fg, DEFAULT_FG), self._color(ch0.bg, DEFAULT_BG)
                if ch0.reverse:
                    fg, bg = bg, fg
                rect = QRectF(start * cw, y, (c - start) * cw, ch)
                p.fillRect(rect, bg)
                run = "".join(text)
                if run.strip():
                    p.setFont(self.bold_font if ch0.bold else self.font_)
                    p.setPen(fg)
                    if run.isascii():
                        p.drawText(QPointF(rect.x(), y + self.ascent), run)
                    else:
                        for i, t in enumerate(text):
                            if t.strip():
                                p.drawText(QPointF(rect.x() + i * cw, y + self.ascent), t)
                if ch0.underscore:
                    p.setPen(fg)
                    p.drawLine(QPointF(rect.x(), y + ch - 1), QPointF(rect.right(), y + ch - 1))
        cur = self.screen.cursor
        if not cur.hidden and 0 <= cur.y < self.screen.lines and 0 <= cur.x < self.screen.columns:
            x, y = cur.x * cw, cur.y * ch
            under = buf[cur.y][cur.x]
            color = self._color(under.fg, DEFAULT_FG)
            if not self.hasFocus():
                p.setPen(color)
                p.drawRect(QRectF(x, y, cw - 1, ch - 1))
            elif self.insert_mode:
                p.fillRect(QRectF(x, y, max(2.0, cw / 6), ch), color)
            else:
                p.fillRect(QRectF(x, y, cw, ch), color)
                if under.data.strip():
                    p.setFont(self.bold_font if under.bold else self.font_)
                    p.setPen(self._color(under.bg, DEFAULT_BG))
                    p.drawText(QPointF(x, y + self.ascent), under.data)

    # -- input --------------------------------------------------------------------
    def event(self, ev):
        if ev.type() == ev.Type.KeyPress and ev.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.keyPressEvent(ev)
            return True
        return super().event(ev)

    def keyPressEvent(self, ev):
        b = key_to_xterm(ev, app_cursor=(1 << 5) in self.screen.mode)
        if b:
            self.pty.write(b)
        ev.accept()

    def inputMethodEvent(self, ev):
        if ev.commitString():
            self.pty.write(ev.commitString().encode("utf-8"))
        ev.accept()

    def focusInEvent(self, ev):
        if (1004 << 5) in self.screen.mode:
            self.pty.write(b"\x1b[I")
        self.update()
        super().focusInEvent(ev)

    def focusOutEvent(self, ev):
        if (1004 << 5) in self.screen.mode:
            self.pty.write(b"\x1b[O")
        self.update()
        super().focusOutEvent(ev)

    def _mouse(self, ev, button: int, release=False, motion=False):
        if not any(m << 5 in self.screen.mode for m in (1000, 1002, 1003)):
            return
        col = max(0, min(self.screen.columns - 1, int(ev.position().x() // self.cw))) + 1
        row = max(0, min(self.screen.lines - 1, int(ev.position().y() // self.ch))) + 1
        m = ev.modifiers()
        b = button + (4 if m & Qt.KeyboardModifier.ShiftModifier else 0) \
            + (8 if m & Qt.KeyboardModifier.AltModifier else 0) \
            + (16 if m & Qt.KeyboardModifier.ControlModifier else 0) + (32 if motion else 0)
        if (1006 << 5) in self.screen.mode:
            self.pty.write(f"\x1b[<{b};{col};{row}{'m' if release else 'M'}".encode())
        else:
            self.pty.write(b"\x1b[M" + bytes([32 + (3 if release else b), 32 + min(col, 223), 32 + min(row, 223)]))

    _BTN = {Qt.MouseButton.LeftButton: 0, Qt.MouseButton.MiddleButton: 1, Qt.MouseButton.RightButton: 2}

    def mousePressEvent(self, ev):
        self.setFocus()
        b = self._BTN.get(ev.button())
        if b is not None:
            self._mouse_btn = b
            self._mouse(ev, b)

    def mouseMoveEvent(self, ev):
        if self._mouse_btn is not None:
            self._mouse(ev, self._mouse_btn, motion=True)

    def mouseReleaseEvent(self, ev):
        if self._mouse_btn is not None:
            self._mouse(ev, self._mouse_btn, release=True)
            self._mouse_btn = None

    def mouseDoubleClickEvent(self, ev):
        self.mousePressEvent(ev)

    def wheelEvent(self, ev):
        d = ev.angleDelta().y()
        for _ in range(max(1, abs(d) // 120)):
            self._mouse(ev, 64 if d > 0 else 65)


# -- the channel ----------------------------------------------------------------

class _Signals(QObject):
    buffer_changed = pyqtSignal(int)
    exited = pyqtSignal(int)


class VimTermBackend(EditorBackend):
    def __init__(self, files: list[str] | None = None, vim: str | None = None,
                 cwd: str | None = None, vimrc: str | None = None,
                 extra_args: list[str] | None = None,
                 lilypond_vim_dir: str | None = None) -> None:
        super().__init__()
        self.signals = _Signals()
        self.mirrors: dict[int, DocumentMirror] = {}
        self.names: dict[int, str] = {}
        self.buf = 0
        self._cursor = (0, 0)
        self._mode = "n"
        self._commands: dict[str, Callable[[list[str]], object]] = {}
        self._batch: list | None = None       # actions collected during a :Lily request
        self._req_sel = None
        self._next_id = -1
        self._responses: dict[int, object] = {}
        self._pending: list = []
        self._in_wait = 0
        self._sock: QTcpSocket | None = None
        self._buf_data = ""
        self._decoder = json.JSONDecoder()
        self.token = secrets.token_hex(16)

        self.server = QTcpServer()
        self.server.listen(QHostAddress.SpecialAddress.LocalHost, 0)
        self.server.newConnection.connect(self._accept)
        vim = vim or find_vim()
        # LilyPond's own Vim files (syntax, indent), added before the vimrc runs.
        rtp = []
        for d in ([lilypond_vim_dir] if lilypond_vim_dir else []) + [FORMAT_PLUGIN_DIR]:
            rtp += ["--cmd", "set runtimepath+=" + d.replace("\\", "\\\\").replace(" ", "\\ ").replace(",", "\\,")]
        rtp += ["--cmd", f"let g:lilydesk_ly = {vim_list(ly_command())}"]
        argv = [vim, *(["-u", vimrc] if vimrc else []), *(extra_args or []), *rtp,
                "--cmd", f"let g:lilydesk_port = {self.server.serverPort()}"
                              f" | let g:lilydesk_token = '{self.token}'",
                "-S", os.path.join(VIM_DIR, "lilydesk_vim.vim"), *(files or [])]
        env = dict(os.environ, TERM="xterm-256color", COLORTERM="truecolor")
        self.term = TerminalWidget(argv, env, cwd)
        self.term.exited.connect(self.signals.exited.emit)

    # -- channel plumbing ------------------------------------------------------
    def _accept(self):
        sock = self.server.nextPendingConnection()
        if self._sock is not None:          # one Vim only
            sock.close()
            return
        self._sock = sock
        self._authed = False
        sock.readyRead.connect(self._read)

    def _read(self):
        if self._sock is None:
            return
        self._buf_data += bytes(self._sock.readAll()).decode("utf-8", errors="replace")
        while True:
            s = self._buf_data.lstrip()
            if not s:
                self._buf_data = ""
                return
            try:
                msg, end = self._decoder.raw_decode(s)
            except json.JSONDecodeError:
                self._buf_data = s
                return          # incomplete: wait for more
            self._buf_data = s[end:]
            self._dispatch(msg)

    def _send(self, obj) -> None:
        if self._sock is not None:
            self._sock.write(json.dumps(obj).encode("utf-8"))
            self._sock.flush()

    def _call(self, func: str, *args, wait: bool = True, timeout_ms: int = 5000):
        """Ask Vim to call a function; with wait, return its result."""
        if self._sock is None:
            return None
        if not wait:                      # no number: Vim sends no answer
            self._send(["call", func, list(args)])
            return None
        msg_id = self._next_id
        self._next_id -= 1
        self._send(["call", func, list(args), msg_id])
        self._in_wait += 1
        try:
            while msg_id not in self._responses:
                if not self._sock.waitForReadyRead(timeout_ms):
                    raise TimeoutError(f"Vim did not answer {func}")
                self._read()
        finally:
            self._in_wait -= 1
        result = self._responses.pop(msg_id)
        if not self._in_wait:
            self._flush_pending()
        return result

    def _flush_pending(self):
        while self._pending:
            self._handle(*self._pending.pop(0))

    def _dispatch(self, msg) -> None:
        if not isinstance(msg, list) or len(msg) != 2:
            return
        msg_id, payload = msg
        if isinstance(msg_id, int) and msg_id < 0:      # an answer to _call
            self._responses[msg_id] = payload
            return
        if not isinstance(payload, list) or not payload:
            return
        kind = payload[0]
        if kind == "hello":
            self._authed = payload[1] == self.token
            if not self._authed:
                self._sock.close()
            elif self._commands:
                self._send_ops()
            return
        if not getattr(self, "_authed", False):
            return
        if kind == "lily":                              # a request: answer it
            self._send([msg_id, self._lily(payload)])
            return
        if kind == "lines":
            self._apply_lines(payload)                  # always at once (keeps the mirror right)
        if self._in_wait:
            self._pending.append((kind, payload))
        else:
            self._handle(kind, payload)

    def _apply_lines(self, payload):
        _, buf, first, last, lines, tick = payload
        m = self.mirrors.setdefault(buf, DocumentMirror(""))
        if last == -1:
            m.lines = list(lines) or [""]
            m.tick = tick
            m._log.clear()
        else:
            m.on_lines(first, last, list(lines), tick)

    def _handle(self, kind, payload):
        if kind == "lines":
            _, buf, first, last, lines, tick = payload
            if buf == self.buf:
                self._emit_lines(first, last, list(lines), tick)
        elif kind == "bufenter":
            _, buf, path = payload
            self.names[buf] = path
            if buf != self.buf and buf in self.mirrors:
                self.buf = buf
                self.signals.buffer_changed.emit(buf)
        elif kind == "cursor":
            _, buf, line, col = payload
            if buf == self.buf:
                self._cursor = (line, col)
                self._emit_cursor(line, col)
        elif kind == "mode":
            self._mode = payload[1]
            self.term.insert_mode = self._mode.startswith(("i", "R"))
            self.term.update()
            for f in self.on_mode:
                f(self._mode)
        elif kind == "saved":
            _, buf, path = payload
            if buf in self.mirrors:
                self.names[buf] = path
                for f in self.on_saved:
                    f(path)

    # -- :Lily ---------------------------------------------------------------------
    def _lily(self, payload):
        _, raw, sel, cursor = payload
        try:
            args = shlex.split(raw)
            if not args:
                raise ValueError("usage: :Lily <op> [args]")
            name, rest = args[0], args[1:]
            if name not in self._commands:
                raise ValueError(f"unknown :Lily op '{name}'")
            self._batch = []
            self._req_sel = (tuple(sel[0]), tuple(sel[1])) if sel else None
            if cursor:
                self._cursor = tuple(cursor)
            self._commands[name](rest)
            return {"actions": self._batch}
        except Exception as e:
            return {"error": f"{e}"}
        finally:
            self._batch = None
            self._req_sel = None

    def _do(self, actions: list) -> None:
        """Make edits in Vim: within a :Lily request they ride on its answer;
        otherwise Vim is asked now and we wait until it has made them."""
        if self._batch is not None:
            self._batch.extend(actions)
        else:
            self._call("LilydeskDo", actions)

    def _send_ops(self):
        self._send(["ex", "let g:lilydesk_ops = " + json.dumps(sorted(self._commands))])

    # -- EditorBackend ----------------------------------------------------------------
    @property
    def mirror(self) -> DocumentMirror | None:
        return self.mirrors.get(self.buf)

    def path(self) -> str:
        return self.names.get(self.buf, "")

    def text(self) -> str:
        m = self.mirror
        return m.text if m else ""

    def apply_edits(self, hunks: list[Hunk], undo_label: str = "") -> None:
        m = self.mirror
        if not m or not hunks:
            return
        text = m.text
        # Vim edits whole lines: hunks sharing lines are applied together to
        # the original lines, one replace per group, last group first.
        groups: list[list] = []          # [first line, last line, [hunks]]
        for h in sorted(hunks, key=lambda h: h.start):
            l0 = m.position(h.start)[0]
            l1 = m.position(h.end)[0]
            if groups and l0 <= groups[-1][1]:
                groups[-1][1] = max(groups[-1][1], l1)
                groups[-1][2].append(h)
            else:
                groups.append([l0, l1, [h]])
        actions = []
        for l0, l1, hs in reversed(groups):
            a = m.offset(l0, 0)
            b = m.offset(l1, len(m.lines[l1]))
            seg = text[a:b]
            for h in sorted(hs, key=lambda h: h.start, reverse=True):
                seg = seg[:h.start - a] + h.text + seg[h.end - a:]
            actions.append(["replace", l0, l1, seg.split("\n")])
        self._do(actions)

    def cursor(self):
        return self._cursor

    def set_cursor(self, line: int, col: int) -> None:
        self._cursor = (line, col)
        self._do([["cursor", line, col]])
        if self._batch is None:
            self._emit_cursor(line, col)

    def selection(self):
        if self._req_sel:
            return self._req_sel
        if self._batch is not None or not self._mode.startswith(("v", "V", "\x16")):
            return None
        r = self._call("LilydeskSel")
        return (tuple(r[0]), tuple(r[1])) if r else None

    def set_selection(self, a, b) -> None:
        self._do([["select", list(a), list(b)]])

    def open_file(self, path: str) -> None:
        self._call("LilydeskEdit", path, wait=False)

    def undo(self) -> None:
        self._do([["undo"]])

    def redo(self) -> None:
        self._do([["redo"]])

    def highlight(self, ns, ranges, style) -> None:
        packed = [[a[0], a[1], b[0], b[1]] for a, b in ranges]
        self._call("LilydeskHl", self.buf, ns, packed, style, wait=False)

    def clear(self, ns) -> None:
        self._call("LilydeskHl", self.buf, ns, [], "LilydeskScore", wait=False)

    def show_diagnostics(self, diagnostics: list[Diagnostic]) -> None:
        items = [{"line": d.line, "col": d.col, "message": d.message, "severity": d.severity}
                 for d in diagnostics]
        self._call("LilydeskDiag", self.buf, items, wait=False)

    def register_command(self, name, callback) -> None:
        self._commands[name] = callback
        if getattr(self, "_authed", False):
            self._send_ops()

    def widget(self):
        return self.term

    def focus(self) -> None:
        self.term.setFocus()

    def command(self, cmd: str) -> None:
        self._send(["ex", cmd])

    def request_close(self) -> bool:
        if not self.term.pty.alive():
            return True
        self._send(["ex", "confirm qa"])
        return False

    def stop(self) -> None:
        """Quit without saving (tests, emergencies): :qa! removes swap files."""
        if self.term.pty.alive():
            self._send(["ex", "qa!"])
            for _ in range(100):
                if not self.term.pty.alive():
                    break
                if self._sock is not None:
                    self._sock.waitForReadyRead(20)
        self.term.pty.kill()
        if self._sock is not None:
            self._sock.readyRead.disconnect()
            self._sock.close()
            self._sock = None
        self.server.close()
