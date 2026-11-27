"""The score view: qpageview with a MuPDF backend, clicks reported as grobs."""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor

import qpageview
from qpageview import highlight

from .mupdfpage import MuPdfDocument
from .scoremap import Grob, ScoreMap


class _CursorHighlighter(highlight.Highlighter):
    color = QColor(255, 120, 0)
    lineWidth = 2
    radius = 2


class _SelectionHighlighter(highlight.Highlighter):
    color = QColor(40, 120, 255)
    lineWidth = 1
    radius = 1


# Denemo-style note entry while the score has the focus: (key, modifiers) ->
# :Lily command. Letters insert notes after the cursor, Shift+letter adds
# to the chord, Alt+letter changes the pitch, digits are Denemo durations.
_DENEMO_DIGITS = ["1", "2", "4", "8", "16", "32", "64"]


def entry_command(ev) -> str | None:
    key = ev.key()
    text = ev.text()
    mods = ev.modifiers()
    shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
    ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
    alt = bool(mods & Qt.KeyboardModifier.AltModifier)
    K = Qt.Key
    if K.Key_A <= key <= K.Key_G and not ctrl:
        name = chr(key - K.Key_A + ord("a"))
        if alt:
            return f"pitch {name}"
        return f"chord {name}" if shift else f"note {name}"
    if K.Key_0 <= key <= K.Key_6 and not (ctrl or alt):
        return f"dur {_DENEMO_DIGITS[key - K.Key_0]}"
    simple = {
        K.Key_Up: "octave 1" if ctrl else "step 1",
        K.Key_Down: "octave -1" if ctrl else "step -1",
        K.Key_Left: "prev", K.Key_Right: "next",
        K.Key_Delete: "delete", K.Key_Backspace: "delete",
        K.Key_R: "rest",
    }
    if key in simple and not alt:
        return simple[key]
    by_text = {".": "dot", "+": "sharp", "=": "sharp", "#": "sharp", "-": "flat",
               "'": "octave 1", ",": "octave -1", "~": "tie",
               "(": "mark slur-start", ")": "mark slur-end", "<": "cresc", ">": "decresc",
               "!": "mark hairpin-end"}
    if text in by_text and not ctrl:
        return by_text[text]
    return None


class ScorePane(qpageview.View):
    grobClicked = pyqtSignal(object, object)   # Grob, Qt.KeyboardModifiers
    entryCommand = pyqtSignal(str)             # a :Lily command from a key
    leave = pyqtSignal()                       # Esc: back to the editor

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(qpageview.FitWidth)
        self.smap: ScoreMap | None = None
        self._cursor_hl = _CursorHighlighter()
        self._sel_hl = _SelectionHighlighter()
        self._press = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setStyleSheet("ScorePane { border: 2px solid transparent; }"
                           "ScorePane:focus { border: 2px solid #e08000; }")

    def show_result(self, pdf: str, smap: ScoreMap | None) -> None:
        pos = self.position() if self.pageCount() else None
        zoom = self.zoomFactor()
        mode = self.viewMode()
        self.setDocument(MuPdfDocument(pdf))
        self.smap = smap
        if pos is None:
            self.setViewMode(qpageview.FitWidth)
        else:
            self.setViewMode(mode)
            if mode == qpageview.FixedScale:
                self.setZoomFactor(zoom)
            self.setPosition(pos, allowKinetic=False)

    # -- grob <-> view geometry ------------------------------------------------
    def _areas(self, grobs: list[Grob]) -> dict:
        areas = {}
        if not self.smap:
            return areas
        for g in grobs:
            if g.page - 1 >= self.pageCount():
                continue
            page = self.page(g.page)
            size = page.pageSize()
            x0, y0, x1, y1 = self.smap.page_rect(g)
            pad = 1.0
            areas.setdefault(page, []).append(QRectF(
                (x0 - pad) / size.width(), (y0 - pad) / size.height(),
                (x1 - x0 + 2 * pad) / size.width(), (y1 - y0 + 2 * pad) / size.height()))
        return areas

    def show_cursor(self, grobs: list[Grob], scroll: bool = True) -> None:
        if grobs:
            self.highlight(self._areas(grobs), self._cursor_hl, scroll=scroll)
        else:
            self.clearHighlight(self._cursor_hl)

    def show_selection(self, grobs: list[Grob]) -> None:
        if grobs:
            self.highlight(self._areas(grobs), self._sel_hl)
        else:
            self.clearHighlight(self._sel_hl)

    def grob_at(self, viewport_pos) -> Grob | None:
        if not self.smap:
            return None
        pos = viewport_pos - self.layoutPosition()
        page = self.pageLayout().pageAt(pos)
        if not page:
            return None
        norm = page.mapFromPage(1, 1).point(QPointF(pos - page.pos()))
        size = page.pageSize()
        num = self.pageLayout().index(page) + 1
        return self.smap.object_at(num, norm.x() * size.width(), norm.y() * size.height())

    # -- mouse -------------------------------------------------------------------
    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self._press = ev.position().toPoint()
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev):
        super().mouseReleaseEvent(ev)
        if ev.button() == Qt.MouseButton.LeftButton and self._press is not None:
            moved = (ev.position().toPoint() - self._press).manhattanLength()
            self._press = None
            if moved < 4:   # a click, not a drag-scroll
                g = self.grob_at(ev.position().toPoint())
                if g is not None:
                    self.grobClicked.emit(g, ev.modifiers())

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key.Key_Escape:
            self.leave.emit()
            return
        cmd = entry_command(ev)
        if cmd:
            self.entryCommand.emit(cmd)
            ev.accept()
            return
        super().keyPressEvent(ev)
