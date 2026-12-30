"""Adornos de los lados cuando la ventana es ancha. Se pintan solo FUERA de la columna central y no capturan el ratón.
Unos se mueven solos, otros siguen el cursor o el estado de Nova, y otros son quietos (no gastan nada)."""
import math
import random
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

DESIGNS = (("none", "Ninguno"), ("luciernagas", "Luciérnagas (se mueven solas)"), ("olas", "Olas (se mueven solas)"),
           ("paisaje", "Paisaje nocturno (quieto)"), ("orbitas", "Órbitas (quieto)"), ("constelacion", "Constelación (sigue el cursor)"),
           ("burbujas", "Burbujas (huyen del cursor)"), ("voz", "Ondas de voz (reaccionan a Nova)"))
STATIC = {"none", "paisaje", "orbitas"}
DEFAULT = "luciernagas"
MIN_SIDE = 90  # con menos margen no hay sitio para adornos


def _a(color, alpha):
    c = QColor(color)
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


def _fade(area, i, color, alpha):
    """Pleno en el borde de la ventana y desvanecido hacia la columna, para que no se vea un corte."""
    g = QLinearGradient(area.left(), 0, area.right(), 0)
    g.setColorAt(i, _a(color, alpha))
    g.setColorAt(0.5, _a(color, alpha * 0.8))
    g.setColorAt(1 - i, _a(color, 0))
    return g


