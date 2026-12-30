"""La pestaña «Archivos»: dos páginas, «Enviar» (al celular) y «Recibidos» (del celular), con el mismo aspecto que el resto de Nova."""
import time
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from nova.companion import cli, files
from nova.ui import uiprefs
from nova.ui.panels import DIM, _label, _scroll
from nova.ui.settings_ui import run_bg
from nova.ui.ui_kit import C, ChipButton, EmptyState, GlassCard, IconButton, InfoPill, PageHeader, draw_icon

NAME_CSS = "color:#cdd6f4;font-size:10.5pt;font-weight:600;"
SMALL = "color:#6c7086;font-size:8pt;"


def size_text(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}".replace(".0 ", " ")
        n /= 1024


def ago(ts, now=None):
    d = max(0, (now or time.time()) - ts)
    if d < 60:
        return "ahora mismo"
    if d < 3600:
        return f"hace {int(d // 60)} min"
    if d < 86400:
        return f"hace {int(d // 3600)} h"
    return f"hace {int(d // 86400)} d"


def sent_text(ok, bad, companion_up=True):
    """Lo que se le dice a la persona después de mandar archivos al celular."""
    if ok and not bad:
        text = "📱 Enviado al celular" + (f": {ok[0].name}" if len(ok) == 1 else f" ({len(ok)} archivos)")
        return text if companion_up else text + "\n⚠ El servidor del celular está apagado: actívalo en Ajustes → Avisos al celular."
    if ok:
        return f"📱 Enviados {len(ok)} al celular · ✘ {bad[0]}"
    return f"✘ No pude mandarlo al celular: {bad[0] if bad else 'nada que enviar'}"


def kind_of(name):
    ext = Path(name).suffix.lower().lstrip(".")
    if ext in ("jpg", "jpeg", "png", "gif", "webp", "heic", "bmp", "svg"):
        return ext.upper()[:4], "pink"
    if ext in ("pdf", "doc", "docx", "odt", "txt", "md", "xls", "xlsx", "csv", "ppt", "pptx"):
        return ext.upper()[:4], "blue"
    if ext in ("mp3", "ogg", "flac", "wav", "m4a", "opus", "mp4", "mkv", "webm", "mov"):
        return ext.upper()[:4], "green"
    if ext in ("zip", "rar", "7z", "tar", "gz"):
        return ext.upper()[:4], "peach"
    return (ext.upper()[:4] or "ARCH"), "mauve"


class ExtBadge(QLabel):
    """Una cajita con la extensión (PDF, JPG…) en el color de su tipo: se reconoce de un vistazo qué es cada archivo."""

    def __init__(self, name):
        text, accent = kind_of(name)
        super().__init__(text)
        self.setFixedSize(46, 36)
        self.setAlignment(Qt.AlignCenter)
        col = QColor(C[accent])
        self.setStyleSheet(f"background:rgba({col.red()},{col.green()},{col.blue()},0.16);color:{col.name()};border-radius:10px;font-size:8pt;font-weight:700;")


