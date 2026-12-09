"""Ventana (PySide6): fondo aurora + personaje animado + páginas Chat / Timers / Control / Vigía / Notas / Memoria (navegación abajo) + avisos."""
import html
import time

from PySide6.QtCore import Property, QEasingCurve, QObject, QPropertyAnimation, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen, QTextDocument, QTextOption
from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from nova.core import config
from nova.core import updater
from nova.system import hyprwin
from nova.ui import uiprefs
from nova.features import watches
from nova.ui.chat import ChatView
from nova.ui.orb import LABEL, PALETTE, Orb

# En el modo mini la ventana es pequeña y no se ve el chat: el estado dice qué hacer, no solo qué pasa.
LABEL_MINI = dict(LABEL, idle=f"Di «{config.WAKE_WORDS[0]}»", listening="Te escucho…", muted="Micrófono apagado")
from nova.ui.panels import ControlPanel, MemoryPanel, NotesPanel, TimersPanel, WatchPanel
from nova.ui.settings_ui import SettingsPage, Wizard, run_bg
from nova.ui.ui_kit import (Backdrop, ChipButton, FadeStack, GlassCard, GlassInput, GradientTitle, IconButton, InfoPill, StatusPill, TabBar, font, qc)

DIAS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


class QtUI(QObject):
    """Puente motor → ventana. Se puede llamar desde cualquier hilo: Qt encola las señales hacia la ventana."""
    sig_state, sig_level = Signal(str), Signal(float)
    sig_user, sig_token, sig_done = Signal(str), Signal(str), Signal()
    sig_tool, sig_tool_done, sig_notice = Signal(str, str), Signal(str, bool), Signal(str)
    sig_emotion, sig_toast, sig_clear = Signal(str), Signal(str), Signal()
    sig_confirm, sig_confirm_done = Signal(str), Signal()

    def state(self, s): self.sig_state.emit(s)
    def level(self, x): self.sig_level.emit(float(x))
    def user(self, text): self.sig_user.emit(text)
    def token(self, text): self.sig_token.emit(text)
    def reply_done(self): self.sig_done.emit()
    def tool(self, name, args): self.sig_tool.emit(name, args)
    def tool_done(self, name, ok): self.sig_tool_done.emit(name, bool(ok))
    def notice(self, text): self.sig_notice.emit(text)
    def emotion(self, name): self.sig_emotion.emit(name)
    def toast(self, text): self.sig_toast.emit(text)
    def clear_chat(self): self.sig_clear.emit()
    def confirm(self, question): self.sig_confirm.emit(question)
    def confirm_done(self): self.sig_confirm_done.emit()


