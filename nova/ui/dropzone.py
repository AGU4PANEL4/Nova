"""Al arrastrar archivos sobre Nova (modo mini o ventana completa) aparece un panel de cristal que reconoce el archivo y ofrece, en baldosas de
colores, los formatos a los que se puede convertir. El panel sube suave, el borde discontinuo «camina» alrededor (la zona de soltar) y las baldosas
aparecen una tras otra; la que tocas se ilumina, y al soltar se confirma con un destello antes de irse. Se suelta sobre un formato y se convierte; fuera de
las baldosas, o sobre «Más opciones», se abre la ventana de Convertir con el archivo ya puesto. Con contraseña no se convierte aquí (no se pide en ningún
sitio que no sea la ventana).

Arriba del todo hay siempre una baldosa «Enviar al celular» (vale para cualquier archivo, también los que no se convierten).

Todo se calcula en tu equipo y no se lee más que el tipo y el tamaño del archivo (y si pide contraseña, para avisar).
"""
from dataclasses import dataclass
from pathlib import Path

import math

from PySide6.QtCore import QElapsedTimer, QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from nova.system import convert
from nova.ui.convert_style import PHONE, draw_badge, draw_tile
from nova.ui.ui_kit import font, qc

MAX_FILES = 12


@dataclass
class Chip:
    label: str
    fmt: str | None          # None = abrir la ventana de Convertir
    merge: bool = False
    rect: QRectF = None


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}".replace(".0 ", " ")
        n /= 1024


def local_files(mime):
    """Rutas de archivos reales de lo que se arrastra (las carpetas y lo remoto se ignoran)."""
    out = []
    for u in mime.urls():
        if u.isLocalFile() and Path(u.toLocalFile()).is_file():
            out.append(u.toLocalFile())
    return out[:MAX_FILES]


def _ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3  # frena suave al llegar, sin rebote


