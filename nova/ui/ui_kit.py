"""Piezas visuales reutilizables: fondo aurora, tarjetas de cristal, iconos vectoriales, pestañas animadas, sliders y anillos."""
import math
import random
import time

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPolygonF, QRadialGradient)
from PySide6.QtWidgets import QApplication, QAbstractButton, QGraphicsOpacityEffect, QSlider, QStackedWidget, QWidget

from nova.core import config

C = {"base": "#11111b", "mantle": "#181825", "surface": "#1e1e2e", "s1": "#313244", "s2": "#45475a", "ov": "#6c7086",
     "sub": "#a6adc8", "text": "#cdd6f4", "blue": "#89b4fa", "mauve": "#cba6f7", "pink": "#f5c2e7", "teal": "#94e2d5",
     "green": "#a6e3a1", "yellow": "#f9e2af", "peach": "#fab387", "red": "#f38ba8"}
RADIUS = 26


def qc(c, a=255):
    """Color a partir de un nombre de la paleta, un «#hex» o un QColor, con transparencia a (0-255)."""
    q = QColor(c) if isinstance(c, QColor) else QColor(C.get(c, c))
    q.setAlpha(max(0, min(255, int(a))))
    return q


def font(pt, weight=QFont.Normal):
    f = QFont()
    f.setPointSizeF(pt)
    f.setWeight(weight)
    return f


# ───────────────────────── iconos vectoriales (cuadrícula de 24×24 centrada) ─────────────────────────
def _poly(*pts):
    return QPolygonF([QPointF(x, y) for x, y in pts])


