"""An on-screen piano for quick note entry: a click enters that note (as a
MIDI keyboard's would), Shift+click adds it to the chord at the cursor."""
from __future__ import annotations

from PyQt6.QtCore import QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QSizePolicy, QWidget

_BLACK = {1, 3, 6, 8, 10}          # semitones above C that are black keys
_NAMES = "C D EF G A B"


class PianoWidget(QWidget):
    keyClicked = pyqtSignal(int, bool)     # MIDI key, Shift held (add to the chord)
    keyReleased = pyqtSignal(int)          # (for recording: how long it was held)

    def __init__(self, low: int = 36, high: int = 96, parent=None):
        super().__init__(parent)
        self.low, self.high = low, high    # C2 … C7: five octaves
        self.lit: set[int] = set()         # keys shown pressed
        self._pressed: int | None = None
        self.setMinimumSize(360, 70)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setToolTip("Click a key to enter that note after the cursor (in Select mode with\n"
                        "the cursor on a note: to replace it); Shift+click adds it to the chord")
        self._unlight = QTimer(self, singleShot=True, interval=250)
        self._unlight.timeout.connect(self._clear_lit)

    def sizeHint(self) -> QSize:
        return QSize(720, 110)

    # -- geometry ----------------------------------------------------------
    def _whites(self) -> list[int]:
        return [k for k in range(self.low, self.high + 1) if k % 12 not in _BLACK]

    def _rects(self) -> dict[int, QRectF]:
        whites = self._whites()
        w = self.width() / len(whites)
        h = self.height() - 1
        out: dict[int, QRectF] = {}
        for i, k in enumerate(whites):
            out[k] = QRectF(i * w, 0, w, h)
        bw, bh = w * 0.6, h * 0.62
        for k in range(self.low, self.high + 1):
            if k % 12 in _BLACK:
                left = out[k - 1]
                out[k] = QRectF(left.right() - bw / 2, 0, bw, bh)
        return out

    def key_at(self, x: float, y: float) -> int | None:
        rects = self._rects()
        for k, r in rects.items():           # black keys lie on top
            if k % 12 in _BLACK and r.contains(x, y):
                return k
        for k, r in rects.items():
            if k % 12 not in _BLACK and r.contains(x, y):
                return k
        return None

    # -- drawing -------------------------------------------------------------
    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rects = self._rects()
        lit = QColor(30, 110, 230)
        line = QPen(QColor(90, 90, 90), 1)
        f = QFont(self.font())
        f.setPointSizeF(max(6.0, min(9.0, rects[self.low].width() / 3)))
        p.setFont(f)
        for k, r in rects.items():
            if k % 12 in _BLACK:
                continue
            p.setPen(line)
            p.setBrush(lit.lighter(160) if k in self.lit else QColor(255, 255, 255))
            p.drawRect(r)
            if k % 12 == 0:                   # C2 … C7, middle C marked
                p.setPen(QColor(30, 110, 230) if k == 60 else QColor(110, 110, 110))
                p.drawText(r.adjusted(0, 0, 0, -3), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                           f"C{k // 12 - 1}")
        for k, r in rects.items():
            if k % 12 not in _BLACK:
                continue
            p.setPen(line)
            p.setBrush(lit if k in self.lit else QColor(25, 25, 25))
            p.drawRect(r)
        p.end()

    def show_keys(self, keys, hold: bool = False):
        """Light keys (played on a MIDI keyboard, or clicked)."""
        self.lit = set(keys)
        self.update()
        if not hold:
            self._unlight.start()

    def _clear_lit(self):
        if self._pressed is None:
            self.lit = set()
            self.update()

    # -- mouse ---------------------------------------------------------------
    def mousePressEvent(self, ev):
        if ev.button() != Qt.MouseButton.LeftButton:
            return
        k = self.key_at(ev.position().x(), ev.position().y())
        if k is None:
            return
        self._pressed = k
        self.show_keys([k], hold=True)
        shift = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        self.keyClicked.emit(k, shift)

    def mouseReleaseEvent(self, _ev):
        if self._pressed is not None:
            self.keyReleased.emit(self._pressed)
        self._pressed = None
        self._unlight.start()

    @staticmethod
    def name(key: int) -> str:
        n = _NAMES[key % 12].strip() or (_NAMES[key % 12 - 1] + "♯")
        return f"{n}{key // 12 - 1}"
