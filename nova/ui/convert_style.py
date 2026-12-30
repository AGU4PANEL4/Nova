"""El aspecto de los formatos, igual en la capa que sale al arrastrar un archivo y en la ventana de Convertir: cada familia tiene su color
(PDF rojo, Word y texto azul, Excel verde, PowerPoint naranja, imágenes lila) y cada formato su insignia y su baldosa.
"""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGridLayout, QSizePolicy, QWidget

from nova.system import convert
from nova.ui.ui_kit import C, font, qc

PHONE = "__phone__"  # la baldosa «Enviar al celular» del panel de arrastrar (no es un formato)
FAMILY = {PHONE: "green", "pdf": "red", "docx": "blue", "odt": "blue", "rtf": "blue", "txt": "teal", "xlsx": "green", "ods": "green", "csv": "green",
          "pptx": "peach", "odp": "peach", "png": "mauve", "jpg": "mauve", "jpeg": "mauve", "webp": "mauve", "bmp": "mauve", "gif": "mauve",
          "tiff": "mauve", "tif": "mauve", convert.UNLOCK: "yellow"}
NAME = dict(convert.SHORT, **{convert.UNLOCK: "Quitar contraseña", PHONE: "Enviar al celular"})


def color_of(fmt):
    return FAMILY.get(str(fmt).lower().lstrip("."), "sub")


def badge_text(fmt):
    return "🔓" if fmt == convert.UNLOCK else str(fmt).upper().lstrip(".")[:4]


def draw_badge(p, rect, fmt, alpha=255, size_pt=None):
    """La insignia del formato: un cuadrado redondeado teñido con la extensión dentro."""
    name = color_of(fmt)
    r = QRectF(rect)
    g = QLinearGradient(r.topLeft(), r.bottomRight())
    g.setColorAt(0, qc(name, 95 * alpha / 255))
    g.setColorAt(1, qc(name, 40 * alpha / 255))
    p.setBrush(QBrush(g))
    p.setPen(QPen(qc(name, 150 * alpha / 255), 1))
    p.drawRoundedRect(r, r.height() * 0.3, r.height() * 0.3)
    p.setPen(qc(QColor(C.get(name, name)).lighter(125), 255 * alpha / 255))
    p.setFont(font(size_pt or max(6.5, r.height() * 0.2), QFont.Bold))
    p.drawText(r, Qt.AlignCenter, badge_text(fmt))


def draw_tile(p, rect, fmt, label, hover=0.0, selected=False, alpha=255, action=False, wide=False):
    """Una baldosa de formato: fondo de cristal, insignia y nombre. `hover` va de 0 a 1 (se anima fuera); `action` es la baldosa «Más opciones»."""
    name = "ov" if action else color_of(fmt)
    r = QRectF(rect)
    a = alpha / 255.0
    path = QPainterPath()
    path.addRoundedRect(r, 16, 16)
    base = qc("text", (10 + 16 * hover) * a)
    p.fillPath(path, base)
    phone = fmt == PHONE  # «Enviar al celular»: un toque verde en reposo, para distinguirla de los formatos
    if phone:
        p.fillPath(path, qc("green", (24 + 24 * hover) * a))
    if selected or hover > 0.02:
        tint = QLinearGradient(r.topLeft(), r.bottomRight())
        tint.setColorAt(0, qc(name, (50 + 90 * hover + (60 if selected else 0)) * a))
        tint.setColorAt(1, qc(name, (14 + 40 * hover + (40 if selected else 0)) * a))
        p.fillPath(path, QBrush(tint))
    p.setPen(QPen(qc(name if (selected or hover > 0.02 or phone) else "text", (200 if selected else 70 + 150 * hover if hover > 0.02 else 120 if phone else 38) * a), 1.5 if selected or hover > 0.3 else 1))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    if wide or action:
        p.setPen(qc("green" if phone else "text" if not action else "sub", (245 if hover > 0.3 or selected else 215 if phone else 190) * a))
        p.setFont(font(9.5, QFont.DemiBold))
        p.drawText(r, Qt.AlignCenter, label)
        return
    side = min(r.height() * 0.46, 34)
    badge = QRectF(r.center().x() - side * 0.65, r.top() + r.height() * 0.13, side * 1.3, side)
    draw_badge(p, badge, fmt, 255 * a)
    p.setPen(qc("text", (235 if hover > 0.3 or selected else 205) * a))
    p.setFont(font(9, QFont.DemiBold))
    p.drawText(QRectF(r.left(), badge.bottom() + 3, r.width(), r.bottom() - badge.bottom() - 5), Qt.AlignCenter, label)


