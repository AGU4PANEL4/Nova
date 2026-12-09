"""Modo «Editar» del panel de Control: se edita el propio panel, sin pantalla aparte.

Al pulsar ✎ Editar cada sección y cada atajo se ve con su borde y se puede agarrar y arrastrar; la ✕ lo oculta (queda atenuado, a la vista, para
poder volver a mostrarlo con un toque) y el botón de ancho de la cabecera alterna entre «todo el ancho» y «la mitad». Lo que ves es lo que queda.

Aquí viven solo las piezas visuales: `SectionFrame` (el marco de una sección), `EditCover` (la capa que se agarra) y `WidthToggle`. La lógica
(guardar, deshacer, dónde cae lo que se suelta) está en `ControlPanel`.
"""
from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QVBoxLayout, QWidget

from nova.ui.arrange import start_drag
from nova.ui.ui_kit import C, IconButton, _Hover, draw_icon, font, qc

BAND = 30  # alto de la cabecera de una sección mientras se edita


class WidthToggle(_Hover):
    """Pictograma: una barra ancha (la sección ocupa todo el ancho) o dos mitades (ocupa la mitad y va al lado de otra de mitad)."""

    def __init__(self, half=False):
        super().__init__()
        self.half = bool(half)
        self.setFixedSize(38, 26)
        self._tip()

    def _tip(self):
        self.setToolTip("Ocupa la mitad del ancho (va al lado de otra de mitad). Pulsa para que ocupe todo el ancho." if self.half
                        else "Ocupa todo el ancho. Pulsa para que ocupe solo la mitad.")

    def set_half(self, half):
        self.half = bool(half)
        self._tip()
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setBrush(qc("teal", (70 if self.half else 24) + int(40 * self._h)))
        p.setPen(QPen(qc("teal", 160 if self.half else 80), 1))
        p.drawRoundedRect(r, 8, 8)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(qc("text", 230), 1.4))
        if self.half:
            p.drawRoundedRect(QRectF(r.left() + 6, r.top() + 6, 9, 11), 2, 2)
            p.drawRoundedRect(QRectF(r.left() + 19, r.top() + 6, 9, 11), 2, 2)
        else:
            p.drawRoundedRect(QRectF(r.left() + 6, r.top() + 6, 22, 11), 2, 2)
        p.end()


class SectionFrame(QWidget):
    """Envuelve una sección del panel. Normal: no se nota (sin márgenes). Editando: deja arriba un hueco para la cabecera y dibuja un borde."""

    def __init__(self, content, accent="blue"):
        super().__init__()
        self.content, self.accent, self.editing, self.shown_state = content, accent, False, True
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(0)
        self.box.addWidget(content)

    def set_editing(self, on):
        self.editing = bool(on)
        self.box.setContentsMargins(0, BAND if on else 0, 0, 0)
        self.update()

    def paintEvent(self, _):
        if not self.editing:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        a = QColor(C[self.accent])
        pen = QPen(qc(a, 150 if self.shown_state else 60), 1.4, Qt.DashLine)
        p.setPen(pen)
        p.setBrush(qc(a, 10 if self.shown_state else 4))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 16, 16)
        p.end()


