"""Ventana «Convertir archivos»: añades o arrastras archivos, eliges el formato, (si quieres) cambias el nombre y, si hace falta, escribes la contraseña.
Cuando todo sale bien se cierra sola y Nova te avisa del resultado; si algo falla se queda abierta para reintentarlo.

Mismo aspecto que la capa que sale al arrastrar un archivo sobre Nova (convert_style.py): baldosas de color por formato, tarjetas de cristal y un botón con degradado.
Todo se hace en tu equipo (ver nova/system/convert.py). La contraseña solo se escribe aquí: no pasa por el modelo, ni por el chat,
ni por ningún registro, y el campo se vacía en cuanto empieza la conversión.
"""
import subprocess
import threading
from html import escape as html_escape
from pathlib import Path

from PySide6.QtCore import QPointF, QPropertyAnimation, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QRadialGradient
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton,
                               QScrollArea, QToolButton, QVBoxLayout, QWidget)

from nova.system import convert
from nova.ui.convert_style import NAME as NAMES
from nova.ui.convert_style import TilePicker, draw_badge
from nova.ui.output_options import OutputOptions
from nova.ui.ui_kit import IconTile

EXTS = sorted({e for exts in convert.KINDS.values() for e in exts})
FILTER = "Archivos que sé convertir (" + " ".join(f"*{e}" for e in EXTS) + ");;Todos los archivos (*)"
AUTO_CLOSE_MS = 900

STYLE = """
QDialog{background:transparent;}
QLabel{color:#cdd6f4;font-size:10pt;background:transparent;}
QLabel#title{font-size:17pt;font-weight:700;color:#cdd6f4;}
QLabel#subtitle{color:#7f849c;font-size:9.5pt;}
QLabel#pill{background:rgba(166,227,161,0.12);color:#a6e3a1;border:1px solid rgba(166,227,161,0.35);border-radius:12px;padding:4px 11px;font-size:8.5pt;font-weight:600;}
QLabel#section{color:#a6adc8;font-size:8pt;font-weight:700;}
QLabel#dim{color:#7f849c;font-size:9pt;}
QFrame#card{background:rgba(205,214,244,0.045);border:1px solid rgba(205,214,244,0.10);border-radius:20px;}
QFrame#drop{border:2px dashed rgba(205,214,244,0.22);border-radius:18px;background:rgba(137,180,250,0.03);}
QFrame#drop:hover{border-color:rgba(137,180,250,0.7);background:rgba(137,180,250,0.08);}
QFrame#row{background:rgba(205,214,244,0.06);border:1px solid rgba(205,214,244,0.09);border-radius:14px;}
QToolButton{border:none;color:#7f849c;font-size:12pt;padding:2px 8px;border-radius:10px;background:transparent;}
QToolButton:hover{background:rgba(243,139,168,0.18);color:#f38ba8;}
QScrollArea{border:none;background:transparent;}
QScrollArea > QWidget > QWidget{background:transparent;}
QScrollBar:vertical{background:transparent;width:8px;}
QScrollBar::handle:vertical{background:rgba(205,214,244,0.2);border-radius:4px;min-height:24px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}
QLineEdit{background:rgba(17,17,27,0.55);border:1px solid rgba(205,214,244,0.14);border-radius:13px;padding:9px 13px;color:#cdd6f4;font-size:10pt;}
QLineEdit:focus{border:1px solid #89b4fa;background:rgba(137,180,250,0.08);}
QCheckBox{color:#cdd6f4;font-size:10pt;spacing:9px;background:transparent;}
QCheckBox::indicator{width:18px;height:18px;border-radius:6px;border:1px solid rgba(205,214,244,0.35);background:rgba(205,214,244,0.06);}
QCheckBox::indicator:checked{background:#89b4fa;border-color:#89b4fa;}
QPushButton{background:rgba(205,214,244,0.08);border:1px solid rgba(205,214,244,0.16);border-radius:14px;padding:9px 18px;color:#cdd6f4;font-size:10pt;}
QPushButton:hover{background:rgba(205,214,244,0.16);}
QPushButton:disabled{color:#585b70;border-color:rgba(205,214,244,0.07);}
QPushButton#go{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #89b4fa,stop:1 #cba6f7);border:none;color:#11111b;font-weight:700;padding:11px 30px;border-radius:15px;font-size:10.5pt;}
QPushButton#go:hover{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #a6c4fb,stop:1 #d9bdf9);}
QPushButton#go:disabled{background:#313244;color:#6c7086;}
QPushButton#link{border:none;background:transparent;color:#89b4fa;padding:4px 6px;}
QPushButton#link:hover{color:#b4befe;background:transparent;}
QProgressBar{background:rgba(205,214,244,0.08);border:none;border-radius:2px;max-height:4px;min-height:4px;}
QProgressBar::chunk{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #89b4fa,stop:1 #cba6f7);border-radius:2px;}
"""