class DropArea(QWidget):
    """El recuadro grande de «Arrastra aquí»: acepta archivos soltados y también el clic para elegirlos."""
    dropped = Signal(list)
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setMinimumHeight(150)
        self.setCursor(Qt.PointingHandCursor)
        self.hot = False

    @staticmethod
    def paths_of(mime):
        return [u.toLocalFile() for u in mime.urls() if u.isLocalFile()] if mime.hasUrls() else []

    def dragEnterEvent(self, e):
        if self.paths_of(e.mimeData()):
            e.acceptProposedAction()
            self.hot = True
            self.update()

    def dragLeaveEvent(self, e):
        self.hot = False
        self.update()

    def dropEvent(self, e):
        self.hot = False
        self.update()
        paths = self.paths_of(e.mimeData())
        if paths:
            e.acceptProposedAction()
            self.dropped.emit(paths)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        green = QColor(C["green"])
        fill = QColor(green)
        fill.setAlpha(46 if self.hot else 20)
        p.setBrush(fill)
        pen = QPen(green if self.hot else QColor(180, 190, 254, 110), 2, Qt.DashLine)
        p.setPen(pen)
        p.drawRoundedRect(r, 18, 18)
        draw_icon(p, "send", QRectF(r.center().x() - 20, r.top() + 22, 40, 40), green, 2.2)
        f = QFont()
        f.setPointSizeF(12)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#cdd6f4"))
        p.drawText(QRectF(r.left(), r.top() + 70, r.width(), 26), Qt.AlignCenter, "Suelta aquí lo que quieras mandarle al celular" if self.hot else "Arrastra aquí los archivos")
        f.setBold(False)
        f.setPointSizeF(9.5)
        p.setFont(f)
        p.setPen(QColor("#8d93ad"))
        p.drawText(QRectF(r.left(), r.top() + 98, r.width(), 22), Qt.AlignCenter, "o pulsa para elegirlos en tus carpetas")
        p.end()


