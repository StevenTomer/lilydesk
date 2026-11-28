"""Pictures for the keypad's buttons, drawn with LilyPond's own music font
(Emmentaler), so a staccato button shows the staccato LilyPond prints.

Emmentaler keeps its symbols in the Private Use Area, at code points that
can differ between LilyPond versions, so LilyPond itself is asked for them
(by glyph name) once per version; the answer is cached.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import tempfile

from PyQt6.QtCore import QObject, QPointF, QProcess, QRectF, QStandardPaths, Qt, pyqtSignal
from PyQt6.QtGui import (QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath,
                         QPainterPathStroker, QPalette, QPen, QPixmap)
from PyQt6.QtWidgets import QApplication

GLYPH_NAMES = [
    "noteheads.s0", "noteheads.s1", "noteheads.s2", "flags.u3", "flags.u4", "flags.u5", "flags.u6",
    "rests.0", "rests.1", "rests.2", "rests.3", "dots.dot",
    "accidentals.sharp", "accidentals.flat", "accidentals.natural",
    "scripts.staccato", "scripts.sforzato", "scripts.tenuto", "scripts.umarcato",
    "scripts.ustaccatissimo", "scripts.uportato", "scripts.ufermata", "scripts.trill",
    "scripts.turn", "scripts.prall", "scripts.mordent", "scripts.upbow", "scripts.downbow",
    "scripts.segno", "scripts.coda", "scripts.rcomma", "scripts.espr",
    "clefs.G", "clefs.F", "clefs.C", "timesig.C44", "pedal.Ped",
    "scripts.uupbow", "scripts.udownbow",
]
# Names that changed between LilyPond versions (2.25 has up/down variants).
ALIASES = {"scripts.upbow": ("scripts.uupbow",), "scripts.downbow": ("scripts.udownbow",)}

_QUERY = r"""
#(let ((font (ly:system-font-load "emmentaler-20")))
   (for-each (lambda (n)
               ;; name -> glyph index -> code point (2.25 dropped
               ;; ly:font-glyph-name-to-charcode; this works in both)
               (let* ((i (ly:font-glyph-name-to-index font n))
                      (c (if (< i 0) 0 (ly:font-index-to-charcode font i))))
                 (format #t "GLYPH ~a ~a\n" n c)))
             '(%s)))
"""


def emmentaler_file(lilypond: str) -> str | None:
    """LilyPond's own copy (share/lilypond/<version>/fonts/otf), or one a
    distribution installed with the system fonts (Fedora: share/fonts/lilypond)."""
    exe = shutil.which(lilypond) or lilypond
    if not exe or not os.path.exists(exe):
        return None
    base = os.path.dirname(os.path.dirname(os.path.realpath(exe)))
    for pattern in (("share", "lilypond", "*", "fonts", "otf"), ("share", "fonts", "lilypond"),
                    ("share", "fonts", "*", "lilypond"), ("share", "fonts", "opentype", "*")):
        found = sorted(glob.glob(os.path.join(base, *pattern, "emmentaler-20.otf")))
        if found:
            return found[-1]
    return None


def _cache_key(exe: str) -> str:
    import hashlib
    real = os.path.realpath(shutil.which(exe) or exe)
    try:
        stamp = str(os.path.getmtime(real))
    except OSError:
        stamp = ""
    return hashlib.sha1((real + stamp).encode()).hexdigest()[:12]


class MusicFont(QObject):
    """Emmentaler, loaded into Qt, with its glyph code points. `ready` fires
    when the code points are known (at once, if cached)."""
    ready = pyqtSignal()

    def __init__(self, lilypond: str, parent=None):
        super().__init__(parent)
        self.family: str | None = None
        self.codes: dict[str, int] = {}
        self._proc: QProcess | None = None
        path = emmentaler_file(lilypond)
        fid = QFontDatabase.addApplicationFont(path) if path else -1
        fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        if fams:
            self.family = fams[0]
        elif "Emmentaler-20" in QFontDatabase.families():
            self.family = "Emmentaler-20"      # installed as a system font
        else:
            return
        cache_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation) \
            or tempfile.gettempdir()
        self._cache = os.path.join(cache_dir, f"emmentaler-{_cache_key(lilypond)}.json")
        try:
            with open(self._cache, encoding="utf-8") as f:
                codes = json.load(f)
            if all(n in codes for n in GLYPH_NAMES):
                self.codes = codes
                return
        except (OSError, ValueError):
            pass
        self._ask(lilypond)

    def _ask(self, lilypond: str) -> None:
        fd, ly = tempfile.mkstemp(suffix=".ly")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(_QUERY % " ".join(f'"{n}"' for n in GLYPH_NAMES))
        self._query_file = ly
        self._proc = QProcess(self)
        self._proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._proc.finished.connect(self._answered)
        self._proc.start(lilypond, ["-s", ly])

    def _answered(self, *_):
        out = bytes(self._proc.readAll()).decode(errors="replace")
        try:
            os.unlink(self._query_file)
        except OSError:
            pass
        codes = {n: 0 for n in GLYPH_NAMES}     # 0: not in this version's font
        for line in out.splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[0] == "GLYPH" and parts[2].isdigit():
                codes[parts[1]] = int(parts[2])
        if any(codes.values()):
            self.codes = codes
            try:
                os.makedirs(os.path.dirname(self._cache), exist_ok=True)
                with open(self._cache, "w", encoding="utf-8") as f:
                    json.dump(codes, f)
            except OSError:
                pass
            self.ready.emit()

    def char(self, name: str) -> str | None:
        for n in (name, *ALIASES.get(name, ())):
            c = self.codes.get(n)
            if c:
                return chr(c)
        return None

    @property
    def ok(self) -> bool:
        return bool(self.family and self.codes)


# -- drawing ---------------------------------------------------------------------
# A glyph spec is a tuple:
#   ("note", "8", dotted)        a note value
#   ("g", "scripts.staccato")    one Emmentaler glyph
#   ("dyn", "mf")                a dynamic in Emmentaler's letters
#   ("t", "Abc", {"italic": 1})  text in the UI font (size, italic, bold)
#   ("seq", [spec, ...])         side by side
#   ("draw", name)               a drawn picture (bar lines, hairpins, slurs…)

_FALLBACK = {
    "scripts.staccato": "·", "scripts.sforzato": ">", "scripts.tenuto": "–",
    "scripts.umarcato": "^", "scripts.ustaccatissimo": "▾", "scripts.ufermata": "𝄐",
    "scripts.trill": "tr", "accidentals.sharp": "♯", "accidentals.flat": "♭",
    "accidentals.natural": "♮", "rests.2": "𝄽", "clefs.G": "𝄞", "clefs.F": "𝄢",
    "dots.dot": "•", "noteheads.s2": "●",
}


class GlyphPainter:
    def __init__(self, font: MusicFont | None):
        self.font = font

    def _music_path(self, name_or_text: str, size: float, is_name: bool = True) -> QPainterPath | None:
        f = self.font
        if not f or not f.ok:
            return None
        s = f.char(name_or_text) if is_name else name_or_text
        if not s:
            return None
        qf = QFont(f.family)
        qf.setPixelSize(max(1, round(size)))
        p = QPainterPath()
        p.addText(0, 0, qf, s)
        return p

    def icon(self, spec, px: int, color: QColor | None = None) -> QIcon:
        app = QApplication.instance()
        dpr = app.devicePixelRatio() if app else 1.0
        pal = app.palette() if app else QPalette()
        icon = QIcon()
        for mode, role_color in ((QIcon.Mode.Normal, color or pal.color(QPalette.ColorRole.ButtonText)),
                                 (QIcon.Mode.Active, color or pal.color(QPalette.ColorRole.ButtonText)),
                                 (QIcon.Mode.Selected, pal.color(QPalette.ColorRole.HighlightedText)),
                                 (QIcon.Mode.Disabled, pal.color(QPalette.ColorGroup.Disabled,
                                                                 QPalette.ColorRole.ButtonText))):
            pm = QPixmap(round(px * dpr), round(px * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            self.paint(p, QRectF(0, 0, px, px), spec, role_color)
            p.end()
            icon.addPixmap(pm, mode)
        return icon

    # Every picture is a path, fitted into the button (small symbols are not
    # blown up: `scale` caps the size relative to a staff space).
    def paint(self, p: QPainter, box: QRectF, spec, color: QColor) -> None:
        ss = box.height() * 0.2            # a staff space, in pixels
        path, fill = self.path(spec, ss)
        if path is None or path.isEmpty():
            return
        r = path.boundingRect()
        margin = box.width() * 0.12
        avail = box.adjusted(margin, margin, -margin, -margin)
        k = min(1.0, avail.width() / max(r.width(), 1e-6), avail.height() / max(r.height(), 1e-6))
        p.save()
        p.translate(avail.center())
        p.scale(k, k)
        p.translate(-r.center())
        if fill:
            p.fillPath(path, color)
        else:
            p.setPen(QPen(color, max(1.0, ss * 0.18) / k, cap=Qt.PenCapStyle.RoundCap))
            p.drawPath(path)
        p.restore()

    def path(self, spec, ss: float) -> tuple[QPainterPath | None, bool]:
        kind = spec[0]
        if kind == "note":
            return self._note(spec[1], len(spec) > 2 and spec[2], ss), True
        if kind == "g":
            path = self._music_path(spec[1], ss * 4 * (spec[2] if len(spec) > 2 else 1.0))
            if path is None:
                return self._text(_FALLBACK.get(spec[1], "?"), ss * 3, {}), True
            return path, True
        if kind == "dyn":
            path = self._music_path(spec[1], ss * 4 * (0.9 if len(spec[1]) > 2 else 1.1), is_name=False)
            if path is None:
                return self._text(spec[1], ss * 2.6, {"italic": 1, "bold": 1}), True
            return path, True
        if kind == "t":
            opts = spec[2] if len(spec) > 2 else {}
            return self._text(spec[1], ss * 2.6 * opts.get("size", 1.0), opts), True
        if kind == "seq":
            out = QPainterPath()
            x = 0.0
            for part in spec[1]:
                sub, _fill = self.path(part, ss)
                if sub is None or sub.isEmpty():
                    continue
                r = sub.boundingRect()
                out.addPath(sub.translated(x - r.left(), 0))
                x += r.width() + ss * 0.3
            return out, True
        if kind == "draw":
            return self._drawn(spec[1], ss)
        return None, True

    def _text(self, s: str, size: float, opts: dict) -> QPainterPath:
        f = QFont()
        f.setPixelSize(max(1, round(size)))
        f.setItalic(bool(opts.get("italic")))
        f.setBold(bool(opts.get("bold")))
        p = QPainterPath()
        p.addText(0, 0, f, s)
        return p

    def _note(self, d: str, dotted: bool, ss: float) -> QPainterPath:
        head = {"1": "noteheads.s0", "2": "noteheads.s1"}.get(d, "noteheads.s2")
        hp = self._music_path(head, ss * 4)
        out = QPainterPath()
        if hp is None:   # no music font: a simple drawn note
            out.addEllipse(QRectF(0, -ss, ss * 1.3, ss))
            hr = out.boundingRect()
        else:
            out.addPath(hp)
            hr = hp.boundingRect()
        if d != "1":
            stem_x = hr.right() - ss * 0.13
            top = hr.center().y() - ss * {"16": 3.9, "32": 4.6, "64": 5.3}.get(d, 3.4)
            out.addRect(QRectF(stem_x, top, ss * 0.13, hr.center().y() - top))
            flag = {"8": "flags.u3", "16": "flags.u4", "32": "flags.u5", "64": "flags.u6"}.get(d)
            if flag:
                fp = self._music_path(flag, ss * 4)
                if fp is not None:
                    out.addPath(fp.translated(stem_x, top))
        if dotted:
            dp = self._music_path("dots.dot", ss * 4)
            if dp is not None:
                out.addPath(dp.translated(hr.right() + ss * 0.4, hr.center().y() - dp.boundingRect().center().y()))
        return out

    def _drawn(self, name: str, ss: float) -> tuple[QPainterPath, bool]:
        p = QPainterPath()
        h = ss * 4      # a staff's height
        if name in ("bar.double", "bar.final", "bar.repeat-start", "bar.repeat-end", "bar"):
            thin, thick, gap = ss * 0.16, ss * 0.5, ss * 0.45
            parts = {"bar": [("l", thin)], "bar.double": [("l", thin), ("g", gap), ("l", thin)],
                     "bar.final": [("l", thin), ("g", gap), ("l", thick)],
                     "bar.repeat-start": [("l", thick), ("g", gap), ("l", thin), ("g", gap), ("d", 0)],
                     "bar.repeat-end": [("d", 0), ("g", gap), ("l", thin), ("g", gap), ("l", thick)]}[name]
            x = 0.0
            for kind, w in parts:
                if kind == "l":
                    p.addRect(QRectF(x, 0, w, h))
                    x += w
                elif kind == "g":
                    x += w
                else:
                    r = ss * 0.25
                    p.addEllipse(QPointF(x + r, h * 0.375), r, r)
                    p.addEllipse(QPointF(x + r, h * 0.625), r, r)
                    x += 2 * r
            # staff lines for context
            frame = QPainterPath()
            for i in range(5):
                frame.addRect(QRectF(-ss, i * ss - ss * 0.03, x + 2 * ss, ss * 0.06))
            return p.united(frame), True
        if name in ("cresc", "decresc", "cresc.end"):
            w = ss * 4.5
            if name == "decresc":
                p.moveTo(0, -ss * 0.8)
                p.lineTo(w, 0)
                p.lineTo(0, ss * 0.8)
            else:
                p.moveTo(w, -ss * 0.8)
                p.lineTo(0, 0)
                p.lineTo(w, ss * 0.8)
            if name == "cresc.end":
                p.moveTo(w + ss * 0.7, -ss * 1.1)
                p.lineTo(w + ss * 0.7, ss * 1.1)
            return p, False
        if name in ("slur", "tie", "phrasing"):
            heads = QPainterPath()
            hp = self._music_path("noteheads.s2", ss * 4)
            w = ss * (3.2 if name == "tie" else 4.5)
            if hp is not None:
                heads.addPath(hp)
                heads.addPath(hp.translated(w, 0 if name == "tie" else -ss))
            arc = QPainterPath()
            y = -ss * 1.6 if name != "tie" else ss * 0.9
            arc.moveTo(ss * 0.6, y)
            arc.quadTo(w / 2 + ss * 0.6, y + (-ss * 1.6 if name != "tie" else ss * 1.0), w + ss * 0.6,
                       y - (ss if name == "slur" else 0))
            stroke = QPainterPath(arc)
            st = QPainterPathStroker()
            st.setWidth(ss * 0.22)
            st.setCapStyle(Qt.PenCapStyle.RoundCap)
            return heads.united(st.createStroke(stroke)), True
        if name in ("slur-start", "slur-end"):
            return self._text("(" if name == "slur-start" else ")", ss * 4, {}), True
        if name == "triplet":
            p.moveTo(0, ss * 0.6)
            p.lineTo(0, 0)
            p.lineTo(ss * 1.5, 0)
            p.moveTo(ss * 3.3, 0)
            p.lineTo(ss * 4.8, 0)
            p.lineTo(ss * 4.8, ss * 0.6)
            st = QPainterPathStroker()
            st.setWidth(ss * 0.16)
            out = st.createStroke(p)
            three = self._text("3", ss * 2.4, {"italic": 1, "bold": 1})
            r = three.boundingRect()
            out.addPath(three.translated(ss * 2.4 - r.center().x(), -r.center().y()))
            return out, True
        if name in ("grace", "acciaccatura"):
            note = self._note("8", False, ss * 0.7)
            r = note.boundingRect()
            st = QPainterPathStroker()
            st.setWidth(ss * 0.14)
            slash = QPainterPath()
            slash.moveTo(r.left() + r.width() * 0.25, r.top() + r.height() * 0.62)
            slash.lineTo(r.right(), r.top() + r.height() * 0.1)
            return note.united(st.createStroke(slash)), True
        if name in ("8va", "8vb"):
            t = self._text(name, ss * 2.4, {"italic": 1, "bold": 1})
            r = t.boundingRect()
            dash = QPainterPath()
            for i in range(3):
                dash.addRect(QRectF(r.right() + ss * (0.4 + i * 0.9), r.top() + ss * 0.2, ss * 0.5, ss * 0.14))
            dash.addRect(QRectF(r.right() + ss * 2.8, r.top() + ss * 0.2, ss * 0.14, ss * 0.9))
            return t.united(dash), True
        if name == "time":
            f = self.font
            if f and f.ok:
                top = self._music_path("3", ss * 4, is_name=False)
                bot = self._music_path("4", ss * 4, is_name=False)
                if top is not None and bot is not None:
                    out = QPainterPath()
                    out.addPath(top.translated(0, -ss * 2))
                    out.addPath(bot)
                    return out, True
            return self._text("¾", ss * 3, {}), True
        if name == "tempo":
            note = self._note("4", False, ss)
            eq = self._text("=", ss * 2.6, {})
            r = note.boundingRect()
            out = QPainterPath(note)
            out.addPath(eq.translated(r.right() + ss * 0.5, 0))
            return out, True
        if name == "key":
            out = QPainterPath()
            sh = self._music_path("accidentals.sharp", ss * 4)
            fl = self._music_path("accidentals.flat", ss * 4)
            if sh is None or fl is None:
                return self._text("♯♭", ss * 3, {}), True
            out.addPath(sh)
            out.addPath(fl.translated(sh.boundingRect().width() + ss * 0.4, 0))
            return out, True
        if name in ("undo", "redo"):
            # A curved arrow: an arc, and its head.
            arc = QPainterPath()
            w, h = ss * 4.4, ss * 2.6
            if name == "undo":
                arc.moveTo(w, h)
                arc.cubicTo(w, -h * 0.25, ss * 0.8, -h * 0.35, ss * 0.5, h * 0.35)
                tip = QPointF(ss * 0.5, h * 0.35)
                head = [QPointF(tip.x() - ss * 0.9, tip.y() - ss * 0.9), tip,
                        QPointF(tip.x() + ss * 0.9, tip.y() - ss * 0.5)]
            else:
                arc.moveTo(0, h)
                arc.cubicTo(0, -h * 0.25, w - ss * 0.8, -h * 0.35, w - ss * 0.5, h * 0.35)
                tip = QPointF(w - ss * 0.5, h * 0.35)
                head = [QPointF(tip.x() + ss * 0.9, tip.y() - ss * 0.9), tip,
                        QPointF(tip.x() - ss * 0.9, tip.y() - ss * 0.5)]
            arc.moveTo(head[0])
            arc.lineTo(head[1])
            arc.lineTo(head[2])
            return arc, False
        if name == "copy":
            p.addRoundedRect(QRectF(0, 0, ss * 2.6, ss * 3.2), ss * 0.3, ss * 0.3)
            p.addRoundedRect(QRectF(ss * 1.2, ss * 1.2, ss * 2.6, ss * 3.2), ss * 0.3, ss * 0.3)
            return p, False
        if name == "paste":
            p.addRoundedRect(QRectF(0, ss * 0.5, ss * 3.2, ss * 3.8), ss * 0.3, ss * 0.3)
            p.addRoundedRect(QRectF(ss * 0.9, 0, ss * 1.4, ss * 1.0), ss * 0.2, ss * 0.2)
            for i in range(3):
                p.moveTo(ss * 0.7, ss * (1.8 + i * 0.8))
                p.lineTo(ss * 2.5, ss * (1.8 + i * 0.8))
            return p, False
        if name == "cut":
            p.addEllipse(QPointF(ss * 0.8, ss * 3.4), ss * 0.7, ss * 0.7)
            p.addEllipse(QPointF(ss * 3.2, ss * 3.4), ss * 0.7, ss * 0.7)
            p.moveTo(ss * 1.3, ss * 2.9)
            p.lineTo(ss * 3.2, 0)
            p.moveTo(ss * 2.7, ss * 2.9)
            p.lineTo(ss * 0.8, 0)
            return p, False
        if name == "selectall":
            # A dashed box round two notes.
            heads = QPainterPath()
            hp = self._music_path("noteheads.s2", ss * 4)
            if hp is not None:
                r = hp.boundingRect()
                heads.addPath(hp.translated(ss * 1.0 - r.left(), ss * 2.4 - r.center().y()))
                heads.addPath(hp.translated(ss * 2.6 - r.left(), ss * 1.6 - r.center().y()))
            box = QPainterPath()
            x0, y0, x1, y1 = 0.0, 0.0, ss * 4.6, ss * 4.0
            step = ss * 0.7
            x = x0
            while x < x1:                     # dashes along top and bottom
                box.addRect(QRectF(x, y0, min(step * 0.6, x1 - x), ss * 0.18))
                box.addRect(QRectF(x, y1 - ss * 0.18, min(step * 0.6, x1 - x), ss * 0.18))
                x += step
            y = y0
            while y < y1:                     # and the sides
                box.addRect(QRectF(x0, y, ss * 0.18, min(step * 0.6, y1 - y)))
                box.addRect(QRectF(x1 - ss * 0.18, y, ss * 0.18, min(step * 0.6, y1 - y)))
                y += step
            return heads.united(box), True
        return self._text("?", ss * 3, {}), True