def fade_in(widget, ms=200, delay=0):
    """Aparece poco a poco (si el widget se esconde o se borra antes, no pasa nada)."""
    def go():
        try:
            if not widget.isVisible():
                return
            eff = QGraphicsOpacityEffect(widget)
            eff.setOpacity(0.0)
            widget.setGraphicsEffect(eff)
            anim = QPropertyAnimation(eff, b"opacity", widget)
            anim.setDuration(ms)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.finished.connect(lambda: widget.setGraphicsEffect(None))
            widget._fade = anim
            anim.start()
        except RuntimeError:
            pass
    if delay:
        QTimer.singleShot(delay, go)
    else:
        go()


class Badge(QWidget):
    """La insignia de color del formato (o el candado si el archivo tiene contraseña)."""

    def __init__(self, fmt, locked=False):
        super().__init__()
        self.fmt, self.locked = fmt, locked
        self.setFixedSize(46, 36)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        draw_badge(p, QRectF(self.rect()).adjusted(1, 1, -1, -1), convert.UNLOCK if self.locked else self.fmt, 255, size_pt=8)
        p.end()


class FileRow(QFrame):
    removed = Signal(str)

    def __init__(self, path, locked, parent=None):
        super().__init__(parent)
        self.setObjectName("row")
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 8, 6, 8)
        h.setSpacing(12)
        h.addWidget(Badge(Path(path).suffix.lstrip(".").lower(), locked))
        col = QVBoxLayout()
        col.setSpacing(0)
        name = QLabel(Path(path).name)
        name.setToolTip(str(path))
        name.setTextInteractionFlags(Qt.NoTextInteraction)
        try:
            size = Path(path).stat().st_size
            from nova.ui.dropzone import human_size
            sub = f"{convert.KIND_NAMES.get(convert.kind_of(path), '')} · {human_size(size)}" + (" · tiene contraseña" if locked else "")
        except OSError:
            sub = ""
        dim = QLabel(sub)
        dim.setObjectName("dim")
        col.addWidget(name)
        col.addWidget(dim)
        h.addLayout(col, 1)
        x = QToolButton()
        x.setText("✕")
        x.setCursor(Qt.PointingHandCursor)
        x.setToolTip("Quitar de la lista")
        x.clicked.connect(lambda: self.removed.emit(path))
        h.addWidget(x)
        self.name_label = name

    def resizeEvent(self, e):
        super().resizeEvent(e)
        from PySide6.QtGui import QFontMetrics
        w = max(80, self.width() - 46 - 24 - 60)
        self.name_label.setText(QFontMetrics(self.name_label.font()).elidedText(Path(self.name_label.toolTip()).name, Qt.ElideMiddle, w))


def _card(title=None):
    """Tarjeta de cristal con un título pequeño en mayúsculas."""
    card = QFrame()
    card.setObjectName("card")
    v = QVBoxLayout(card)
    v.setContentsMargins(16, 13, 16, 15)
    v.setSpacing(10)
    label = None
    if title:
        label = QLabel(title)
        label.setObjectName("section")
        v.addWidget(label)
    return card, v, label