class DropZone(QWidget):
    convert_requested = Signal(list, str, bool)   # rutas, formato, unir imágenes en un PDF
    send_requested = Signal(list)                 # rutas → mandarlas al celular
    open_requested = Signal(list, str)            # rutas, formato (o "") → abrir la ventana de Convertir
    CONFIRM = 0.34                                # segundos que dura el destello de confirmar antes de irse

    def __init__(self, parent):
        super().__init__(parent)
        self.paths, self.all_paths, self.chips, self.hover, self.protected, self.note = [], [], [], -1, False, ""
        self.title, self.subtitle = "", ""
        self.panel = QRectF()
        self.hv = []
        self.confirm = None   # (índice de la baldosa, instante en el que se soltó)
        self.clock = QElapsedTimer()
        self.ticker = QTimer(self)
        self.ticker.setInterval(16)
        self.ticker.timeout.connect(self._tick)
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self.cancel)
        self.hide()

    # ───────── qué hay debajo del puntero ─────────
    def begin(self, paths):
        """Analiza lo arrastrado y arranca la animación. Devuelve False si no hay nada que convertir."""
        self.hide_timer.stop()
        if self.isVisible() and paths == self.paths and self.confirm is None:
            return True
        supported = [p for p in paths if convert.kind_of(p)]
        self.paths, self.all_paths = supported, list(paths)
        self.chips, self.hover, self.protected, self.note, self.confirm = [], -1, False, "", None
        self.chips.append(Chip("📱 Enviar al celular" if len(paths) == 1 else f"📱 Enviar al celular ({len(paths)} archivos)", PHONE))
        if not supported:
            names = ", ".join(Path(p).name for p in paths[:2])
            self.title, self.subtitle = "No sé convertir esto", names or "archivo no compatible"
            self.note = "Suelta aquí para abrir el convertidor igualmente"
            self.chips.append(Chip("⚙ Más opciones", None))
            self._start()
            return True
        first = supported[0]
        kinds = {convert.kind_of(p) for p in supported}
        self.protected = any(convert.is_protected(p) for p in supported)
        size = sum(Path(p).stat().st_size for p in supported)
        if len(supported) == 1:
            self.title = Path(first).name
            kind, ext = convert.KIND_NAMES[convert.kind_of(first)], Path(first).suffix.lower().lstrip(".").upper()
            self.subtitle = (kind if kind.upper() == ext else f"{kind} · {ext}") + f" · {human_size(size)}"
        else:
            self.title = f"{len(supported)} archivos"
            self.subtitle = (convert.KIND_NAMES[next(iter(kinds))] + "s" if len(kinds) == 1 else "varios tipos") + f" · {human_size(size)}"
        targets = convert.common_targets(supported)
        if self.protected:
            self.note = "🔒 Tiene contraseña: se pide en la ventana, no aquí"
        for t in targets:
            self.chips.append(Chip("🔓 Quitar contraseña" if t == convert.UNLOCK else convert.SHORT.get(t, t.upper()), t))
        if len(supported) > 1 and kinds == {"imagen"} and "pdf" in targets and not self.protected:
            at = 1  # (el 0 es siempre «Enviar al celular»)
            self.chips.insert(at + (1 if len(self.chips) > at and self.chips[at].fmt == "pdf" else 0), Chip("PDF único", "pdf", True))
        if not targets:
            self.note = "Estos archivos no comparten ningún formato: conviértelos por separado"
        self.chips.append(Chip("⚙ Más opciones", None))
        self._start()
        return True

    def _start(self):
        self.hv = [0.0] * len(self.chips)
        self._layout()
        self.clock.restart()
        self.show()
        self.raise_()
        self.ticker.start()
        self.update()

    def _t(self):
        return self.clock.elapsed() / 1000.0 if self.clock.isValid() else 0.0

    def _tick(self):
        for i in range(len(self.hv)):
            target = 1.0 if i == self.hover and self.confirm is None else 0.0
            self.hv[i] += (target - self.hv[i]) * 0.28
        if self.confirm is not None and self._t() - self.confirm[1] >= self.CONFIRM:
            self.cancel()
            return
        self.update()

    # ───────── geometría ─────────
    def _layout(self):
        """Panel centrado: ficha del archivo arriba, baldosas de formato en cuadrícula y la fila de «Más opciones» abajo."""
        W, H = self.width(), self.height()
        compact = H < 470 or W < 400
        pw, pad, gap = min(W - 24, 420), 16, 9
        cols = 3 if pw >= 300 else 2
        header_h, tile_h = (58 if compact else 68), (60 if compact else 72)
        phone = [c for c in self.chips if c.fmt == PHONE]
        normal = [c for c in self.chips if c.fmt not in (None, convert.UNLOCK, PHONE)]
        unlock = [c for c in self.chips if c.fmt == convert.UNLOCK]
        action = [c for c in self.chips if c.fmt is None]
        rows = -(-len(normal) // cols) if normal else 0

        def total(th):
            h = pad + header_h + 10 + (22 if normal or unlock else 0) + ((44 + gap) if phone else 0)
            if unlock:
                h += 40 + gap
            if rows:
                h += rows * th + (rows - 1) * gap + gap
            return h + 38 + pad
        th = tile_h
        while total(th) > H - 20 and th > 44:
            th -= 2
        ph = total(th)
        px, py = (W - pw) / 2, max(10.0, (H - ph) / 2)
        self.panel = QRectF(px, py, pw, ph)
        self.header = QRectF(px + pad, py + pad, pw - 2 * pad, header_h)
        y = py + pad + header_h + 10
        inner = pw - 2 * pad
        for c in phone:  # «Enviar al celular»: arriba del todo, antes de los formatos
            c.rect = QRectF(px + pad, y, inner, 44)
            y += 44 + gap
        self.label_y = y
        if normal or unlock:
            y += 22
        for c in unlock:
            c.rect = QRectF(px + pad, y, inner, 40)
            y += 40 + gap
        tw = (inner - gap * (cols - 1)) / cols
        for k, c in enumerate(normal):
            r, col = divmod(k, cols)
            c.rect = QRectF(px + pad + col * (tw + gap), y + r * (th + gap), tw, th)
        if rows:
            y += rows * th + (rows - 1) * gap + gap
        for c in action:
            c.rect = QRectF(px + pad, y, inner, 38)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.chips:
            self._layout()

    # ───────── dibujo ─────────
    def paintEvent(self, _e):
        t = self._t()
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        veil = _ease(t / 0.22)
        p.fillRect(self.rect(), qc("base", 214 * veil))
        pe = _ease(t / 0.38)
        panel = self.panel.translated(0, (1 - pe) * 30)
        p.setOpacity(pe)
        self._paint_panel(p, panel, t)
        self._paint_header(p, panel)
        p.setOpacity(1.0)
        dy = panel.top() - self.panel.top()
        conf = None
        if self.confirm is not None:
            conf = _ease((t - self.confirm[1]) / self.CONFIRM)
        if self.chips and any(not c.fmt is None or True for c in self.chips):
            p.setPen(qc("sub", 200 * pe))
            f = font(8, QFont.Bold)
            f.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
            p.setFont(f)
            if any(c.fmt not in (None, PHONE) for c in self.chips):
                p.drawText(QRectF(self.panel.left() + 18, self.label_y + dy, self.panel.width() - 36, 18), Qt.AlignLeft | Qt.AlignVCenter, "SUELTA SOBRE UN FORMATO")
        for i, c in enumerate(self.chips):
            if c.rect is None:
                continue
            local = _ease((t - 0.16 - i * 0.045) / 0.28)
            if local <= 0:
                continue
            alpha = 255 * local
            hover = self.hv[i] if i < len(self.hv) else 0.0
            selected = conf is not None and self.confirm[0] == i
            if conf is not None and not selected:
                alpha *= 1 - 0.7 * conf
            r = c.rect.translated(0, (1 - local) * 14 + dy)
            if selected:
                r = r.adjusted(-2 * conf, -2 * conf, 2 * conf, 2 * conf)
            draw_tile(p, r, c.fmt, c.label, 1.0 if selected else hover, selected, alpha, action=c.fmt is None, wide=c.fmt in (convert.UNLOCK, PHONE))
            if selected:
                self._ring(p, r.center(), conf)
        p.end()

    def _paint_panel(self, p, r, t):
        path = QPainterPath()
        path.addRoundedRect(r, 26, 26)
        breath = 0.5 + 0.5 * math.sin(t * 2.4)
        for k, a in ((9, 14), (5, 22), (2, 34)):  # resplandor suave que respira
            p.setPen(QPen(qc("blue", a * (0.6 + 0.8 * breath)), k))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, qc("#26263a", 250))
        g.setColorAt(1, qc("#1a1a29", 250))
        p.fillPath(path, QBrush(g))
        bd = QLinearGradient(r.topLeft(), r.topRight())
        bd.setColorAt(0, qc("blue", 190))
        bd.setColorAt(1, qc("mauve", 190))
        p.setPen(QPen(QBrush(bd), 1.4))
        p.drawPath(path)
        inner = QPainterPath()
        inner.addRoundedRect(r.adjusted(7, 7, -7, -7), 20, 20)
        ants = QPen(qc("text", 70), 1.1)
        ants.setDashPattern([3.0, 5.0])
        ants.setDashOffset(-t * 7.0)  # el borde discontinuo «camina»: es la zona donde soltar
        p.setPen(ants)
        p.drawPath(inner)

    def _paint_header(self, p, panel):
        dy = panel.top() - self.panel.top()
        h = self.header.translated(0, dy)
        ext = Path(self.paths[0]).suffix.lower().lstrip(".") if self.paths else ""
        icon = QRectF(h.left(), h.top() + 2, h.height() * 0.78, h.height() - 4)
        if self.paths and len(self.paths) == 1:
            draw_badge(p, icon, ext, 255, size_pt=9)
        else:
            draw_badge(p, icon, ext if self.paths else "?", 255, size_pt=9)
        x = icon.right() + 14
        w = h.right() - x
        p.setPen(qc("text"))
        f1 = font(11.5 if self.width() >= 400 else 10.5, QFont.Bold)
        p.setFont(f1)
        p.drawText(QRectF(x, h.top() + 2, w, 24), Qt.AlignLeft | Qt.AlignVCenter, QFontMetrics(f1).elidedText(self.title, Qt.ElideMiddle, int(w)))
        p.setPen(qc("sub"))
        f2 = font(9, QFont.Medium)
        p.setFont(f2)
        p.drawText(QRectF(x, h.top() + 27, w, 18), Qt.AlignLeft | Qt.AlignVCenter, QFontMetrics(f2).elidedText(self.subtitle, Qt.ElideRight, int(w)))
        if self.note:
            p.setPen(qc("peach" if self.protected else "sub"))
            f3 = font(8.5, QFont.DemiBold)
            p.setFont(f3)
            p.drawText(QRectF(x, h.top() + 45, w, 16), Qt.AlignLeft | Qt.AlignVCenter, QFontMetrics(f3).elidedText(self.note, Qt.ElideRight, int(w)))

    def _ring(self, p, center, k):
        """Onda que sale de la baldosa elegida al soltar."""
        for n, delay in enumerate((0.0, 0.18)):
            q = _ease((k - delay) / (1 - delay)) if k > delay else 0.0
            if q <= 0:
                continue
            p.setPen(QPen(qc("blue", 190 * (1 - q)), 2.2 - 1.2 * q))
            p.setBrush(Qt.NoBrush)
            rad = 18 + 70 * q
            p.drawEllipse(center, rad, rad * 0.8)

    # ───────── ratón / arrastre ─────────
    def chip_at(self, pos):
        for k, c in enumerate(self.chips):
            if c.rect is not None and c.rect.adjusted(-4, -4, 4, 4).contains(pos):
                return k
        return -1

    def move_to(self, pos):
        self.hide_timer.stop()
        if self.confirm is not None:
            return
        k = self.chip_at(pos)
        if k != self.hover:
            self.hover = k

    def finish(self, pos):
        """Se soltó en `pos`. Con una baldosa: destello de confirmación y se avisa al momento (la conversión ya empieza); si no, se abre la ventana."""
        k = self.chip_at(pos)
        paths, chip = list(self.paths), self.chips[k] if k >= 0 else None
        if chip is not None and chip.fmt == PHONE:  # mandar al celular: sirve para cualquier archivo, también los que no se convierten
            self.hide_timer.stop()
            self.confirm = (k, self._t())
            self.send_requested.emit(list(self.all_paths))
            return
        if not paths:
            self.cancel()
            return
        self.hide_timer.stop()
        if chip is None or chip.fmt is None:
            self.cancel()
            self.open_requested.emit(paths, "")
            return
        self.confirm = (k, self._t())
        if self.protected:
            self.open_requested.emit(paths, chip.fmt)  # la contraseña solo se escribe en la ventana
        else:
            self.convert_requested.emit(paths, chip.fmt, chip.merge)

    def leave_soon(self):
        """El puntero salió (o pasó de un widget a otro): se espera un instante antes de esconder, para no parpadear."""
        if self.confirm is None:
            self.hide_timer.start(180)

    def cancel(self):
        self.hide_timer.stop()
        self.ticker.stop()
        self.confirm = None
        self.hide()
        self.hover = -1

    def is_active(self):
        return self.isVisible()


def drag_event_types():
    return (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop, QEvent.DragLeave)
