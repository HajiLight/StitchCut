"""Makes the program icon files from their source, stitchcut/resources/stitchcut_icon.svg.

    python tools/make_icon.py

Writes stitchcut/resources/stitchcut.ico (16 to 256 px, for Windows and the .exe) and
stitchcut/resources/stitchcut_256.png.  The icon is drawn by hand for this project; the SVG
file says so and is the only source.  Run it again after changing the SVG.
"""

from __future__ import annotations

import os
from pathlib import Path
import struct
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402

RESOURCES = Path(__file__).resolve().parents[1] / "stitchcut" / "resources"
SOURCE = RESOURCES / "stitchcut_icon.svg"
ICO = RESOURCES / "stitchcut.ico"
PNG = RESOURCES / "stitchcut_256.png"
SIZES = (16, 24, 32, 48, 64, 128, 256)


def render_png(renderer: QSvgRenderer, size: int) -> bytes:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def ico_file(images: list[tuple[int, bytes]]) -> bytes:
    """An ICO file holding PNG images (the form Windows Vista and later read)."""
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries, payload = b"", b""
    for size, png in images:
        dimension = 0 if size >= 256 else size  # 0 means 256 in the ICO directory
        entries += struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32, len(png), offset + len(payload))
        payload += png
    return header + entries + payload


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    renderer = QSvgRenderer(str(SOURCE))
    if not renderer.isValid():
        print(f"Cannot read {SOURCE}", file=sys.stderr)
        return 1
    images = [(size, render_png(renderer, size)) for size in SIZES]
    ICO.write_bytes(ico_file(images))
    PNG.write_bytes(images[-1][1])
    print(f"Written {ICO.name} ({', '.join(str(s) for s in SIZES)} px) and {PNG.name}")
    del app
    return 0


if __name__ == "__main__":
    sys.exit(main())