class SendPanel(QWidget):
    """«Enviar»: arrastras archivos (o los eliges) y aparecen solos en la app del celular. Debajo, lo que aún espera a que el celular lo baje."""
    toast = Signal(str)
    count = Signal(int)

    def __init__(self, companion_up=None):
        super().__init__()
        self.companion_up = companion_up or (lambda: True)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(9)
        head = PageHeader("send", "Enviar al celular", "Arrastra o elige lo que quieras mandarle", "green")
        self.pill = InfoPill("send", "green")
        head.right.addWidget(self.pill)
        v.addWidget(head)
        self.drop = DropArea()
        self.drop.dropped.connect(self.send)
        self.drop.clicked.connect(self.pick)
        v.addWidget(self.drop)
        row = QHBoxLayout()
        self.pick_btn = ChipButton("Elegir archivos…", "green")
        self.pick_btn.setFixedWidth(QFontMetrics(self.pick_btn.font()).horizontalAdvance("Elegir archivos…") + 44)
        self.pick_btn.clicked.connect(self.pick)
        row.addWidget(self.pick_btn)
        row.addStretch(1)
        v.addLayout(row)
        self.warn = _label("⚠ El servidor del celular está apagado: actívalo en Ajustes → Avisos al celular para que el celular pueda bajarlos.", "color:#f9e2af;font-size:9pt;", True)
        self.warn.hide()
        v.addWidget(self.warn)
        self.area, self.box = _scroll()
        v.addWidget(self.area, 1)
        v.addWidget(_label("Aparecen solos en la app (pestaña Archivos). Con la app cerrada llegan en unos minutos; si no estás en tu Wi-Fi, al volver a ella.", DIM, True))
        self.items, self._sig = [], None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh(force=True)
        self.timer.start(4000)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.timer.stop()

    # ---- mandar
    def pick(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Archivos para el celular")
        if paths:
            self.send(paths)

    def send(self, paths):
        self.toast.emit("📱 Enviando al celular…")
        run_bg(lambda: cli.send_files(paths), self._sent)

    def _sent(self, res):
        if not res[0]:
            self.toast.emit(f"✘ No pude mandarlo al celular ({type(res[1]).__name__})")
        else:
            self.toast.emit(sent_text(*res[1], self.companion_up()))
        self.refresh(force=True)

    def remove(self, name):
        if files.remove(name):
            self.toast.emit(f"Quité «{name}»: el celular ya no lo verá")
        self.refresh(force=True)

    # ---- la lista de lo que espera
    def refresh(self, force=False):
        waiting = files.listing()
        up = self.companion_up()
        sig = (tuple((f["name"], f["size"], f["modified"]) for f in waiting), up, int(time.time() // 60))
        if sig == self._sig and not force:
            return
        self._sig = sig
        self.warn.setVisible(bool(waiting) and not up)
        for w in self.items:
            self.box.removeWidget(w)
            w.hide()
            w.setParent(None)
            w.deleteLater()
        self.items = []
        self.pill.set(f"{len(waiting)} esperando" if waiting else "nada pendiente", accent="green")
        rows = []
        if waiting:
            rows.append(_label(f"Esperando a que el celular los baje ({len(waiting)})", "color:#a6e3a1;font-size:9.5pt;font-weight:700;"))
        now = time.time()
        for f in waiting:
            card = GlassCard(14, tint="green")
            h = QHBoxLayout(card)
            h.setContentsMargins(10, 8, 8, 8)
            h.setSpacing(10)
            h.addWidget(ExtBadge(f["name"]), 0, Qt.AlignVCenter)
            col = QVBoxLayout()
            col.setSpacing(1)
            col.addWidget(_label(f["name"], NAME_CSS, True))
            col.addWidget(_label(f"{size_text(f['size'])} · {ago(f['modified'], now)}", SMALL))
            x = IconButton("close", 28, tip="Quitar: el celular ya no lo verá")
            x.clicked.connect(lambda _=False, n=f["name"]: self.remove(n))
            h.addLayout(col, 1)
            h.addWidget(x, 0, Qt.AlignVCenter)
            rows.append(card)
        for i, w in enumerate(rows):
            self.box.insertWidget(i, w)
            self.items.append(w)
        self.count.emit(len(waiting))


class ReceivedPanel(QWidget):
    """«Recibidos»: lo que el celular ha mandado, lo más nuevo primero, con botones para abrirlo, ver su carpeta y borrarlo (para que no se acumule)."""
    toast = Signal(str)
    count = Signal(int)

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(9)
        head = PageHeader("download", "Recibidos", "Lo que mandaste desde el celular", "teal")
        self.pill = InfoPill("download", "teal")
        self.clear_btn = ChipButton("Borrar todo", "red")
        self.clear_btn.setFixedWidth(QFontMetrics(self.clear_btn.font()).horizontalAdvance("Borrar todo") + 40)
        self.clear_btn.clicked.connect(self.clear_all)
        head.right.addWidget(self.pill)
        v.addWidget(head)
        bar = QHBoxLayout()  # «Borrar todo» en su propia fila: en la cabecera no cabe junto al título en una ventana de 440 px
        bar.addStretch(1)
        bar.addWidget(self.clear_btn)
        v.addLayout(bar)
        self.area, self.box = _scroll()
        v.addWidget(self.area, 1)
        v.addWidget(_label("Desde el celular: en cualquier app pulsa «Compartir» y elige Nova. Aquí puedes ir borrando lo que ya no necesites.", DIM, True))
        self.items, self._sig, self._seen_at = [], None, 0.0
        self._armed = None  # lo que se borrará con la siguiente pulsación (por si no hay papelera y el borrado sería definitivo)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.arm_timer = QTimer(self)
        self.arm_timer.setSingleShot(True)
        self.arm_timer.timeout.connect(self._disarm)

    # ---- lo nuevo desde la última vez que se miró (para el distintivo de la pestaña y la marca «nuevo»)
    @staticmethod
    def unseen(now_list=None):
        seen = float(uiprefs.get("files_seen", 0) or 0)
        return sum(1 for f in (files.received() if now_list is None else now_list) if f["modified"] > seen)

    def showEvent(self, e):
        super().showEvent(e)
        self._seen_at = float(uiprefs.get("files_seen", 0) or 0)  # lo posterior a esto se marca «nuevo» durante esta visita
        self.refresh(force=True)
        uiprefs.set(files_seen=time.time())
        self.count.emit(0)
        self.timer.start(4000)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.timer.stop()
        uiprefs.set(files_seen=time.time())
        self._disarm()

    # ---- borrar
    def _set_clear_label(self, text):
        self.clear_btn.label = text  # (ChipButton pinta su propio texto)
        self.clear_btn.update()

    def _disarm(self):
        self._armed = None
        self._set_clear_label("Borrar todo")

    def _arm(self, what, message):
        self._armed = what
        self.arm_timer.start(4000)
        self.toast.emit(message)

    def delete_one(self, path):
        name = Path(path).name
        if not files.trash_available() and self._armed != path:  # sin papelera, borrar es para siempre: se pide una segunda pulsación
            return self._arm(path, f"«{name}» se borrará para siempre. Pulsa otra vez para confirmar.")
        try:
            how = files.delete_received(path)
        except (OSError, ValueError) as e:
            self.toast.emit(f"✘ No pude borrar «{name}»: {e}")
        else:
            self.toast.emit(f"Enviado a la papelera: {name}" if how == "papelera" else f"Borrado: {name}")
        self._disarm()
        self.refresh(force=True)

    def clear_all(self):
        listing = files.received()
        if not listing:
            return
        if self._armed != "todo":
            self._set_clear_label("¿Seguro?")
            return self._arm("todo", f"Se quitarán los {len(listing)} archivos recibidos"
                                     + (" (van a la papelera)." if files.trash_available() else " para siempre. Pulsa otra vez para confirmar."))
        done = 0
        for f in listing:
            try:
                files.delete_received(f["path"])
                done += 1
            except (OSError, ValueError):
                pass
        self.toast.emit(f"Quité {done} archivo{'s' if done != 1 else ''}" + (" (en la papelera)" if files.trash_available() else ""))
        self._disarm()
        self.refresh(force=True)

    # ---- abrir
    def open_file(self, path):
        files.open_path(path)

    def show_folder(self, path):
        files.show_in_folder(path)

    # ---- la lista
    def refresh(self, force=False):
        got = files.received()
        sig = (tuple((f["name"], f["size"], f["modified"]) for f in got), int(time.time() // 60))
        if sig == self._sig and not force:
            return
        self._sig = sig
        for w in self.items:
            self.box.removeWidget(w)
            w.hide()
            w.setParent(None)
            w.deleteLater()
        self.items = []
        self.pill.set(f"{len(got)} archivo{'s' if len(got) != 1 else ''}", accent="teal")
        self.clear_btn.setVisible(bool(got))
        rows = []
        if not got:
            rows.append(EmptyState("download", "Todavía no has recibido nada",
                                   "Desde el celular: abre cualquier archivo o foto, pulsa «Compartir» y elige Nova. Llega aquí solo.", "teal"))
        now = time.time()
        for f in got:
            new = f["modified"] > self._seen_at
            card = GlassCard(14, tint="green" if new else "teal")
            h = QHBoxLayout(card)
            h.setContentsMargins(10, 8, 8, 8)
            h.setSpacing(10)
            h.addWidget(ExtBadge(f["name"]), 0, Qt.AlignVCenter)
            col = QVBoxLayout()
            col.setSpacing(1)
            col.addWidget(_label(f["name"], NAME_CSS, True))
            col.addWidget(_label(f"{size_text(f['size'])} · {ago(f['modified'], now)}" + ("  ·  ● nuevo" if new else ""), "color:#a6e3a1;font-size:8pt;" if new else SMALL))
            op = ChipButton("Abrir", "teal")
            op.setFixedWidth(QFontMetrics(op.font()).horizontalAdvance("Abrir") + 36)
            op.clicked.connect(lambda _=False, p=f["path"]: self.open_file(p))
            fo = IconButton("folder", 28, tip="Ver en su carpeta")
            fo.clicked.connect(lambda _=False, p=f["path"]: self.show_folder(p))
            de = IconButton("trash", 28, tip="Borrar")
            de.clicked.connect(lambda _=False, p=f["path"]: self.delete_one(p))
            h.addLayout(col, 1)
            h.addWidget(op, 0, Qt.AlignVCenter)
            h.addWidget(fo, 0, Qt.AlignVCenter)
            h.addWidget(de, 0, Qt.AlignVCenter)
            rows.append(card)
        for i, w in enumerate(rows):
            self.box.insertWidget(i, w)
            self.items.append(w)
