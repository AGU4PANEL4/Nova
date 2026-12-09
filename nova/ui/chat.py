"""Chat con globos de mensaje: tú a la derecha, el asistente a la izquierda con avatar, etiquetas de herramientas,
indicador de «escribiendo…» y un estado inicial con sugerencias."""
import math
import time

from PySide6.QtCore import QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from nova.core import config
from nova.ui.ui_kit import Tile

TOOL_LABEL = {
    "set_timer": ("⏱", "Temporizador"), "set_reminder_at": ("⏰", "Recordatorio"), "list_timers": ("⏱", "Temporizadores"),
    "cancel_timer": ("⏱", "Cancelando temporizador"), "web_research": ("🔍", "Buscando en la web"), "remember": ("🧠", "Guardando en memoria"),
    "forget": ("🧠", "Olvidando"), "list_memories": ("🧠", "Memoria"), "open_app": ("🚀", "Abriendo app"), "hypr_workspace": ("🖥", "Escritorio"),
    "window_action": ("🪟", "Ventana"), "list_windows": ("🪟", "Ventanas"), "focus_window": ("🪟", "Ventana"), "volume": ("🔊", "Volumen"),
    "brightness": ("☀", "Brillo"), "media": ("🎵", "Multimedia"), "screenshot": ("📷", "Captura"), "system_power": ("⏻", "Sistema"),
    "caelestia_cmd": ("🎨", "Escritorio"), "system_status": ("📊", "Estado del equipo"), "get_time": ("🕒", "Hora"), "routine": ("▶", "Rutina"), "look_at_screen": ("👁", "Mirando la pantalla"), "read_clipboard": ("📋", "Portapapeles"), "phone_send": ("📱", "Celular"), "routine_create": ("▶", "Creando rutina"), "routine_delete": ("▶", "Borrando rutina"), "notes": ("📝", "Notas"), "reminder": ("⏰", "Recordatorio"), "weather": ("⛅", "Clima"), "music": ("🎵", "Música"), "watch_create": ("👁", "Vigilando"),
    "watch_list": ("👁", "Vigilancias"), "watch_cancel": ("👁", "Dejando de vigilar"),
}
SUGGESTIONS = [("timer", "Pon un temporizador de 10 minutos", "blue"), ("search", "Busca las noticias de hoy", "teal"),
               ("volume", "Sube el volumen al 40", "mauve"), ("sparkle", "¿Qué recuerdas de mí?", "pink")]
CHIP = {
    "run": "color:#fab387;background:rgba(250,179,135,0.13);border:1px solid rgba(250,179,135,0.35);",
    "ok": "color:#a6e3a1;background:rgba(166,227,161,0.11);border:1px solid rgba(166,227,161,0.32);",
    "bad": "color:#f38ba8;background:rgba(243,139,168,0.12);border:1px solid rgba(243,139,168,0.35);",
}
DIM = "color:#6c7086;"


class Avatar(QWidget):
    def __init__(self, size=28):
        super().__init__()
        self.setFixedSize(size, size)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        g = QRadialGradient(QPointF(w * 0.35, h * 0.3), w * 0.95)
        g.setColorAt(0, QColor("#f5c2e7"))
        g.setColorAt(1, QColor("#b4a0e6"))
        p.setBrush(QBrush(g))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(1, 1, w - 2, h - 2))
        p.setBrush(QColor("#1e1e2e"))
        for x in (0.36, 0.64):
            p.drawEllipse(QPointF(w * x, h * 0.46), w * 0.065, w * 0.085)
        pen = QPen(QColor("#1e1e2e"), 1.5)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        path = QPainterPath(QPointF(w * 0.38, h * 0.66))
        path.quadTo(w * 0.5, h * 0.76, w * 0.62, h * 0.66)
        p.drawPath(path)
        p.end()


