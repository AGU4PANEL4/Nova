"""Navegación en dos niveles: la barra de abajo tiene pocos grupos grandes (Chat · Tiempo · Sistema · Personal) y cada grupo reúne las páginas parecidas
(Timers y Recordatorios; Control y Vigía; Notas y Memoria) con un selector pequeño arriba. Así, aunque se vayan añadiendo funciones, la barra no se amontona:
una función nueva entra en el grupo al que se parece.
"""
from PySide6.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QBrush, QFont, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QVBoxLayout, QWidget

from nova.ui.ui_kit import FadeStack, draw_icon, font, qc


class SegmentBar(QWidget):
    """Selector de páginas dentro de un grupo: píldoras con icono y nombre, con la elegida resaltada y el número de pendientes."""
    changed = Signal(int)

    def __init__(self, items):
        super().__init__()
        self.items, self.cur, self.hover, self.badges = items, 0, -1, {}
        self.pos_x = 0.0
        self.setFixedHeight(52)  # antes 38: botones más grandes y cómodos de pulsar
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(240)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(lambda v: (setattr(self, "pos_x", float(v)), self.update()))

    def seg_w(self):
        return (self.width() - 6) / max(1, len(self.items))

    def set_badge(self, i, n):
        self.badges[i] = n
        self.update()

    def select(self, i, emit=True):
        if not 0 <= i < len(self.items) or i == self.cur:
            return
        self.anim.stop()
        self.anim.setStartValue(self.pos_x)
        self.anim.setEndValue(float(i))
        self.anim.start()
        self.cur = i
        if emit:
            self.changed.emit(i)

    def _index_at(self, x):
        return max(0, min(len(self.items) - 1, int((x - 3) // self.seg_w())))

    def mousePressEvent(self, e):
        self.select(self._index_at(e.position().x()))

    def mouseMoveEvent(self, e):
        self.hover = self._index_at(e.position().x())
        self.update()

    def leaveEvent(self, _):
        self.hover = -1
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(qc("text", 14))
        p.setPen(QPen(qc("text", 26), 1))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        sw = self.seg_w()
        pill = QRectF(3 + self.pos_x * sw + 1, 3, sw - 2, self.height() - 6)
        g = QLinearGradient(pill.topLeft(), pill.bottomRight())
        g.setColorAt(0, qc("blue", 100))
        g.setColorAt(1, qc("mauve", 86))
        p.setBrush(QBrush(g))
        p.setPen(QPen(qc("text", 50), 1))
        p.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)
        for i, (icon, name, _panel) in enumerate(self.items):
            seg = QRectF(3 + i * sw, 3, sw, self.height() - 6)
            near = max(0.0, 1 - abs(self.pos_x - i))
            col = qc("text", 150 + 105 * near if i != self.hover else 230)
            f = font(10.5, QFont.DemiBold if near > 0.5 else QFont.Medium)
            fm = QFontMetrics(f)
            n = self.badges.get(i, 0)
            label_w = fm.horizontalAdvance(name)
            total = 22 + 8 + label_w + (26 if n else 0)
            x = seg.center().x() - total / 2
            draw_icon(p, icon, QRectF(x, seg.center().y() - 11, 22, 22), col, 2.0)
            p.setPen(col)
            p.setFont(f)
            p.drawText(QRectF(x + 30, seg.top(), label_w + 4, seg.height()), Qt.AlignLeft | Qt.AlignVCenter, name)
            if n:
                bx = x + 30 + label_w + 6
                badge = QRectF(bx, seg.center().y() - 9, 20 if n < 10 else 26, 18)
                p.setBrush(qc("peach", 230))
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(badge, 9, 9)
                p.setPen(qc("base"))
                p.setFont(font(8.5, QFont.Bold))
                p.drawText(badge, Qt.AlignCenter, str(min(n, 99)))
        p.end()


class Hub(QWidget):
    """Un grupo de páginas parecidas: selector arriba y la página elegida debajo. `count` avisa del total de pendientes del grupo."""
    count = Signal(int)

    def __init__(self, items):
        super().__init__()
        self.panels = [panel for _, _, panel in items]
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        self.bar = SegmentBar(items)
        self.stack = FadeStack()
        for panel in self.panels:
            self.stack.addWidget(panel)
        v.addWidget(self.bar)
        v.addWidget(self.stack, 1)
        self.bar.changed.connect(self.stack.setCurrentIndex)

    def set_badge(self, panel, n):
        self.bar.set_badge(self.panels.index(panel), n)
        self.count.emit(sum(self.bar.badges.values()))

    def show_panel(self, panel):
        i = self.panels.index(panel)
        self.bar.select(i, emit=False)
        self.stack.setCurrentIndex(i)

    def current_panel(self):
        return self.panels[self.stack.currentIndex()]