class SubtitleBar(QWidget):
    """Subtítulos del modo mini: lo que dijiste y lo que responde Nova, que se desvanecen solos al terminar.
    Se pintan a mano con opacidad del pintor (nada de QGraphicsEffect, que con ventanas translúcidas rompe el dibujo en algunas GPU)."""

    def __init__(self):
        super().__init__()
        self._alpha = 0.0
        self.html = ""
        self.doc = QTextDocument()
        opt = QTextOption(Qt.AlignHCenter)
        opt.setWrapMode(QTextOption.WordWrap)
        self.doc.setDefaultTextOption(opt)
        self.anim = QPropertyAnimation(self, b"alpha", self)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.fade_out)
        self.user = self.reply = ""
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)

    def _get_alpha(self):
        return self._alpha

    def _set_alpha(self, v):
        self._alpha = float(v)
        self.update()

    alpha = Property(float, _get_alpha, _set_alpha)

    PAD_X, PAD_Y, MIN_H = 16, 10, 58  # relleno de la tarjeta de subtítulos y su alto mínimo (no depende del texto)

    def _fit(self):
        # El alto mínimo es FIJO: si creciera con el texto, una respuesta larga subiría el mínimo de la ventana por encima de 330 px y
        # Hyprland ya no podría encogerla (modo mini roto). Lo que no cabe se recorta por arriba: siempre se ve lo último que se dijo.
        self.doc.setTextWidth(max(60, self.width() - 2 * self.PAD_X - 4))
        self.setMinimumHeight(self.MIN_H)
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        if self.html:  # tarjeta de cristal ajustada al texto, centrada; todo se desvanece con la misma opacidad
            p.setOpacity(self._alpha)
            text_h = self.doc.size().height()
            h = min(text_h + 2 * self.PAD_Y, self.height() - 4)
            card = QRectF(2, (self.height() - h) / 2, self.width() - 4, h)
            hidden = max(0.0, text_h - (h - 2 * self.PAD_Y))  # lo que no cabe: se recorta por arriba y se ve el final
            g = QLinearGradient(card.topLeft(), card.bottomLeft())
            g.setColorAt(0, qc("text", 30))
            g.setColorAt(1, qc("text", 11))
            p.setBrush(QBrush(g))
            p.setPen(QPen(qc("blue", 80), 1))
            p.drawRoundedRect(card, 18, 18)
            p.save()
            p.translate(2 + self.PAD_X, card.top() + self.PAD_Y - hidden)
            self.doc.drawContents(p, QRectF(0, hidden, card.width() - 2 * self.PAD_X, h - 2 * self.PAD_Y))
            p.restore()
            if hidden > 0:  # un desvanecido arriba avisa de que hay más texto por encima
                fade = QRectF(card.left() + 8, card.top() + 3, card.width() - 16, 14)
                g2 = QLinearGradient(fade.topLeft(), fade.bottomLeft())
                g2.setColorAt(0, qc("base", 235))
                g2.setColorAt(1, qc("base", 0))
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(g2))
                p.drawRoundedRect(fade, 8, 8)
        if self._alpha < 0.98:  # sin subtítulos: una pista discreta de cómo hablarle
            p.resetTransform()
            p.setOpacity((1.0 - self._alpha) * 0.7)
            p.setPen(qc("sub"))
            p.setFont(font(9.5))
            p.drawText(QRectF(0, 0, self.width(), self.height()), Qt.AlignCenter, f"Toca a {config.NAME} o di «{config.WAKE_WORDS[0]}»")

    def _render(self):
        tail = self.reply if len(self.reply) <= 260 else "…" + self.reply[-260:].lstrip()
        parts = []
        if self.user:
            parts.append(f'<div style="color:#a6adc8;font-size:9pt;margin-bottom:3px;">{html.escape(self.user[-140:])}</div>')
        if tail:
            parts.append(f'<div style="color:#cdd6f4;font-size:11.5pt;font-weight:600;">{html.escape(tail)}</div>')
        self.html = "".join(parts)
        self.doc.setHtml(self.html)
        self._fit()

    def _fade(self, to, ms):
        self.anim.stop()
        self.anim.setDuration(ms)
        self.anim.setStartValue(self._alpha)
        self.anim.setEndValue(to)
        self.anim.start()

    def show_now(self):
        self.timer.stop()
        self._fade(1.0, 160)

    def fade_out(self):
        self._fade(0.0, 700)

    def on_user(self, text):
        self.user, self.reply = text, ""
        self._render()
        self.show_now()

    def on_token(self, text):
        self.reply += text
        self._render()
        self.show_now()

    def on_done(self):
        self.timer.start(7000)

    def on_notice(self, text):
        self.user, self.reply = "", text
        self._render()
        self.show_now()
        self.timer.start(7000)


