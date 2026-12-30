"""«Guardar como…»: sale al soltar un archivo sobre un formato (o sobre «Más opciones» no: eso abre la ventana completa). Pide el nombre y la carpeta
—por defecto, los del archivo original— y deja marcar «mandar también al celular». Solo pregunta; la conversión la hace quien la abrió."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from nova.system import convert
from nova.ui.convert_dialog import STYLE, _card
from nova.ui.convert_style import NAME as NAMES
from nova.ui.output_options import OutputOptions
from nova.ui.ui_kit import IconTile


class SaveAsDialog(QDialog):
    def __init__(self, paths, fmt, merge=False, parent=None):
        super().__init__(parent)
        self.paths, self.fmt, self.merge = [str(p) for p in paths], fmt, merge
        self.setWindowTitle("Nova · Guardar como")
        self.setStyleSheet(STYLE)
        self.setModal(True)
        self.setMinimumWidth(460)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(IconTile("convert", 42, "blue"), 0, Qt.AlignVCenter)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        target = "un solo PDF" if merge else NAMES.get(fmt, str(fmt).upper())
        title = QLabel(f"Convertir a {target}")
        title.setObjectName("title")
        title.setStyleSheet("font-size:14pt;")
        what = Path(self.paths[0]).name if len(self.paths) == 1 else f"{len(self.paths)} archivos"
        sub = QLabel(what)
        sub.setObjectName("subtitle")
        sub.setToolTip("\n".join(Path(p).name for p in self.paths))
        titles.addWidget(title)
        titles.addWidget(sub)
        head.addLayout(titles, 1)
        v.addLayout(head)

        card, cv, _ = _card()
        self.single = len(self.paths) == 1 or merge
        self.name = QLineEdit()
        self.name_label = QLabel("NOMBRE DEL ARCHIVO NUEVO")
        self.name_label.setObjectName("section")
        self.ext = QLabel()
        self.ext.setObjectName("dim")
        if self.single:
            first = self.paths[0]
            self.name.setText(Path(first).stem + " y otras" if merge else convert.default_name(first, fmt))
            ext = "pdf" if merge else (convert.norm_format(fmt) if convert.norm_format(fmt) != convert.UNLOCK else Path(first).suffix.lstrip(".").lower())
            self.ext.setText(f".{ext}" if ext else "")
            row = QHBoxLayout()
            row.addWidget(self.name, 1)
            row.addWidget(self.ext)
            cv.addWidget(self.name_label)
            cv.addLayout(row)
            self.name.returnPressed.connect(self.accept)
        else:
            note = QLabel("Cada archivo conserva su nombre (con la extensión nueva).")
            note.setObjectName("dim")
            note.setWordWrap(True)
            cv.addWidget(note)
        self.options = OutputOptions()
        self.options.set_sources(self.paths)
        cv.addWidget(self.options)
        v.addWidget(card)

        bottom = QHBoxLayout()
        self.b_cancel = QPushButton("Cancelar")
        self.b_cancel.clicked.connect(self.reject)
        self.b_go = QPushButton("Convertir")
        self.b_go.setObjectName("go")
        self.b_go.setDefault(True)
        self.b_go.setCursor(Qt.PointingHandCursor)
        self.b_go.clicked.connect(self.accept)
        bottom.addWidget(self.b_cancel)
        bottom.addStretch()
        bottom.addWidget(self.b_go)
        v.addLayout(bottom)
        self.name.setFocus() if self.single else self.b_go.setFocus()
        if self.single:
            self.name.selectAll()

    def result_options(self):
        """Lo elegido: nombre (sin extensión; None = el de siempre), carpeta (None = junto al original) y si se manda al celular."""
        name = self.name.text().strip() if self.single else None
        return {"name": convert.clean_name(name, self.fmt) or None if name is not None else None,
                "out_dir": self.options.out_dir(), "send_phone": self.options.send_phone()}

    def paintEvent(self, _e):
        p = QPainter(self)
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0, QColor("#1f1f31"))
        g.setColorAt(1, QColor("#161622"))
        p.fillRect(self.rect(), QBrush(g))
        p.end()