def draw_icon(p, name, rect, color, width=1.9):
    p.save()
    p.translate(rect.center())
    s = min(rect.width(), rect.height()) / 24.0
    p.scale(s, s)
    pen = QPen(color, width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    R = QRectF
    if name == "chat":
        p.drawRoundedRect(R(-9, -8, 18, 13), 4, 4)
        p.drawPolyline(_poly((-4, 5), (-6, 10), (1, 5)))
    elif name == "timer":
        p.drawEllipse(QPointF(0, 2), 8, 8)
        p.drawLine(QPointF(0, 2), QPointF(0, -3))
        p.drawLine(QPointF(-3, -9), QPointF(3, -9))
        p.drawLine(QPointF(5.7, -3.7), QPointF(7.5, -5.5))
    elif name == "bell":  # campana: cuerpo, borde y badajo
        path = QPainterPath()
        path.moveTo(-7, 5)
        path.cubicTo(-5.5, 3, -5.5, -1, -5.5, -3.5)
        path.cubicTo(-5.5, -7, -3, -8.5, 0, -8.5)
        path.cubicTo(3, -8.5, 5.5, -7, 5.5, -3.5)
        path.cubicTo(5.5, -1, 5.5, 3, 7, 5)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(0, -10.5), QPointF(0, -8.5))
        p.drawArc(R(-2.6, 5.4, 5.2, 5), 180 * 16, 180 * 16)
    elif name == "sliders":
        for y, kx in ((-6, -3), (0, 4), (6, -1)):
            p.drawLine(QPointF(-9, y), QPointF(9, y))
            p.setBrush(color)
            p.drawEllipse(QPointF(kx, y), 2.4, 2.4)
            p.setBrush(Qt.NoBrush)
    elif name == "sparkle":
        path = QPainterPath(QPointF(0, -10))
        path.cubicTo(1, -3, 3, -1, 10, 0)
        path.cubicTo(3, 1, 1, 3, 0, 10)
        path.cubicTo(-1, 3, -3, 1, -10, 0)
        path.cubicTo(-3, -1, -1, -3, 0, -10)
        p.drawPath(path)
    elif name in ("mic", "mic_off"):
        p.drawRoundedRect(R(-3.2, -10, 6.4, 12), 3.2, 3.2)
        p.drawArc(R(-7, -6, 14, 14), 200 * 16, 140 * 16)
        p.drawLine(QPointF(0, 8), QPointF(0, 11))
        p.drawLine(QPointF(-3.5, 11), QPointF(3.5, 11))
        if name == "mic_off":
            p.setPen(QPen(qc("red"), width + 0.3, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(-8, -9), QPointF(8, 9))
    elif name == "gear":
        p.drawEllipse(QPointF(0, 0), 3.0, 3.0)
        p.drawEllipse(QPointF(0, 0), 6.4, 6.4)
        for k in range(8):
            t = k * math.pi / 4
            p.drawLine(QPointF(6.4 * math.cos(t), 6.4 * math.sin(t)), QPointF(9.4 * math.cos(t), 9.4 * math.sin(t)))
    elif name == "mini":  # ventana pequeña dentro de otra
        p.drawRoundedRect(R(-10, -8, 20, 16), 3, 3)
        p.drawRoundedRect(R(1, 0, 8, 5.5), 1.5, 1.5)
    elif name == "expand":
        for pts in (((-9, -3), (-9, -9), (-3, -9)), ((3, -9), (9, -9), (9, -3)), ((9, 3), (9, 9), (3, 9)), ((-3, 9), (-9, 9), (-9, 3))):
            p.drawPolyline(_poly(*pts))
    elif name == "close":
        p.drawLine(QPointF(-6, -6), QPointF(6, 6))
        p.drawLine(QPointF(-6, 6), QPointF(6, -6))
    elif name == "send":
        p.drawLine(QPointF(0, 8), QPointF(0, -7))
        p.drawPolyline(_poly((-6, -1), (0, -7), (6, -1)))
    elif name == "transfer":  # dos flechas: una sube y otra baja
        p.drawLine(QPointF(-4, 8), QPointF(-4, -7))
        p.drawPolyline(_poly((-8, -3), (-4, -7), (0, -3)))
        p.drawLine(QPointF(4, -8), QPointF(4, 7))
        p.drawPolyline(_poly((0, 3), (4, 7), (8, 3)))
    elif name == "download":
        p.drawLine(QPointF(0, -8), QPointF(0, 4))
        p.drawPolyline(_poly((-6, -2), (0, 4), (6, -2)))
        p.drawPolyline(_poly((-8, 4), (-8, 8), (8, 8), (8, 4)))
    elif name == "plus":
        p.drawLine(QPointF(0, -7), QPointF(0, 7))
        p.drawLine(QPointF(-7, 0), QPointF(7, 0))
    elif name in ("eye", "eye_off"):  # ojo abierto = se ve; ojo tachado = oculto
        path = QPainterPath()
        path.moveTo(-10, 0)
        path.quadTo(0, -10, 10, 0)
        path.quadTo(0, 10, -10, 0)
        p.drawPath(path)
        p.drawEllipse(QPointF(0, 0), 3, 3)
        if name == "eye_off":
            p.drawLine(QPointF(-8, 8), QPointF(8, -8))
    elif name == "chev_up":
        p.drawLine(QPointF(-6, 3), QPointF(0, -3))
        p.drawLine(QPointF(0, -3), QPointF(6, 3))
    elif name == "chev_down":
        p.drawLine(QPointF(-6, -3), QPointF(0, 3))
        p.drawLine(QPointF(0, 3), QPointF(6, -3))
    elif name == "grip":  # seis puntos: «agárrame y arrástrame»
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        for x in (-4, 4):
            for y in (-6, 0, 6):
                p.drawEllipse(QPointF(x, y), 1.6, 1.6)
    elif name == "play":
        p.setBrush(color)
        p.drawPolygon(_poly((-4, -8), (8, 0), (-4, 8)))
    elif name == "pause":
        p.setBrush(color)
        p.drawRoundedRect(R(-6, -7, 4, 14), 1.5, 1.5)
        p.drawRoundedRect(R(2, -7, 4, 14), 1.5, 1.5)
    elif name in ("prev", "next"):
        m = -1 if name == "prev" else 1
        p.setBrush(color)
        p.drawPolygon(_poly((-m * 7, -7), (m * 4, 0), (-m * 7, 7)))
        p.drawLine(QPointF(m * 7, -7), QPointF(m * 7, 7))
    elif name == "trash":
        p.drawLine(QPointF(-8, -5), QPointF(8, -5))
        p.drawPolyline(_poly((-3, -5), (-3, -8), (3, -8), (3, -5)))
        p.drawPolyline(_poly((-6, -3), (-5, 9), (5, 9), (6, -3)))
        p.drawLine(QPointF(-2, 0), QPointF(-2, 6))
        p.drawLine(QPointF(2, 0), QPointF(2, 6))
    elif name == "camera":
        p.drawRoundedRect(R(-10, -6, 20, 15), 3, 3)
        p.drawEllipse(QPointF(0, 1.5), 4.2, 4.2)
        p.drawPolyline(_poly((-4, -6), (-2.5, -9), (2.5, -9), (4, -6)))
    elif name == "region":
        p.drawPolyline(_poly((-6, -10), (-6, 6), (10, 6)))
        p.drawPolyline(_poly((-10, -6), (6, -6), (6, 10)))
    elif name == "lock":
        p.drawRoundedRect(R(-7, -1, 14, 11), 2.5, 2.5)
        p.drawArc(R(-4.5, -9, 9, 11), 0, 180 * 16)
        p.drawPoint(QPointF(0, 5))
    elif name == "globe":
        p.drawEllipse(QPointF(0, 0), 9, 9)
        p.drawEllipse(QPointF(0, 0), 4, 9)
        p.drawLine(QPointF(-9, 0), QPointF(9, 0))
    elif name == "terminal":
        p.drawRoundedRect(R(-10, -8, 20, 16), 3, 3)
        p.drawPolyline(_poly((-5, -3), (-1, 0), (-5, 3)))
        p.drawLine(QPointF(1, 4), QPointF(6, 4))
    elif name == "folder":
        path = QPainterPath(QPointF(-10, -5))
        path.lineTo(-10, 8)
        path.lineTo(10, 8)
        path.lineTo(10, -3)
        path.lineTo(1, -3)
        path.lineTo(-1, -6)
        path.lineTo(-8, -6)
        path.quadTo(-10, -6, -10, -4)
        p.drawPath(path)
    elif name == "music":
        p.setBrush(color)
        p.drawEllipse(QPointF(-4, 6), 3.2, 2.6)
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(-0.9, 6), QPointF(-0.9, -8))
        p.drawPolyline(_poly((-0.9, -8), (7, -5), (7, -2)))
    elif name == "chart":
        for x, h in ((-6, 6), (0, 12), (6, 9)):
            p.drawLine(QPointF(x, 9), QPointF(x, 9 - h))
    elif name in ("volume", "volume_off"):
        p.drawPolygon(_poly((-9, -3), (-5, -3), (0, -7), (0, 7), (-5, 3), (-9, 3)))
        if name == "volume":
            p.drawArc(R(-2, -5, 8, 10), -50 * 16, 100 * 16)
            p.drawArc(R(-2, -9, 14, 18), -50 * 16, 100 * 16)
        else:
            p.drawLine(QPointF(3, -3), QPointF(9, 3))
            p.drawLine(QPointF(3, 3), QPointF(9, -3))
    elif name == "sun":
        p.drawEllipse(QPointF(0, 0), 4.2, 4.2)
        for k in range(8):
            a = k * math.pi / 4
            p.drawLine(QPointF(math.cos(a) * 7, math.sin(a) * 7), QPointF(math.cos(a) * 10, math.sin(a) * 10))
    elif name == "clock":
        p.drawEllipse(QPointF(0, 0), 9, 9)
        p.drawPolyline(_poly((0, -5), (0, 0), (4, 2)))
    elif name == "search":
        p.drawEllipse(QPointF(-2, -2), 7, 7)
        p.drawLine(QPointF(3, 3), QPointF(9, 9))
    elif name == "convert":  # dos flechas que se cruzan: de un formato a otro
        p.drawLine(QPointF(-8, -4), QPointF(7, -4))
        p.drawPolyline(_poly((3, -8), (8, -4), (3, 0)))
        p.drawLine(QPointF(8, 5), QPointF(-7, 5))
        p.drawPolyline(_poly((-3, 1), (-8, 5), (-3, 9)))
    elif name == "bolt":
        p.setBrush(color)
        p.drawPolygon(_poly((2, -10), (-6, 2), (0, 2), (-2, 10), (6, -2), (0, -2)))
    p.restore()


