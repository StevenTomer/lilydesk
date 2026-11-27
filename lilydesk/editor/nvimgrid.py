"""Qt widget that draws Neovim's ext_linegrid UI and sends it input.

Only the global grid (grid 1) is drawn: no ext_multigrid, ext_cmdline or
ext_popupmenu, so everything (statusline, airline, NERDTree, the command
line, the popup menu) looks exactly as in a terminal or gvim.
"""
from __future__ import annotations

import os
import re

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (QColor, QFont, QFontMetricsF, QGuiApplication, QKeyEvent,
                         QPainter, QPen)
from PyQt6.QtWidgets import QWidget

DEFAULT_FONT = ("Consolas", 11.0) if os.name == "nt" else ("Monospace", 11.0)

_SPECIAL_KEYS = {
    Qt.Key.Key_Escape: "Esc", Qt.Key.Key_Return: "CR", Qt.Key.Key_Enter: "CR",
    Qt.Key.Key_Backspace: "BS", Qt.Key.Key_Tab: "Tab", Qt.Key.Key_Backtab: "Tab",
    Qt.Key.Key_Delete: "Del", Qt.Key.Key_Insert: "Insert", Qt.Key.Key_Home: "Home",
    Qt.Key.Key_End: "End", Qt.Key.Key_PageUp: "PageUp", Qt.Key.Key_PageDown: "PageDown",
    Qt.Key.Key_Left: "Left", Qt.Key.Key_Right: "Right", Qt.Key.Key_Up: "Up",
    Qt.Key.Key_Down: "Down", Qt.Key.Key_Space: "Space",
    **{getattr(Qt.Key, f"Key_F{i}"): f"F{i}" for i in range(1, 25)},
}
_MODIFIER_KEYS = {Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Meta,
                  Qt.Key.Key_AltGr, Qt.Key.Key_CapsLock, Qt.Key.Key_NumLock}


def key_to_nvim(ev: QKeyEvent) -> str | None:
    """Translate a Qt key press into Neovim key notation."""
    key = Qt.Key(ev.key())
    if key in _MODIFIER_KEYS:
        return None
    mods = ev.modifiers()
    ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
    alt = bool(mods & Qt.KeyboardModifier.AltModifier)
    shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
    meta = bool(mods & Qt.KeyboardModifier.MetaModifier)
    if os.name != "nt" and QGuiApplication.platformName() == "cocoa":  # pragma: no cover
        ctrl, meta = meta, ctrl
    prefix = ("C-" if ctrl else "") + ("A-" if alt else "") + ("D-" if meta else "")

    if key in _SPECIAL_KEYS:
        name = _SPECIAL_KEYS[key]
        if key == Qt.Key.Key_Backtab:
            shift = True
        if name == "Space" and not (prefix or shift):
            return " "
        return f"<{prefix}{'S-' if shift else ''}{name}>"

    text = ev.text()
    if ctrl or alt:
        # Qt gives control characters as text; use the key code instead.
        if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            ch = chr(key - Qt.Key.Key_A + ord("a"))
            if shift and not ctrl:
                ch = ch.upper()
            elif shift:
                prefix += "S-"
            return f"<{prefix}{ch}>"
        if text and text.isprintable():
            ch = text
        elif 0x20 <= key < 0x7f:
            ch = chr(key)
        else:
            return None
        if ch == "<":
            ch = "lt"
        return f"<{prefix}{ch}>"
    if not text:
        return None
    return text.replace("<", "<lt>")


class _Attr:
    __slots__ = ("fg", "bg", "sp", "reverse", "bold", "italic", "underline",
                 "undercurl", "strikethrough", "blend")

    def __init__(self, d: dict):
        self.fg = d.get("foreground")
        self.bg = d.get("background")
        self.sp = d.get("special")
        self.reverse = d.get("reverse", False)
        self.bold = d.get("bold", False)
        self.italic = d.get("italic", False)
        self.underline = d.get("underline", False) or d.get("underdouble", False)
        self.undercurl = d.get("undercurl", False) or d.get("underdotted", False) \
            or d.get("underdashed", False)
        self.strikethrough = d.get("strikethrough", False)


