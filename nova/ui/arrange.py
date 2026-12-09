"""Piezas compartidas para ordenar cosas: lo que viaja en un arrastre y un grupo de tarjetas en cuadrícula con orden y ocultas.

El modo «Editar» del panel de Control (dónde se agarra, se suelta y se oculta) está en editmode.py y panels.py; aquí solo vive lo común.
"""
from PySide6.QtCore import QMimeData, QPointF, Qt
from PySide6.QtGui import QDrag

MIME = "application/x-nova-layout"


def encode(kind, ident):
    m = QMimeData()
    m.setData(MIME, f"{kind}:{ident}".encode("utf-8"))
    return m


def decode(mime):
    """(tipo, id) de lo que se arrastra, o None si no es nuestro."""
    if mime is None or not mime.hasFormat(MIME):
        return None
    raw = bytes(mime.data(MIME)).decode("utf-8", "replace")
    kind, _, ident = raw.partition(":")
    return (kind, ident) if kind and ident else None


def start_drag(widget, kind, ident, max_width=300):
    """Empieza a arrastrar `widget` (bloquea hasta que se suelta). La imagen que sigue al cursor es el propio widget."""
    drag = QDrag(widget)
    drag.setMimeData(encode(kind, ident))
    pix = widget.grab()
    if pix.width() > max_width:
        pix = pix.scaledToWidth(max_width, Qt.SmoothTransformation)
    drag.setPixmap(pix)
    drag.setHotSpot((pix.rect().topLeft() + QPointF(26, pix.height() / 2).toPoint()))
    return drag.exec(Qt.MoveAction)


class TileGroup:
    """Un conjunto de tarjetas en cuadrícula con un orden y cosas ocultas: los atajos rápidos y las rutinas. `prefix` distingue sus ids al guardar lo
    oculto (las rutinas llevan «rutina:»), para que una rutina y un atajo con el mismo nombre no se confundan."""

    def __init__(self, kind, cols, prefix=""):
        self.kind, self.cols, self.prefix = kind, cols, prefix
        self.container, self.grid = None, None
        self.tiles, self.order = {}, []

    def key(self, tid):
        return self.prefix + tid

    def attach(self, container, grid):
        self.container, self.grid = container, grid

    def merge_order(self, saved, defaults):
        """Orden guardado (sin duplicados ni ids que ya no existen) + lo nuevo al final."""
        saved = [x for x in dict.fromkeys(saved or []) if x in defaults]
        self.order = saved + [x for x in defaults if x not in saved]

    def relayout(self, hidden, cols=None):
        """Coloca las tarjetas visibles en orden y sin huecos; las ocultas desaparecen."""
        if self.grid is None:
            return []
        cols = cols or self.cols
        while self.grid.count():
            self.grid.takeAt(0)
        shown = [tid for tid in self.order if self.key(tid) not in hidden]
        for i, tid in enumerate(shown):
            self.grid.addWidget(self.tiles[tid], i // cols, i % cols)
            self.tiles[tid].show()
        for tid in self.order:
            if tid not in shown:
                self.tiles[tid].hide()
        return shown