class EditCover(QWidget):
    """La capa que se agarra mientras se edita. Cubre un atajo entero, o una sección entera, o solo la cabecera de una sección que lleva atajos dentro
    (así los atajos de dentro siguen siendo agarrables). Arrastrarla mueve el elemento; la ✕ lo oculta; si está oculto, tocarlo lo vuelve a mostrar.

    `panel` pone las reglas: begin_drag(), set_shown(kind, id, bool), set_half(id, bool), is_shown(kind, id), is_half(id)."""

    def __init__(self, target, panel, kind, ident, label="", accent="blue", band=0, cover_all=True, sizable=False):
        super().__init__(target)
        self.target, self.panel, self.kind, self.ident = target, panel, kind, ident
        self.label, self.accent, self.band, self.cover_all = label, accent, band, cover_all
        self.shown_state = True
        self._press = None
        self.setCursor(Qt.SizeAllCursor)
        self.setToolTip("Arrastra para cambiar el orden")
        small = band == 0
        self.b_hide = IconButton("close", 22 if small else 26, tip="Ocultar del panel")
        self.b_hide.clicked.connect(self._hide_or_show)
        self.b_size = None
        if sizable:
            self.b_size = WidthToggle(panel.is_half(ident))
            self.b_size.setParent(self)
            self.b_size.clicked.connect(lambda: panel.set_half(ident, not panel.is_half(ident)))
        self.b_hide.setParent(self)
        target.installEventFilter(self)
        self.hide()

    # ---- estado y posición
    def set_state(self, shown):
        self.shown_state = bool(shown)
        self.b_hide.set_icon("close" if shown else "eye")
        self.b_hide.setToolTip("Ocultar del panel" if shown else "Volver a mostrar")
        self.setCursor(Qt.SizeAllCursor if shown else Qt.PointingHandCursor)
        if self.b_size is not None:
            self.b_size.set_half(self.panel.is_half(self.ident))
            self.b_size.setVisible(shown)
        self._fit()
        self.update()

    def _full(self):
        return self.cover_all or not self.shown_state

    def _fit(self):
        t = self.target
        self.setGeometry(0, 0, t.width(), t.height() if self._full() else self.band)
        w = self.width()
        pad = 4 if self.band == 0 else 6
        bh = self.b_hide
        top = pad if self.band == 0 else (self.band - bh.height()) // 2
        bh.move(w - bh.width() - pad, top)
        if self.b_size is not None:
            self.b_size.move(bh.x() - self.b_size.width() - 6, (self.band - self.b_size.height()) // 2)
        self.raise_()

    def eventFilter(self, obj, ev):
        if obj is self.target and ev.type() == QEvent.Resize:
            self._fit()
        return False

    def showEvent(self, e):
        super().showEvent(e)
        self._fit()

    # ---- agarrar, arrastrar, tocar
    def _hide_or_show(self):
        self.panel.set_shown(self.kind, self.ident, not self.shown_state)

    def mousePressEvent(self, e):
        self._press = e.position().toPoint()
        e.accept()

    def mouseMoveEvent(self, e):
        if self._press is not None and self.shown_state and (e.position().toPoint() - self._press).manhattanLength() >= 6:
            self._press = None
            self.panel.begin_drag(self)
        e.accept()

    def mouseReleaseEvent(self, e):
        was_click = self._press is not None
        self._press = None
        if was_click and not self.shown_state:
            self._hide_or_show()  # un toque en algo oculto lo vuelve a mostrar
        e.accept()

    def drag(self):
        """Empieza a arrastrar el elemento (bloquea hasta que se suelta)."""
        return start_drag(self.target, self.kind, self.ident)

    # ---- dibujo
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        a, on = QColor(C[self.accent]), self.shown_state
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.band:
            head = QRectF(r.left(), r.top(), r.width(), self.band - 2)
            p.setPen(Qt.NoPen)
            p.setBrush(qc(a, 46 if on else 18))
            p.drawRoundedRect(head, 14, 14)
            draw_icon(p, "grip", QRectF(10, (self.band - 16) / 2, 12, 16), qc("ov"))
            p.setPen(qc("text", 240 if on else 130))
            p.setFont(font(9.5, QFont.DemiBold))
            right = (self.width() - self.b_hide.x()) + (self.b_size.width() + 6 if self.b_size is not None and on else 0)
            p.drawText(QRectF(30, 0, self.width() - 30 - right, self.band), Qt.AlignVCenter | Qt.AlignLeft,
                       self.label + ("" if on else "  ·  oculto"))
        if self._full() and not on:
            p.setPen(Qt.NoPen)
            p.setBrush(qc("base", 150))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, self.band or 1, -1, -1), 15, 15)
            if not self.band:
                draw_icon(p, "eye_off", QRectF(r.center().x() - 11, r.center().y() - 11, 22, 22), qc("sub"), 2.0)
        elif not self.band:
            p.setBrush(qc(a, 12))
            p.setPen(QPen(qc(a, 150), 1.3, Qt.DashLine))
            p.drawRoundedRect(r, 15, 15)
        p.end()