# ───────────────────────── fondo aurora ─────────────────────────
class Backdrop(QWidget):
    """Fondo de toda la ventana: degradado con luces de aurora que flotan y toman el color del personaje, estrellas y borde."""

    def __init__(self, color_fn):
        super().__init__()
        self.color_fn = color_fn
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        rnd = random.Random(11)
        self.stars = [(rnd.random(), rnd.random() * 0.55, rnd.uniform(0.6, 1.7), rnd.random() * 6) for _ in range(46)]
        self.t0 = time.time()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        if config.BG_FPS > 0:
            self.timer.start(int(1000 / config.BG_FPS))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        r = QRectF(0.5, 0.5, w - 1, h - 1)
        clip = QPainterPath()
        clip.addRoundedRect(r, RADIUS, RADIUS)
        p.setClipPath(clip)
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, QColor(28, 28, 44, 246))
        g.setColorAt(1, QColor(14, 14, 22, 248))
        p.fillRect(self.rect(), g)
        t, c = time.time() - self.t0, QColor(self.color_fn())
        blobs = ((0.22 + 0.14 * math.sin(t * 0.13), 0.16 + 0.07 * math.cos(t * 0.17), 0.95, c, 78),
                 (0.86 + 0.08 * math.cos(t * 0.11), 0.30 + 0.10 * math.sin(t * 0.09), 0.75, QColor(C["mauve"]), 40),
                 (0.50 + 0.22 * math.sin(t * 0.07), 0.98, 1.0, QColor(C["teal"]), 26),
                 (0.05, 0.62 + 0.08 * math.sin(t * 0.1), 0.6, QColor(C["blue"]), 22))
        for fx, fy, rad, col, al in blobs:
            gg = QRadialGradient(QPointF(fx * w, fy * h), rad * w)
            gg.setColorAt(0, qc(col, al))
            gg.setColorAt(1, qc(col, 0))
            p.fillRect(self.rect(), gg)
        p.setPen(Qt.NoPen)
        for x, y, s, ph in self.stars:
            tw = (0.5 + 0.5 * math.sin(t * 0.8 + ph * 3)) ** 2
            p.setBrush(qc("text", 30 + 110 * tw))
            p.drawEllipse(QPointF(x * w, y * h), s, s)
        vg = QLinearGradient(0, h * 0.7, 0, h)  # viñeta inferior
        vg.setColorAt(0, QColor(0, 0, 0, 0))
        vg.setColorAt(1, QColor(0, 0, 0, 70))
        p.fillRect(self.rect(), vg)
        p.setClipping(False)
        bg = QLinearGradient(0, 0, w, h)
        bg.setColorAt(0, qc("text", 105))
        bg.setColorAt(0.45, qc("ov", 36))
        bg.setColorAt(1, qc(c.lighter(130), 90))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QBrush(bg), 1.3))
        p.drawRoundedRect(r, RADIUS, RADIUS)
        p.setPen(QPen(qc("text", 14), 1))
        p.drawRoundedRect(r.adjusted(2, 2, -2, -2), RADIUS - 2, RADIUS - 2)
        p.end()


# ───────────────────────── tarjeta de cristal ─────────────────────────
class GlassCard(QWidget):
    def __init__(self, radius=18, tint=None, parent=None):
        super().__init__(parent)
        self.radius, self.tint = radius, tint

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0, qc(self.tint or "text", 27 if not self.tint else 36))
        g.setColorAt(1, qc(self.tint or "text", 10 if not self.tint else 15))
        p.setBrush(QBrush(g))
        bd = QLinearGradient(0, 0, self.width(), self.height())
        bd.setColorAt(0, qc(self.tint or "text", 70))
        bd.setColorAt(1, qc(self.tint or "text", 22))
        p.setPen(QPen(QBrush(bd), 1))
        p.drawRoundedRect(r, self.radius, self.radius)
        p.setPen(QPen(qc("text", 26), 1))  # brillo en el borde superior
        p.drawLine(QPointF(self.radius, 1.5), QPointF(self.width() - self.radius, 1.5))
        p.end()


# ───────────────────────── botones ─────────────────────────
class _Hover(QAbstractButton):
    """Base con animación suave de hover."""

    def __init__(self):
        super().__init__()
        self._h = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(170)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._set_h)
        self.setCursor(Qt.PointingHandCursor)

    def _set_h(self, v):
        self._h = float(v)
        self.update()

    def _go(self, v):
        self._anim.stop()
        self._anim.setStartValue(self._h)
        self._anim.setEndValue(float(v))
        self._anim.start()

    def enterEvent(self, e):
        self._go(1)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._go(0)
        super().leaveEvent(e)