class Bubble(QLabel):
    PX, PY = 14, 9

    def __init__(self, role):
        super().__init__()
        self.role, self.text_, self.maxw = role, "", 300
        self.setWordWrap(True)
        self.setTextFormat(Qt.PlainText)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        f = self.font()
        f.setPointSize(11)
        self.setFont(f)
        user = role == "user"
        bg = ("qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 rgba(137,180,250,0.36),stop:1 rgba(203,166,247,0.28))" if user else
              "qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 rgba(205,214,244,0.13),stop:1 rgba(205,214,244,0.05))")
        border = "rgba(180,190,254,0.50)" if user else "rgba(205,214,244,0.16)"
        tail = "border-bottom-right-radius:5px;" if user else "border-bottom-left-radius:5px;"
        self.setStyleSheet(f"QLabel{{background:{bg};border:1px solid {border};border-radius:16px;{tail}"
                           f"color:#e6e9ef;padding:{self.PY}px {self.PX}px;}}")
        self.ensurePolished()

    def set_text(self, text, maxw=None):
        self.text_ = text
        self.maxw = maxw or self.maxw
        inner = max(40, self.maxw - 2 * self.PX - 4)
        r = QFontMetrics(self.font()).boundingRect(QRect(0, 0, inner, 100000), Qt.TextWordWrap, text or " ")
        self.setText(text)
        w = min(self.maxw, r.width() + 2 * self.PX + 8)
        self.setFixedWidth(w)
        # el alto se lo pedimos al propio QLabel (es quien dibuja): así nunca se corta una línea
        h = self.heightForWidth(w) if self.hasHeightForWidth() else 0
        self.setFixedHeight(max(h, r.height() + 2 * self.PY + 4))


class Row(QWidget):
    def __init__(self, role, maxw):
        super().__init__()
        user = role == "user"
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        self.bubble = Bubble(role)
        self.bubble.maxw = maxw
        stamp = QLabel(time.strftime("%H:%M"))
        stamp.setStyleSheet(DIM + "font-size:8pt;")
        col = QVBoxLayout()
        col.setSpacing(2)
        al = Qt.AlignRight if user else Qt.AlignLeft
        col.addWidget(self.bubble, 0, al)
        col.addWidget(stamp, 0, al)
        if user:
            h.addStretch()
            h.addLayout(col)
        else:
            h.addWidget(Avatar(), 0, Qt.AlignTop)
            h.addLayout(col)
            h.addStretch()


class Typing(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(60, 34)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setBrush(QColor(205, 214, 244, 24))
        p.setPen(QPen(QColor(205, 214, 244, 44), 1))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 16, 16)
        p.setPen(Qt.NoPen)
        t = time.time()
        for i in range(3):
            lift = max(0.0, math.sin(t * 6 - i * 0.9)) * 4
            p.setBrush(QColor("#a6adc8"))
            p.drawEllipse(QPointF(19 + i * 11, self.height() / 2 - lift), 3.2, 3.2)
        p.end()


class Empty(QWidget):
    chosen = Signal(str)

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 14, 6, 6)
        v.setSpacing(8)
        title = QLabel(f"¡Hola! Soy {config.NAME}")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("color:#cdd6f4;font-size:15pt;font-weight:600;")
        sub = QLabel("Háblame o escribe. Prueba con:")
        sub.setAlignment(Qt.AlignCenter)
        sub.setStyleSheet(DIM + "font-size:10pt;")
        v.addWidget(title)
        v.addWidget(sub)
        v.addSpacing(4)
        for icon, text, accent in SUGGESTIONS:
            t = Tile(icon, text, accent, horizontal=True)
            t.setMinimumHeight(46)
            t.clicked.connect(lambda _=False, tx=text: self.chosen.emit(tx))
            v.addWidget(t)


