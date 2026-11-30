"""Draws lilydesk's icon (a note on a page) into build/lilydesk.ico."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QRectF, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen  # noqa: E402

app = QGuiApplication(sys.argv[:1])
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "build")
os.makedirs(out, exist_ok=True)
pngs = []
for size in (16, 24, 32, 48, 64, 128, 256):
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 256
    p.setPen(QPen(QColor(60, 50, 40), max(1.0, 6 * s)))
    p.setBrush(QColor(250, 244, 230))
    p.drawRoundedRect(QRectF(28 * s, 12 * s, 200 * s, 232 * s), 18 * s, 18 * s)
    p.setPen(QPen(QColor(120, 110, 100), max(1.0, 3 * s)))
    for i in range(5):                       # a staff
        y = (70 + i * 26) * s
        p.drawLine(int(48 * s), int(y), int(208 * s), int(y))
    p.setPen(QColor(25, 25, 25))
    f = QFont("Segoe UI Symbol")
    f.setPixelSize(int(190 * s))
    p.setFont(f)
    p.drawText(QRectF(28 * s, 0, 200 * s, 256 * s), Qt.AlignmentFlag.AlignCenter, "♪")
    p.end()
    path = os.path.join(out, f"icon{size}.png")
    img.save(path)
    pngs.append(path)

# An .ico of PNG images (Windows Vista and later read them).
import struct  # noqa: E402

blobs = [open(pth, "rb").read() for pth in pngs]
sizes = (16, 24, 32, 48, 64, 128, 256)
head = struct.pack("<HHH", 0, 1, len(blobs))
offset = 6 + 16 * len(blobs)
entries = b""
for size, blob in zip(sizes, blobs):
    entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(blob), offset)
    offset += len(blob)
with open(os.path.join(out, "lilydesk.ico"), "wb") as f:
    f.write(head + entries + b"".join(blobs))
print("wrote", os.path.join(out, "lilydesk.ico"))
