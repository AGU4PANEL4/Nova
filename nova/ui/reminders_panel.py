"""Pestaña «Recordatorios»: lo que Nova te va a recordar, cada cosa con la fecha y la hora a la que se activa (no una cuenta atrás: para eso están los
Temporizadores). Se añaden escribiendo una frase («mañana 9:30 llamar al banco», «todos los lunes 8:00 gimnasio»); al escribir se ve cuándo sonará.
"""
import time
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from nova.core import config
from nova.features import reminders, when
from nova.notify import phone, phonesched
from nova.ui.needinfo import sized
from nova.ui.panels import DIM, _label, _scroll
from nova.ui.ui_kit import ChipButton, EmptyState, GlassCard, GlassInput, IconButton, PageHeader

WEEKDAYS = {d.capitalize() for d in when.DAYS}
QUICK = (("Hoy 20:00", "hoy 20:00 "), ("Mañana 9:00", "mañana 9:00 "), ("En 1 hora", "en 1 hora "), ("Lunes 9:00", "el lunes 9:00 "))


class RemindersPanel(QWidget):
    ring, count, toast, happy = Signal(str), Signal(int), Signal(str), Signal()

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(9)
        v.addWidget(PageHeader("bell", "Recordatorios", "Avisos a una fecha y hora; al celular llegan aunque el PC esté apagado", "peach"))
        self.input = GlassInput("ej: mañana 9:30 llamar al banco")
        self.input.submitted.connect(self.add)
        self.input.line.textChanged.connect(self._preview)
        v.addWidget(self.input)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        for label, prefix in QUICK:
            c = ChipButton(label)
            c.clicked.connect(lambda _=False, p=prefix: self._prefill(p))
            chips.addWidget(c)
        v.addLayout(chips)
        self.preview = _label("", DIM, True)
        v.addWidget(self.preview)
        self.area, self.box = _scroll()
        v.addWidget(self.area, 1)
        v.addWidget(_label("También por voz: «recuérdame mañana a las 9 llamar al banco», «pospón el de las 5 diez minutos» o «cámbialo a las 6».", DIM, True))
        self.phone_lbl = _label("", DIM, True)
        v.addWidget(self.phone_lbl)
        self.rows, self._sig, self.known = [], None, {}
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)

    # ───────── mostrar ─────────
    def showEvent(self, e):
        super().showEvent(e)
        self._phone_status()
        self.refresh()
        self.timer.start(3000)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.timer.stop()

    def refresh(self, force=False):
        now = datetime.now()
        items = reminders.pending(now)
        # un recordatorio que desaparece justo cuando le tocaba ha sonado: se avisa en la ventana (el sonido lo pone el sistema)
        current = {i["id"]: i for i in items if i["src"] == "timer"}
        for rid, it in list(self.known.items()):
            if rid not in current:
                del self.known[rid]
                if it["when"] <= time.time() + 1.5:
                    self.ring.emit(it["text"])
        self.known.update(current)
        self.count.emit(len(items))
        sig = (now.date().isoformat(), tuple((i["id"], i["when"], i["text"]) for i in items))
        if sig == self._sig and not force:
            return
        self._sig = sig
        for w in self.rows:
            self.box.removeWidget(w)
            w.hide()
            w.setParent(None)
            w.deleteLater()
        self.rows = []
        widgets = []
        if not items:
            widgets.append(EmptyState("bell", "Sin recordatorios", "Escribe uno arriba, por ejemplo «mañana 9:30 llamar al banco»,\no dile a Nova «recuérdame…».", "peach"))
        last = None
        for it in items:
            label, hhmm, full = when.when_parts(it["when"], now)
            if label != last:
                last = label
                named = label in ("Hoy", "Mañana") or label.split()[0] in WEEKDAYS
                widgets.append(_label(f"{label} · {full}" if named else label, "color:#a6adc8;font-size:9pt;font-weight:600;padding-top:4px;"))
            widgets.append(self._card(it, hhmm))
        for i, w in enumerate(widgets):
            self.box.insertWidget(i, w)
            self.rows.append(w)

    def _phone_status(self):
        """Dice si los recordatorios llegan también al celular (y cómo conseguirlo si no)."""
        if phone.configured() and config.PHONE_REMINDERS:
            self.phone_lbl.setStyleSheet("color:#a6e3a1;font-size:9pt;")
            why = phonesched.why_not("reminder")
            self.phone_lbl.setText("📱 También te llegan al celular (ntfy), aunque el PC esté apagado: se programan en el servidor hasta 3 días antes."
                                   if not why else f"📱 También te llegan al celular (ntfy) cuando suenan en el PC. Con el PC apagado no: {why}.")
        elif phone.configured():
            self.phone_lbl.setStyleSheet(DIM)
            self.phone_lbl.setText("📱 Tu celular está conectado, pero los recordatorios no se mandan: actívalo en Ajustes → Avisos al celular.")
        else:
            self.phone_lbl.setStyleSheet(DIM)
            self.phone_lbl.setText("📱 Para recibirlos también en el celular, conéctalo en Ajustes → Avisos al celular.")

    def _card(self, it, hhmm):
        card = GlassCard(16, tint="peach")
        h = QHBoxLayout(card)
        h.setContentsMargins(14, 9, 8, 9)
        h.setSpacing(14)
        t = QLabel(hhmm)
        t.setStyleSheet("color:#fab387;font-size:17pt;font-weight:700;background:transparent;")
        t.setMinimumWidth(66)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(_label(it["text"], "color:#cdd6f4;font-size:10.5pt;font-weight:600;", True))
        if it["repeat"]:
            col.addWidget(_label("↻ " + it["repeat"], DIM, True))
        x = IconButton("close", 28, tip="Cancelar este recordatorio")
        x.clicked.connect(lambda _=False, item=it: self._cancel(item))
        z = sized(ChipButton(f"+{config.SNOOZE_MINUTES} min", "peach"), 70)
        z.setToolTip(f"Posponer {config.SNOOZE_MINUTES} minutos")
        z.clicked.connect(lambda _=False, item=it: self._snooze(item))
        h.addWidget(t, 0, Qt.AlignVCenter)
        h.addLayout(col, 1)
        h.addWidget(z, 0, Qt.AlignVCenter)
        h.addWidget(x, 0, Qt.AlignVCenter)
        return card

    # ───────── añadir y quitar ─────────
    def _prefill(self, prefix):
        line = self.input.line
        line.setText(prefix)
        line.setFocus()
        line.setCursorPosition(len(prefix))

    def _preview(self, text):
        text = text.strip()
        if not text:
            self.preview.setText("")
            return
        try:
            p = when.parse_when(text)
        except ValueError as e:
            self.preview.setStyleSheet(DIM)
            self.preview.setText(str(e).capitalize() + ".")
            return
        self.preview.setStyleSheet("color:#a6e3a1;font-size:9pt;")
        if p["repeat"] == "once":
            self.preview.setText(f"⏰ Sonará {when.when_text(p['when'].timestamp())}: {p['message']}")
        else:
            self.preview.setText(f"↻ Se repetirá, empezando {when.when_text(p['when'].timestamp())}: {p['message']}")

    def add(self, text):
        try:
            made = reminders.add_from_text(text)
        except ValueError as e:
            self.preview.setStyleSheet("color:#f38ba8;font-size:9pt;")
            self.preview.setText(str(e).capitalize() + ".")
            self.input.line.setText(text)
            return
        except Exception as e:  # noqa: BLE001 - se le dice al usuario
            self.toast.emit(f"No pude crear el recordatorio ({type(e).__name__})")
            return
        self.preview.setText("")
        self.toast.emit(f"⏰ {when.when_text(made['when'])}: {made['text']}")
        self.happy.emit()
        self.refresh(force=True)

    def _snooze(self, item):
        try:
            ts = reminders.shift(item, config.SNOOZE_MINUTES)
        except Exception as e:  # noqa: BLE001 - se le dice al usuario
            self.toast.emit(f"No pude posponerlo ({type(e).__name__})")
            return
        self.known.pop(item["id"], None)
        self.toast.emit(f"⏰ Pospuesto {when.when_text(ts)}: {item['text'][:60]}")
        self.refresh(force=True)

    def _cancel(self, item):
        reminders.cancel(item)
        self.known.pop(item["id"], None)
        self.refresh(force=True)