class IconButton(_Hover):
    def __init__(self, icon, size=34, filled=False, accent="blue", tip=None, ghost=False):
        super().__init__()
        self.icon_name, self.filled, self.accent, self.ghost = icon, filled, accent, ghost  # ghost: sin círculo hasta que lo señalas (cabeceras)
        self.setFixedSize(size, size)
        if tip:
            self.setToolTip(tip)

    def set_icon(self, name):
        self.icon_name = name
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        k = 0.93 if self.isDown() else 1.0
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        r = QRectF(r.center().x() - r.width() / 2 * k, r.center().y() - r.height() / 2 * k, r.width() * k, r.height() * k)
        on = self.isEnabled()
        if self.filled:
            a = QColor(C[self.accent])
            if on and self._h > 0.01:
                gl = QRadialGradient(r.center(), r.width() * 0.95)
                gl.setColorAt(0.5, qc(a, 90 * self._h))
                gl.setColorAt(1, qc(a, 0))
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(gl))
                p.drawEllipse(r.center(), r.width() * 0.95, r.width() * 0.95)
            g = QLinearGradient(r.topLeft(), r.bottomRight())
            g.setColorAt(0, a.lighter(118) if on else qc("s2"))
            g.setColorAt(1, a.darker(112) if on else qc("s1"))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(g))
            p.drawEllipse(r)
            icol = qc("base") if on else qc("ov")
        elif self.ghost:
            p.setBrush(qc("text", 26 * self._h))
            p.setPen(Qt.NoPen)
            p.drawEllipse(r)
            icol = qc("text", (175 + 70 * self._h) if on else 80)
        else:
            p.setBrush(qc("text", 18 + 26 * self._h))
            p.setPen(QPen(qc("text", 40 + 50 * self._h), 1))
            p.drawEllipse(r)
            icol = qc("text", 235 if on else 90)
        ir = r.adjusted(r.width() * 0.26, r.height() * 0.26, -r.width() * 0.26, -r.height() * 0.26)
        draw_icon(p, self.icon_name, ir, icol)
        p.end()


class Tile(_Hover):
    """Tarjeta pulsable con icono y etiqueta (los atajos rápidos y las rutinas del panel de Control)."""

    def __init__(self, icon, label, accent="blue", horizontal=False):
        super().__init__()
        self.icon_name, self.label, self.accent, self.horizontal = icon, label, accent, horizontal
        self.setMinimumHeight(40 if horizontal else 58)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1 + (0 if self.isDown() else -self._h * 1.5), -1, -1)
        a = QColor(C[self.accent])
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, qc(a, 30 + 40 * self._h))
        g.setColorAt(1, qc(a, 10 + 22 * self._h))
        p.setBrush(QBrush(g))
        p.setPen(QPen(qc(a, 60 + 130 * self._h), 1))
        p.drawRoundedRect(r, 15, 15)
        if self.horizontal:
            draw_icon(p, self.icon_name, QRectF(r.left() + 12, r.center().y() - 8, 16, 16), qc(a.lighter(125)))
            p.setPen(qc("text"))
            p.setFont(font(9.5, QFont.Medium))
            p.drawText(QRectF(r.left() + 34, r.top(), r.width() - 38, r.height()), Qt.AlignVCenter | Qt.AlignLeft, self.label)
        else:
            draw_icon(p, self.icon_name, QRectF(r.center().x() - 11, r.top() + 9, 22, 22), qc(a.lighter(125)), 2.0)
            p.setPen(qc("text", 225))
            p.setFont(font(8.5, QFont.Medium))
            p.drawText(QRectF(r.left(), r.top() + 33, r.width(), r.height() - 34), Qt.AlignHCenter | Qt.AlignTop, self.label)
        p.end()


# ───────────────────────── etiquetas pintadas ─────────────────────────
class GradientTitle(QWidget):
    def __init__(self, text, pt=21):
        super().__init__()
        self.text, self.f = text, font(pt, QFont.Bold)
        self.f.setLetterSpacing(QFont.PercentageSpacing, 102)
        fm = QFontMetrics(self.f)
        self.setFixedSize(fm.horizontalAdvance(text) + 8, fm.height() + 2)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        fm = QFontMetrics(self.f)
        path = QPainterPath()
        path.addText(2, fm.ascent() + 1, self.f, self.text)
        g = QLinearGradient(0, 0, self.width(), 0)
        g.setColorAt(0, qc("blue"))
        g.setColorAt(0.55, qc("mauve"))
        g.setColorAt(1, qc("pink"))
        p.fillPath(path, QBrush(g))
        p.end()