class SidePanels(QWidget):
    def __init__(self, parent, color_fn, state_fn, column):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.color_fn, self.state_fn, self.column = color_fn, state_fn, column
        self.design, self.t, self._last, self.level = DEFAULT, 0.0, time.time(), 0.0
        rnd = random.Random(7)
        self.seeds = [(rnd.random(), rnd.random(), rnd.random(), rnd.random()) for _ in range(34)]
        self.push = {}  # burbujas: cuánto se ha apartado cada una
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)

    def set_design(self, key):
        self.design = key if key in dict(DESIGNS) else DEFAULT
        self.push.clear()
        self._sync()

    def side(self):
        return (self.width() - self.column) // 2

    def _sync(self):
        run = self.isVisible() and self.design not in STATIC and self.side() >= MIN_SIDE
        if run and not self.timer.isActive():
            self._last = time.time()
            self.timer.start(33)
        elif not run:
            self.timer.stop()
        self.update()

    def showEvent(self, e):
        self._sync()

    def hideEvent(self, e):
        self.timer.stop()

    def resizeEvent(self, e):
        self._sync()

    def _tick(self):
        now = time.time()
        self.t += min(0.1, now - self._last)
        self._last = now
        goal = {"listening": 1.0, "speaking": 0.85, "thinking": 0.5}.get(self.state_fn(), 0.12)
        self.level += (goal - self.level) * 0.1
        side = self.side()
        self.update(0, 0, side, self.height())  # solo los lados: la columna central no se repinta por esto
        self.update(self.width() - side, 0, side, self.height())

    def paintEvent(self, _):
        side = self.side()
        if self.design == "none" or side < MIN_SIDE:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        color, h = QColor(self.color_fn()), self.height()
        cursor = QPointF(self.mapFromGlobal(QCursor.pos()))
        draw = getattr(self, "_draw_" + self.design)
        for i, x0 in enumerate((14, self.width() - side + 6)):
            area = QRectF(x0, 60, side - 20, h - 84)
            p.save()
            p.setClipRect(area)
            draw(p, area, i, color, cursor)
            p.restore()

    def _points(self, area, i):
        half = len(self.seeds) // 2
        return self.seeds[i * half:(i + 1) * half]

    # ───── se mueven solos ─────
    def _draw_luciernagas(self, p, r, i, color, cursor):
        p.setPen(Qt.NoPen)
        for sx, sy, s, ph in self._points(r, i):
            x = r.x() + sx * r.width() + 24 * math.sin(self.t * (0.2 + s * 0.3) + ph * 6)
            y = r.y() + (sy * r.height() - self.t * (6 + s * 10)) % r.height()
            glow = 0.5 + 0.5 * math.sin(self.t * 1.4 + ph * 9)
            for rad, al in ((9 + s * 5, 22), (2 + s * 2, 150)):
                p.setBrush(_a(color if ph > 0.4 else "#f9e2af", al * (0.35 + glow)))
                p.drawEllipse(QPointF(x, y), rad, rad)

    def _draw_olas(self, p, r, i, color, cursor):
        p.setPen(Qt.NoPen)
        for k, col in enumerate((color, QColor("#cba6f7"), QColor("#94e2d5"))):
            path = QPainterPath(r.bottomLeft())
            base = r.bottom() - r.height() * (0.34 - k * 0.09)
            for step in range(41):
                x = r.x() + r.width() * step / 40
                path.lineTo(x, base + 18 * math.sin(x * 0.014 + self.t * (0.6 + k * 0.25) + i * 2 + k))
            path.lineTo(r.bottomRight())
            p.fillPath(path, _fade(r, i, col, 40 + k * 10))

    # ───── quietos ─────
    def _draw_paisaje(self, p, r, i, color, cursor):
        p.setPen(Qt.NoPen)
        for sx, sy, s, _ph in self._points(r, i):
            p.setBrush(_a("#cdd6f4", 50 + s * 110))
            p.drawEllipse(QPointF(r.x() + sx * r.width(), r.y() + sy * r.height() * 0.55), 0.8 + s, 0.8 + s)
        if i:  # la luna, a la derecha
            c = QPointF(r.center().x(), r.y() + r.height() * 0.2)
            for rad, al in ((62, 18), (46, 30), (32, 190)):
                p.setBrush(_a("#f5e0dc", al))
                p.drawEllipse(c, rad, rad)
        for k, (top, col) in enumerate(((0.62, "#45475a"), (0.74, "#313244"), (0.86, "#1e1e2e"))):
            path = QPainterPath(r.bottomLeft())
            for step in range(7):
                peak = (self.seeds[(i * 11 + k * 7 + step) % len(self.seeds)][1] - 0.5) * 0.14
                path.lineTo(r.x() + r.width() * step / 6, r.y() + r.height() * (top + peak))
            path.lineTo(r.bottomRight())
            p.fillPath(path, _fade(r, i, col, 230))

    def _draw_orbitas(self, p, r, i, color, cursor):
        c = QPointF(r.x() if not i else r.right(), r.y() + r.height() * (0.7 if not i else 0.28))
        for k in range(1, 8):
            rad = k * r.width() / 6.5
            p.setPen(QPen(_a("#b4befe", 70 - k * 6), 1.3))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(c, rad, rad)
            ang = self.seeds[k + i * 8][0] * 1.6 - 0.8 + (math.pi if i else 0)
            p.setPen(Qt.NoPen)
            p.setBrush(_a(("#89b4fa", "#cba6f7", "#94e2d5", "#f5c2e7")[k % 4], 170))
            p.drawEllipse(QPointF(c.x() + rad * math.cos(ang), c.y() + rad * math.sin(ang)), 3 + k % 3, 3 + k % 3)

    # ───── interactivos ─────
    def _draw_constelacion(self, p, r, i, color, cursor):
        pts = [QPointF(r.x() + sx * r.width() + 10 * math.sin(self.t * 0.3 + ph * 6),
                       r.y() + sy * r.height() + 10 * math.cos(self.t * 0.25 + s * 6)) for sx, sy, s, ph in self._points(r, i)]
        near = r.contains(cursor)
        for n, a in enumerate(pts):
            for b in pts[n + 1:]:
                d = math.hypot(a.x() - b.x(), a.y() - b.y())
                if d < 150:
                    p.setPen(QPen(_a("#b4befe", 70 * (1 - d / 150)), 1))
                    p.drawLine(a, b)
            d = math.hypot(a.x() - cursor.x(), a.y() - cursor.y())
            if near and d < 190:
                p.setPen(QPen(_a(color, 220 * (1 - d / 190)), 1.4))
                p.drawLine(a, cursor)
        p.setPen(Qt.NoPen)
        p.setBrush(_a("#cdd6f4", 170))
        for a in pts:
            p.drawEllipse(a, 2.2, 2.2)

    def _draw_burbujas(self, p, r, i, color, cursor):
        for n, (sx, sy, s, ph) in enumerate(self._points(r, i)):
            x = r.x() + sx * r.width() + 14 * math.sin(self.t * 0.5 + ph * 6)
            y = r.y() + (sy * r.height() - self.t * (10 + s * 16)) % r.height()
            ox, oy = self.push.get((i, n), (0.0, 0.0))
            dx, dy = x + ox - cursor.x(), y + oy - cursor.y()
            d = math.hypot(dx, dy) or 1.0
            if d < 110:
                ox, oy = ox + dx / d * (110 - d) * 0.18, oy + dy / d * (110 - d) * 0.18
            ox, oy = ox * 0.95, oy * 0.95
            self.push[(i, n)] = (ox, oy)
            rad = 6 + s * 20
            p.setPen(QPen(_a(color, 110), 1.3))
            p.setBrush(_a(color, 22))
            p.drawEllipse(QPointF(x + ox, y + oy), rad, rad)

    def _draw_voz(self, p, r, i, color, cursor):
        p.setPen(Qt.NoPen)
        count, gap = 22, r.height() / 22
        for n in range(count):
            wave = abs(math.sin(self.t * 3.1 + n * 0.55 + i) * math.sin(self.t * 1.3 + n * 0.21))
            length = 8 + r.width() * 0.8 * self.level * wave * math.sin(math.pi * (n + 0.5) / count)
            x = r.x() if not i else r.right() - length
            g = QLinearGradient(x, 0, x + length, 0)
            g.setColorAt(i, _a(color, 170))
            g.setColorAt(1 - i, _a(color, 20))
            p.setBrush(g)
            p.drawRoundedRect(QRectF(x, r.y() + n * gap + gap * 0.3, length, gap * 0.4), 4, 4)