class FormatTile(QWidget):
    """Baldosa pulsable (se usa en la ventana de Convertir): marcada = formato elegido."""
    clicked = Signal()

    def __init__(self, fmt, label, parent=None, wide=False):
        super().__init__(parent)
        self.fmt, self.label, self.wide = fmt, label, wide
        self.checked, self._hover = False, 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(40 if wide else 72)
        self.setToolTip(label)
        from PySide6.QtCore import QVariantAnimation
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(140)
        self._anim.valueChanged.connect(lambda v: (setattr(self, "_hover", float(v)), self.update()))

    def setChecked(self, on):
        self.checked = bool(on)
        self.update()

    def isChecked(self):
        return self.checked

    def _to(self, v):
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(v)
        self._anim.start()

    def enterEvent(self, e):
        self._to(1.0)

    def leaveEvent(self, e):
        self._to(0.0)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        draw_tile(p, QRectF(self.rect()).adjusted(1, 1, -1, -1), self.fmt, self.label, self._hover, self.checked, 255, wide=self.wide)
        p.end()


class TilePicker(QWidget):
    """Los formatos como baldosas en cuadrícula (una sola elegida). Tiene los métodos básicos de un desplegable
    (addItem, clear, count, itemData, currentData, findData, setCurrentIndex) para que el resto del código no cambie."""
    currentIndexChanged = Signal(int)

    def __init__(self, parent=None, columns=4):
        super().__init__(parent)
        self.columns = columns
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(10)
        self._items, self._cur = [], -1

    def clear(self):
        for _, _, b in self._items:
            self.grid.removeWidget(b)
            b.hide()
            b.setParent(None)
            b.deleteLater()
        self._items, self._cur = [], -1

    def addItem(self, label, data=None):
        wide = data == convert.UNLOCK
        tile = FormatTile(data, NAME.get(data, label), wide=wide)
        idx = len(self._items)
        tile.clicked.connect(lambda i=idx: self.setCurrentIndex(i))
        self._items.append((label, data, tile))
        self._relayout()
        if self._cur < 0:
            self.setCurrentIndex(0)

    def _relayout(self):
        for _, _, b in self._items:
            self.grid.removeWidget(b)
        row = col = 0
        for _, data, tile in self._items:
            if data == convert.UNLOCK:
                if col:
                    row, col = row + 1, 0
                self.grid.addWidget(tile, row, 0, 1, self.columns)
                row += 1
                continue
            self.grid.addWidget(tile, row, col)
            col += 1
            if col == self.columns:
                row, col = row + 1, 0
        for c in range(self.columns):
            self.grid.setColumnStretch(c, 1)

    def count(self):
        return len(self._items)

    def itemData(self, i):
        return self._items[i][1] if 0 <= i < len(self._items) else None

    def currentIndex(self):
        return self._cur

    def currentData(self):
        return self.itemData(self._cur)

    def findData(self, data):
        return next((i for i, (_, d, _) in enumerate(self._items) if d == data), -1)

    def setCurrentIndex(self, i):
        if not 0 <= i < len(self._items):
            return
        changed = i != self._cur
        self._cur = i
        for k, (_, _, tile) in enumerate(self._items):
            tile.setChecked(k == i)
        if changed:
            self.currentIndexChanged.emit(i)

    def pop_in(self):
        """Las baldosas aparecen una tras otra."""
        from nova.ui.convert_dialog import fade_in
        for k, (_, _, tile) in enumerate(self._items):
            fade_in(tile, 220, delay=k * 28)