class StatusPill(QWidget):
    def __init__(self):
        super().__init__()
        self.color, self.text, self.t0, self.big = QColor(C["ov"]), "", time.time(), False
        self.setFixedHeight(22)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(60)
        self.set("ov", "Despertando…")

    def set_big(self, on):
        """Versión grande y legible para el modo mini."""
        self.big = bool(on)
        self.setFixedHeight(30 if on else 22)
        self._fit()

    def _fit(self):
        self.setFixedWidth(QFontMetrics(font(11 if self.big else 9, QFont.DemiBold if self.big else QFont.Normal)).horizontalAdvance(self.text)
                           + (44 if self.big else 36))
        self.update()

    def set(self, color, text):
        self.color, self.text = QColor(C.get(color, color)), text
        self._fit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(qc(self.color, 34))
        p.setPen(QPen(qc(self.color, 100), 1))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        pulse = 0.5 + 0.5 * math.sin((time.time() - self.t0) * 3.2)
        p.setPen(Qt.NoPen)
        p.setBrush(qc(self.color, 60 * pulse))
        k = 1.5 if self.big else 1.0
        x0 = 16 if self.big else 12
        p.drawEllipse(QPointF(x0, r.center().y()), (4 + 3 * pulse) * k, (4 + 3 * pulse) * k)
        p.setBrush(qc(self.color.lighter(120)))
        p.drawEllipse(QPointF(x0, r.center().y()), 3.2 * k, 3.2 * k)
        p.setPen(qc(self.color.lighter(135)))
        p.setFont(font(11, QFont.DemiBold) if self.big else font(9, QFont.Medium))
        p.drawText(QRectF(x0 + 11 * k, 0, r.width() - x0 - 11 * k, r.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text)
        p.end()


class InfoPill(QWidget):
    """Píldora pequeña: icono + texto, con barrita opcional (cupo de tokens)."""

    def __init__(self, icon, accent="sub", flat=False):
        super().__init__()
        self.icon_name, self.accent, self.text, self.frac, self.flat = icon, accent, "", None, flat  # flat: sin cápsula, solo icono y texto
        self.setFixedHeight(22 if flat else 26)
        self.set("")

    def set(self, text, frac=None, accent=None):
        self.text, self.frac = text, frac
        self.accent = accent or self.accent
        w = QFontMetrics(font(8.5)).horizontalAdvance(text) + (26 if self.flat else 36) + (46 if frac is not None else 0)
        self.setFixedWidth(max(40 if self.flat else 60, w))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        a = QColor(C.get(self.accent, self.accent))
        if not self.flat:
            p.setBrush(qc("text", 14))
            p.setPen(QPen(qc("text", 34), 1))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        draw_icon(p, self.icon_name, QRectF(2 if self.flat else 9, r.center().y() - 6, 12, 12), qc(a.lighter(120), 230), 2.2)
        p.setPen(qc("text", 170 if self.flat else 215))
        p.setFont(font(8.5, QFont.Medium))
        tx = 19 if self.flat else 25
        p.drawText(QRectF(tx, 0, r.width() - tx - (50 if self.frac is not None else 4 if self.flat else 8), r.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text)
        if self.frac is not None:
            bx, bw = r.right() - 46, 38
            p.setPen(Qt.NoPen)
            p.setBrush(qc("text", 30))
            p.drawRoundedRect(QRectF(bx, r.center().y() - 3, bw, 6), 3, 3)
            g = QLinearGradient(bx, 0, bx + bw, 0)
            g.setColorAt(0, qc(a.lighter(110)))
            g.setColorAt(1, qc(a))
            p.setBrush(QBrush(g))
            p.drawRoundedRect(QRectF(bx, r.center().y() - 3, max(5, bw * max(0.0, min(1.0, self.frac))), 6), 3, 3)
        p.end()


# ───────────────────────── navegación inferior con indicador deslizante ─────────────────────────
class TabBar(QWidget):
    """Barra de navegación (va abajo): cada destino lleva su icono sobre la etiqueta, con espacio para respirar, y un indicador que se desliza."""
    changed = Signal(int)
    reselected = Signal(int)  # clic en la pestaña que ya estaba marcada (útil si se está en Ajustes)

    def __init__(self, tabs):
        super().__init__()
        self.tabs, self.cur, self.hover, self.badges = tabs, 0, -1, {}
        self.setFixedHeight(60)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.pos_x = 0.0
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(280)
        self.anim.setEasingCurve(QEasingCurve.OutBack)
        self.anim.valueChanged.connect(lambda v: (setattr(self, "pos_x", float(v)), self.update()))

    def seg_w(self):
        return (self.width() - 8) / len(self.tabs)

    def set_badge(self, i, n):
        self.badges[i] = n
        self.update()

    def select(self, i, emit=True):
        if i == self.cur:
            if emit:
                self.reselected.emit(i)
            return
        self.anim.stop()
        self.anim.setStartValue(self.pos_x)
        self.anim.setEndValue(float(i))
        self.anim.start()
        self.cur = i
        if emit:
            self.changed.emit(i)

    def mousePressEvent(self, e):
        self.select(max(0, min(len(self.tabs) - 1, int((e.position().x() - 4) // self.seg_w()))))

    def mouseMoveEvent(self, e):
        self.hover = max(0, min(len(self.tabs) - 1, int((e.position().x() - 4) // self.seg_w())))
        self.update()

    def leaveEvent(self, _):
        self.hover = -1
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0, qc("text", 20))
        g.setColorAt(1, qc("text", 9))
        p.setBrush(QBrush(g))
        p.setPen(QPen(qc("text", 30), 1))
        p.drawRoundedRect(r, 22, 22)
        sw = self.seg_w()
        pill = QRectF(4 + self.pos_x * sw + 2, 5, sw - 4, self.height() - 10)
        g = QLinearGradient(pill.topLeft(), pill.bottomRight())
        g.setColorAt(0, qc("blue", 92))
        g.setColorAt(1, qc("mauve", 80))
        p.setPen(QPen(qc("text", 46), 1))
        p.setBrush(QBrush(g))
        p.drawRoundedRect(pill, 17, 17)
        for i, (icon, name) in enumerate(self.tabs):
            seg = QRectF(4 + i * sw, 4, sw, self.height() - 8)
            near = max(0.0, 1 - abs(self.pos_x - i))
            col = qc("text", 140 + 115 * near if i != self.hover else 225)
            ic = 20
            ix, iy = seg.center().x() - ic / 2, seg.top() + 7 - 2 * near
            draw_icon(p, icon, QRectF(ix, iy, ic, ic), col, 2.0)
            p.setPen(col)
            p.setFont(font(8, QFont.DemiBold if near > 0.5 else QFont.Medium))
            p.drawText(QRectF(seg.left(), seg.top() + 29, seg.width(), 16), Qt.AlignCenter, name)
            n = self.badges.get(i, 0)
            if n:
                bx, by = ix + ic + 1, iy + 2
                p.setPen(Qt.NoPen)
                p.setBrush(qc("peach"))
                p.drawEllipse(QPointF(bx, by), 7, 7)
                p.setPen(qc("base"))
                p.setFont(font(7.5, QFont.Bold))
                p.drawText(QRectF(bx - 7, by - 7, 14, 14), Qt.AlignCenter, str(min(n, 99)))
        p.end()


class FadeStack(QStackedWidget):
    """Pila de páginas con fundido al cambiar. El fundido usa un efecto gráfico, que con ventanas translúcidas es delicado, así que:
    solo se anima si de verdad cambia de página y la pila se ve; se cancela el fundido anterior antes de empezar otro; y las
    animaciones nunca tocan un efecto que ya no existe."""

    def _cancel_fades(self):
        for k in range(self.count()):
            w = self.widget(k)
            anim = getattr(w, "_fade", None)
            if anim is not None:
                anim.stop()
                w._fade = None
                w.setGraphicsEffect(None)

    def setCurrentIndex(self, i):
        same = i == self.currentIndex()
        self._cancel_fades()
        super().setCurrentIndex(i)
        if same or not self.isVisible():
            return
        w = self.widget(i)
        eff = QGraphicsOpacityEffect(w)
        w.setGraphicsEffect(eff)
        anim = QVariantAnimation(w)
        anim.setDuration(240)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)

        def step(v):
            try:
                eff.setOpacity(float(v))
            except RuntimeError:  # el efecto ya se retiró
                pass

        def done():
            try:
                if w.graphicsEffect() is eff:
                    w.setGraphicsEffect(None)
            except RuntimeError:
                pass
        anim.valueChanged.connect(step)
        anim.finished.connect(done)
        anim.start()
        w._fade = anim


# ───────────────────────── slider con brillo ─────────────────────────
class FancySlider(QSlider):
    def __init__(self, accent="blue"):
        super().__init__(Qt.Horizontal)
        self.accent = accent
        self.setRange(0, 100)
        self.setFixedHeight(30)
        self.setCursor(Qt.PointingHandCursor)
        self._h = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.valueChanged.connect(lambda v: (setattr(self, "_h", float(v)), self.update()))

    M = 13

    def wheelEvent(self, e):
        """La rueda NO mueve el slider: al desplazarte por el panel, el volumen o el brillo cambiaban sin querer. Se ignora y la rueda desplaza el panel."""
        e.ignore()

    def _val(self, x):
        t = max(0.0, min(1.0, (x - self.M) / max(1, self.width() - 2 * self.M)))
        return int(round(self.minimum() + t * (self.maximum() - self.minimum())))

    def mousePressEvent(self, e):
        self.setSliderDown(True)
        self.setValue(self._val(e.position().x()))
        self._go(1)

    def mouseMoveEvent(self, e):
        if self.isSliderDown():
            self.setValue(self._val(e.position().x()))

    def mouseReleaseEvent(self, e):
        self.setSliderDown(False)
        self._go(0)

    def _go(self, v):
        self._anim.stop()
        self._anim.setStartValue(self._h)
        self._anim.setEndValue(float(v))
        self._anim.start()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        span = max(1, self.maximum() - self.minimum())
        x = self.M + (self.value() - self.minimum()) / span * (w - 2 * self.M)
        cy = h / 2
        a = QColor(C[self.accent]) if self.isEnabled() else QColor(C["ov"])
        p.setPen(Qt.NoPen)
        p.setBrush(qc("text", 26))
        p.drawRoundedRect(QRectF(self.M - 4, cy - 4, w - 2 * self.M + 8, 8), 4, 4)
        g = QLinearGradient(self.M, 0, max(self.M + 1, x), 0)
        g.setColorAt(0, qc(a.lighter(115)))
        g.setColorAt(1, qc(QColor(C["mauve"]) if self.accent == "blue" and self.isEnabled() else a))
        glow = QLinearGradient(self.M, 0, max(self.M + 1, x), 0)
        glow.setColorAt(0, qc(a, 0))
        glow.setColorAt(1, qc(a, 70))
        p.setBrush(QBrush(glow))
        p.drawRoundedRect(QRectF(self.M - 4, cy - 8, max(0.0, x - self.M + 8), 16), 8, 8)
        p.setBrush(QBrush(g))
        p.drawRoundedRect(QRectF(self.M - 4, cy - 4, max(0.0, x - self.M + 4), 8), 4, 4)
        rr = 9 + 2.5 * self._h
        hg = QRadialGradient(QPointF(x, cy), rr * 2.2)
        hg.setColorAt(0.35, qc(a, 70 + 60 * self._h))
        hg.setColorAt(1, qc(a, 0))
        p.setBrush(QBrush(hg))
        p.drawEllipse(QPointF(x, cy), rr * 2.2, rr * 2.2)
        p.setBrush(qc("text"))
        p.setPen(QPen(qc(a, 200), 2))
        p.drawEllipse(QPointF(x, cy), rr, rr)
        p.end()


# ───────────────────────── anillo de progreso ─────────────────────────
class RingGauge(QWidget):
    """Anillo con degradado cónico, brillo y punta luminosa. frac_fn() devuelve 0..1; center_fn() el texto central."""

    def __init__(self, size=150, thick=12):
        super().__init__()
        self.thick, self.frac, self.color_a, self.color_b = thick, 0.0, QColor(C["blue"]), QColor(C["mauve"])
        self.center, self.sub, self.dim = "", "", False
        self.setFixedSize(size, size)

    def set(self, frac, center, sub="", a="blue", b="mauve", dim=False):
        self.frac, self.center, self.sub, self.dim = max(0.0, min(1.0, frac)), center, sub, dim
        self.color_a, self.color_b = QColor(C.get(a, a)), QColor(C.get(b, b))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w = self.width()
        m = self.thick / 2 + 6
        r = QRectF(m, m, w - 2 * m, w - 2 * m)
        c = r.center()
        if not self.dim:
            gl = QRadialGradient(c, w * 0.55)
            gl.setColorAt(0.6, qc(self.color_a, 38))
            gl.setColorAt(1, qc(self.color_a, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(gl))
            p.drawEllipse(c, w * 0.55, w * 0.55)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(qc("text", 22), self.thick, Qt.SolidLine, Qt.RoundCap))
        p.drawEllipse(r)
        if self.frac > 0.003 and not self.dim:
            cg = QConicalGradient(c, 90 - 360 * self.frac)
            cg.setColorAt(0, self.color_a)
            cg.setColorAt(max(0.01, self.frac), self.color_b)
            cg.setColorAt(1, self.color_b)
            for wd, al in ((self.thick + 8, 36), (self.thick + 3, 70)):  # resplandor
                gp = QPen(qc(self.color_b, al), wd, Qt.SolidLine, Qt.RoundCap)
                p.setPen(gp)
                p.drawArc(r, 90 * 16, int(-360 * 16 * self.frac))
            p.setPen(QPen(QBrush(cg), self.thick, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(r, 90 * 16, int(-360 * 16 * self.frac))
            ang = math.radians(90 - 360 * self.frac)
            tip = QPointF(c.x() + math.cos(ang) * r.width() / 2, c.y() - math.sin(ang) * r.width() / 2)
            p.setPen(Qt.NoPen)
            p.setBrush(qc("text", 235))
            p.drawEllipse(tip, self.thick * 0.28, self.thick * 0.28)
        p.setPen(qc("text", 120 if self.dim else 245))
        big = w * 0.19 if len(self.center) <= 5 else w * 0.15
        p.setFont(font(max(8, big * 0.62), QFont.Bold))
        p.drawText(QRectF(0, c.y() - w * 0.17, w, w * 0.26), Qt.AlignCenter, self.center)
        if self.sub:
            p.setPen(qc("sub", 200))
            p.setFont(font(max(7, w * 0.062)))
            p.drawText(QRectF(0, c.y() + w * 0.05, w, w * 0.14), Qt.AlignCenter, self.sub)
        p.end()


class Equalizer(QWidget):
    def __init__(self, bars=5):
        super().__init__()
        self.bars, self.active, self.color = bars, False, QColor(C["pink"])
        self.setFixedSize(26, 22)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(70)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        t = time.time()
        p.setPen(Qt.NoPen)
        bw = self.width() / (self.bars * 1.6)
        for i in range(self.bars):
            v = (0.35 + 0.65 * abs(math.sin(t * (3.1 + i * 0.9) + i))) if self.active else 0.18
            x = i * bw * 1.6 + bw * 0.3
            p.setBrush(qc(self.color, 230 if self.active else 90))
            p.drawRoundedRect(QRectF(x, self.height() * (1 - v), bw, self.height() * v), bw / 2, bw / 2)
        p.end()


class Glyph(QWidget):
    """Icono suelto (no pulsable)."""

    def __init__(self, icon, size=20, accent="sub"):
        super().__init__()
        self.icon_name, self.accent = icon, accent
        self.setFixedSize(size, size)

    def set_icon(self, name):
        self.icon_name = name
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        draw_icon(p, self.icon_name, QRectF(self.rect()), qc(QColor(C.get(self.accent, self.accent)).lighter(120), 235), 2.0)
        p.end()


class ChipButton(_Hover):
    """Botón en cápsula con texto (atajos de tiempo, etc.)."""

    def __init__(self, text, accent="blue"):
        super().__init__()
        self.label, self.accent = text, accent
        self.setFixedHeight(32)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1 + (0 if self.isDown() else -self._h), -1, -1)
        a = QColor(C[self.accent])
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, qc(a, 38 + 50 * self._h))
        g.setColorAt(1, qc(QColor(C["mauve"]), 20 + 40 * self._h))
        p.setBrush(QBrush(g))
        p.setPen(QPen(qc(a, 80 + 120 * self._h), 1))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(qc("text", 235))
        p.setFont(font(9, QFont.DemiBold))
        p.drawText(r, Qt.AlignCenter, self.label)
        p.end()


class GlassInput(QWidget):
    """Caja de texto de cristal: el borde brilla al enfocar. `line` es el QLineEdit y `send` el botón."""
    submitted = Signal(str)

    def __init__(self, placeholder, with_send=True):
        super().__init__()
        from PySide6.QtWidgets import QHBoxLayout, QLineEdit
        self.setFixedHeight(48)
        self._f = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(200)
        self._anim.valueChanged.connect(lambda v: (setattr(self, "_f", float(v)), self.update()))
        h = QHBoxLayout(self)
        h.setContentsMargins(18, 4, 6, 4)
        h.setSpacing(6)
        self.line = QLineEdit()
        self.line.setPlaceholderText(placeholder)
        self.line.setStyleSheet("QLineEdit{background:transparent;border:none;color:#cdd6f4;font-size:11pt;padding:6px 0;}")
        self.line.installEventFilter(self)
        h.addWidget(self.line, 1)
        self.send = IconButton("send", 36, filled=True, accent="blue")
        self.send.setEnabled(False)
        if with_send:
            h.addWidget(self.send)
        self.line.textChanged.connect(lambda t: self.send.setEnabled(bool(t.strip())))
        self.line.returnPressed.connect(self._emit)
        self.send.clicked.connect(self._emit)

    def _emit(self):
        t = self.line.text().strip()
        if t:
            self.line.clear()
            self.submitted.emit(t)

    def eventFilter(self, obj, ev):
        from PySide6.QtCore import QEvent
        if obj is self.line and ev.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self._anim.stop()
            self._anim.setStartValue(self._f)
            self._anim.setEndValue(1.0 if ev.type() == QEvent.FocusIn else 0.0)
            self._anim.start()
        return super().eventFilter(obj, ev)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self._f > 0.01:
            gl = QLinearGradient(0, 0, self.width(), 0)
            gl.setColorAt(0, qc("blue", 60 * self._f))
            gl.setColorAt(1, qc("mauve", 60 * self._f))
            p.setPen(QPen(QBrush(gl), 5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0, qc("text", 22))
        g.setColorAt(1, qc("text", 9))
        p.setBrush(QBrush(g))
        bd = QLinearGradient(0, 0, self.width(), 0)
        bd.setColorAt(0, qc("blue", 60 + 150 * self._f))
        bd.setColorAt(1, qc("mauve", 60 + 150 * self._f))
        p.setPen(QPen(QBrush(bd), 1.2))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.end()


class IconTile(QWidget):
    """Icono dentro de una baldosa redondeada teñida: la «firma» visual de cada página y de los estados vacíos."""

    def __init__(self, icon, size=36, accent="blue"):
        super().__init__()
        self.icon_name, self.accent = icon, accent
        self.setFixedSize(size, size)

    def set_icon(self, name, accent=None):
        self.icon_name = name
        self.accent = accent or self.accent
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        a = QColor(C.get(self.accent, self.accent))
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, qc(a, 70))
        g.setColorAt(1, qc(a, 26))
        p.setBrush(QBrush(g))
        p.setPen(QPen(qc(a, 96), 1))
        p.drawRoundedRect(r, r.width() * 0.32, r.width() * 0.32)
        k = r.width() * 0.28
        draw_icon(p, self.icon_name, r.adjusted(k, k, -k, -k), qc(a.lighter(125), 245), 2.0)
        p.end()


class PageHeader(QWidget):
    """Cabecera igual en todas las páginas: baldosa con icono, título, una línea de ayuda y, a la derecha, lo que haga falta (`right`)."""

    def __init__(self, icon, title, subtitle="", accent="blue"):
        super().__init__()
        from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout
        h = QHBoxLayout(self)
        h.setContentsMargins(2, 0, 0, 2)
        h.setSpacing(11)
        self.tile = IconTile(icon, 38, accent)
        h.addWidget(self.tile, 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(1)
        self.title = QLabel(title)
        self.title.setStyleSheet("color:#cdd6f4;font-size:14pt;font-weight:700;background:transparent;")
        self.subtitle = QLabel(subtitle)
        self.subtitle.setStyleSheet("color:#8d93ad;font-size:9pt;background:transparent;")
        self.subtitle.setVisible(bool(subtitle))
        col.addWidget(self.title)
        col.addWidget(self.subtitle)
        h.addLayout(col, 1)
        self.right = QHBoxLayout()
        self.right.setSpacing(8)
        h.addLayout(self.right)

    def set_subtitle(self, text):
        self.subtitle.setText(text)
        self.subtitle.setVisible(bool(text))


class EmptyState(QWidget):
    """Lo que se ve cuando aún no hay nada: un icono grande, qué es esto y cómo se llena. Sustituye a los textos sueltos."""

    def __init__(self, icon, title, hint, accent="blue", min_h=230):
        super().__init__()
        from PySide6.QtWidgets import QLabel, QVBoxLayout
        self.setMinimumHeight(min_h)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 18, 24, 18)
        v.setSpacing(8)
        v.addStretch(1)
        v.addWidget(IconTile(icon, 58, accent), 0, Qt.AlignHCenter)
        v.addSpacing(4)
        t = QLabel(title)
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("color:#cdd6f4;font-size:11.5pt;font-weight:700;background:transparent;")
        h = QLabel(hint)
        h.setAlignment(Qt.AlignCenter)
        h.setWordWrap(True)
        h.setStyleSheet("color:#8d93ad;font-size:9.5pt;background:transparent;")
        v.addWidget(t)
        v.addWidget(h)
        v.addStretch(2)
        self.title, self.hint = t, h


class ProgressSteps(QWidget):
    """Una barrita de segmentos para el asistente de primer uso: lo hecho, el paso actual y lo que falta."""

    def __init__(self, accent="teal"):
        super().__init__()
        self.accent, self.cur, self.total = accent, 0, 1
        self.setFixedHeight(8)

    def set(self, cur, total):
        self.cur, self.total = cur, max(1, total)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        gap = 5
        w = (self.width() - gap * (self.total - 1)) / self.total
        a = QColor(C.get(self.accent, self.accent))
        p.setPen(Qt.NoPen)
        for i in range(self.total):
            r = QRectF(i * (w + gap), 1, w, self.height() - 2)
            if i < self.cur:
                p.setBrush(qc(a, 150))
            elif i == self.cur:
                g = QLinearGradient(r.topLeft(), r.topRight())
                g.setColorAt(0, qc("blue"))
                g.setColorAt(1, qc("mauve"))
                p.setBrush(QBrush(g))
            else:
                p.setBrush(qc("text", 30))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.end()