class NvimGridWidget(QWidget):
    def __init__(self, client, parent=None):
        super().__init__(parent)
        self.client = client
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setMouseTracking(False)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.rows, self.cols = 24, 80
        self.cells: list[list[list]] = []   # [text, hl]
        self.attrs: dict[int, _Attr] = {0: _Attr({})}
        self.default_fg, self.default_bg, self.default_sp = 0xffffff, 0x000000, 0xff0000
        self.cursor_row = self.cursor_col = 0
        self.mode_info: list[dict] = []
        self.mode_idx = 0
        self._attached = False
        self._pending_resize: tuple[int, int] | None = None
        self._mouse_button = None
        self._mouse_cell = None
        self._resize_timer = QTimer(self, singleShot=True, interval=30)
        self._resize_timer.timeout.connect(self._send_resize)
        self.set_font(*DEFAULT_FONT)
        self._clear_cells()

    # -- font / geometry ------------------------------------------------------
    def set_font(self, family: str, size: float, bold=False, italic=False) -> None:
        f = QFont(family)
        f.setPointSizeF(size)
        f.setStyleHint(QFont.StyleHint.TypeWriter)
        f.setFixedPitch(True)
        f.setKerning(False)
        f.setBold(bold)
        f.setItalic(italic)
        self.font_ = f
        fm = QFontMetricsF(f)
        self.cw = fm.horizontalAdvance("M")
        self.ch = max(1.0, round(fm.height()))
        self.ascent = fm.ascent()
        self._fonts: dict[tuple[bool, bool], QFont] = {}
        self._queue_resize()
        self.update()

    def _font(self, bold: bool, italic: bool) -> QFont:
        k = (bold, italic)
        if k not in self._fonts:
            f = QFont(self.font_)
            f.setBold(bold or self.font_.bold())
            f.setItalic(italic or self.font_.italic())
            self._fonts[k] = f
        return self._fonts[k]

    def set_guifont(self, value: str) -> None:
        """Accepts gvim's Windows/macOS form 'Name:h11:b' and GTK's 'Name 11'."""
        if not value:
            return
        first = value.split(",")[0].strip()
        if ":" in first:
            name, *opts = first.split(":")
            size, bold, italic = DEFAULT_FONT[1], False, False
            for o in opts:
                if o.startswith("h"):
                    try:
                        size = float(o[1:])
                    except ValueError:
                        pass
                bold |= o == "b"
                italic |= o == "i"
            self.set_font(name.replace("_", " "), size, bold, italic)
        else:
            m = re.match(r"^(.*?)\s+(\d+(?:\.\d+)?)$", first.replace("\\ ", " "))
            if m:
                self.set_font(m.group(1), float(m.group(2)))
            else:
                self.set_font(first, DEFAULT_FONT[1])

    def _grid_size(self) -> tuple[int, int]:
        return max(1, int(self.height() // self.ch)), max(1, int(self.width() // self.cw))

    def _queue_resize(self) -> None:
        self._resize_timer.start()

    def _send_resize(self) -> None:
        if not self._attached:
            return
        rows, cols = self._grid_size()
        if (rows, cols) != (self.rows, self.cols):
            self.client.request("nvim_ui_try_resize", cols, rows)

    def resizeEvent(self, ev):
        self._queue_resize()
        super().resizeEvent(ev)

    def attach(self) -> None:
        rows, cols = self._grid_size()
        if self.width() < 50:   # not laid out yet
            rows, cols = 40, 100
        self.client.call("nvim_ui_attach", cols, rows,
                         {"rgb": True, "ext_linegrid": True, "ext_termcolors": False})
        self._attached = True

    # -- redraw events ---------------------------------------------------------
    def _clear_cells(self) -> None:
        self.cells = [[[" ", 0] for _ in range(self.cols)] for _ in range(self.rows)]

    def redraw(self, batches: list) -> None:
        for batch in batches:
            name, *calls = batch
            handler = getattr(self, "_ev_" + name, None)
            if handler is not None:
                for args in calls:
                    handler(*args)

    def _ev_grid_resize(self, grid, width, height):
        if grid != 1:
            return
        self.rows, self.cols = height, width
        self._clear_cells()

    def _ev_default_colors_set(self, fg, bg, sp, *_):
        if fg >= 0:
            self.default_fg = fg
        if bg >= 0:
            self.default_bg = bg
        if sp >= 0:
            self.default_sp = sp

    def _ev_hl_attr_define(self, hl_id, rgb_attr, _cterm, _info):
        self.attrs[hl_id] = _Attr(rgb_attr)

    def _ev_grid_clear(self, grid):
        if grid == 1:
            self._clear_cells()

    def _ev_grid_cursor_goto(self, grid, row, col):
        if grid == 1:
            self.cursor_row, self.cursor_col = row, col

    def _ev_grid_line(self, grid, row, col, cells, *_wrap):
        if grid != 1 or row >= self.rows:
            return
        line = self.cells[row]
        hl = 0
        for cell in cells:
            text = cell[0]
            if len(cell) > 1:
                hl = cell[1]
            repeat = cell[2] if len(cell) > 2 else 1
            for _ in range(repeat):
                if col < self.cols:
                    line[col] = [text, hl]
                col += 1

    def _ev_grid_scroll(self, grid, top, bot, left, right, rows, _cols):
        if grid != 1:
            return
        if rows > 0:
            for r in range(top, bot - rows):
                self.cells[r][left:right] = self.cells[r + rows][left:right]
        elif rows < 0:
            for r in range(bot - 1, top - rows - 1, -1):
                self.cells[r][left:right] = self.cells[r + rows][left:right]
        # Rows left behind are redrawn by Neovim; copy lists to avoid aliasing.
        for r in range(top, bot):
            self.cells[r] = [list(c) for c in self.cells[r]]

    def _ev_mode_info_set(self, _enabled, infos):
        self.mode_info = infos

    def _ev_mode_change(self, _mode, idx):
        self.mode_idx = idx

    def _ev_option_set(self, name, value):
        if name == "guifont" and isinstance(value, str):
            self.set_guifont(value)

    def _ev_set_title(self, title):
        w = self.window()
        if w is not None and title:
            w.setWindowTitle(title)

    def _ev_flush(self):
        self.update()

    # -- painting -------------------------------------------------------------
    @staticmethod
    def _qc(rgb: int) -> QColor:
        return QColor((rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255)

    def _colors(self, hl: int):
        a = self.attrs.get(hl) or self.attrs[0]
        fg = self.default_fg if a.fg is None else a.fg
        bg = self.default_bg if a.bg is None else a.bg
        if a.reverse:
            fg, bg = bg, fg
        sp = self.default_sp if a.sp is None else a.sp
        return a, fg, bg, sp

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), self._qc(self.default_bg))
        cw, ch = self.cw, self.ch
        for r, line in enumerate(self.cells):
            y = r * ch
            # Group runs of the same highlight.
            c = 0
            n = len(line)
            while c < n:
                hl = line[c][1]
                start = c
                text = []
                while c < n and line[c][1] == hl:
                    text.append(line[c][0])
                    c += 1
                a, fg, bg, sp = self._colors(hl)
                rect = QRectF(start * cw, y, (c - start) * cw, ch)
                if bg != self.default_bg:
                    p.fillRect(rect, self._qc(bg))
                run = "".join(text)
                if run.strip():
                    p.setFont(self._font(a.bold, a.italic))
                    p.setPen(self._qc(fg))
                    if run.isascii():
                        p.drawText(QPointF(rect.x(), y + self.ascent), run)
                    else:   # wide/combining characters: place each cell exactly
                        for i, t in enumerate(text):
                            if t and t != " ":
                                p.drawText(QPointF(rect.x() + i * cw, y + self.ascent), t)
                if a.underline or a.undercurl or a.strikethrough:
                    pen = QPen(self._qc(sp if (a.undercurl or a.sp is not None) else fg))
                    if a.undercurl:
                        pen.setStyle(Qt.PenStyle.DotLine)
                    p.setPen(pen)
                    if a.underline or a.undercurl:
                        p.drawLine(rect.bottomLeft() + _pt(0, -1), rect.bottomRight() + _pt(0, -1))
                    if a.strikethrough:
                        p.drawLine(QPointF(rect.x(), y + ch / 2), QPointF(rect.right(), y + ch / 2))
        self._paint_cursor(p)

    def _paint_cursor(self, p: QPainter) -> None:
        if not (0 <= self.cursor_row < self.rows and 0 <= self.cursor_col < self.cols):
            return
        info = self.mode_info[self.mode_idx] if self.mode_idx < len(self.mode_info) else {}
        shape = info.get("cursor_shape", "block")
        pct = info.get("cell_percentage", 100) or 100
        cell = self.cells[self.cursor_row][self.cursor_col]
        wide = self.cursor_col + 1 < self.cols and self.cells[self.cursor_row][self.cursor_col + 1][0] == ""
        x, y = self.cursor_col * self.cw, self.cursor_row * self.ch
        w = self.cw * (2 if wide else 1)
        attr_id = info.get("attr_id", 0)
        if attr_id:
            a, cfg, cbg, _ = self._colors(attr_id)
        else:
            a, fg, bg, _ = self._colors(cell[1])
            cfg, cbg = bg, fg
        if not self.hasFocus():
            p.setPen(self._qc(cbg))
            p.drawRect(QRectF(x, y, w - 1, self.ch - 1))
            return
        if shape == "horizontal":
            h = max(1.0, self.ch * pct / 100)
            p.fillRect(QRectF(x, y + self.ch - h, w, h), self._qc(cbg))
        elif shape == "vertical":
            p.fillRect(QRectF(x, y, max(1.0, self.cw * pct / 100), self.ch), self._qc(cbg))
        else:
            p.fillRect(QRectF(x, y, w, self.ch), self._qc(cbg))
            if cell[0].strip():
                ca = self.attrs.get(cell[1]) or self.attrs[0]
                p.setFont(self._font(ca.bold, ca.italic))
                p.setPen(self._qc(cfg))
                p.drawText(QPointF(x, y + self.ascent), cell[0])

    # -- input ------------------------------------------------------------------
    def event(self, ev):
        # Let Tab / Shift-Tab reach Vim instead of moving the focus.
        if ev.type() == ev.Type.KeyPress and ev.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.keyPressEvent(ev)
            return True
        return super().event(ev)

    def keyPressEvent(self, ev: QKeyEvent):
        keys = key_to_nvim(ev)
        if keys:
            self.client.request("nvim_input", keys)
        ev.accept()

    def inputMethodEvent(self, ev):
        if ev.commitString():
            self.client.request("nvim_input", ev.commitString().replace("<", "<lt>"))
        ev.accept()

    def inputMethodQuery(self, query):
        if query == Qt.InputMethodQuery.ImCursorRectangle:
            return QRectF(self.cursor_col * self.cw, self.cursor_row * self.ch, self.cw, self.ch).toRect()
        return super().inputMethodQuery(query)

    def focusInEvent(self, ev):
        if self._attached:
            self.client.request("nvim_ui_set_focus", True)
        self.update()
        super().focusInEvent(ev)

    def focusOutEvent(self, ev):
        if self._attached:
            self.client.request("nvim_ui_set_focus", False)
        self.update()
        super().focusOutEvent(ev)

    def _cell_at(self, pos):
        return (max(0, min(self.rows - 1, int(pos.y() // self.ch))),
                max(0, min(self.cols - 1, int(pos.x() // self.cw))))

    @staticmethod
    def _mods(ev) -> str:
        m = ev.modifiers()
        return (("C" if m & Qt.KeyboardModifier.ControlModifier else "")
                + ("A" if m & Qt.KeyboardModifier.AltModifier else "")
                + ("S" if m & Qt.KeyboardModifier.ShiftModifier else ""))

    _BUTTONS = {Qt.MouseButton.LeftButton: "left", Qt.MouseButton.RightButton: "right",
                Qt.MouseButton.MiddleButton: "middle"}

    def mousePressEvent(self, ev):
        self.setFocus()
        b = self._BUTTONS.get(ev.button())
        if b:
            self._mouse_button = b
            self._mouse_cell = self._cell_at(ev.position())
            self.client.request("nvim_input_mouse", b, "press", self._mods(ev), 0, *self._mouse_cell)

    def mouseMoveEvent(self, ev):
        if self._mouse_button:
            cell = self._cell_at(ev.position())
            if cell != self._mouse_cell:
                self._mouse_cell = cell
                self.client.request("nvim_input_mouse", self._mouse_button, "drag",
                                    self._mods(ev), 0, *cell)

    def mouseReleaseEvent(self, ev):
        if self._mouse_button:
            self.client.request("nvim_input_mouse", self._mouse_button, "release",
                                self._mods(ev), 0, *self._cell_at(ev.position()))
            self._mouse_button = None

    def mouseDoubleClickEvent(self, ev):
        # Neovim counts clicks itself from press timing.
        self.mousePressEvent(ev)

    def wheelEvent(self, ev):
        d = ev.angleDelta()
        row, col = self._cell_at(ev.position())
        if d.y():
            action = "up" if d.y() > 0 else "down"
            for _ in range(max(1, abs(d.y()) // 120)):
                self.client.request("nvim_input_mouse", "wheel", action, self._mods(ev), 0, row, col)
        if d.x():
            action = "left" if d.x() > 0 else "right"
            self.client.request("nvim_input_mouse", "wheel", action, self._mods(ev), 0, row, col)

    def sizeHint(self):
        from PyQt6.QtCore import QSize
        return QSize(int(self.cw * 90), int(self.ch * 40))


def _pt(x, y):
    from PyQt6.QtCore import QPointF
    return QPointF(x, y)
