"""The score view: qpageview with a MuPDF backend, clicks reported as grobs."""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QRubberBand

import qpageview
from qpageview import highlight

from .mupdfpage import MuPdfDocument
from .scoremap import ITEM_TYPES, SELECTABLE, Grob, ScoreMap, _top_line, caret_line, half_space, name_after_steps, pitch_at, pitch_name, staff_of


class _CursorHighlighter(highlight.Highlighter):
    color = QColor(255, 120, 0)
    lineWidth = 2
    radius = 2


class _PlayHighlighter(highlight.Highlighter):
    color = QColor(30, 170, 60)
    lineWidth = 3
    radius = 3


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
    if ctrl and not alt:   # the usual editing keys, on the music
        ctrl_keys = {K.Key_Z: "redo" if shift else "undo", K.Key_Y: "redo", K.Key_A: "selectall",
                     K.Key_C: "copy", K.Key_X: "cut", K.Key_V: "paste"}
        if key in ctrl_keys:
            return ctrl_keys[key]
    if K.Key_A <= key <= K.Key_G and not ctrl:
        name = chr(key - K.Key_A + ord("a"))
        if alt:
            return f"pitch {name}"
        return f"chord {name}" if shift else f"note {name}"
    if K.Key_0 <= key <= K.Key_6 and not (ctrl or alt):
        return f"dur {_DENEMO_DIGITS[key - K.Key_0]}"
    if shift and not alt and key in (K.Key_Left, K.Key_Right):
        return "extend " + ("-1" if key == K.Key_Left else "1")
    simple = {
        K.Key_Up: "octave 1" if ctrl else "step 1",
        K.Key_Down: "octave -1" if ctrl else "step -1",
        K.Key_Left: "prev", K.Key_Right: "next",
        K.Key_Delete: "delete", K.Key_Backspace: "delete",
        K.Key_R: "rest",
        K.Key_Space: "play",
        K.Key_Home: "rewind",
        K.Key_N: "enternotes",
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
    noteDragged = pyqtSignal(object, int)      # NoteHead grob, scale steps (up > 0)
    rangeSelected = pyqtSignal(list, object)   # grobs inside a dragged box; the item nearest where it began
    staffClicked = pyqtSignal(object, float, float)   # StaffSymbol, x, y (page points): a click on no object

    # The left button is for the music (clicks, dragging notes, selecting
    # with a box), never for scrolling: the wheel and Page Up/Down scroll.
    draggingEnabled = False

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(qpageview.FitWidth)
        self.smap: ScoreMap | None = None
        self._cursor_hl = _CursorHighlighter()
        self._sel_hl = _SelectionHighlighter()
        self._play_hl = _PlayHighlighter()
        self._press = None
        self._drag = None
        self.enter_notes = False      # Enter notes: a click on a staff puts a note there
        self._hover = None            # (view rect, name) of the ghost note under the mouse
        self._band: QRubberBand | None = None
        self._caret = None            # (anchor grob, after)
        self.drag_enabled = True
        self.viewport().setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setStyleSheet("ScorePane { border: 2px solid transparent; }"
                           "ScorePane:focus { border: 2px solid #e08000; }")

    def show_result(self, pdf: str, smap: ScoreMap | None, crop: bool = False) -> None:
        """Show a PDF and its score map. crop: show each page only where it
        has music (for the preview strip)."""
        pos = self.position() if self.pageCount() and not crop else None
        zoom = self.zoomFactor()
        mode = self.viewMode()
        crops = {}
        if crop and smap:
            for (book, page), grobs in smap.by_page.items():
                rects = [smap.page_rect(g) for g in grobs]
                if book == 1 and rects:
                    pad = 8.0
                    crops[page] = (min(r[0] for r in rects) - pad, min(r[1] for r in rects) - pad,
                                   max(r[2] for r in rects) + pad, max(r[3] for r in rects) + pad)
        doc = MuPdfDocument(pdf, crops=crops)
        self.setDocument(doc)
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
            x0, y0, x1, y1 = self._local(page, self.smap.page_rect(g))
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

    def show_playing(self, grobs: list[Grob], scroll: bool = False) -> None:
        """The notes sounding while the score plays."""
        if grobs:
            self.highlight(self._areas(grobs), self._play_hl, scroll=scroll)
        else:
            self.clearHighlight(self._play_hl)

    def show_caret(self, caret: tuple[Grob, bool] | None, scroll: bool = False) -> None:
        """The score cursor: where the text cursor is, as an insertion line."""
        self._caret = caret
        if scroll:
            r = self._caret_rect()
            if r is not None:
                rect = r.toAlignedRect().adjusted(-40, -10, 40, 10)
                self.ensureVisible(rect.translated(-self.layoutPosition()))
        self.viewport().update()

    def _caret_rect(self) -> QRectF | None:
        if not self._caret or not self.smap:
            return None
        line = caret_line(self.smap, *self._caret)
        if line is None:
            return None
        num, x, y0, y1 = line
        return self._points_to_view(num, (x, y0, x, y1))

    def grobs_in_view_rect(self, rect: QRectF) -> list[Grob]:
        """Selectable grobs (with a source) whose boxes meet a viewport rectangle."""
        out = []
        if not self.smap:
            return out
        for (book, num), grobs in self.smap.by_page.items():
            if book != 1:
                continue
            for g in grobs:
                if g.type in SELECTABLE and g.line is not None:
                    r = self.view_rect(g)
                    if r is not None and r.intersects(rect):
                        out.append(g)
        return out

    def _nearest_item(self, grobs: list[Grob], pos: QPointF) -> Grob | None:
        """The note or rest closest to a point (where a box drag began)."""
        best, best_d = None, None
        for g in grobs:
            if g.type not in ITEM_TYPES:
                continue
            r = self.view_rect(g)
            if r is None:
                continue
            dx = max(r.left() - pos.x(), 0.0, pos.x() - r.right())
            dy = max(r.top() - pos.y(), 0.0, pos.y() - r.bottom())
            d = dx * dx + dy * dy
            if best_d is None or d < best_d:
                best, best_d = g, d
        return best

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
        ox, oy = getattr(page, "origin", (0.0, 0.0))
        return self.smap.object_at(num, ox + norm.x() * size.width(), oy + norm.y() * size.height())

    @staticmethod
    def _local(page, rect):
        """Page points -> points in the (possibly cropped) displayed page."""
        ox, oy = getattr(page, "origin", (0.0, 0.0))
        return rect[0] - ox, rect[1] - oy, rect[2] - ox, rect[3] - oy

    def _page_of(self, viewport_pos):
        pos = viewport_pos - self.layoutPosition()
        page = self.pageLayout().pageAt(pos)
        if not page:
            return None, None
        norm = page.mapFromPage(1, 1).point(QPointF(pos - page.pos()))
        size = page.pageSize()
        ox, oy = getattr(page, "origin", (0.0, 0.0))
        return page, (self.pageLayout().index(page) + 1, ox + norm.x() * size.width(),
                      oy + norm.y() * size.height())

    def view_rect(self, g: Grob) -> QRectF | None:
        """A grob's box in viewport pixels."""
        if not self.smap:
            return None
        return self._points_to_view(g.page, self.smap.page_rect(g))

    def _points_to_view(self, num: int, rect) -> QRectF | None:
        """(x0, y0, x1, y1) points on page num (1-based) -> viewport pixels."""
        if num - 1 >= self.pageCount():
            return None
        page = self.page(num)
        size = page.pageSize()
        x0, y0, x1, y1 = self._local(page, rect)
        norm = QRectF(x0 / size.width(), y0 / size.height(),
                      (x1 - x0) / size.width(), (y1 - y0) / size.height())
        r = page.mapToPage(1, 1).rect(norm)
        return QRectF(r).translated(QPointF(page.pos() + self.layoutPosition()))

    def staff_at(self, viewport_pos):
        """(StaffSymbol, x, y) for a point on or near a staff (within two
        staff spaces of its lines), x and y in page points; else None."""
        if not self.smap:
            return None
        _page, where = self._page_of(viewport_pos)
        if not where:
            return None
        num, x, y = where
        best, best_d = None, None
        for st in self.smap.by_page.get((1, num), ()):
            if st.type != "StaffSymbol":
                continue
            x0, y0, x1, y1 = self.smap.page_rect(st)
            if not (x0 <= x <= x1):
                continue
            room = 4 * half_space(self.smap, st)
            d = y0 - y if y < y0 else y - y1 if y > y1 else 0.0
            if d <= room and (best_d is None or d < best_d):
                best, best_d = st, d
        return (best, x, y) if best is not None else None

    def wheelEvent(self, ev):
        # Shift+wheel: left and right (Ctrl+wheel zooms, the wheel scrolls).
        mods = ev.modifiers()
        if mods & Qt.KeyboardModifier.ShiftModifier and not mods & Qt.KeyboardModifier.ControlModifier:
            d = ev.pixelDelta()
            delta = (d.y() or d.x()) if not d.isNull() else \
                (ev.angleDelta().y() or ev.angleDelta().x()) // 2
            sb = self.horizontalScrollBar()
            sb.setValue(sb.value() - delta)
            ev.accept()
            return
        super().wheelEvent(ev)

    def _head_at(self, viewport_pos) -> Grob | None:
        if not self.smap:
            return None
        _page, where = self._page_of(viewport_pos)
        if not where:
            return None
        num, x, y = where
        return self.smap.object_at(num, x, y, slop=1.0, types=("NoteHead",))

    # -- mouse: click, and drag a note head up or down -------------------------
    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self._press = ev.position().toPoint()
            head = self._head_at(self._press) if self.drag_enabled else None
            if head is not None:
                # Claimed: this press never scrolls the view.
                r = self.view_rect(head)
                st = staff_of(self.smap, head)
                page = self.page(head.page)
                px_per_pt = page.width / page.pageSize().width() if page.pageSize().width() else 1
                half = half_space(self.smap, st) * px_per_pt if st else (r.height() / 2 if r else 5)
                self._drag = {"grob": head, "y": self._press.y(), "half": max(2.0, half),
                              "steps": 0, "active": False}
                ev.accept()
                return
            if self._band is None:
                self._band = QRubberBand(QRubberBand.Shape.Rectangle, self.viewport())
            self._band.setGeometry(QRect(self._press, QSize()))
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        d = self._drag
        if d is not None:
            dy = d["y"] - ev.position().y()
            if not d["active"] and abs(dy) >= 3:
                d["active"] = True
                self.viewport().setCursor(Qt.CursorShape.SizeVerCursor)
            if d["active"]:
                steps = round(dy / d["half"])
                if steps != d["steps"]:
                    d["steps"] = steps
                    self.viewport().update()
            return
        if self._press is not None and ev.buttons() & Qt.MouseButton.LeftButton and self._band is not None:
            pos = ev.position().toPoint()
            if (pos - self._press).manhattanLength() >= 4:
                self._band.setGeometry(QRect(self._press, pos).normalized())
                self._band.show()
            return
        if not ev.buttons():
            self._update_hover(ev.position().toPoint())
            over = self.drag_enabled and self._head_at(ev.position().toPoint()) is not None
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if over else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev):
        d, self._drag = self._drag, None
        if d is not None:
            self.viewport().unsetCursor()
            self.viewport().update()
            self._press = None
            if d["active"] and d["steps"]:
                self.noteDragged.emit(d["grob"], d["steps"])
            elif not d["active"]:
                self.grobClicked.emit(d["grob"], ev.modifiers())
            return
        if ev.button() == Qt.MouseButton.LeftButton and self._press is not None:
            start = QPointF(self._press)
            band = self._band is not None and self._band.isVisible()
            rect = QRectF(self._band.geometry()) if band else None
            if self._band is not None:
                self._band.hide()
            self._press = None
            if band:          # a box: select what's in it
                grobs = self.grobs_in_view_rect(rect)
                if grobs:
                    self.rangeSelected.emit(grobs, self._nearest_item(grobs, start))
            else:             # a click
                g = self.grob_at(ev.position().toPoint())
                if g is not None:
                    self.grobClicked.emit(g, ev.modifiers())
                else:
                    hit = self.staff_at(ev.position().toPoint())
                    if hit is not None:
                        self.staffClicked.emit(*hit)
            return
        super().mouseReleaseEvent(ev)

    def paintEvent(self, ev):
        super().paintEvent(ev)
        r = self._caret_rect()
        if r is not None:
            p = QPainter(self.viewport())
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            focus = self.hasFocus()
            p.setPen(QPen(QColor(30, 110, 230) if focus else QColor(30, 110, 230, 170),
                          3.0 if focus else 2.0, cap=Qt.PenCapStyle.RoundCap))
            p.drawLine(r.topLeft(), r.bottomLeft())
            p.end()
        if self._hover is not None and self._drag is None:
            self._paint_hover()
        d = self._drag
        if not d or not d["active"] or not d["steps"]:
            return
        r = self.view_rect(d["grob"])
        if r is None:
            return
        ghost = r.translated(0, -d["steps"] * d["half"])
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(224, 128, 0)
        p.setPen(QPen(color, 1.5))
        color.setAlpha(110)
        p.setBrush(color)
        p.drawEllipse(ghost)
        name = name_after_steps(self.smap, d["grob"], d["steps"])
        if name:
            f = p.font()
            f.setBold(True)
            p.setFont(f)
            fm = p.fontMetrics()
            box = QRectF(ghost.center().x() - fm.horizontalAdvance(name) / 2 - 4,
                         ghost.top() - fm.height() - 6, fm.horizontalAdvance(name) + 8, fm.height() + 2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 230))
            p.drawRoundedRect(box, 3, 3)
            p.setPen(QColor(160, 80, 0))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, name)

    def _update_hover(self, vpos):
        """Enter notes: a ghost note on the line or space under the mouse."""
        hover = None
        if self.enter_notes and self.smap and self._head_at(vpos) is None:
            hit = self.staff_at(vpos)
            if hit is not None:
                st, x, y = hit
                step, alter, octave, _key = pitch_at(self.smap, st, x, y)
                _sx0, sy0, _sx1, _sy1 = self.smap.page_rect(st)
                half = half_space(self.smap, st)
                pos = round(_top_line(st) - (y - sy0) / half)
                cy = sy0 + (_top_line(st) - pos) * half
                r = self._points_to_view(st.page, (x - 1.3 * half, cy - half, x + 1.3 * half, cy + half))
                if r is not None:
                    hover = (r, pitch_name(step, alter, octave))
        if hover != self._hover:
            self._hover = hover
            self.viewport().update()

    def leaveEvent(self, ev):
        if self._hover is not None:
            self._hover = None
            self.viewport().update()
        super().leaveEvent(ev)

    def _paint_hover(self):
        r, name = self._hover
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(30, 110, 230)
        p.setPen(QPen(color, 1.5))
        color.setAlpha(90)
        p.setBrush(color)
        p.drawEllipse(r)
        f = p.font()
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        box = QRectF(r.center().x() - fm.horizontalAdvance(name) / 2 - 4,
                     r.top() - fm.height() - 6, fm.horizontalAdvance(name) + 8, fm.height() + 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 230))
        p.drawRoundedRect(box, 3, 3)
        p.setPen(QColor(20, 80, 180))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, name)
        p.end()

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key.Key_Escape:
            if self._drag is not None:   # cancel a drag
                self._drag = None
                self.viewport().unsetCursor()
                self.viewport().update()
                return
            self.leave.emit()
            return
        cmd = entry_command(ev)
        if cmd:
            self.entryCommand.emit(cmd)
            ev.accept()
            return
        super().keyPressEvent(ev)
