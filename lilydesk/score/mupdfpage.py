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
    def __init__(self, doc: _Doc, pageNumber: int, renderer=None):
        super().__init__(renderer)
        self.document = doc
        self.pageNumber = pageNumber
        with doc as d:
            r = d[pageNumber].rect
        self.setPageSize(QSizeF(r.width, r.height))

    def mutex(self):
        return self.document

    def group(self):
        return self.document

    def ident(self):
        return self.pageNumber


class MuPdfDocument(document.SingleSourceDocument):
    def __init__(self, source=None, renderer=None):
        super().__init__(source, renderer or MuPdfRenderer())

    def createPages(self):
        src = self.source()
        if not src:
            return ()
        doc = _Doc(src)
        return [MuPdfPage(doc, n, self.renderer) for n in range(doc.doc.page_count)]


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
        clip = pymupdf.Rect(tile.x / sx, tile.y / sy, (tile.x + tile.w) / sx, (tile.y + tile.h) / sy)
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
