"""Dónde se guarda lo convertido y si, además, se manda al celular. Lo comparten la ventana «Guardar como…» (al soltar un archivo sobre un formato)
y la ventana de Convertir. Por defecto el resultado queda junto al original; solo si eliges otra carpeta se guarda allí."""
from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from nova.ui import uiprefs


def pretty(path):
    """/home/ana/Documentos → ~/Documentos"""
    p = Path(path)
    try:
        return "~/" + str(p.relative_to(Path.home())) if p != Path.home() else "~"
    except ValueError:
        return str(p)


class OutputOptions(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._dir, self._sources = None, []
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        self.folder_label = QLabel("CARPETA DONDE SE GUARDA")
        self.folder_label.setObjectName("section")
        v.addWidget(self.folder_label)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.folder = QLineEdit()
        self.folder.setReadOnly(True)
        self.change_btn = QPushButton("Cambiar…")
        self.change_btn.clicked.connect(self.pick)
        self.reset_btn = QPushButton("Junto al original")
        self.reset_btn.setObjectName("link")
        self.reset_btn.clicked.connect(self.reset)
        row.addWidget(self.folder, 1)
        row.addWidget(self.change_btn)
        v.addLayout(row)
        v.addWidget(self.reset_btn, 0)
        self.phone = QCheckBox("Mandar también al celular cuando termine")
        self.phone.setChecked(bool(uiprefs.get("convert_send_phone", False)))
        self.phone.toggled.connect(lambda on: uiprefs.set(convert_send_phone=bool(on)))
        v.addWidget(self.phone)
        self._refresh()

    # ---- lo que se ve
    def set_sources(self, paths):
        """Los archivos de origen: de ellos sale la carpeta por defecto (la del original, o «junto a cada original» si están en sitios distintos)."""
        self._sources = [str(p) for p in paths]
        self._refresh()

    def _default_text(self):
        parents = {str(Path(p).parent) for p in self._sources}
        if len(parents) == 1:
            return pretty(next(iter(parents)))
        return "Junto a cada archivo original" if parents else ""

    def _refresh(self):
        self.folder.setText(pretty(self._dir) if self._dir else self._default_text())
        self.folder.setToolTip(str(self._dir) if self._dir else "")
        self.reset_btn.setVisible(self._dir is not None)

    # ---- lo que se elige
    def pick(self):
        start = str(self._dir or (Path(self._sources[0]).parent if self._sources else Path.home()))
        chosen = QFileDialog.getExistingDirectory(self, "Carpeta donde guardar", start)
        if chosen:
            self._dir = Path(chosen)
            self._refresh()

    def reset(self):
        self._dir = None
        self._refresh()

    def out_dir(self):
        """La carpeta elegida, o None = junto al original (que es lo que hace la conversión si no se le dice otra)."""
        return self._dir

    def send_phone(self):
        return self.phone.isChecked()
