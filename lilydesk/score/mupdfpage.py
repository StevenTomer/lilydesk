"""qpageview pages rendered with PyMuPDF (the PyPI PyQt6 wheels have no QtPdf).

Renders exactly the requested tile (MuPDF can clip), so zoomed-in scores stay
cheap. MuPDF documents are not thread safe, so each document is a mutex.
"""
from __future__ import annotations

import threading

import pymupdf
from PyQt6.QtCore import QSizeF
from PyQt6.QtGui import QImage, QPainter, QTransform

from qpageview import document, page, render


class _Doc:
    """A MuPDF document plus the lock qpageview's render threads use."""
    def __init__(self, path: str):
        self.doc = pymupdf.open(path)
        self.lock = threading.Lock()

    def __enter__(self):
        self.lock.acquire()
        return self.doc

    def __exit__(self, *exc):
        self.lock.release()


class MuPdfPage(page.AbstractRenderedPage):
    def __init__(self, doc: _Doc, pageNumber: int, renderer=None, crop=None):
        """crop: (x0, y0, x1, y1) in points to show only that part of the page."""
        super().__init__(renderer)
        self.document = doc
        self.pageNumber = pageNumber
        with doc as d:
            r = d[pageNumber].rect
        if crop:
            x0, y0, x1, y1 = (max(0, crop[0]), max(0, crop[1]),
                              min(r.width, crop[2]), min(r.height, crop[3]))
            self.origin = (x0, y0)
            self.setPageSize(QSizeF(x1 - x0, y1 - y0))
        else:
            self.origin = (0.0, 0.0)
            self.setPageSize(QSizeF(r.width, r.height))

    def mutex(self):
        return self.document

    def group(self):
        return self.document

    def ident(self):
        return self.pageNumber


class MuPdfDocument(document.SingleSourceDocument):
    def __init__(self, source=None, renderer=None, crops: dict | None = None):
        """crops: 1-based page number -> (x0, y0, x1, y1) points."""
        super().__init__(source, renderer or MuPdfRenderer())
        self.crops = crops or {}

    def createPages(self):
        src = self.source()
        if not src:
            return ()
        doc = _Doc(src)
        return [MuPdfPage(doc, n, self.renderer, self.crops.get(n + 1))
                for n in range(doc.doc.page_count)]


class MuPdfRenderer(render.AbstractRenderer):
    def render(self, page, key, tile, paperColor=None):
        if key.rotation:
            return super().render(page, key, tile, paperColor)
        return self._image(page, key, tile, paperColor)

    def draw(self, page, painter: QPainter, key, tile, paperColor=None):
        painter.drawImage(0, 0, self._image(page, key, tile, paperColor))

    def _image(self, page, key, tile, paperColor):
        size = page.pageSize()
        sx = key.width / size.width()
        sy = key.height / size.height()
        ox, oy = page.origin
        clip = pymupdf.Rect(ox + tile.x / sx, oy + tile.y / sy,
                            ox + (tile.x + tile.w) / sx, oy + (tile.y + tile.h) / sy)
        with page.document as d:
            pix = d[page.pageNumber].get_pixmap(matrix=pymupdf.Matrix(sx, sy), clip=clip,
                                                alpha=False, annots=False)
        img = QImage(pix.samples, pix.width, pix.height, pix.stride,
                     QImage.Format.Format_RGB888).copy()
        if paperColor is not None and paperColor.lightness() < 255:
            # Tint white paper (e.g. a cream background) without touching ink.
            p = QPainter(img)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
            p.fillRect(img.rect(), paperColor)
            p.end()
        return img