class ConvertDialog(QDialog):
    finished_all = Signal(list)   # [(nombre, ok, texto, ruta, [origenes])] desde el hilo de trabajo
    converted = Signal(list)      # rutas creadas, cuando todo salió bien (la ventana se cierra y Nova avisa)

    def __init__(self, parent=None, paths=(), to=None):
        super().__init__(parent)
        self.setWindowTitle("Nova · Convertir archivos")
        self.setStyleSheet(STYLE)
        self.setAcceptDrops(True)
        self.resize(600, 780)
        self.setMinimumWidth(520)  # el alto mínimo lo marca el contenido: si no, las baldosas se pisarían
        self.paths, self.protected, self.last_dir, self.busy, self._name_dirty = [], {}, None, False, False
        self._shown_formats = []
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 22, 24, 20)
        v.setSpacing(13)

        head = QHBoxLayout()
        head.setSpacing(14)
        head.addWidget(IconTile("convert", 48, "blue"), 0, Qt.AlignVCenter)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        title = QLabel("Convertir archivos")
        title.setObjectName("title")
        sub = QLabel("Word, Excel, PowerPoint, PDF e imágenes")
        sub.setObjectName("subtitle")
        titles.addWidget(title)
        titles.addWidget(sub)
        head.addLayout(titles, 1)
        pill = QLabel("🔒 100 % en tu equipo")
        pill.setObjectName("pill")
        pill.setToolTip("Ningún archivo ni contraseña se sube a internet.")
        head.addWidget(pill, 0, Qt.AlignTop)
        v.addLayout(head)

        # ── archivos: zona para soltar (vacía) o la lista
        files_card, fv, _ = _card("ARCHIVOS")
        self.drop = QFrame()
        self.drop.setObjectName("drop")
        self.drop.setCursor(Qt.PointingHandCursor)
        self.drop.setMinimumHeight(130)
        dv = QVBoxLayout(self.drop)
        dv.setAlignment(Qt.AlignCenter)
        dv.setSpacing(4)
        icon = QLabel("📂")
        icon.setStyleSheet("font-size:28pt;")
        icon.setAlignment(Qt.AlignCenter)
        t1 = QLabel("Arrastra aquí tus archivos")
        t1.setAlignment(Qt.AlignCenter)
        t1.setStyleSheet("font-size:12pt;font-weight:600;")
        t2 = QLabel("o pulsa para elegirlos")
        t2.setObjectName("dim")
        t2.setAlignment(Qt.AlignCenter)
        for w in (icon, t1, t2):
            dv.addWidget(w)
        self.drop.mousePressEvent = lambda e: self.pick()
        fv.addWidget(self.drop, 1)
        self.listbox = QWidget()
        lv = QVBoxLayout(self.listbox)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(6)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.rows_host = QWidget()
        self.rows = QVBoxLayout(self.rows_host)
        self.rows.setContentsMargins(0, 0, 4, 0)
        self.rows.setSpacing(8)
        self.rows.addStretch()
        self.scroll.setWidget(self.rows_host)
        self.scroll.viewport().setAutoFillBackground(False)
        self.rows_host.setAutoFillBackground(False)
        lv.addWidget(self.scroll, 1)
        self.b_add = QPushButton("＋ Añadir más archivos")
        self.b_add.setObjectName("link")
        self.b_add.setCursor(Qt.PointingHandCursor)
        self.b_add.clicked.connect(self.pick)
        lv.addWidget(self.b_add, 0, Qt.AlignLeft)
        fv.addWidget(self.listbox, 1)
        v.addWidget(files_card, 1)

        # ── formato: las mismas baldosas que al arrastrar
        self.card_to, tv, self.to_label = _card("CONVERTIR A")
        self.to = TilePicker(columns=4)
        self.to.currentIndexChanged.connect(self._sync)
        tv.addWidget(self.to)
        self.merge = QCheckBox("Unir todas las imágenes en un solo PDF")
        self.merge.setChecked(True)
        self.merge.toggled.connect(self._sync_name)
        tv.addWidget(self.merge)
        v.addWidget(self.card_to)

        # ── opciones: nombre y contraseña (solo si hacen falta)
        self.card_opts, ov, _ = _card()
        self.name_label = QLabel("NOMBRE DEL ARCHIVO NUEVO (sin la extensión)")
        self.name_label.setObjectName("section")
        self.name = QLineEdit()
        self.name.textEdited.connect(lambda _t: setattr(self, "_name_dirty", True))
        self.name.returnPressed.connect(self.start)
        ov.addWidget(self.name_label)
        ov.addWidget(self.name)
        self.pw_label = QLabel("CONTRASEÑA DEL ARCHIVO (solo para abrirlo; no se guarda)")
        self.pw_label.setObjectName("section")
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.Password)
        self.pw.setPlaceholderText("Escríbela aquí, no por voz ni por el chat")
        self.pw.returnPressed.connect(self.start)
        ov.addWidget(self.pw_label)
        ov.addWidget(self.pw)
        self.outopts = OutputOptions()  # carpeta donde guardar (por defecto, la del original) y «mandar también al celular»
        ov.addWidget(self.outopts)
        v.addWidget(self.card_opts)

        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.hide()
        v.addWidget(self.bar)
        self.out = QLabel("")
        self.out.setWordWrap(True)
        self.out.setTextFormat(Qt.RichText)
        self.out.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.out)

        bottom = QHBoxLayout()
        self.b_open = QPushButton("Abrir carpeta")
        self.b_open.clicked.connect(self.open_folder)
        self.b_go = QPushButton("Convertir")
        self.b_go.setObjectName("go")
        self.b_go.setCursor(Qt.PointingHandCursor)
        self.b_go.setDefault(True)
        self.b_go.clicked.connect(self.start)
        bottom.addWidget(self.b_open)
        bottom.addStretch()
        bottom.addWidget(self.b_go)
        v.addLayout(bottom)
        self.finished_all.connect(self._finished)
        self.add_paths(paths)
        self._refresh()
        if to and self.to.findData(to) >= 0:
            self.to.setCurrentIndex(self.to.findData(to))

    def paintEvent(self, _):
        """Fondo oscuro con dos resplandores suaves (azul arriba a la izquierda, lila abajo a la derecha), como la ventana de Nova."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0, QColor("#1f1f31"))
        g.setColorAt(1, QColor("#161622"))
        p.fillRect(self.rect(), QBrush(g))
        for center, color in ((QPointF(self.width() * 0.1, 0), "#89b4fa"), (QPointF(self.width() * 0.95, self.height()), "#cba6f7")):
            r = QRadialGradient(center, max(self.width(), self.height()) * 0.7)
            c0 = QColor(color)
            c0.setAlpha(46)
            c1 = QColor(color)
            c1.setAlpha(0)
            r.setColorAt(0, c0)
            r.setColorAt(1, c1)
            p.fillRect(self.rect(), QBrush(r))
        p.end()

    # ───────── lista de archivos ─────────
    def pick(self):
        start = str(Path(self.paths[-1]).parent) if self.paths else str(Path.home())
        files, _ = QFileDialog.getOpenFileNames(self, "Elige los archivos a convertir", start, FILTER)
        self.add_paths(files)

    def add_paths(self, paths):
        skipped = []
        for p in paths:
            p = str(Path(p))
            if p in self.paths:
                continue
            if not convert.kind_of(p) or not Path(p).is_file():
                skipped.append(Path(p).name)
                continue
            self.paths.append(p)
            self.protected[p] = convert.is_protected(p)
        self._name_dirty = False
        self._refresh()
        if skipped:
            self.out.setText(f"<span style='color:#f9e2af'>No sé convertir: {', '.join(skipped[:4])}</span>")

    def remove_path(self, path):
        if self.busy:
            return
        self.paths = [p for p in self.paths if p != path]
        self._name_dirty = False
        self._refresh()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.add_paths([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])

    # ───────── qué se puede hacer con lo elegido ─────────
    def _refresh(self):
        # filas
        while self.rows.count() > 1:
            item = self.rows.takeAt(0)
            w = item.widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for p in self.paths:
            row = FileRow(p, bool(self.protected.get(p)))
            row.removed.connect(self.remove_path)
            self.rows.insertWidget(self.rows.count() - 1, row)
        had = self.listbox.isVisible()
        self.drop.setVisible(not self.paths)
        self.listbox.setVisible(bool(self.paths))
        # formatos
        keep = self.to.currentData()
        targets = convert.common_targets(self.paths)
        self.to.blockSignals(True)
        self.to.clear()
        for t in targets:
            self.to.addItem(NAMES.get(t, t.upper()), t)
        self.to.blockSignals(False)
        i = self.to.findData(keep)
        self.to.setCurrentIndex(i if i >= 0 else 0)
        if targets != self._shown_formats and self.to.isVisible():
            self.to.pop_in()
        self._shown_formats = targets
        self._sync()

    def _sync(self, *_):
        has = bool(self.paths)
        to = self.to.currentData()
        no_common = has and not self.to.count()
        imgs = has and all(convert.kind_of(p) == "imagen" for p in self.paths)
        need_pw = any(self.protected.get(p) for p in self.paths)
        was = {w: w.isVisible() for w in (self.to, self.merge, self.name, self.pw)}
        self.to_label.setVisible(has)
        self.to.setVisible(has and not no_common)
        self.merge.setVisible(imgs and to == "pdf" and len(self.paths) > 1)
        self.pw_label.setVisible(need_pw)
        self.pw.setVisible(need_pw)
        if no_common:
            self.out.setText("<span style='color:#f9e2af'>Estos archivos no tienen ningún formato en común: conviértelos por separado.</span>")
            self._no_common_msg = True
        elif getattr(self, "_no_common_msg", False):
            self._no_common_msg = False
            self.out.setText("")
        self._sync_name()
        self.b_go.setEnabled(has and bool(self.to.count()) and not self.busy)
        self.b_go.setText("Convirtiendo…" if self.busy else ("Convertir" if len(self.paths) < 2 else f"Convertir {len(self.paths)} archivos"))
        self.card_to.setVisible(has)
        self.outopts.set_sources(self.paths)
        self.card_opts.setVisible(has)
        self.b_open.setVisible(self.last_dir is not None)
        for w, was_vis in was.items():
            if w.isVisible() and not was_vis and not self.busy:
                fade_in(w, 200)

    def _sync_name(self, *_):
        """El nombre solo se puede cambiar si el resultado es un único archivo; si no, cada uno conserva el suyo."""
        merging = self.merge.isVisible() and self.merge.isChecked()
        single = (len(self.paths) == 1 or merging) and bool(self.to.count())
        was = self.name.isVisible()
        self.name_label.setVisible(single)
        self.name.setVisible(single)
        if single and not self._name_dirty:
            to = self.to.currentData()
            self.name.setText(Path(self.paths[0]).stem + " y otras" if merging else convert.default_name(self.paths[0], to))
        if single and not was and self.isVisible():
            fade_in(self.name, 200)

    # ───────── convertir (en otro hilo, para no congelar la ventana) ─────────
    def start(self):
        if self.busy or not self.paths or not self.to.count():
            return
        password = self.pw.text()
        if any(self.protected.get(p) for p in self.paths) and not password:
            self.out.setText("<span style='color:#f9e2af'>Escribe la contraseña para poder abrir el archivo.</span>")
            self.pw.setFocus()
            return
        to, merge = self.to.currentData(), self.merge.isVisible() and self.merge.isChecked()
        paths = list(self.paths)
        name = self.name.text().strip() if self.name.isVisible() else None
        out_dir, send = self.outopts.out_dir(), self.outopts.send_phone()
        self.pw.clear()  # la contraseña vive solo en esta variable hasta que termine el trabajo
        self.busy = True
        self.out.setText("")
        self.bar.show()
        self._sync()
        threading.Thread(target=self._work, args=(paths, to, password, merge, name, out_dir, send), daemon=True).start()

    def _work(self, paths, to, password, merge, name=None, out_dir=None, send=False):
        results = []
        self._sent = None
        try:
            if merge:
                try:
                    dest = convert.images_to_pdf(paths, out_dir=out_dir, name=name)
                    results.append((f"{len(paths)} imágenes", True, f"→ {dest.name}", str(dest), paths))
                except convert.ConvertError as e:
                    results.append((f"{len(paths)} imágenes", False, str(e), "", paths))
            else:
                for p in paths:
                    fname = Path(p).name
                    try:
                        dest = convert.convert(p, to, password=password if self.protected.get(p) else None, out_dir=out_dir, name=name if len(paths) == 1 else None)
                        results.append((fname, True, f"→ {dest.name}", str(dest), [p]))
                    except convert.ConvertError as e:
                        results.append((fname, False, str(e), "", [p]))
                    except Exception as e:  # nunca dejar la ventana colgada
                        results.append((fname, False, f"error inesperado ({type(e).__name__})", "", [p]))
            if send and any(r[1] for r in results):
                from nova.companion import cli
                self._sent = cli.send_outputs([r[3] for r in results if r[1]])
        finally:
            password = None
            self.finished_all.emit(results)

    def _finished(self, results):
        self.busy = False
        self.bar.hide()
        ok = [r for r in results if r[1]]
        bad = [r for r in results if not r[1]]
        if ok:
            self.last_dir = str(Path(ok[-1][3]).parent)
            done = {str(s) for r in ok for s in r[4]}  # lo ya convertido sale de la lista; lo que falló se queda para reintentarlo
            self.paths = [p for p in self.paths if p not in done]
            self._name_dirty = False
        self._refresh()
        if bad:
            lines = [f"<span style='color:#f38ba8'>✘</span> {name} — {text}" for name, _, text, _, _ in bad]
            lines += [f"<span style='color:#a6e3a1'>✔</span> {name} {text}" for name, _, text, _, _ in ok]
            self.out.setText("<br>".join(lines))
            if any("contraseña" in r[2].lower() for r in bad):
                self.pw.setFocus()
            return
        # todo bien: se avisa y la ventana se cierra sola
        dests = [r[3] for r in ok]
        sent, self._sent = getattr(self, "_sent", None), None
        extra = ""
        if sent and sent[0] and not sent[1]:
            extra = " · 📱 enviado al celular"
        elif sent:
            extra = f" · <span style='color:#f38ba8'>✘ no pude mandarlo al celular: {html_escape(sent[1][0]) if sent[1] else 'nada que enviar'}</span>"
        self.out.setText("<span style='color:#a6e3a1;font-size:11pt'>✔ Listo</span> " + (Path(dests[0]).name if len(dests) == 1 else f"{len(dests)} archivos") + extra)
        self.converted.emit(dests)
        if not (sent and sent[1]):  # si el envío al celular falló, la ventana se queda para que se vea el motivo
            QTimer.singleShot(AUTO_CLOSE_MS, self._auto_close)

    def _auto_close(self):
        if self.busy or self.paths:  # si mientras tanto se añadió algo, no se cierra
            return
        self.close()

    def reset(self):
        self.pw.clear()
        self.outopts.reset()
        self.out.setText("")
        self.last_dir = None
        self._name_dirty = False
        self.name.clear()
        self._sync()

    def open_folder(self):
        if self.last_dir:
            subprocess.Popen(["xdg-open", self.last_dir], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def closeEvent(self, e):
        self.pw.clear()
        if not self.busy and not self.paths:
            self.reset()
        super().closeEvent(e)