class ChatView(QScrollArea):
    suggestion = Signal(str)

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("QScrollArea{background:transparent;border:none;}QWidget#inner{background:transparent;}"
                           "QScrollBar:vertical{width:6px;background:transparent;}"
                           "QScrollBar::handle:vertical{background:#45475a;border-radius:3px;}"
                           "QScrollBar::add-line,QScrollBar::sub-line{height:0;}")
        inner = QWidget()
        inner.setObjectName("inner")
        self.box = QVBoxLayout(inner)
        self.box.setContentsMargins(2, 6, 6, 6)
        self.box.setSpacing(8)
        self.empty = Empty()
        self.empty.chosen.connect(self.suggestion)
        self.box.addWidget(self.empty)
        self.typing = QWidget()
        th = QHBoxLayout(self.typing)
        th.setContentsMargins(0, 0, 0, 0)
        th.setSpacing(8)
        th.addWidget(Avatar(), 0, Qt.AlignTop)
        th.addWidget(Typing())
        th.addStretch()
        self.typing.hide()
        self.box.addWidget(self.typing)
        self.box.addStretch()
        self.setWidget(inner)
        self.items, self.rows, self.chips = [], [], []
        self.cur, self.cur_text, self.awaiting = None, "", False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(120)
        self._n = 0

    # ---------- utilidades ----------
    def _maxw(self):
        return max(160, int(self.viewport().width() * 0.80))

    def _add(self, w):
        self.empty.hide()
        self.box.insertWidget(self.box.count() - 2, w)
        self.items.append(w)
        eff = QGraphicsOpacityEffect(w)
        w.setGraphicsEffect(eff)
        anim = QPropertyAnimation(eff, b"opacity", w)
        anim.setDuration(220)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.finished.connect(lambda w=w: w.setGraphicsEffect(None))
        anim.start()
        w._anim = anim
        self.follow(force=True)

    def follow(self, force=False):
        bar = self.verticalScrollBar()
        if force or bar.maximum() - bar.value() < 140:
            QTimer.singleShot(30, lambda: bar.setValue(bar.maximum()))

    def _tick(self):
        self._n += 1
        if self.typing.isVisible():
            self.typing.findChild(Typing).update()
        if self._n % 3 == 0:  # los chips en curso «respiran»
            for c in self.chips:
                if c.state == "run":
                    c.refresh(self._n // 3)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        mw = self._maxw()
        for r in self.rows:
            r.bubble.set_text(r.bubble.text_, mw)

    # ---------- mensajes ----------
    def add_user(self, text):
        r = Row("user", self._maxw())
        r.bubble.set_text(text, self._maxw())
        self.rows.append(r)
        self.cur, self.cur_text, self.awaiting = None, "", True
        self._add(r)

    def on_token(self, tok):
        if self.cur is None:
            self.set_typing(False)
            self.cur = Row("assistant", self._maxw())
            self.rows.append(self.cur)
            self._add(self.cur)
            self.cur_text = ""
        self.cur_text += tok
        self.cur.bubble.set_text(self.cur_text, self._maxw())
        self.follow()

    def end_assistant(self):
        self.cur, self.cur_text, self.awaiting = None, "", False
        self.set_typing(False)

    def add_tool(self, name):
        icon, label = TOOL_LABEL.get(name, ("⚙", name))
        chip = Chip(name, icon, label)
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(36, 0, 0, 0)
        h.addWidget(chip)
        h.addStretch()
        self.chips.append(chip)
        self.cur, self.cur_text = None, ""
        self._add(row)

    def tool_done(self, name, ok):
        for c in reversed(self.chips):
            if c.name == name and c.state == "run":
                c.set_state("ok" if ok else "bad")
                break

    def add_notice(self, text):
        lbl = QLabel(text)
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(DIM + "font-size:9pt;font-style:italic;")
        self._add(lbl)

    def set_typing(self, on):
        on = bool(on) and self.cur is None
        if on != self.typing.isVisible():
            self.typing.setVisible(on)
            if on:
                self.follow(force=True)

    def on_state(self, s):
        self.set_typing(s == "thinking" and self.awaiting)

    def reset(self):
        for w in self.items:
            w.deleteLater()
        self.items, self.rows, self.chips = [], [], []
        self.cur, self.cur_text, self.awaiting = None, "", False
        self.typing.hide()
        self.empty.show()


class Chip(QLabel):
    def __init__(self, name, icon, label):
        super().__init__()
        self.name, self.icon, self.label, self.state = name, icon, label, "run"
        self.refresh(0)

    def refresh(self, n):
        suffix = {"run": "·" * (n % 3 + 1), "ok": "  ✓", "bad": "  ✗"}[self.state]
        self.setText(f"{self.icon} {self.label} {suffix}")
        self.setStyleSheet(f"QLabel{{{CHIP[self.state]}border-radius:11px;padding:3px 11px;font-size:9pt;}}")

    def set_state(self, state):
        self.state = state
        self.refresh(0)
