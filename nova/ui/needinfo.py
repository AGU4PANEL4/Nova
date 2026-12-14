"""Tarjeta «¿Cuándo?»: cuando Nova te pide por voz un dato que falta (la hora de un recordatorio), aparece también aquí para completarlo
tocando, sin tener que repetirlo hablando. Si lo contestas por voz, la tarjeta se quita sola."""
from datetime import datetime, timedelta

from PySide6.QtCore import QTime, QTimer, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QHBoxLayout, QLabel, QTimeEdit, QVBoxLayout

from nova.features import reminders
from nova.ui.ui_kit import ChipButton, GlassCard, IconButton

TIMES = ("08:00", "12:00", "15:00", "18:00", "20:00")
TIME_CSS = ("QTimeEdit{background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.16);border-radius:10px;padding:4px 10px;"
            "color:#cdd6f4;font-size:11pt;font-weight:600;}QTimeEdit::up-button,QTimeEdit::down-button{width:0;}")
LIFETIME_MS = 3 * 60 * 1000


def sized(chip, min_w=60):
    """Un ChipButton no sabe qué ancho necesita: se le da el de su texto (con aire a los lados)."""
    chip.setFixedWidth(max(min_w, QFontMetrics(chip.font()).horizontalAdvance(chip.label) + 30))
    return chip


class NeedInfoCard(GlassCard):
    created = Signal(str)  # la frase con la que se creó el recordatorio (la ventana la pasa al motor)
    closed = Signal()

    def __init__(self, create):
        """`create(frase)` crea el recordatorio y devuelve {"text", "when", "repeat"} o lanza ValueError con lo que hay que corregir."""
        super().__init__(16, tint="peach")
        self._create, self.info, self.day = create, {}, "hoy"
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 10, 10, 10)
        v.setSpacing(7)
        top = QHBoxLayout()
        self.title = QLabel("")
        self.title.setWordWrap(True)
        self.title.setStyleSheet("color:#fab387;font-size:10.5pt;font-weight:700;background:transparent;")
        x = IconButton("close", 26, tip="Cerrar (también puedes contestarle por voz)")
        x.clicked.connect(self.dismiss)
        top.addWidget(self.title, 1)
        top.addWidget(x)
        v.addLayout(top)
        self.days_row = QHBoxLayout()
        self.days_row.setSpacing(6)
        self.day_chips = {}
        for label, key in (("Hoy", "hoy"), ("Mañana", "mañana"), ("Pasado mañana", "pasado mañana")):
            c = sized(ChipButton(label, "blue"))
            c.clicked.connect(lambda _=False, k=key: self._pick_day(k))
            self.day_chips[key] = c
            self.days_row.addWidget(c)
        self.days_row.addStretch()
        v.addLayout(self.days_row)
        times = QHBoxLayout()
        times.setSpacing(6)
        for t in TIMES:
            c = sized(ChipButton(t, "mauve"), 58)
            c.clicked.connect(lambda _=False, tt=t: self.edit.setTime(QTime.fromString(tt, "HH:mm")))
            times.addWidget(c)
        times.addStretch()
        v.addLayout(times)
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.edit = QTimeEdit()
        self.edit.setDisplayFormat("HH:mm")
        self.edit.setStyleSheet(TIME_CSS)
        self.edit.setFixedWidth(92)
        ok = sized(ChipButton("Crear recordatorio", "green"))
        ok.clicked.connect(self.submit)
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        self.msg.setStyleSheet("color:#f38ba8;font-size:9pt;background:transparent;")
        bottom.addWidget(self.edit)
        bottom.addWidget(ok)
        bottom.addWidget(self.msg, 1)
        v.addLayout(bottom)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.dismiss)
        self.hide()

    def show_for(self, info):
        """Muestra la tarjeta para lo que falta: info = {text, date, repeat, days}."""
        self.info = dict(info)
        text = (info.get("text") or "").strip()
        self.title.setText("⏰ ¿A qué hora?" + (f"  «{text[:60]}»" if text else ""))
        ask_day = (info.get("repeat") or "once") == "once" and not info.get("date")
        for c in self.day_chips.values():
            c.setVisible(ask_day)
        now = datetime.now()
        self._pick_day("hoy" if now.hour < 20 else "mañana")
        nxt = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        self.edit.setTime(QTime(nxt.hour, 0))
        self.msg.setText("")
        self.timer.start(LIFETIME_MS)
        self.show()

    def _pick_day(self, key):
        self.day = key
        for k, c in self.day_chips.items():
            c.accent = "green" if k == key else "blue"
            c.update()

    def submit(self):
        hhmm = self.edit.time().toString("HH:mm")
        phrase = reminders.phrase_for(self.info, self.day, hhmm)
        try:
            made = self._create(phrase)
        except ValueError as e:
            self.msg.setText(str(e).capitalize() + ".")
            return
        except Exception as e:  # noqa: BLE001
            self.msg.setText(f"No pude crearlo ({type(e).__name__}).")
            return
        self.timer.stop()
        self.hide()
        self.created.emit(made["text"])

    def dismiss(self):
        self.timer.stop()
        self.hide()
        self.closed.emit()
