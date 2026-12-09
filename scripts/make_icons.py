"""Genera assets/icons/<tamaño>.png a partir de assets/logo.svg (solo hace falta si cambias el logo).  Uso: python scripts/make_icons.py"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def render(svg, size):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    r = QSvgRenderer(str(svg))
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    r.render(p)
    p.end()
    return img


def main():
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)  # noqa: F841
    from nova.ui import branding
    branding.ICONS.mkdir(parents=True, exist_ok=True)
    for n in branding.SIZES:
        out = branding.ICONS / f"{n}.png"
        if not render(branding.LOGO, n).save(str(out)):
            sys.exit(f"No pude escribir {out}")
        print("✔", out.relative_to(ROOT))


if __name__ == "__main__":
    main()