class AssistantWindow(QWidget):
    TABS = (("chat", "Chat"), ("timer", "Timers"), ("sliders", "Control"), ("search", "Vigía"), ("folder", "Notas"),
        ("sparkle", "Memoria"))
    ORB_BIG, ORB_SMALL, ORB_MINI = 260, 150, 130
    MINI_SIZE = (380, 330)
    PAGE_SETTINGS, PAGE_WIZARD = 6, 7

    def __init__(self, ui, engine, setup=False, force_wizard=False):
        super().__init__()
        self.engine = engine
        self.setup, self.mini, self._page, self._wizard = setup, False, 0, None
        self._force_wizard = force_wizard  # `--setup`: abrir el asistente de configuración aunque ya haya claves
        self._full_size, self._mini_state, self._mini_busy, self._tab_before = None, None, False, 0
        self.setWindowTitle(config.NAME)
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.resize(440, 840)
        self.muted = False
        self._state = "loading"

        self.orb = Orb()
        self.backdrop = Backdrop(lambda: self.orb.color)
        self.backdrop.setParent(self)
        self.backdrop.lower()

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 14, 22, 16)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(10)
        self.title = GradientTitle(config.NAME)
        self.pill = StatusPill()
        self.btn_mute = IconButton("mic", 36, tip="Silenciar micrófono", ghost=True)
        self.btn_mini = IconButton("mini", 36, tip="Modo mini con subtítulos", ghost=True)
        self.btn_gear = IconButton("gear", 36, tip="Ajustes", ghost=True)
        btn_close = IconButton("close", 36, tip="Cerrar", ghost=True)
        head.addWidget(self.title)
        head.addWidget(self.pill, 0, Qt.AlignVCenter)
        head.addStretch()
        head.addWidget(self.btn_mini)
        head.addWidget(self.btn_gear)
        head.addWidget(self.btn_mute)
        head.addWidget(btn_close)
        root.addLayout(head)

        info = QHBoxLayout()  # reloj y cupo: una línea discreta bajo la cabecera, sin cápsulas flotando sobre el personaje
        info.setContentsMargins(4, 0, 0, 0)
        info.setSpacing(14)
        self.clock = InfoPill("clock", "blue", flat=True)
        self.quota = InfoPill("bolt", "green", flat=True)
        info.addWidget(self.clock)
        info.addWidget(self.quota)
        info.addStretch()
        root.addLayout(info)

        self.orb.setFixedHeight(self.ORB_BIG)
        root.addWidget(self.orb, 0)
        self.orb_anim = QVariantAnimation(self)  # el personaje se encoge fuera del chat para dejar sitio a los paneles
        self.orb_anim.setDuration(340)
        self.orb_anim.setEasingCurve(QEasingCurve.OutCubic)
        self.orb_anim.valueChanged.connect(lambda v: self.orb.setFixedHeight(int(v)))

        self.sub = SubtitleBar()  # solo se ve en el modo mini
        self.sub.hide()
        root.addWidget(self.sub)

        self.tabs = TabBar(self.TABS)  # la navegación va abajo (se añade al final del diseño)

        self.stack = FadeStack()
        self.chat, self.timers, self.control, self.watch, self.notes, self.memory = (
            ChatView(), TimersPanel(), ControlPanel(), WatchPanel(), NotesPanel(), MemoryPanel(engine))
        for page in (self.chat, self.timers, self.control, self.watch, self.notes, self.memory):
            self.stack.addWidget(page)
        self.stack.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)  # ocupa lo que sobra, sin forzar un alto mínimo
        for page in (self.chat, self.timers, self.control, self.watch, self.notes, self.memory):
            page.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self.settings = SettingsPage(engine)  # páginas extra del mismo cuadro: 6 = ajustes, 7 = asistente de primer uso
        self.stack.addWidget(self.settings)
        self.settings.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        root.addWidget(self.stack, 1)

        self.confirm_box = GlassCard(16, tint="yellow")
        cl = QHBoxLayout(self.confirm_box)
        cl.setContentsMargins(14, 8, 10, 8)
        self.confirm_lbl = QLabel("")
        self.confirm_lbl.setWordWrap(True)
        self.confirm_lbl.setStyleSheet("color:#f9e2af;font-size:10pt;")
        yes, no = ChipButton("Sí", "green"), ChipButton("No", "red")
        yes.setFixedWidth(60)
        no.setFixedWidth(60)
        cl.addWidget(self.confirm_lbl, 1)
        cl.addWidget(yes)
        cl.addWidget(no)
        self.confirm_box.hide()
        root.addWidget(self.confirm_box)

        # aviso de actualización: «Actualizar» / «Ahora no»; nada se instala sin pulsarlo
        self.update_box = GlassCard(16, tint="green")
        ul = QHBoxLayout(self.update_box)
        ul.setContentsMargins(14, 8, 10, 8)
        self.update_lbl = QLabel("")
        self.update_lbl.setWordWrap(True)
        self.update_lbl.setStyleSheet("color:#a6e3a1;font-size:10pt;")
        self.update_yes, self.update_no = ChipButton("Actualizar", "green"), ChipButton("Ahora no", "yellow")
        for b in (self.update_yes, self.update_no):
            b.setFixedWidth(104)
        ul.addWidget(self.update_lbl, 1)
        ul.addWidget(self.update_yes)
        ul.addWidget(self.update_no)
        self.update_box.hide()
        root.addWidget(self.update_box)
        self.update_info, self.update_state, self.update_busy, self.update_pending = None, "offer", False, False
        self.update_yes.clicked.connect(self._update_yes)
        self.update_no.clicked.connect(self._update_no)
        self.settings.updates.update_found.connect(lambda info: self.show_update(info, from_settings=True))
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(self.auto_update_check)
        self.update_timer.start(30 * 60 * 1000)  # cada media hora mira si ya toca (UPDATE_CHECK_HOURS)
        QTimer.singleShot(25000, self.auto_update_check)  # y poco después de abrir, sin estorbar el arranque

        self.inputbox = GlassInput(f"Escribe o di «{config.WAKE_WORDS[0]}»…")
        root.addWidget(self.inputbox)
        root.addWidget(self.tabs)

        # aviso flotante
        self.toast_lbl = QLabel(self)
        self.toast_lbl.setWordWrap(True)
        self.toast_lbl.setAlignment(Qt.AlignCenter)
        self.toast_lbl.setStyleSheet("background:rgba(36,37,54,0.97);color:#f5e0dc;border:1px solid rgba(180,190,254,0.55);"
                                     "border-radius:16px;padding:9px 18px;font-size:10pt;")
        self.toast_fx = QGraphicsOpacityEffect(self.toast_lbl)
        self.toast_lbl.setGraphicsEffect(self.toast_fx)
        self.toast_anim = QPropertyAnimation(self.toast_fx, b"opacity", self)
        self.toast_anim.finished.connect(lambda: self.toast_lbl.hide() if self.toast_fx.opacity() < 0.05 else None)
        self.toast_timer = QTimer(self)
        self.toast_timer.setSingleShot(True)
        self.toast_timer.timeout.connect(self._fade_toast)
        self.toast_lbl.hide()

        # reloj y cupo de tokens
        self.info_timer = QTimer(self)
        self.info_timer.timeout.connect(self.refresh_info)
        self.info_timer.start(1000)
        self.refresh_info()

        ui.sig_state.connect(self.on_state)
        ui.sig_level.connect(self.orb.set_level)
        ui.sig_user.connect(self.chat.add_user)
        ui.sig_token.connect(self.chat.on_token)
        ui.sig_done.connect(self.chat.end_assistant)
        ui.sig_tool.connect(lambda name, args: self.chat.add_tool(name))
        ui.sig_tool_done.connect(self.chat.tool_done)
        ui.sig_notice.connect(self.chat.add_notice)
        ui.sig_clear.connect(self.chat.reset)
        ui.sig_emotion.connect(self.orb.react)
        ui.sig_toast.connect(self.show_toast)
        ui.sig_confirm.connect(self.on_confirm)
        ui.sig_user.connect(self.sub.on_user)
        ui.sig_token.connect(self.sub.on_token)
        ui.sig_done.connect(self.sub.on_done)
        ui.sig_notice.connect(self.sub.on_notice)
        ui.sig_confirm_done.connect(self.confirm_box.hide)
        self.orb.clicked.connect(engine.request_wake)
        self.btn_mute.clicked.connect(self.toggle_mute)
        self.btn_mini.clicked.connect(lambda: self.set_mini(not self.mini))
        self.btn_gear.clicked.connect(self.open_settings)
        self.settings.closed.connect(self.close_settings)
        self.settings.ui_changed.connect(self.apply_ui_prefs)
        self.settings.wizard_requested.connect(self.open_wizard)
        self.settings.toast.connect(self.show_toast)
        btn_close.clicked.connect(QApplication.quit)
        yes.clicked.connect(lambda: engine.answer_confirm(True))
        no.clicked.connect(lambda: engine.answer_confirm(False))
        self.inputbox.submitted.connect(engine.submit_text)
        self.chat.suggestion.connect(engine.submit_text)
        self.control.routine.connect(self._run_routine)
        self.control.ask.connect(engine.submit_look)
        self.tabs.changed.connect(self.set_tab)
        self.tabs.reselected.connect(self.set_tab)
        self.timers.ring.connect(self.on_ring)
        self.timers.count.connect(lambda n: self.tabs.set_badge(1, n))
        self.timers.happy.connect(lambda: self.orb.react("happy"))
        for panel in (self.timers, self.control, self.watch, self.notes, self.memory):
            panel.toast.connect(self.show_toast)
        self.watch.count.connect(lambda n: self.tabs.set_badge(3, n))
        self.notes.count.connect(lambda n: self.tabs.set_badge(4, n))
        self.watch_timer = QTimer(self)  # la insignia de la pestaña se actualiza aunque no la mires
        self.watch_timer.timeout.connect(self._refresh_badges)
        self.watch_timer.start(5000)
        self._refresh_badges()
        if hyprwin.revive_button(uiprefs, self.MINI_FAIL_LIMIT):
            hyprwin._log("reactivo el botón del modo mini: se había quitado solo tras fallos de una versión anterior")
        self.apply_ui_prefs()
        if uiprefs.get("mini") and uiprefs.get("mini_enabled", True) and not setup:
            # en Hyprland la ventana aún no existe para el compositor al arrancar: se espera un poco antes de pedirle el tamaño
            QTimer.singleShot(1500 if hyprwin.available() else 0, lambda: self.set_mini(True, save=False))
        QTimer.singleShot(350, self._maybe_onboard)

    # ---------- ajustes, asistente de primer uso y modo mini ----------
    def _show_page(self, i):
        self._page = i
        self.stack.setCurrentIndex(i)
        self.inputbox.setVisible(i == 0 and not self.mini)
        if not self.mini:
            self.orb_anim.stop()
            self.orb_anim.setStartValue(self.orb.height())
            self.orb_anim.setEndValue(self.ORB_BIG if i == 0 else self.ORB_SMALL)
            self.orb_anim.start()

    def open_settings(self):
        self._tab_before = self.tabs.cur
        self._show_page(self.PAGE_SETTINGS)

    def close_settings(self):
        self.tabs.select(self._tab_before, emit=False)
        self._show_page(self._tab_before)

    def apply_ui_prefs(self):
        self.btn_mini.setVisible(bool(uiprefs.get("mini_enabled", True)))

    def open_wizard(self):
        if self._wizard is not None:
            return
        self._wizard = Wizard(self.engine)
        self.stack.addWidget(self._wizard)
        self._wizard.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self._wizard.finished.connect(self._wizard_done)
        self.tabs.hide()
        self._show_page(self.stack.indexOf(self._wizard))

    def _wizard_done(self, restarting):
        w, self._wizard = self._wizard, None
        self.tabs.show()
        self.tabs.setEnabled(True)
        self._show_page(self.tabs.cur)
        self.stack.removeWidget(w)
        w.deleteLater()
        self.apply_ui_prefs()  # lo que se eligió en «Más cosas» (opciones de la ventana) se aplica al momento
        if not restarting and self.setup and not (config.GROQ_API_KEY or config.GEMINI_API_KEY):
            self.show_toast("Sin clave no puedo pensar: ponla en ⚙ Ajustes")

    def _maybe_onboard(self):
        if self.setup or self._force_wizard or (not uiprefs.get("onboarded") and not (config.GROQ_API_KEY or config.GEMINI_API_KEY)):
            self.open_wizard()

    def _mini_layout(self, on):
        """Solo el contenido: qué se ve y cuánto mide el personaje. El tamaño de la ventana lo gestiona quien llama."""
        self.sub.setVisible(on)
        self.btn_gear.setVisible(not on)
        self.title.setVisible(not on)
        self.pill.set_big(on)
        self._update_pill(on)
        self.btn_mini.set_icon("expand" if on else "mini")
        self.btn_mini.setToolTip("Volver a la ventana completa" if on else "Modo mini con subtítulos")
        for w in (self.tabs, self.stack, self.inputbox, self.clock, self.quota):
            w.setVisible(False if on else (w is not self.tabs or self._wizard is None))
        self.update_box.setVisible(self.update_pending and not on)
        if on:
            self.orb_anim.stop()
            self.orb.setFixedHeight(self.ORB_MINI)
        else:
            self._show_page(self._page)

    def set_mini(self, on, save=True):
        """Modo mini: solo el personaje y los subtítulos de lo que dices y responde; sin pestañas.
        En Hyprland la ventana la dimensiona el propio compositor (hyprwin) y se comprueba; si no obedece, el modo mini se
        desactiva solo. En otros escritorios se ajusta el tamaño con Qt."""
        if on == self.mini or self._mini_busy:
            return
        if not hyprwin.available():
            if on:
                self._full_size = self.size()
            self.mini = on
            self._mini_layout(on)
            full = self._full_size or self.size().__class__(440, 840)
            self.layout().invalidate()
            self.layout().activate()  # recalcula el mínimo con lo que se ocultó, o resize() se queda con el anterior
            self.resize(*(self.MINI_SIZE if on else (full.width(), full.height())))
            if save:
                uiprefs.set(mini=on)
            return
        self._mini_busy = True
        hyprwin._log(f"{'entrar' if on else 'salir'} del modo mini (Hyprland)")
        if on:
            self._full_size = self.size()
            self._mini_layout(True)
            self.mini = True
            # Qt debe publicar su nuevo tamaño mínimo (ya sin la pila de páginas) ANTES de pedirle a Hyprland que encoja la ventana:
            # si no, Hyprland respeta el mínimo viejo y la ventana no baja de tamaño
            self.layout().invalidate()
            self.layout().activate()
            size = self._mini_request()
            QTimer.singleShot(250, lambda: run_bg(lambda: hyprwin.enter(*size), lambda res: self._mini_entered(res, save)))
        else:
            state, self._mini_state = self._mini_state, None
            self.mini = False
            self._mini_layout(False)
            if state:
                run_bg(lambda: hyprwin.leave(state), lambda res: setattr(self, "_mini_busy", False))
            else:
                self._mini_busy = False
            if save:
                uiprefs.set(mini=False)

    def _mini_request(self):
        """Tamaño que se le pide a Hyprland: el del modo mini, pero nunca menos que el mínimo que Qt publica para el contenido (si no, Hyprland no puede darlo)."""
        need = self.minimumSizeHint()
        return max(self.MINI_SIZE[0], need.width()), max(self.MINI_SIZE[1], need.height())

    MINI_FAIL_LIMIT = 3  # fallos seguidos de «no se aplicó el tamaño» tras los que el botón se quita solo

    def _mini_entered(self, res, save):
        self._mini_busy = False
        ok, val = res
        if ok and val.get("ok"):
            self._mini_state = val["state"]
            uiprefs.set(mini_fails=0, **({"mini": True} if save else {}))
            if val.get("adjusted"):
                hyprwin._log(f"modo mini activo con {val['adjusted'][0]}×{val['adjusted'][1]} (el mínimo de la ventana)")
            return
        self.mini = False  # no se pudo: se deja la ventana completa tal cual estaba
        self._mini_layout(False)
        if not ok:
            hyprwin._log(f"fallo inesperado: {type(val).__name__}: {val}")
            val = {"reason": "error", "detail": f"{type(val).__name__}: {val}"}
        reason = val.get("reason")
        uiprefs.set(mini=False)
        if reason == "not_applied":
            fails = int(uiprefs.get("mini_fails", 0)) + 1
            uiprefs.set(mini_fails=fails)  # solo se cuenta: el botón NO se quita solo, para que puedas volver a intentarlo
            self.show_toast(f"Hyprland no aplicó el tamaño del modo mini ({fails} fallo{'s' if fails != 1 else ''} seguido{'s' if fails != 1 else ''}). "
                            "⚙ Ajustes → Ventana y opciones → «Copiar diagnóstico del modo mini», o ejecuta ./run.sh --report y pásame el archivo")
        elif reason == "no_client":
            self.show_toast("No encuentro la ventana de Nova entre las de Hyprland. ./run.sh --report guarda lo que ve Hyprland y el registro del modo mini")
        else:
            self.show_toast(f"Hyprland dio un error al cambiar el tamaño: {str(val.get('detail', ''))[:90]}")

    def _refresh_badges(self):
        from nova.features import notes
        self.tabs.set_badge(3, WatchPanel.total())  # vigilancias activas + cumplidas sin «Entendido»
        self.tabs.set_badge(4, len(notes.active_reminders()) + len(notes.items()))

    def _run_routine(self, rid):
        from nova.features import routines
        r = routines.get(rid)
        if r:
            self.engine.start_routine(r)

    # ---------- ventana ----------
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.backdrop.setGeometry(self.rect())
        self.backdrop.lower()

    def mousePressEvent(self, e):  # arrastrar la ventana desde la cabecera (funciona en Wayland)
        if e.button() == Qt.LeftButton and e.position().y() < 62 and self.windowHandle():
            self.windowHandle().startSystemMove()

    def set_tab(self, i):
        if self._page == self.PAGE_SETTINGS:  # estás en Ajustes: si hay cambios sin guardar, pregunta antes de irte
            self.settings.request_leave(lambda: self._leave_settings_to(i), stay=lambda: self.tabs.select(self._tab_before, emit=False))
        else:
            self._show_page(i)

    def _leave_settings_to(self, i):
        self.tabs.select(i, emit=False)
        self._show_page(i)

    def refresh_info(self):
        lt = time.localtime()
        self.clock.set(f"{time.strftime('%H:%M', lt)} · {DIAS[lt.tm_wday]} {lt.tm_mday} {MESES[lt.tm_mon - 1]}")
        q = getattr(getattr(self.engine, "assistant", None), "quota", lambda: None)()
        if q:
            _, rem, lim, _ = q
            frac = rem / lim
            self.quota.set("Cupo", frac, "green" if frac > 0.5 else "yellow" if frac > 0.2 else "red")
        else:
            self.quota.set("Cupo —", None, "sub")

    # ---------- avisos ----------
    # ───────────── actualizaciones ─────────────
    def auto_update_check(self):
        if self.update_busy or self._wizard is not None or not updater.auto_enabled() or not updater.due():
            return
        self.update_busy = True

        def done(res):
            self.update_busy = False
            updater.mark_checked()  # aunque falle (sin internet): no se insiste cada media hora
            if res[0]:
                info = res[1]
                if info.state == updater.AVAILABLE and not updater.skipped(info):
                    self.show_update(info)
        run_bg(updater.check, done)

    def _set_update_buttons(self, state):
        """offer: Actualizar/Ahora no · busy: trabajando · restart: Reiniciar/Después · error: solo Cerrar."""
        self.update_state = state
        yes, no = {"offer": ("Actualizar", "Ahora no"), "busy": ("Actualizando…", ""), "restart": ("Reiniciar ahora", "Después"), "error": ("", "Cerrar")}[state]
        for b, text in ((self.update_yes, yes), (self.update_no, no)):
            b.label = text
            b.setVisible(bool(text))
            b.setEnabled(state != "busy")
            b.update()

    def show_update(self, info, from_settings=False):
        self.update_info = info
        n = info.behind
        news = "".join(f"\n• {c}" for c in info.commits[:3]) + ("\n• …" if len(info.commits) > 3 else "")
        head = (f"⬆ Hay una versión nueva de Nova: {info.target}" if info.target else
                f"⬆ Hay una actualización de Nova ({n} cambio{'s' if n != 1 else ''} nuevo{'s' if n != 1 else ''})")
        self.update_lbl.setText(f"{head}.{news}")
        self.update_lbl.setStyleSheet("color:#a6e3a1;font-size:10pt;")
        self._set_update_buttons("offer")
        self.update_pending = True
        if self.mini:
            self.show_toast("Hay una actualización de Nova: ábrela en la ventana completa.")
        else:
            self.update_box.show()

    def _update_yes(self):
        if self.update_state == "restart":
            from nova.core import appctl
            return appctl.restart(self.engine)
        if self.update_state != "offer":
            return
        self._set_update_buttons("busy")
        self.update_lbl.setText("Actualizando Nova… (no cierres la ventana)")

        def done(res):
            if not res[0] or not res[1].ok:
                msg = f"{type(res[1]).__name__}" if not res[0] else res[1].message
                self.update_lbl.setText("✘ " + msg)
                self.update_lbl.setStyleSheet("color:#f38ba8;font-size:10pt;")
                return self._set_update_buttons("error")
            r = res[1]
            extra = f"\nDependencias: {r.deps}" if r.deps and r.deps != "instaladas" else ""
            self.update_lbl.setText(f"✔ {r.message} Reinicia Nova para usar la versión nueva.{extra}")
            self._set_update_buttons("restart")
        run_bg(updater.apply, done)

    def _update_no(self):
        if self.update_state == "offer" and self.update_info:
            updater.skip(self.update_info)  # no vuelve a avisar de ESTE cambio; uno más nuevo sí
        self.update_pending = False
        self.update_box.hide()

    def show_toast(self, text):
        self.toast_lbl.setText(text)
        self.toast_lbl.setMaximumWidth(self.width() - 70)
        self.toast_lbl.adjustSize()
        self.toast_lbl.move((self.width() - self.toast_lbl.width()) // 2, 66)
        self.toast_lbl.raise_()
        self.toast_lbl.show()
        self.toast_anim.stop()
        self.toast_anim.setDuration(180)
        self.toast_anim.setStartValue(0.0)
        self.toast_anim.setEndValue(1.0)
        self.toast_anim.start()
        self.toast_timer.start(2600)

    def _fade_toast(self):
        self.toast_anim.stop()
        self.toast_anim.setDuration(450)
        self.toast_anim.setStartValue(self.toast_fx.opacity())
        self.toast_anim.setEndValue(0.0)
        self.toast_anim.start()

    def on_ring(self, message):
        self.orb.react("ring")
        self.show_toast(f"⏰ {message}")
        self.chat.add_notice(f"⏰ {message}")

    # ---------- eventos del motor ----------
    def on_state(self, s):
        self._state = s
        self.orb.set_state(s)
        self.chat.on_state(s)
        self._update_pill()

    def _update_pill(self, mini=None):
        s = self._state
        self.pill.set(PALETTE.get(s, "#89b4fa"), (LABEL_MINI if (self.mini if mini is None else mini) else LABEL).get(s, s))

    def on_confirm(self, q):
        self.confirm_lbl.setText(q)
        self.confirm_box.show()

    def toggle_mute(self):
        self.muted = not self.muted
        self.btn_mute.set_icon("mic_off" if self.muted else "mic")
        self.engine.set_muted(self.muted)
