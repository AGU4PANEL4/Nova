"""Ajustes dentro de la ventana y asistente de primer uso: claves, micrófono, voz, ciudad, detector del nombre y opciones.
Todo se guarda en el .env (envfile.py) sin que tengas que editarlo. Lo que cambia ya (voz, ciudad) se aplica al instante;
lo demás avisa con «Reiniciar ahora»."""
import json
import os
import re
import threading
import time
import unicodedata
import urllib.parse

from pathlib import Path

from PySide6.QtCore import QObject, QRectF, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontMetrics, QKeySequence, QLinearGradient, QPainter, QPen, QShortcut
from PySide6.QtWidgets import QCheckBox, QComboBox as _QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QStackedWidget, QVBoxLayout, QWidget

from nova.core import appctl
from nova.core import config
from nova.core import envfile
from nova.features import agenda
from nova.core import keycheck
from nova.ai import llm
from nova.ui.hubs import SegmentBar
from nova.ui import sides
from nova.notify import ntfylocal
from nova.features import routines
from nova.features import triggers
from nova.core import usage
from nova.notify import phone
from nova.ui import uiprefs
from nova.voice import voices
from nova.ui.panels import DIM, _label, _scroll
from nova.ui.ui_kit import C, ChipButton, GlassCard, IconTile, PageHeader, ProgressSteps, _Hover, draw_icon, font, qc

GROQ_KEYS_URL = "https://console.groq.com/keys"
GEMINI_KEYS_URL = "https://aistudio.google.com/app/apikey"
TITLE = "color:#cdd6f4;font-size:11pt;font-weight:700;"
OK_CSS, ERR_CSS, WAIT_CSS = "color:#a6e3a1;font-size:9.5pt;", "color:#f38ba8;font-size:9.5pt;", "color:#f9e2af;font-size:9.5pt;"
INPUT_CSS = ("QLineEdit{background:rgba(49,50,68,0.9);color:#cdd6f4;border:1px solid rgba(180,190,254,0.25);border-radius:10px;"
             "padding:7px 11px;font-size:10pt;}QLineEdit:focus{border:1px solid rgba(180,190,254,0.7);}")
class QComboBox(_QComboBox):
    """Selector que ignora la rueda del ratón: al desplazar la página de Ajustes con la rueda, el selector bajo el cursor cambiaba
    de opción sin que te dieras cuenta. Ignorar el evento hace que lo reciba la página y se desplace. Se cambia con un clic."""

    def __init__(self, *a):
        super().__init__(*a)
        self.setStyleSheet(COMBO_CSS)  # todos con el mismo aspecto, sin depender de que cada pantalla se acuerde
        self.setFocusPolicy(Qt.StrongFocus)  # no coge el foco solo por pasar la rueda por encima
        # el ancho NO depende de la opción más larga (si no, un texto largo ensanchaba la página más que la ventana y se cortaba por la derecha)
        self.setSizeAdjustPolicy(_QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(14)

    def wheelEvent(self, e):
        e.ignore()


COMBO_CSS = ("QComboBox{background:rgba(49,50,68,0.9);color:#cdd6f4;border:1px solid rgba(180,190,254,0.25);border-radius:10px;"
             "padding:6px 11px;font-size:10pt;}QComboBox::drop-down{border:none;width:24px;}"
             "QComboBox QAbstractItemView{background:#1e1e2e;color:#cdd6f4;selection-background-color:#45475a;border:1px solid #45475a;outline:0;}")
CHECK_CSS = ("QCheckBox{color:#cdd6f4;font-size:10pt;spacing:10px;padding:3px 0;}"
             "QCheckBox::indicator{width:34px;height:18px;border-radius:9px;background:#45475a;}"
             "QCheckBox::indicator:checked{background:#a6e3a1;}")


# ───────────────────────── utilidades ─────────────────────────
class _Bridge(QObject):
    done = Signal(object)


_live = set()


def run_bg(fn, callback):
    """Ejecuta fn() en un hilo y llama a callback((ok, resultado_o_error)) en el hilo de la ventana."""
    b = _Bridge()
    _live.add(b)

    def deliver(result):
        _live.discard(b)
        callback(result)
    b.done.connect(deliver)

    def go():
        try:
            r = (True, fn())
        except Exception as e:  # noqa: BLE001 - se muestra al usuario
            r = (False, e)
        b.done.emit(r)
    threading.Thread(target=go, daemon=True).start()


def chip(text, accent="blue", min_w=70):
    b = ChipButton(text, accent)
    b.setFixedWidth(max(min_w, QFontMetrics(b.font()).horizontalAdvance(text) + 34))
    return b


def open_url(url):
    """Abre una página en tu navegador (las pruebas lo sustituyen)."""
    QDesktopServices.openUrl(QUrl(url))


def apply_sections(sections, done):
    """Aplica en orden las secciones con cambios pendientes (algunas son asíncronas: validar una clave, descargar una voz).
    Se detiene en la primera que falle y llama a done(True/False)."""
    todo = [sec for sec in sections if sec.dirty()]

    def step(i):
        if i >= len(todo):
            return done(True)
        todo[i].apply(lambda ok: step(i + 1) if ok else done(False))
    step(0)


def check_groq_key(key):
    """Valida la clave contra Groq. → cuántos modelos ve. Lanza la excepción de la API si no sirve."""
    from openai import OpenAI
    client = OpenAI(api_key=key, base_url="https://api.groq.com/openai/v1", timeout=10, max_retries=0)
    return len(list(client.models.list()))


def check_gemini_key(key):
    """Valida la clave contra Gemini (su API compatible con OpenAI). → cuántos modelos ve. Lanza la excepción de la API si no sirve."""
    from openai import OpenAI
    client = OpenAI(api_key=key, base_url="https://generativelanguage.googleapis.com/v1beta/openai/", timeout=10, max_retries=0)
    return len(list(client.models.list()))


def list_input_devices():
    """[(texto, valor)] de los micrófonos. El valor es lo que se guarda en AUDIO_INPUT_DEVICE ('' = predeterminado)."""
    out = [("Predeterminado del sistema", "")]
    import sounddevice as sd
    for d in sd.query_devices():
        if d.get("max_input_channels", 0) > 0:
            out.append((d["name"], d["name"]))
    return out


def measure_mic(device, seconds=2.0):
    """Graba unos segundos y devuelve el nivel pico (0..1)."""
    import sounddevice as sd
    dev = int(device) if str(device).isdigit() else (device or None)
    x = sd.rec(int(seconds * 16000), samplerate=16000, channels=1, dtype="float32", device=dev)
    sd.wait()
    return float(abs(x).max())


class Section(GlassCard):
    """Tarjeta con título, ayuda opcional y un cuerpo vertical.
    Los cambios quedan PENDIENTES hasta apply(): dirty() dice si hay, revert() los descarta. `changed` avisa de que se editó algo y
    `needs_restart` de que lo guardado se aplica al reiniciar."""
    needs_restart = Signal()
    toast = Signal(str)
    changed = Signal()

    def dirty(self):
        return False

    def apply(self, cb):
        cb(True)

    def revert(self):
        pass

    def __init__(self, title, hint="", tint="blue"):
        super().__init__(16, tint=tint)
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(14, 11, 14, 12)
        self.v.setSpacing(7)
        self.v.addWidget(_label(title, TITLE))
        if hint:
            self.v.addWidget(_label(hint, DIM, True))
        self.status = _label("", OK_CSS, True)  # siempre visible (vacío): así los botones de su fila quedan a la derecha

    def say(self, text, kind="ok"):
        self.status.setStyleSheet({"ok": OK_CSS, "err": ERR_CSS, "wait": WAIT_CSS}[kind])
        self.status.setText(text)

    def row(self, *widgets, stretch_first=True):
        h = QHBoxLayout()
        h.setSpacing(8)
        for i, w in enumerate(widgets):
            h.addWidget(w, 1 if (i == 0 and stretch_first) else 0)
        self.v.addLayout(h)
        return h


# ───────────────────────── secciones ─────────────────────────
class KeyRow(QWidget):
    """Un campo de clave: se comprueba SOLA poco después de pegarla y dice al lado si sirve, sin tener que pulsar nada."""
    changed = Signal()
    DEBOUNCE_MS = 700

    def __init__(self, provider, caption, saved_key):
        super().__init__()
        self.provider, self.saved = provider, saved_key
        self.state, self.result, self._gen, self._checked, self._waiters, self._running = "empty", None, 0, "", [], None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(3)
        v.addWidget(_label(caption, "color:#cdd6f4;font-size:10pt;font-weight:600;"))
        self.edit = QLineEdit()
        self.edit.setEchoMode(QLineEdit.Password)
        self.edit.setStyleSheet(INPUT_CSS)
        self.link = chip("Obtener ↗", "mauve", 96)
        self.link.setToolTip("Abre la página donde se consigue esta clave, gratis")
        h = QHBoxLayout()
        h.setSpacing(8)
        h.addWidget(self.edit, 1)
        h.addWidget(self.link)
        v.addLayout(h)
        self.note = _label("", OK_CSS, True)
        v.addWidget(self.note)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(self.DEBOUNCE_MS)
        self.timer.timeout.connect(lambda: self.check())
        self.edit.textChanged.connect(self._typed)
        self.refresh_saved()

    # ---- estado
    def key(self):
        return keycheck.clean(self.edit.text())

    def usable(self):
        """¿La clave escrita ahora está comprobada y sirve?"""
        return bool(self.key()) and self.state in keycheck.USABLE and self._checked == self.key()

    def refresh_saved(self, saved=None):
        if saved is not None:
            self.saved = saved
        info = keycheck.PROVIDERS[self.provider]
        self.edit.setPlaceholderText(f"Guardada (termina en …{self.saved[-4:]}). Pega otra para cambiarla" if self.saved
                                     else f"Clave de {info['name']} ({info['prefix']}…)")
        if not self.key():
            self._show("✔ Ya tienes una guardada." if self.saved else "", "ok")

    def _show(self, text, kind):
        self.note.setStyleSheet({"ok": OK_CSS, "err": ERR_CSS, "wait": WAIT_CSS}[kind])
        self.note.setText(text)

    def _typed(self, _):
        self._gen += 1
        self.result, self._checked = None, ""
        if not self.key():
            self.state = "empty"
            self.timer.stop()
            self.refresh_saved()
            self._flush()  # quien esperaba el resultado de una clave que ya se borró no se queda colgado
        else:
            self.state = "pending"
            self._show("Se comprobará en un momento…", "wait")
            self.timer.start()
        self.changed.emit()

    # ---- comprobar
    def _flush(self):
        waiters, self._waiters = self._waiters, []
        for fn in waiters:
            fn()

    def check(self, then=None):
        """Comprueba la clave ahora. Si ya se comprobó (o hay una comprobación en marcha), reutiliza ese resultado. `then()` avisa al terminar."""
        if then:
            self._waiters.append(then)
        k = self.key()
        if not k:
            return self._flush()
        err = keycheck.format_error(self.provider, k)
        if err:
            self.state, self.result, self._checked = "badformat", keycheck.KeyResult("badformat", detail=err), k
            self._show(*keycheck.describe(self.provider, self.result))
            self.changed.emit()
            return self._flush()
        if self._running == self._gen:
            return  # ya hay una comprobación en marcha para ESTE texto: al terminar avisa a los que esperan
        if self.result is not None and self._checked == k:
            return self._flush()
        self.timer.stop()
        self.state = "checking"
        self._show("Comprobando la clave…", "wait")
        gen = self._running = self._gen
        fn = (lambda x: check_gemini_key(x)) if self.provider == "gemini" else (lambda x: check_groq_key(x))  # se busca al usar: las pruebas lo sustituyen
        run_bg(lambda: keycheck.run(fn, k), lambda res: self._done(gen, k, res))

    def _done(self, gen, k, res):
        result = res[1] if res[0] else keycheck.classify(res[1])
        if gen != self._gen:  # mientras tanto se cambió el texto: este resultado ya no vale (la comprobación del texto nuevo la lanza la espera automática)
            return
        self._running = None
        self.result, self._checked, self.state = result, k, result.status
        self._show(*keycheck.describe(self.provider, result))
        self.changed.emit()
        self._flush()


class KeySection(Section):
    """Las claves de las dos APIs gratuitas. Cada una se comprueba sola al pegarla; se guardan al pulsar «Probar y guardar» (o «Siguiente» en el asistente)."""
    ENV = {"groq": "GROQ_API_KEY", "gemini": "GEMINI_API_KEY"}

    def __init__(self):
        super().__init__("Claves de API (gratis)",
                         "Pega cada clave: se comprueba sola. Se guardan solo en tu .env, con permisos privados. Groq es la principal; Gemini es opcional "
                         "(respaldo) y su plan gratuito no está en todas las regiones.", "mauve")
        saved = envfile.read()
        self.groq_row = KeyRow("groq", "Groq · principal", saved.get("GROQ_API_KEY") or config.GROQ_API_KEY)
        self.gemini_row = KeyRow("gemini", "Gemini · respaldo (opcional)", saved.get("GEMINI_API_KEY") or config.GEMINI_API_KEY)
        self.rows = (self.groq_row, self.gemini_row)
        self.groq, self.gemini = self.groq_row.edit, self.gemini_row.edit
        self.groq_link, self.gemini_link = self.groq_row.link, self.gemini_row.link
        self.btn = chip("Probar y guardar", "green")
        self.v.addWidget(self.groq_row)
        self.v.addWidget(self.gemini_row)
        self.row(self.status, self.btn)
        self.groq_link.clicked.connect(lambda: open_url(GROQ_KEYS_URL))
        self.gemini_link.clicked.connect(lambda: open_url(GEMINI_KEYS_URL))
        for r in self.rows:
            r.changed.connect(self.changed.emit)
        self.btn.clicked.connect(lambda: self.apply(lambda ok: None))

    @staticmethod
    def have_saved(provider):
        """¿Hay ya una clave guardada de este proveedor? (en el .env o cargada al arrancar)"""
        env = KeySection.ENV[provider]
        return bool(envfile.read().get(env) or getattr(config, env, ""))

    def dirty(self):
        return any(r.key() for r in self.rows)

    def revert(self):
        for r in self.rows:
            r.edit.clear()
        self.say("")

    def apply(self, cb):
        rows = [r for r in self.rows if r.key()]
        if not rows:
            self.say("Pega una clave primero.", "err")
            return cb(False)
        self.btn.setEnabled(False)
        self.say("Probando…", "wait")
        left = [len(rows)]

        def one_done():
            left[0] -= 1
            if left[0] == 0:
                self._finish(rows, cb)
        for r in rows:
            r.check(then=one_done)

    def _finish(self, rows, cb):
        self.btn.setEnabled(True)
        good, bad = [r for r in rows if r.usable()], [r for r in rows if not r.usable()]
        good_info = [(r.provider, r.result) for r in good]   # se guarda ahora: al vaciar el campo el resultado de cada fila se reinicia
        bad_info = [(r.provider, r.result) for r in bad]
        if good:  # las buenas se guardan aunque haya una mala: así no se pierde lo que ya está bien
            envfile.set_values({self.ENV[r.provider]: r.key() for r in good})
            for r in good:
                saved = r.key()
                r.edit.clear()
                r.refresh_saved(saved)
            self.needs_restart.emit()
        if bad:
            why = "; ".join(f"{keycheck.PROVIDERS[p]['name']}: " + (keycheck.describe(p, res)[0].lstrip("✘⚠ ").rstrip(".") if res else "sin comprobar")
                            for p, res in bad_info)
            self.say(f"✘ {why}" + ("" if why.endswith(("?", ".")) else ".") + (" (La otra sí se guardó.)" if good_info else ""), "err")
            return cb(False)
        parts = [f"{keycheck.PROVIDERS[p]['name']} ({res.models} modelos)" if res.models else keycheck.PROVIDERS[p]["name"] for p, res in good_info]
        if len(good_info) == 1 and good_info[0][1].models:
            self.say(f"✔ Clave válida ({good_info[0][1].models} modelos). Se aplica al reiniciar.")
        else:
            self.say(f"✔ {'Claves válidas' if len(good_info) > 1 else 'Clave válida'}: " + " y ".join(parts) + ". Se aplica al reiniciar.")
        cb(True)


class ProviderSection(Section):
    """Qué API se usa primero y cuál de respaldo (cuando la principal falla o se queda sin cupo)."""
    CHOICES = (("", "Automático (Groq → Gemini → otra)"), ("groq", "Groq"), ("gemini", "Gemini"), ("extra", "Otra API compatible (EXTRA_…)"))

    def __init__(self):
        super().__init__("APIs: principal y respaldo",
                         "Elige con cuál piensa Nova primero y cuál toma el relevo si la principal falla o llega a su límite gratuito. "
                         "Las claves se ponen arriba; la «otra API» se configura en el .env (EXTRA_…).", "blue")
        self.primary, self.fallback = QComboBox(), QComboBox()
        for box, title in ((self.primary, "Principal"), (self.fallback, "Respaldo")):
            box.setStyleSheet(COMBO_CSS)
            for key, text in self.CHOICES:
                box.addItem(text, key)
            self.v.addWidget(_label(title, DIM, True))
            self.v.addWidget(box)
            box.activated.connect(lambda _: self.changed.emit())
        self.v.addWidget(_label("Uso de hoy (las peticiones se cuentan aquí; los tokens son una estimación)", DIM, True))
        self.usage_lbl = _label("", DIM, True)
        self.usage_lbl.setWordWrap(True)
        self.v.addWidget(self.usage_lbl)
        self.v.addWidget(self.status)
        self._saved = self._read()
        self.revert()
        self.usage_timer = QTimer(self)
        self.usage_timer.setInterval(3000)
        self.usage_timer.timeout.connect(self._refresh_usage)
        self.usage_timer.start()
        self._refresh_usage()

    def _refresh_usage(self):
        if not self.isVisible() and self.usage_lbl.text():
            return
        lines = usage.status_lines(llm.provider_names())
        self.usage_lbl.setText("\n".join(f"• {l}" for l in lines) if lines else "Todavía no hay ninguna API configurada (pon una clave arriba).")

    @staticmethod
    def _read():
        saved = envfile.read()
        return (saved.get("PROVIDER_PRIMARY", config.PROVIDER_PRIMARY).lower(), saved.get("PROVIDER_FALLBACK", config.PROVIDER_FALLBACK).lower())

    @staticmethod
    def _has_key(family):
        saved = envfile.read()
        get = lambda k: saved.get(k) or getattr(config, k, "")
        if family == "groq":
            return bool(get("GROQ_API_KEY"))
        if family == "gemini":
            return bool(get("GEMINI_API_KEY"))
        return bool(get("EXTRA_API_KEY") and get("EXTRA_BASE_URL") and get("EXTRA_MODEL"))

    def _chosen(self):
        return (self.primary.currentData() or "", self.fallback.currentData() or "")

    def dirty(self):
        return self._chosen() != self._saved

    def revert(self):
        for box, val in zip((self.primary, self.fallback), self._saved):
            box.setCurrentIndex(max(0, box.findData(val)))
        self.say("")

    def apply(self, cb):
        primary, fallback = self._chosen()
        if primary and primary == fallback:
            self.say("✘ La principal y el respaldo no pueden ser la misma API.", "err")
            return cb(False)
        missing = [dict(self.CHOICES)[f] for f in (primary, fallback) if f and not self._has_key(f)]
        if missing:
            self.say(f"✘ Falta la clave de: {', '.join(missing)}.", "err")
            return cb(False)
        envfile.set_values({"PROVIDER_PRIMARY": primary, "PROVIDER_FALLBACK": fallback})
        self._saved = (primary, fallback)
        self.needs_restart.emit()
        self.say("✔ Guardado. Se aplica al reiniciar.")
        cb(True)


class MicSection(Section):
    def __init__(self):
        super().__init__("Micrófono", "Elige cuál oye a Nova y compruébalo: di algo durante la prueba.", "teal")
        self.combo = QComboBox()
        self.combo.setStyleSheet(COMBO_CSS)
        self.btn = chip("Probar (2 s)", "teal")
        self.row(self.combo)
        self.row(self.status, self.btn)
        self._saved = envfile.read().get("AUDIO_INPUT_DEVICE", config.AUDIO_INPUT_DEVICE or "")
        try:
            for text, value in list_input_devices():
                self.combo.addItem(text, value)
        except Exception as e:  # sin PortAudio o sin dispositivos
            self.combo.addItem("Predeterminado del sistema", "")
            self.say(f"No pude listar los micrófonos ({type(e).__name__}).", "err")
            self.btn.setEnabled(False)
        self._select(self._saved)
        self.combo.activated.connect(lambda _: self.changed.emit())
        self.btn.clicked.connect(self.test)

    def _select(self, saved):
        for i in range(self.combo.count()):
            v = self.combo.itemData(i) or ""
            if v == saved or (saved and not saved.isdigit() and v and saved.lower() in v.lower()):
                return self.combo.setCurrentIndex(i)
        self.combo.setCurrentIndex(0)

    def value(self):
        return self.combo.currentData() or ""

    def dirty(self):
        return self.value() != self._saved

    def revert(self):
        self._select(self._saved)

    def apply(self, cb):
        envfile.set_values({"AUDIO_INPUT_DEVICE": self.value()})
        self._saved = self.value()
        self.needs_restart.emit()
        self.say("✔ Guardado. Se aplica al reiniciar.")
        cb(True)

    def test(self):
        self.btn.setEnabled(False)
        self.say("Escuchando… di algo", "wait")

        def done(res):
            self.btn.setEnabled(True)
            ok, val = res
            if not ok:
                return self.say(f"✘ No pude abrir el micrófono ({type(val).__name__}).", "err")
            if val < 0.01:
                return self.say(f"⚠ No se oye nada (nivel {val:.3f}). Prueba otro micrófono o sube su volumen.", "err")
            self.say(f"✔ Se oye bien (nivel {val:.2f}).")
        run_bg(lambda: measure_mic(self.value()), done)


class VoiceSection(Section):
    def __init__(self, engine=None):
        super().__init__("Voz de Nova", "Las voces instaladas están listas; las marcadas con ⬇ se descargan (gratis) al guardar.", "pink")
        self.engine = engine
        self.combo = QComboBox()
        self.combo.setStyleSheet(COMBO_CSS)
        self.test_btn, self.use_btn = chip("Probar", "pink"), chip("Usar esta voz", "green")
        self.row(self.combo)
        # ajuste de ESTA voz (se guarda al elegirlo, por voz): si una suena forzada, casi siempre se arregla con el estilo o la velocidad
        self.speed_combo, self.style_combo, self.spk_combo = QComboBox(), QComboBox(), QComboBox()
        for cb in (self.speed_combo, self.style_combo, self.spk_combo):
            cb.setStyleSheet(COMBO_CSS)
            cb.setMinimumContentsLength(8)  # dos selectores y sus etiquetas caben en una fila de la ventana estrecha
        for key, text in voices.SPEED_LABEL.items():
            self.speed_combo.addItem(text, key)
        for key, text in voices.STYLE_LABEL.items():
            self.style_combo.addItem(text, key)
        self.spk_label = _label("Hablante", DIM)
        for text, cb in (("Estilo", self.style_combo), ("Velocidad", self.speed_combo)):
            lbl = _label(text, DIM)
            lbl.setMinimumWidth(70)
            self.row(lbl, cb, stretch_first=False)
        self.spk_label.setMinimumWidth(70)
        self.row(self.spk_label, self.spk_combo, stretch_first=False)
        self.v.addWidget(_label("¿Una voz suena forzada? Prueba «Estable» o cambia la velocidad y pulsa Probar: se recuerda por voz.", DIM, True))
        self.row(self.status, self.test_btn, self.use_btn)
        self.refill()
        self.combo.activated.connect(lambda _: (self.changed.emit(), self.load_tuning()))
        for cb, key in ((self.style_combo, "style"), (self.speed_combo, "speed"), (self.spk_combo, "speaker")):
            cb.activated.connect(lambda _, cb=cb, key=key: self.save_tuning(key, cb.currentData()))
        self.test_btn.clicked.connect(self.test)
        self.use_btn.clicked.connect(lambda: self.apply(lambda ok: None))

    def refill(self):
        self.combo.blockSignals(True)
        self.combo.clear()
        cur = config.PIPER_MODEL
        for vid, path in voices.installed():
            self.combo.addItem(f"{voices.label(vid)}" + (" · en uso" if str(path) == cur else ""), ("have", vid, str(path)))
            if str(path) == cur:
                self.combo.setCurrentIndex(self.combo.count() - 1)
        for vid, _, desc in voices.available_to_download():
            self.combo.addItem(f"⬇ {desc}", ("get", vid, ""))
        self.combo.blockSignals(False)
        self.load_tuning()

    def load_tuning(self):
        """Muestra el ajuste guardado de la voz elegida (si aún no está descargada, se ajusta después)."""
        kind, vid, path = self._sel()
        have = kind == "have" and bool(path)
        for cb in (self.speed_combo, self.style_combo, self.spk_combo):
            cb.setEnabled(have)
        if not have:
            for cb in (self.speed_combo, self.style_combo):
                cb.blockSignals(True)
                cb.setCurrentIndex(-1)
                cb.blockSignals(False)
            self.spk_label.setVisible(False)
            self.spk_combo.setVisible(False)
            return
        t = voices.tuning(path)
        for cb, key in ((self.style_combo, "style"), (self.speed_combo, "speed")):
            cb.blockSignals(True)
            cb.setCurrentIndex(max(0, cb.findData(t[key])))
            cb.blockSignals(False)
        n = voices.model_info(path).get("speakers", 1)
        self.spk_label.setVisible(n > 1)
        self.spk_combo.setVisible(n > 1)
        self.spk_combo.blockSignals(True)
        self.spk_combo.clear()
        for i, name in enumerate(voices.speaker_label(vid, n)):
            self.spk_combo.addItem(name, i)
        self.spk_combo.setCurrentIndex(min(t["speaker"], max(0, n - 1)))
        self.spk_combo.blockSignals(False)

    def save_tuning(self, key, value):
        kind, vid, path = self._sel()
        if kind != "have" or not path or value is None:
            return
        voices.set_tuning(path, **{key: value})
        self.say("Ajustado. Pulsa Probar para oírlo." + (" Ya se usa." if str(path) == config.PIPER_MODEL else ""))

    def _sel(self):
        return self.combo.currentData() or ("have", "", "")

    def dirty(self):
        kind, vid, _ = self._sel()
        return bool(vid) and vid != Path(config.PIPER_MODEL).stem

    def revert(self):
        self.refill()

    def test(self):
        kind, vid, path = self._sel()
        if kind != "have":
            return self.say("Primero guárdala para descargarla.", "wait")
        self.test_btn.setEnabled(False)
        self.say("Hablando…", "wait")

        def done(res):
            self.test_btn.setEnabled(True)
            self.say("" if res[0] else f"✘ No pude reproducirla ({type(res[1]).__name__}: {str(res[1])[:60]}).", "err")
        run_bg(lambda: voices.preview(path), done)

    def apply(self, cb):
        kind, vid, path = self._sel()
        if not vid:
            return cb(True)
        if kind == "have":
            voices.use(path, self.engine)
            self.refill()
            self.say("✔ Listo, ya habla con esa voz.")
            self.changed.emit()
            return cb(True)
        self.use_btn.setEnabled(False)
        self.say("Descargando…", "wait")

        def done(res):
            self.use_btn.setEnabled(True)
            if not res[0]:
                self.say(f"✘ {res[1]}. Puedes copiar el .onnx y su .json a voices/.", "err")
                return cb(False)
            voices.use(res[1], self.engine)
            self.refill()
            self.say("✔ Descargada y activada.")
            self.changed.emit()
            cb(True)
        run_bg(lambda: voices.download(vid), done)


class CitySection(Section):
    def __init__(self):
        super().__init__("Tu ciudad", "Para el clima y el resumen de «buenos días». También puedes decir «mi ciudad es …».", "blue")
        self.input = QLineEdit()
        self.input.setStyleSheet(INPUT_CSS)
        self.input.setPlaceholderText("Ej: Medellín")
        self.btn = chip("Guardar", "blue")
        self.row(self.input, self.btn)
        self.v.addWidget(self.status)
        from nova.features import briefing
        try:
            import json
            name = json.loads(briefing.PLACE_PATH.read_text(encoding="utf-8")).get("name", "")
            if name:
                self.say("Ahora: " + name)
        except Exception:
            pass
        self.btn.clicked.connect(lambda: self.apply(lambda ok: None))
        self.input.returnPressed.connect(lambda: self.apply(lambda ok: None))
        self.input.textChanged.connect(lambda _: self.changed.emit())

    def dirty(self):
        return bool(self.input.text().strip())

    def revert(self):
        self.input.clear()

    def apply(self, cb):
        city = self.input.text().strip()
        if not city:
            return cb(True)
        from nova.features import briefing
        self.btn.setEnabled(False)
        self.say("Buscando…", "wait")

        def done(res):
            self.btn.setEnabled(True)
            if res[0]:
                self.input.clear()
                self.say("✔ " + res[1]["name"])
                return cb(True)
            self.say(f"✘ {res[1]}" if isinstance(res[1], ValueError) else "✘ No pude consultarlo (¿hay conexión?).", "err")
            cb(False)
        run_bg(lambda: briefing.set_city(city), done)


class MusicSection(Section):
    """Qué reproductor usas: Nova lista los que detecta (instalados y abiertos) y deja escribir uno a mano si el tuyo no aparece.
    Lo elegido lo abre el botón de música y «abre mi reproductor», y recibe primero play/pausa/siguiente. Se aplica al instante (sin reiniciar)."""
    AUTO, OTHER, SAVED = "__auto__", "__other__", "__saved__"

    def __init__(self):
        super().__init__("Reproductor de música",
                         "Nova controla cualquier reproductor que esté sonando. Elige cuál abre el botón de música y «abre mi reproductor», y cuál recibe primero "
                         "play, pausa y siguiente. También puedes decirlo: «mi reproductor es Rhythmbox».", "pink")
        from nova.system import players
        self.players = players
        self.combo = QComboBox()
        self.combo.setStyleSheet(COMBO_CSS)
        self.again = chip("Detectar de nuevo", "blue", 130)
        self.row(self.combo, self.again)
        self.manual = QWidget()
        mv = QVBoxLayout(self.manual)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.setSpacing(6)
        self.cmd, self.mpris = QLineEdit(), QLineEdit()
        for box, hint in ((self.cmd, "Comando para abrirlo (ej: tidal-hifi o flatpak run com.example.Player)"),
                          (self.mpris, "Nombre MPRIS (opcional; por defecto, el del comando)")):
            box.setStyleSheet(INPUT_CSS)
            box.setPlaceholderText(hint)
            box.textChanged.connect(lambda _: self.changed.emit())
            mv.addWidget(box)
        mv.addWidget(_label("Con tu reproductor abierto, «playerctl -l» en una terminal muestra su nombre MPRIS exacto.", DIM, True))
        self.v.addWidget(self.manual)
        self.manual.hide()
        self.v.addWidget(self.status)
        self._detected = {}
        self._saved = self._saved_key()
        self.combo.activated.connect(lambda _: (self._toggle_manual(), self.changed.emit()))
        self.again.clicked.connect(self.detect)
        self._fill([])
        self.detect()

    # ---- lo guardado y lo mostrado
    def _saved_key(self):
        c = self.players.chosen()
        if not c:
            return (self.AUTO,)
        if c.get("manual"):
            return (self.OTHER, c.get("cmd", ""), c.get("mpris", ""))
        return (self.SAVED, c.get("cmd", ""), c.get("mpris", ""))

    def _current(self):
        key = self.combo.currentData()
        if key == self.OTHER:
            return (self.OTHER, self.cmd.text().strip(), (self.mpris.text().strip() or os.path.basename((self.cmd.text().strip().split() or [""])[0])))
        if key in (self.AUTO, None):
            return (self.AUTO,)
        p = self._detected.get(key)
        return (self.SAVED, p.cmd, p.mpris) if p else self._saved

    def _label_for(self, p):
        state = " · sonando ▶" if p.status == "Playing" else " · abierto" if p.running else " · instalado" if p.cmd else ""
        return p.label + state

    def _fill(self, found):
        """Rellena la lista con lo detectado; conserva lo elegido aunque no esté abierto ahora."""
        c = self.players.chosen()
        self._detected = {p.key: p for p in found}
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem("Automático (Spotify si lo tienes; si no, el primero que haya)", self.AUTO)
        for p in found:
            self.combo.addItem(self._label_for(p), p.key)
        if c and not c.get("manual") and not any(self.players._same(c.get("mpris") or c.get("label", ""), p) for p in found):
            self._detected[self.SAVED] = self.players.Player(key=self.SAVED, label=c["label"], cmd=c.get("cmd", ""), mpris=c.get("mpris", ""))
            self.combo.addItem(f"{c['label']} · elegido", self.SAVED)
        self.combo.addItem("Otro… (escribir el comando)", self.OTHER)
        want = self._saved
        idx = 0
        if want[0] == self.OTHER:
            idx = self.combo.findData(self.OTHER)
            self.cmd.setText(want[1])
            self.mpris.setText(want[2])
        elif want[0] == self.SAVED:
            idx = next((i for i in range(self.combo.count()) if self.combo.itemData(i) in self._detected
                        and self._detected[self.combo.itemData(i)].cmd == want[1] and self._detected[self.combo.itemData(i)].mpris == want[2]), 0)
            if idx == 0:
                idx = max(0, self.combo.findData(self.SAVED))
        self.combo.setCurrentIndex(idx)
        self.combo.blockSignals(False)
        self._toggle_manual()

    def _toggle_manual(self):
        self.manual.setVisible(self.combo.currentData() == self.OTHER)

    def detect(self):
        self.again.setEnabled(False)
        self.say("Buscando reproductores…", "wait")

        def done(res):
            try:
                self.again.setEnabled(True)
                found = res[1] if res[0] else []
                keep = self._current() if self.isVisible() else None
                self._fill(found)
                if keep and keep != self._saved and keep[0] == self.AUTO:
                    self.combo.setCurrentIndex(0)
                if found:
                    self.say(f"Detecté {len(found)}: " + ", ".join(p.label for p in found[:5]) + ("…" if len(found) > 5 else ""))
                else:
                    self.say("No detecté ninguno. Abre tu reproductor y pulsa «Detectar de nuevo», o elige «Otro…» y escribe su comando.")
            except RuntimeError:  # la sección ya no existe (se cerró Ajustes)
                pass
        run_bg(self.players.detect, done)

    def dirty(self):
        return self._current() != self._saved

    def revert(self):
        self._fill(list(self._detected.values()) if self._detected else [])
        self.say("")

    def apply(self, cb):
        key = self.combo.currentData()
        if key == self.AUTO:
            self.players.clear()
            self._saved = (self.AUTO,)
            self.say(f"✔ Automático: uso {self.players.tile_label()}.")
            return cb(True)
        if key == self.OTHER:
            ok, msg, p = self.players.validate_manual(self.cmd.text(), self.mpris.text())
            if not ok:
                self.say("✘ " + msg, "err")
                return cb(False)
        else:
            p = self._detected.get(key)
            if not p:
                return cb(True)
        self.players.set_chosen(p)
        self._saved = self._saved_key()
        self.say(f"✔ Tu reproductor: {p.label}.")
        cb(True)


class UpdatesSection(Section):
    """Buscar actualizaciones de Nova en su repositorio de git y aplicarlas con tu permiso. El aviso automático se puede apagar aquí."""
    update_found = Signal(object)  # la ventana principal lo usa para mostrar su aviso
    CHANNEL_LABEL = {"tags": "Versiones (incluye alpha y beta)", "stable": "Solo versiones estables", "dev": "Cada cambio (desarrollo)"}

    def __init__(self):
        super().__init__("Actualizaciones",
                         "Nova se actualiza desde su repositorio de GitHub. Nunca se instala nada sin que lo confirmes, y tu .env, voces y modelos no se tocan.", "green")
        from nova.core import updater
        self.updater = updater
        self.version = _label("", DIM, True)
        self.v.addWidget(self.version)
        self.auto = QCheckBox("Avisarme cuando haya una actualización")
        self.auto.setStyleSheet(CHECK_CSS)
        self.auto.setChecked(bool(uiprefs.get("update_auto", True)))
        self.auto.toggled.connect(lambda on: uiprefs.set(update_auto=bool(on)))
        self.v.addWidget(self.auto)
        self.v.addWidget(_label(f"Se comprueba al abrir Nova y cada {self.updater.config.UPDATE_CHECK_HOURS:g} h (UPDATE_CHECK_HOURS en .env; 0 = nunca solo).", DIM, True))
        self.channel = QComboBox()
        self.channel.setStyleSheet(COMBO_CSS)
        for key, text in self.CHANNEL_LABEL.items():
            self.channel.addItem(text, key)
        self.channel.setCurrentIndex(max(0, self.channel.findData(self.updater.channel())))
        self.channel.activated.connect(lambda _: self.set_channel())
        self.row(_label("Recibir", DIM), self.channel, stretch_first=False)
        self.find = chip("Buscar actualizaciones", "blue", 170)
        self.go = chip("Actualizar ahora", "green", 140)
        self.go.hide()
        self.row(self.find, self.go, stretch_first=False)
        self.back = chip("Volver a la versión anterior", "peach", 220)
        self.back.clicked.connect(self.rollback)
        self.back.hide()  # solo aparece si hay una actualización a la que volver
        self.back_why = _label("", DIM, True)
        self.row(self.back, stretch_first=False)
        self.v.addWidget(self.back_why)
        self.news = _label("", DIM, True)
        self.v.addWidget(self.news)
        self.v.addWidget(self.status)
        self.find.clicked.connect(self.search)
        self.go.clicked.connect(self.apply_update)
        self.info = None
        self._shown = False

    def showEvent(self, e):
        super().showEvent(e)
        if not self._shown:  # la versión se lee la primera vez que se abre Ajustes, no al crear la ventana
            self._shown = True
            self.refresh_version()
            self.refresh_back()

    def set_channel(self):
        key = self.channel.currentData()
        uiprefs.set(update_channel=key)
        self.go.hide()
        self.news.setText("")
        self.say({"tags": "Recibirás las versiones etiquetadas, también las alpha y beta.", "stable": "Solo recibirás versiones estables (sin alpha ni beta).",
                  "dev": "Recibirás cada cambio que se publique (puede estar a medio hacer)."}[key] + " Pulsa «Buscar actualizaciones».")

    def refresh_back(self):
        """Muestra «Volver a la versión anterior» solo si se puede (y por qué no, si no)."""
        def done(res):
            try:
                ok, why, last = res[1] if res[0] else (False, "", None)
                self.back.setVisible(bool(last))
                self.back.setEnabled(ok)
                self.back.setText(f"Volver a {last['from_label']}" if ok and last and last.get("from_label") else "Volver a la versión anterior")
                self.back_why.setText("" if ok or not last else f"No se puede volver atrás: {why}.")
            except RuntimeError:
                pass
        run_bg(self.updater.can_rollback, done)

    def rollback(self):
        self.back.setEnabled(False)
        self.say("Volviendo a la versión anterior…", "wait")

        def done(res):
            try:
                if not res[0]:
                    self.refresh_back()
                    return self.say(f"✘ {type(res[1]).__name__}: {str(res[1])[:90]}", "err")
                r = res[1]
                self.refresh_version()
                self.refresh_back()
                if not r.ok:
                    return self.say("✘ " + r.message, "err")
                self.go.hide()
                self.news.setText("")
                self.say(f"✔ {r.message} Reinicia Nova para usarla. No te volveré a ofrecer esa actualización.")
                self.needs_restart.emit()
            except RuntimeError:
                pass
        run_bg(self.updater.rollback, done)

    def refresh_version(self):
        def done(res):
            try:
                (sha, branch), ver = res[1] if res[0] else (("", ""), "")
                if not sha:
                    text = "Esta copia de Nova no es un clon de git: no puede actualizarse sola (mira el README)."
                elif ver and ver != sha:
                    text = f"Versión instalada: {ver} · rama {branch}"
                else:
                    text = f"Versión instalada: {sha} · rama {branch} (aún no hay versiones etiquetadas)"
                self.version.setText(text)
            except RuntimeError:
                pass
        run_bg(lambda: (self.updater.current(), self.updater.version()), done)

    def search(self):
        self.find.setEnabled(False)
        self.go.hide()
        self.news.setText("")
        self.say("Buscando…", "wait")

        def done(res):
            try:
                self.find.setEnabled(True)
                if not res[0]:
                    return self.say(f"✘ {type(res[1]).__name__}: {str(res[1])[:90]}", "err")
                self.set_info(res[1])
            except RuntimeError:
                pass
        run_bg(self.updater.check, done)

    def set_info(self, info):
        self.info = info
        self.updater.mark_checked()
        if info.state == self.updater.AVAILABLE:
            self.say(f"⬆ {info.message}", "ok")
            self.news.setText("\n".join("• " + c for c in info.commits[:5]))
            self.go.show()
            self.update_found.emit(info)
        elif info.state in (self.updater.ERROR, self.updater.NOT_GIT, self.updater.DIVERGED):
            self.say("✘ " + info.message, "err")
        else:
            self.say("✔ " + info.message)

    def apply_update(self):
        self.go.setEnabled(False)
        self.find.setEnabled(False)
        self.say("Actualizando… (no cierres Nova)", "wait")

        def done(res):
            try:
                self.go.setEnabled(True)
                self.find.setEnabled(True)
                if not res[0]:
                    return self.say(f"✘ {type(res[1]).__name__}: {str(res[1])[:90]}", "err")
                r = res[1]
                if not r.ok:
                    return self.say("✘ " + r.message, "err")
                self.go.hide()
                self.news.setText("")
                self.refresh_version()
                self.refresh_back()
                extra = f" Dependencias: {r.deps}." if r.deps and r.deps != "instaladas" else (" Dependencias nuevas instaladas." if r.deps else "")
                self.say(f"✔ {r.message}{extra} Reinicia Nova para usar la versión nueva.")
                self.needs_restart.emit()
            except RuntimeError:
                pass
        run_bg(self.updater.apply, done)

    def dirty(self):
        return False

    def apply(self, cb):
        cb(True)


class QRWidget(QWidget):
    """Dibuja un código QR (módulos negros sobre fondo blanco con margen, como exigen los lectores)."""

    def __init__(self, size=232):
        super().__init__()
        self.matrix = None
        self.setFixedSize(size, size)

    def set_link(self, link):
        self.matrix = ntfylocal.qr_matrix(link)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.fillRect(self.rect(), QColor("#ffffff"))
        if not self.matrix:
            return
        n, margin = len(self.matrix), 12
        cell = max(1, (self.width() - 2 * margin) // n)
        off = (self.width() - cell * n) // 2
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#000000"))
        for r, row in enumerate(self.matrix):
            for c, on in enumerate(row):
                if on:
                    p.drawRect(off + c * cell, off + r * cell, cell, cell)


class AgendaSection(Section):
    """Enlace .ics de tu calendario y cuántos minutos antes de cada evento quieres que Nova avise (agenda.py)."""
    MINS = ((0, "Sin aviso"), (5, "5 minutos antes"), (10, "10 minutos antes"), (15, "15 minutos antes"), (30, "30 minutos antes"))

    def __init__(self):
        super().__init__("Agenda (calendario)",
                         "Pega el enlace .ics de tu calendario para que Nova te diga lo que tienes («qué tengo mañana», «mi próxima reunión»), lo incluya en el "
                         "resumen de «buenos días» y te avise antes de cada evento. En Google Calendar: Configuración → tu calendario → Integrar calendario → "
                         "«Dirección secreta en formato iCal». Es privado: no lo compartas. Varios calendarios, separados por coma.", "yellow")
        self.input = QLineEdit()
        self.input.setStyleSheet(INPUT_CSS)
        self.input.setEchoMode(QLineEdit.PasswordEchoOnEdit)  # el enlace es secreto: oculto salvo mientras lo escribes
        self.input.setPlaceholderText("https://calendar.google.com/…/basic.ics")
        self.minutes = QComboBox()
        self.minutes.setStyleSheet(COMBO_CSS)
        for m, text in self.MINS:
            self.minutes.addItem(text, m)
        self.btn = chip("Probar y guardar", "yellow", 140)
        self.v.addWidget(self.input)
        self.row(self.status, self.minutes, self.btn)
        self._saved = self._read()
        self.revert()
        self.btn.clicked.connect(lambda: self.apply(lambda ok: None))
        self.input.returnPressed.connect(lambda: self.apply(lambda ok: None))
        self.input.textChanged.connect(lambda _: self.changed.emit())
        self.minutes.activated.connect(lambda _: self.changed.emit())

    @staticmethod
    def _read():
        saved = envfile.read()
        try:
            mins = int(saved.get("ICS_ALERT_MIN", config.ICS_ALERT_MIN))
        except ValueError:
            mins = 10
        return saved.get("ICS_URL", config.ICS_URL).strip(), mins

    def _chosen(self):
        return self.input.text().strip(), int(self.minutes.currentData())

    def dirty(self):
        return self._chosen() != self._saved

    def revert(self):
        url, mins = self._saved
        self.input.setText(url)
        self.minutes.setCurrentIndex(max(0, self.minutes.findData(mins)))
        if url:
            self.say("✔ Calendario configurado.")

    def apply(self, cb):
        url, mins = self._chosen()

        def save():
            envfile.set_values({"ICS_URL": url, "ICS_ALERT_MIN": str(mins)})  # también actualiza os.environ: se aplica al momento
            self._saved = (url, mins)
            agenda.clear_cache()

        if not url:
            save()
            self.say("Calendario quitado.")
            return cb(True)
        self.btn.setEnabled(False)
        self.say("Leyendo el calendario…", "wait")

        def probe():
            from datetime import datetime, timedelta
            old = os.environ.get("ICS_URL")
            os.environ["ICS_URL"] = url  # solo mientras se prueba; save() lo deja fijo si funciona
            try:
                agenda.clear_cache()
                now = datetime.now().astimezone()
                return len(agenda.events_between(now, now + timedelta(days=7)))
            finally:
                if old is None:
                    os.environ.pop("ICS_URL", None)
                else:
                    os.environ["ICS_URL"] = old

        def done(res):
            self.btn.setEnabled(True)
            if res[0]:
                save()
                self.say(f"✔ Calendario leído: {res[1]} evento{'s' if res[1] != 1 else ''} en los próximos 7 días.")
                return cb(True)
            err = res[1]
            self.say(f"✘ {err}" if isinstance(err, agenda.AgendaError) else "✘ No pude leer ese enlace (¿es el .ics y hay conexión?).", "err")
            cb(False)
        run_bg(probe, done)


class TriggersSection(Section):
    """Rutinas que se lanzan solas cuando pasa algo (triggers.py). También se crean por voz: «cuando me conecte al wifi Casa ejecuta la rutina trabajo»."""
    KINDS = (("time", "A una hora", "07:30"), ("wifi_connect", "Al conectarme a un Wi‑Fi", "Nombre de la red"),
             ("wifi_disconnect", "Al desconectarme de un Wi‑Fi", "Nombre de la red"), ("monitor_connect", "Al conectar un monitor", ""),
             ("monitor_disconnect", "Al desconectar un monitor", ""), ("charger_plug", "Al enchufar el cargador", ""),
             ("charger_unplug", "Al desenchufar el cargador", ""), ("bluetooth_connect", "Al conectar un dispositivo Bluetooth", "Parte del nombre (vacío = cualquiera)"),
             ("bluetooth_disconnect", "Al desconectar un dispositivo Bluetooth", "Parte del nombre (vacío = cualquiera)"),
             ("battery_below", "Cuando la batería baje de…", "Porcentaje, por ejemplo 15"), ("net_up", "Cuando vuelva el internet", ""),
             ("net_down", "Cuando se caiga el internet", ""))
    DAYS = (("Todos los días", []), ("De lunes a viernes", [0, 1, 2, 3, 4]), ("Fines de semana", [5, 6]))

    def __init__(self):
        super().__init__("Disparadores",
                         "Una rutina tuya que se ejecuta sola cuando pasa algo: te conectas a un Wi‑Fi, conectas un monitor o el cargador, baja la batería, "
                         "se cae el internet o llega una hora. Nova te avisa cada vez que uno se activa. Las rutinas se crean en el archivo de rutinas o por voz.",
                         "peach")
        self.rows = QVBoxLayout()
        self.rows.setSpacing(4)
        self.v.addLayout(self.rows)
        self.kind, self.routine, self.days = QComboBox(), QComboBox(), QComboBox()
        self.value = QLineEdit()
        for box in (self.kind, self.routine, self.days):
            box.setStyleSheet(COMBO_CSS)
        self.value.setStyleSheet(INPUT_CSS)
        for key, text, _ph in self.KINDS:
            self.kind.addItem(text, key)
        for text, d in self.DAYS:
            self.days.addItem(text, d)
        self.add_btn = chip("Añadir", "peach", 90)
        self.v.addWidget(_label("Nuevo disparador", DIM, True))
        self.v.addWidget(self.kind)
        self.v.addWidget(self.value)
        self.v.addWidget(self.days)
        self.v.addWidget(self.routine)
        self.row(self.status, self.add_btn)
        self.kind.activated.connect(lambda _: self._kind_changed())
        self.add_btn.clicked.connect(self.add)
        self._sig = None
        self._refresh_routines()
        self._kind_changed()
        self._refresh()
        self.timer = QTimer(self)
        self.timer.setInterval(4000)
        self.timer.timeout.connect(lambda: self.isVisible() and (self._refresh_routines(), self._refresh()))
        self.timer.start()

    def _kind_changed(self):
        key = self.kind.currentData()
        ph = next((p for k, _t, p in self.KINDS if k == key), "")
        self.value.setVisible(bool(ph))
        self.value.setPlaceholderText(ph)
        self.days.setVisible(key == "time")

    def _refresh_routines(self):
        rs = routines.load()[0]
        have = [self.routine.itemData(i) for i in range(self.routine.count())]
        if have != [r.id for r in rs]:
            self.routine.clear()
            for r in rs:
                self.routine.addItem(r.name, r.id)

    def _refresh(self, force=False):
        ts = triggers.all_triggers()
        sig = [(t["id"], t.get("enabled", True)) for t in ts]
        if sig == self._sig and not force:
            return
        self._sig = sig
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.layout():
                while item.layout().count():
                    w = item.layout().takeAt(0).widget()
                    if w:
                        w.deleteLater()
                item.layout().deleteLater()
            elif item.widget():
                item.widget().deleteLater()
        if not ts:
            self.rows.addWidget(_label("Todavía no hay ningún disparador.", DIM, True))
        for i, t in enumerate(ts, 1):
            h = QHBoxLayout()
            h.setSpacing(8)
            cb = QCheckBox(triggers.describe(t))
            cb.setStyleSheet(CHECK_CSS)
            cb.setChecked(t.get("enabled", True))
            cb.toggled.connect(lambda on, n=i: triggers.set_enabled(str(n), on))
            rm = chip("Quitar", "red", 70)
            rm.clicked.connect(lambda _=False, n=i: self._remove(n))
            h.addWidget(cb, 1)
            h.addWidget(rm)
            self.rows.addLayout(h)

    def _remove(self, n):
        gone = triggers.delete(str(n))
        if gone:
            self.say("Borrado.")
        self._refresh(force=True)

    def add(self):
        if self.routine.count() == 0:
            return self.say("Primero crea una rutina (archivo de rutinas o por voz).", "err")
        kind = self.kind.currentData()
        try:
            t, new = triggers.create(kind, self.routine.currentData(), self.value.text().strip(), days=list(self.days.currentData() or []))
        except triggers.TriggerError as e:
            return self.say(f"✘ {e}", "err")
        self.say("✔ Añadido." if new else "Ya existía.")
        self.value.clear()
        self._refresh(force=True)


class PhoneSection(Section):
    """Avisos al celular con ntfy. Dos modos: el servidor público ntfy.sh, o DIRECTO desde tu PC (Nova lanza su propio servidor ntfy,
    sin servidor externo; Android). Los cambios se aplican al guardar y no hace falta reiniciar."""
    TOGGLES = (("PHONE_WATCH", "Vigilancias cumplidas", True), ("PHONE_REMINDERS", "Recordatorios", True), ("PHONE_TIMERS", "Temporizadores", False),
               ("PHONE_LONG", "Tareas largas de Nova terminadas", True),
               ("PHONE_SCHEDULE", "Con el PC apagado", True))
    progress = Signal(str)

    def __init__(self):
        super().__init__("Avisos al celular (ntfy)",
                         "Instala la app gratuita «ntfy» en tu celular, genera un tema y escanea el QR (o escríbelo a mano en la app). "
                         "El tema funciona como una contraseña: quien lo sepa puede leer tus avisos. Con «Con el PC apagado» marcado, los recordatorios y temporizadores "
                         "se dejan programados en el servidor de ntfy y llegan aunque el PC esté apagado (hasta 3 días antes; el texto espera allí hasta su hora).", "peach")
        saved = self._saved()
        self.mode = QComboBox()
        self.mode.setStyleSheet(COMBO_CSS)
        self.mode.addItem("Servidor público ntfy.sh (Android e iPhone)", "cloud")
        self.mode.addItem("Directo desde mi PC, sin servidor externo (Android)", "local")
        self.mode.setCurrentIndex(1 if saved["NTFY_LOCAL"] == "1" else 0)
        self.v.addWidget(self.mode)
        self.topic = QLineEdit(saved["NTFY_TOPIC"])
        self.topic.setStyleSheet(INPUT_CSS)
        self.topic.setPlaceholderText("Tema (vacío = avisos al celular desactivados)")
        self.gen, self.copy = chip("Generar", "peach", 80), chip("Copiar", "blue", 70)
        self.row(self.topic, self.gen, self.copy)
        self.info = _label("", DIM, True)
        self.v.addWidget(self.info)
        # modo público: servidor y token propios (avanzado)
        self.server = QLineEdit(saved["NTFY_SERVER"])
        self.server.setStyleSheet(INPUT_CSS)
        self.server.setPlaceholderText("Servidor (https://ntfy.sh)")
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setStyleSheet(INPUT_CSS)
        self.token.setPlaceholderText("Token del servidor (solo si el tuyo lo pide)" + (" · ya guardado" if saved["NTFY_TOKEN"] else ""))
        self.cloud_lbl = _label("Servidor y token (avanzado)", DIM)
        for w in (self.cloud_lbl, self.server, self.token):
            self.v.addWidget(w)
        # modo directo: dirección alternativa y servidor
        self.host = QLineEdit(saved["NTFY_LOCAL_HOST"])
        self.host.setStyleSheet(INPUT_CSS)
        self.host.setPlaceholderText("Dirección para el celular (vacío = la de tu red local; o la IP de tu VPN)")
        self.install_btn = chip("Instalar servidor", "mauve")
        self.local_lbl = _label("Solo llega mientras el celular alcance tu PC: misma Wi-Fi, o una VPN tuya (Tailscale, WireGuard) con la dirección de arriba. "
                                "No hay entrega instantánea con servidor propio en iPhone.", DIM, True)
        self.v.addWidget(self.host)
        self.v.addWidget(self.local_lbl)
        self.row(self.status, self.install_btn)
        # QR
        self.qr = QRWidget()
        self.qr.hide()
        self.qr_text = _label("", DIM, True)
        self.qr_text.hide()
        self.v.addWidget(self.qr, 0, Qt.AlignHCenter)
        self.v.addWidget(self.qr_text)
        self.boxes = {}
        for key, text, default in self.TOGGLES:
            cb = QCheckBox("Mandar al celular: " + text.lower())
            cb.setStyleSheet(CHECK_CSS)
            cb.setChecked(saved[key] == "1")
            cb.toggled.connect(lambda _on: self.changed.emit())
            self.v.addWidget(cb)
            self.boxes[key] = cb
        self.qr_btn, self.test_btn = chip("Mostrar QR", "teal"), chip("Enviar prueba", "green")
        self.row(self.qr_btn, self.test_btn, stretch_first=False)
        for w in (self.topic, self.server, self.token, self.host):
            w.textChanged.connect(lambda _: self.changed.emit())
        self.mode.activated.connect(lambda _: (self._sync_mode(), self.changed.emit()))
        self.gen.clicked.connect(lambda: self.topic.setText(phone.new_topic()))
        self.copy.clicked.connect(self._copy)
        self.test_btn.clicked.connect(self.test)
        self.qr_btn.clicked.connect(self.toggle_qr)
        self.install_btn.clicked.connect(self.install_server)
        self.progress.connect(lambda t: self.say(t, "wait"))
        self._sync_mode()

    # ---- estado
    @staticmethod
    def _saved():
        env = envfile.read()
        out = {"NTFY_TOPIC": env.get("NTFY_TOPIC", config.NTFY_TOPIC), "NTFY_SERVER": env.get("NTFY_SERVER", config.NTFY_SERVER),
               "NTFY_TOKEN": env.get("NTFY_TOKEN", config.NTFY_TOKEN), "NTFY_LOCAL": env.get("NTFY_LOCAL", "1" if config.NTFY_LOCAL else "0"),
               "NTFY_LOCAL_HOST": env.get("NTFY_LOCAL_HOST", config.NTFY_LOCAL_HOST)}
        for key, _, default in PhoneSection.TOGGLES:
            out[key] = env.get(key, "1" if default else "0")
        return out

    def _local(self):
        return self.mode.currentData() == "local"

    def _sync_mode(self):
        local = self._local()
        for w in (self.cloud_lbl, self.server, self.token):
            w.setVisible(not local)
        for w in (self.host, self.local_lbl):
            w.setVisible(local)
        self.install_btn.setVisible(local and ntfylocal.binary() is None)
        self.info.setText("Nova lanza el servidor oficial de ntfy en tu PC y la app se conecta directamente a él: ningún servidor externo."
                          if local else "Los avisos pasan por ntfy.sh (o por el servidor que pongas abajo), sin cifrado de extremo a extremo.")
        self.qr.hide()
        self.qr_text.hide()

    def _copy(self):
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(self.topic.text().strip())
        self.say("Tema copiado.")

    def dirty(self):
        s = self._saved()
        return (self.topic.text().strip() != s["NTFY_TOPIC"] or (self.server.text().strip() or "https://ntfy.sh") != s["NTFY_SERVER"]
                or bool(self.token.text().strip()) or ("1" if self._local() else "0") != s["NTFY_LOCAL"]
                or self.host.text().strip() != s["NTFY_LOCAL_HOST"]
                or any(("1" if self.boxes[k].isChecked() else "0") != s[k] for k, _, _ in self.TOGGLES))

    def revert(self):
        s = self._saved()
        self.topic.setText(s["NTFY_TOPIC"])
        self.server.setText(s["NTFY_SERVER"])
        self.host.setText(s["NTFY_LOCAL_HOST"])
        self.token.clear()
        self.mode.setCurrentIndex(1 if s["NTFY_LOCAL"] == "1" else 0)
        for k, _, _ in self.TOGGLES:
            self.boxes[k].setChecked(s[k] == "1")
        self._sync_mode()
        self.say("")

    def _values(self):
        return self.topic.text().strip(), (self.server.text().strip() or "https://ntfy.sh"), self.token.text().strip()

    # ---- guardar
    def _persist(self, topic, server, token, local, host):
        values = {"NTFY_TOPIC": topic, "NTFY_SERVER": server, "NTFY_LOCAL": "1" if local else "0", "NTFY_LOCAL_HOST": host}
        if token:
            values["NTFY_TOKEN"] = token
        for k, _, _ in self.TOGGLES:
            values[k] = "1" if self.boxes[k].isChecked() else "0"
        envfile.set_values(values)
        config.NTFY_TOPIC, config.NTFY_SERVER, config.NTFY_LOCAL, config.NTFY_LOCAL_HOST = topic, server, local, host  # se aplica ya
        if token:
            config.NTFY_TOKEN = token
            self.token.clear()
        for k, _, _ in self.TOGGLES:
            setattr(config, k, values[k] == "1")
        self.changed.emit()

    def apply(self, cb):
        topic, server, token = self._values()
        local, host = self._local(), self.host.text().strip()
        if topic and not phone.valid_topic(topic):
            self.say("✘ El tema no es válido: 8 a 64 letras, números, - o _. Pulsa Generar para crear uno.", "err")
            return cb(False)
        if not local and not phone.server_ok(server):
            self.say("✘ El servidor debe ser https:// (http:// solo en tu red local).", "err")
            return cb(False)
        if host and not re.fullmatch(r"[A-Za-z0-9._:-]{1,253}", host):
            self.say("✘ La dirección para el celular no es válida (una IP o un nombre de dominio).", "err")
            return cb(False)
        if not local:
            self._persist(topic, server, token, False, host)
            ntfylocal.SERVER.stop()
            self.say("✔ Guardado. " + ("Los avisos irán a tu celular." if topic else "Avisos al celular desactivados."))
            return cb(True)
        if not topic:
            self.say("✘ Para el modo directo genera primero un tema.", "err")
            return cb(False)
        self.say("Arrancando el servidor propio…", "wait")

        def done(res):
            if not res[0]:
                self.say(f"✘ {res[1]}" if isinstance(res[1], ntfylocal.LocalError) else f"✘ {type(res[1]).__name__}: {res[1]}", "err")
                self._sync_mode()
                return cb(False)
            self._persist(topic, server, token, True, host)
            self.say(f"✔ Guardado. Servidor propio activo (puerto {config.NTFY_LOCAL_PORT}). Pulsa «Mostrar QR» y escanéalo con el celular.")
            cb(True)
        run_bg(lambda: ntfylocal.SERVER.start(config.NTFY_LOCAL_PORT), done)

    # ---- instalar el servidor, QR y prueba
    def install_server(self):
        self.install_btn.setEnabled(False)
        self.say("Preparando la descarga…", "wait")

        def done(res):
            self.install_btn.setEnabled(True)
            if res[0]:
                self.say("✔ Servidor instalado y verificado.")
            else:
                self.say(f"✘ {res[1]}" if isinstance(res[1], ntfylocal.LocalError) else f"✘ {type(res[1]).__name__}", "err")
            self.install_btn.setVisible(self._local() and ntfylocal.binary() is None)
        run_bg(lambda: ntfylocal.download(self.progress.emit), done)

    def link(self):
        """El enlace ntfy:// que se pone en el QR, según el modo y lo que hay en pantalla. Lanza ValueError con el motivo si falta algo."""
        topic = self.topic.text().strip()
        if not phone.valid_topic(topic):
            raise ValueError("Primero genera un tema (botón Generar).")
        if self._local():
            host = self.host.text().strip() or ntfylocal.lan_ip()
            if not host:
                raise ValueError("No pude averiguar la dirección de tu PC en la red: escríbela en el campo de dirección.")
            return ntfylocal.deep_link(host, config.NTFY_LOCAL_PORT, topic), f"servidor http://{host}:{config.NTFY_LOCAL_PORT} · tema {topic}"
        server = self.server.text().strip() or "https://ntfy.sh"
        u = urllib.parse.urlparse(server)
        if u.hostname in (None, "ntfy.sh"):
            return ntfylocal.cloud_link(topic), f"servidor ntfy.sh · tema {topic}"
        return (f"ntfy://{u.netloc}/{topic}?display=Nova" + ("" if u.scheme == "https" else "&secure=false"), f"servidor {server} · tema {topic}")

    def toggle_qr(self):
        if self.qr.isVisible():
            self.qr.hide()
            self.qr_text.hide()
            return
        try:
            link, manual = self.link()
        except ValueError as e:
            return self.say(str(e), "err")
        self.qr.set_link(link)
        self.qr_text.setText("Escanéalo con la cámara del celular (Android con la app ntfy instalada): se abre la app y se suscribe sola. "
                             "Si no, en la app: + → «Usar otro servidor», y escribe a mano: " + manual)
        self.qr.show()
        self.qr_text.show()

    def test(self):
        topic, server, token = self._values()
        local, port = self._local(), config.NTFY_LOCAL_PORT
        self.test_btn.setEnabled(False)
        self.say("Enviando…", "wait")

        def done(res):
            self.test_btn.setEnabled(True)
            if res[0]:
                return self.say("✔ Enviado. Debería llegar a tu celular en unos segundos.")
            self.say(f"✘ {res[1]}" if isinstance(res[1], (phone.PhoneError, ntfylocal.LocalError)) else f"✘ {type(res[1]).__name__}", "err")

        def job():
            if local:
                ntfylocal.SERVER.start(port)
                return phone.send("Nova", "Hola desde tu asistente 👋 Si ves esto, los avisos funcionan.", tags=["wave"], topic=topic,
                                  server=ntfylocal.SERVER.url, token="")
            return phone.send("Nova", "Hola desde tu asistente 👋 Si ves esto, los avisos funcionan.", tags=["wave"], topic=topic,
                              server=server, token=token or None)
        run_bg(job, done)


class WakeSection(Section):
    cal_msg = Signal(str, bool)  # lo que cuenta la calibración (se emite desde el hilo de la voz)

    def __init__(self, engine=None):
        super().__init__("Nombre y detector",
                         "El detector ligero (Vosk) oye solo el nombre, gasta muy poca CPU y evita falsos avisos. Pruébalo con tu voz antes de usarlo.",
                         "yellow")
        self._saved_words = ", ".join(config.WAKE_WORDS)
        self._saved_engine = config.WAKE_ENGINE if config.WAKE_ENGINE in ("whisper", "vosk") else "whisper"
        self.words = QLineEdit(self._saved_words)
        self.words.setStyleSheet(INPUT_CSS)
        self.words.setPlaceholderText("nova, noba")
        self.engine = QComboBox()
        self.engine.setStyleSheet(COMBO_CSS)
        self.engine.addItem("Whisper (como hasta ahora)", "whisper")
        self.engine.addItem("Detector ligero Vosk", "vosk")
        self.engine.setCurrentIndex(1 if self._saved_engine == "vosk" else 0)
        self._saved_pos = config.WAKE_POSITION
        self.pos = QComboBox()
        self.pos.setStyleSheet(COMBO_CSS)
        self.pos.addItem("Mi nombre al empezar o terminar la frase (menos falsos avisos)", "edges")
        self.pos.addItem("Mi nombre en cualquier parte de la frase", "anywhere")
        self.pos.setCurrentIndex(1 if self._saved_pos == "anywhere" else 0)
        self.pos.activated.connect(lambda _: self.changed.emit())
        self.btn = chip("Probar detector (6 s)", "yellow")
        self.engine_ref = engine
        self.cal_btn = chip("Calibrar mi voz", "green", 150)
        self.ign_btn = chip("Frases ignoradas", "blue", 150)
        self.learned = _label("", DIM, True)
        self.ign = _label("", DIM, True)
        self.v.addWidget(_label("Palabras de activación (separadas por comas)", DIM))
        self.v.addWidget(self.words)
        self.v.addWidget(self.engine)
        self.v.addWidget(_label("Cuándo cuenta el nombre (si se activa sola, deja «al empezar o terminar»)", DIM, True))
        self.v.addWidget(self.pos)
        self.row(self.status, self.btn)
        if engine is not None:  # (el asistente de primer uso no tiene aún la voz en marcha)
            self.v.addWidget(_label("¿No te entiende el nombre? Dilo 5 veces y aprende cómo lo escribe Whisper en tu caso.", DIM, True))
            self.row(self.cal_btn, self.ign_btn, stretch_first=False)
            self.v.addWidget(self.learned)
            self.v.addWidget(self.ign)
            self.cal_btn.clicked.connect(self.calibrate)
            self.ign_btn.clicked.connect(self.show_ignored)
            self.cal_msg.connect(self._cal_msg)
            self._show_learned()
        self.engine.activated.connect(lambda _: self.changed.emit())
        self.words.textChanged.connect(lambda _: self.changed.emit())
        self.btn.clicked.connect(self.test)
        from nova.voice import wake
        ok, why = wake.available()
        if not ok:
            self.say("ℹ El detector ligero aún no está disponible: " + why, "wait")

    def _show_learned(self):
        from nova.voice import wakecal
        names = wakecal.load()
        self.learned.setText(f"Variantes aprendidas: {', '.join(names)}." if names else "")

    def calibrate(self):
        eng = self.engine_ref
        if getattr(eng, "_cal", None):  # segundo clic: cancelar
            eng.cancel_wake_calibration()
            self.cal_btn.setText("Calibrar mi voz")
            return self.say("Calibración cancelada.")
        if not getattr(eng, "listening_started", False):
            return self.say("✘ La voz aún no está en marcha (falta la clave o reiniciar Nova).", "err")
        self.cal_btn.setText("Cancelar")
        eng.start_wake_calibration(5, lambda text, done: self.cal_msg.emit(text, done))

    def _cal_msg(self, text, done):
        self.say(text, "wait" if not done else ("ok" if text.startswith("✔") else "dim"))
        if done:
            self.cal_btn.setText("Calibrar mi voz")
            self._show_learned()

    def show_ignored(self):
        log = list(getattr(self.engine_ref, "wake_log", []))[-8:]
        self.ign.setText("\n".join(f"{time.strftime('%H:%M:%S', time.localtime(t))}  {m}" for t, m in reversed(log))
                         if log else "Todavía no ignoré ninguna frase (solo guardo las últimas 20, en memoria: se borran al cerrar Nova).")

    def _words(self):
        return ", ".join(w.strip().lower() for w in self.words.text().split(",") if w.strip())

    def dirty(self):
        return (self.engine.currentData() != self._saved_engine or (bool(self._words()) and self._words() != self._saved_words)
                or self.pos.currentData() != self._saved_pos)

    def revert(self):
        self.words.setText(self._saved_words)
        self.engine.setCurrentIndex(1 if self._saved_engine == "vosk" else 0)
        self.pos.setCurrentIndex(1 if self._saved_pos == "anywhere" else 0)

    def apply(self, cb):
        values = {"WAKE_ENGINE": self.engine.currentData(), "WAKE_POSITION": self.pos.currentData()}
        config.WAKE_POSITION = self._saved_pos = values["WAKE_POSITION"]  # se lee en cada frase: vale al instante
        if self._words():
            values["WAKE_WORDS"] = self._words()
        envfile.set_values(values)
        self._saved_engine, self._saved_words = values["WAKE_ENGINE"], values.get("WAKE_WORDS", self._saved_words)
        self.needs_restart.emit()
        self.say("✔ Guardado. Se aplica al reiniciar.")
        cb(True)

    def test(self):
        from nova.voice import wake
        from nova.voice.stt import _input_device
        words = [w.strip() for w in self._words().split(",") if w.strip()] or None
        self.btn.setEnabled(False)
        self.say(f"Escuchando… di «{(words or ['nova'])[0]}»", "wait")

        def done(res):
            self.btn.setEnabled(True)
            ok, val = res
            if not ok:
                return self.say(f"✘ {type(val).__name__}: {str(val)[:80]}", "err")
            heard, why = val
            self.say("✔ Te oí. El detector funciona con tu voz." if heard else "✘ " + (why or "No te oí. Acércate al micrófono o prueba otra vez."),
                     "ok" if heard else "err")
        run_bg(lambda: wake.listen_test(6.0, _input_device(), words=words), done)


class OptionsSection(Section):
    ui_changed = Signal()  # cambió una preferencia de la ventana (no del motor): se aplica sin reiniciar
    TOGGLES = (("BARGE_IN", "Poder interrumpirla mientras habla", True, "env"),
               ("IDLE_GAGS", "Trucos del personaje cuando no haces nada", True, "env"),
               ("WATCH", "Vigilancias «avísame cuando…»", True, "env"),
               ("VISION_CLOUD", "Visión en la nube (las capturas salen de tu PC)", True, "env"),
               ("DUCK_MUSIC", "Bajar la música mientras te escucha y habla", True, "env"),
               ("mini_enabled", "Mostrar el botón de modo mini (experimental)", True, "ui"))

    def __init__(self):
        super().__init__("Opciones", "", "green")
        self.boxes = {}
        for key, text, default, kind in self.TOGGLES:
            cb = QCheckBox(text)
            cb.setStyleSheet(CHECK_CSS)
            cb.setChecked(self._saved(key, default, kind))
            cb.toggled.connect(lambda _on: self.changed.emit())
            self.v.addWidget(cb)
            self.boxes[key] = cb
        self.v.addWidget(_label("Adornos a los lados (con la ventana ancha). Se aplica al momento:", DIM, True))
        self.sides = QComboBox()
        for key, text in sides.DESIGNS:
            self.sides.addItem(text, key)
        self.sides.setCurrentIndex(max(0, self.sides.findData(uiprefs.get("sides", sides.DEFAULT))))
        self.sides.activated.connect(self._sides_changed)
        self.v.addWidget(self.sides)
        self.diag = chip("Copiar diagnóstico del modo mini", "blue", 210)
        self.diag.clicked.connect(self._diag)
        self.v.addWidget(self.diag)
        self.icon_fix = chip("Reparar el ícono (barra y buscador)", "blue", 230)
        self.icon_fix.clicked.connect(self._fix_icon)
        self.v.addWidget(self.icon_fix)
        from nova.features import routines
        self.v.addWidget(_label("Rutina al iniciar (se ejecuta la primera vez que abres Nova cada día)", DIM, True))
        self.startup = QComboBox()
        self.startup.setStyleSheet(COMBO_CSS)
        self.startup.addItem("Ninguna", "")
        for r in routines.load()[0]:
            self.startup.addItem(r.name, r.id)
        self._saved_startup = envfile.read().get("STARTUP_ROUTINE", config.STARTUP_ROUTINE)
        self._select_startup()
        self.startup.activated.connect(lambda _: self.changed.emit())
        self.v.addWidget(self.startup)
        self.v.addWidget(_label("Al terminar lo que le pides, Nova…", DIM, True))
        self.follow = QComboBox()
        self.follow.setStyleSheet(COMBO_CSS)
        for key, text in (("voice", "lo dice y pregunta «¿algo más?»"), ("sound", "hace un «ding» corto, sin hablar"), ("off", "no dice nada (solo escucha)")):
            self.follow.addItem(text, key)
        self._saved_follow = envfile.read().get("FOLLOWUP_MODE", config.FOLLOWUP_MODE)
        self._select_follow()
        self.follow.activated.connect(lambda _: self.changed.emit())
        self.v.addWidget(self.follow)

    def _sides_changed(self, _index):
        uiprefs.set(sides=self.sides.currentData())
        self.ui_changed.emit()

    def _diag(self):
        """Copia al portapapeles lo que Hyprland ve y el registro del modo mini, para pegarlo en el chat si falla."""
        from PySide6.QtWidgets import QApplication
        from nova.system import hyprwin
        self.diag.setEnabled(False)
        self.say("Reuniendo datos…", "wait")

        def done(res):
            self.diag.setEnabled(True)
            ok, val = res
            if not ok:
                return self.say(f"✘ {type(val).__name__}: {str(val)[:80]}", "err")
            QApplication.clipboard().setText(val)
            self.say("Diagnóstico copiado: pégalo en el chat.", "ok")
        run_bg(hyprwin.diagnostic, done)

    def _fix_icon(self):
        """Reinstala el ícono y asistente.desktop: lo que leen el buscador de aplicaciones (Super) y la barra de tareas."""
        from nova.ui import branding
        self.icon_fix.setEnabled(False)
        self.say("Reinstalando el ícono…", "wait")

        def done(res):
            self.icon_fix.setEnabled(True)
            ok, val = res
            if not ok:
                return self.say(f"✘ {type(val).__name__}: {str(val)[:80]}", "err")
            self.say("✔ Listo. Cierra y abre Nova para ver el ícono en la barra y en el buscador.", "ok")
        run_bg(branding.repair, done)

    def _select_follow(self):
        i = self.follow.findData(self._saved_follow)
        self.follow.setCurrentIndex(i if i >= 0 else 0)

    def _select_startup(self):
        i = self.startup.findData(self._saved_startup)
        self.startup.setCurrentIndex(i if i >= 0 else 0)

    @staticmethod
    def _saved(key, default, kind):
        if kind == "ui":
            return bool(uiprefs.get(key, default))
        return envfile.read().get(key, "1" if default else "0") == "1"

    def dirty(self):
        return (any(self.boxes[k].isChecked() != self._saved(k, d, kind) for k, _, d, kind in self.TOGGLES)
                or (self.startup.currentData() or "") != self._saved_startup
                or (self.follow.currentData() or "voice") != self._saved_follow)

    def revert(self):
        for k, _, d, kind in self.TOGGLES:
            self.boxes[k].setChecked(self._saved(k, d, kind))
        self._select_startup()
        self._select_follow()

    def apply(self, cb):
        env, ui_changed = {}, False
        for k, _, d, kind in self.TOGGLES:
            now = self.boxes[k].isChecked()
            if now == self._saved(k, d, kind):
                continue
            if kind == "ui":
                uiprefs.set(**{k: now})
                ui_changed = True
            else:
                env[k] = "1" if now else "0"
        if env:
            envfile.set_values(env)
            self.needs_restart.emit()
        chosen = self.startup.currentData() or ""
        if chosen != self._saved_startup:  # solo se lee al arrancar: no hace falta reiniciar para guardarla
            envfile.set_values({"STARTUP_ROUTINE": chosen})
            self._saved_startup = chosen
        mode = self.follow.currentData() or "voice"
        if mode != self._saved_follow:  # se lee en cada turno: vale al instante, sin reiniciar
            envfile.set_values({"FOLLOWUP_MODE": mode})
            config.FOLLOWUP_MODE, config.FOLLOWUP = mode, mode != "off"
            self._saved_follow = mode
        if ui_changed:
            self.ui_changed.emit()
        cb(True)


class _DropZone(QLabel):
    """Un recuadro al que se arrastran archivos desde el gestor de archivos. Emite `dropped(lista de rutas)`."""
    dropped = Signal(list)

    def __init__(self, text):
        super().__init__(text)
        self.setAcceptDrops(True)
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setMinimumHeight(70)
        self._paint(False)

    def _paint(self, hot):
        edge = C["blue"] if hot else "rgba(180,190,254,0.35)"
        bg = "rgba(137,180,250,0.14)" if hot else "rgba(49,50,68,0.55)"
        self.setStyleSheet(f"QLabel{{border:2px dashed {edge};border-radius:14px;background:{bg};color:{C['sub']};font-size:10pt;padding:10px;}}")

    @staticmethod
    def _paths(mime):
        return [u.toLocalFile() for u in mime.urls() if u.isLocalFile()] if mime.hasUrls() else []

    def dragEnterEvent(self, e):
        if self._paths(e.mimeData()):
            e.acceptProposedAction()
            self._paint(True)

    def dragLeaveEvent(self, e):
        self._paint(False)

    def dropEvent(self, e):
        self._paint(False)
        paths = self._paths(e.mimeData())
        if paths:
            e.acceptProposedAction()
            self.dropped.emit(paths)


class CompanionSection(Section):
    """Conexión con el celular por la misma Wi-Fi (API HTTPS + QR de vinculación). Las casillas se guardan con «Guardar»; vincular y quitar celulares es inmediato."""

    def __init__(self, engine=None):
        super().__init__("Celular: control desde tu teléfono",
                         "Maneja temporizadores, recordatorios y notas, pasa archivos y portapapeles y haz búsquedas desde el navegador del celular. Solo funciona "
                         "en tu red local, con HTTPS y una clave distinta por celular (revocable). No da acceso a tu PC más allá de eso.", "teal")
        self.engine_ref = engine
        self._saved_on = bool(config.COMPANION)
        from nova.companion import service as _service
        self._service = _service
        self._saved_service = _service.is_installed()
        outer = self.v
        self.parts = {}

        def part(name):  # lo que sigue se añade a esta pestaña (self.row usa self.v)
            box = self.parts[name] = QWidget()
            self.v = QVBoxLayout(box)
            self.v.setContentsMargins(0, 0, 0, 0)
            self.v.setSpacing(7)
            outer.addWidget(box)
        part("link")
        self.toggle = QCheckBox("Mientras Nova esté abierto")
        self.toggle.setStyleSheet(CHECK_CSS)
        self.toggle.setChecked(self._saved_on and not self._saved_service)
        self.toggle.stateChanged.connect(lambda _: self.changed.emit())
        self.svc = QCheckBox("Siempre activo (servicio)")
        self.svc.setStyleSheet(CHECK_CSS)
        self.svc.setChecked(self._saved_service)
        self.svc.stateChanged.connect(self._svc_changed)
        self.v.addWidget(self.toggle)
        self.v.addWidget(self.svc)
        self.v.addWidget(_label("«Siempre activo» deja el servidor funcionando aunque Nova esté cerrada: así ves tus temporizadores, recordatorios y notas desde el celular "
                                "en cualquier momento (con el PC encendido).", DIM, True))
        self.toggle.setEnabled(not self._saved_service)
        self.pair_btn = chip("Vincular un celular", "green", 170)
        self.pair_btn.clicked.connect(self.pair)
        self.refresh_btn = chip("Actualizar lista", "blue", 150)
        self.refresh_btn.clicked.connect(self.refresh_devices)
        self.app_btn = chip("Descargar la app", "blue", 100)
        self.app_btn.clicked.connect(self.show_app_qr)
        self.refresh_btn.setText("Actualizar")
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        for btn in (self.pair_btn, self.app_btn, self.refresh_btn):
            btn.setMinimumWidth(100)
            btn.setMaximumWidth(16777215)
            buttons.addWidget(btn, 1)  # a lo ancho de la columna, del mismo tamaño que el selector de abajo
        self.v.addLayout(buttons)
        self.app_qr = QRWidget(232)
        self.app_qr.hide()
        self.v.addWidget(self.app_qr, 0, Qt.AlignHCenter)
        self.app_info = _label("", DIM, True)
        self.app_info.hide()
        self.v.addWidget(self.app_info)
        self.qr = QRWidget(232)
        self.qr.hide()
        self.v.addWidget(self.qr, 0, Qt.AlignHCenter)
        self.pair_info = _label("", DIM, True)
        self.v.addWidget(self.pair_info)
        self.v.addWidget(_label("Cuando el celular me mande un archivo:", DIM, True))
        self.on_receive = QComboBox()
        for text, key in (("Avisarme con una notificación (con botón «Abrir»)", "aviso"), ("Abrir el archivo directamente", "abrir"),
                          ("Abrir su carpeta", "carpeta"), ("No hacer nada", "nada")):
            self.on_receive.addItem(text, key)
        self.on_receive.setCurrentIndex(max(0, self.on_receive.findData(config.COMPANION_ON_RECEIVE)))
        self.on_receive.activated.connect(self._on_receive_changed)  # (se aplica al momento, como vincular un celular)
        self.v.addWidget(self.on_receive)
        self.v = outer
        self.v.addWidget(self.status)
        self.v = self.parts["link"].layout()
        self.devs_box = QVBoxLayout()
        self.devs_box.setSpacing(4)
        self.v.addLayout(self.devs_box)
        self.events = _label("", DIM, True)
        self.v.addWidget(self.events)
        self.hint = _label(f"Si el celular no llega a conectar, abre el puerto {config.COMPANION_PORT}: «sudo ufw allow {config.COMPANION_PORT}/tcp» "
                           f"(ufw) o «sudo firewall-cmd --permanent --add-port={config.COMPANION_PORT}/tcp && sudo firewall-cmd --reload» (firewalld).", DIM, True)
        self.v.addWidget(self.hint)
        self.v = outer
        self.show_part("link")
        self._expires = 0.0
        self.tick = QTimer(self)
        self.tick.timeout.connect(self._countdown)
        self.refresh_devices()

    # ---- guardar / descartar
    def _svc_changed(self, _):
        on = self.svc.isChecked()
        self.toggle.setEnabled(not on)
        if on:
            self.toggle.setChecked(False)  # el servicio ya cubre «mientras Nova esté abierto»
        self.changed.emit()

    def dirty(self):
        return (self.toggle.isChecked() != (self._saved_on and not self._saved_service)) or self.svc.isChecked() != self._saved_service

    def revert(self):
        self.svc.setChecked(self._saved_service)
        self.toggle.setChecked(self._saved_on and not self._saved_service)

    def apply(self, cb):
        want_service, on = self.svc.isChecked(), self.toggle.isChecked() and not self.svc.isChecked()
        eng = self.engine_ref
        envfile.set_values({"COMPANION": "1" if on else "0"})  # con el servicio, Nova no abre su propio servidor (no competir por el puerto)
        config.COMPANION = on
        if eng is not None:
            ok, msg = eng.companion_enable(on)  # si hay servicio, esto no hace nada; si lo quitamos, queda apagado
            if not ok:
                self.toggle.setChecked(self._saved_on)
                self.say(f"✘ {msg}", "err")
                return cb(False)
        self._saved_on = on or want_service

        def finish(res):
            good, text = res[1] if res[0] else (False, f"{type(res[1]).__name__}")
            if not good:
                self.svc.setChecked(self._saved_service)
                self.say(f"✘ {text}", "err")
            else:
                self._saved_service = want_service
                self.say("✔ " + ("Servicio instalado: el celular funciona aunque Nova esté cerrada." if want_service else
                                 ("Conexión del celular activada." if on else "Conexión del celular desactivada.")), "ok")
            if not (on or want_service):
                self._hide_qr()
            self.refresh_devices()
            cb(good)
        if want_service != self._saved_service:
            run_bg(self._service.install if want_service else self._service.remove, finish)
        else:
            finish((True, (True, "")))

    # ---- archivos
    def _pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Archivos para el celular")
        if paths:
            self.send_files(paths)

    def send_files(self, paths):
        from nova.companion import cli, server
        self.say("Enviando…", "wait")
        running = bool(self._co() or server.is_running(config.COMPANION_PORT) or self._saved_service)

        def done(res):
            if not res[0]:
                return self.say(f"✘ No pude enviarlo ({type(res[1]).__name__}).", "err")
            ok, bad = res[1]
            names = ", ".join(d.name for d in ok[:3]) + (f" y {len(ok) - 3} más" if len(ok) > 3 else "")
            if ok and not bad:
                text = f"✔ Enviado al celular: {names}. Aparece solo en la app (pestaña Archivos)."
                if not running:
                    return self.say(text + " ⚠ El servidor del celular está apagado: actívalo arriba y pulsa Guardar para que pueda bajarlo.", "wait")
                return self.say(text, "ok")
            if ok:
                return self.say(f"✔ Enviado: {names}. ✘ {bad[0]}", "wait")
            self.say(f"✘ {bad[0]}", "err")
        run_bg(lambda: cli.send_files(paths), done)

    def _on_receive_changed(self, _):
        key = self.on_receive.currentData()
        envfile.set_values({"COMPANION_ON_RECEIVE": key})
        config.COMPANION_ON_RECEIVE = key
        self.say("✔ Hecho.", "ok")

    # ---- vincular
    def _co(self):
        co = getattr(self.engine_ref, "companion", None)
        return co if getattr(co, "running", False) is True else None  # (tolerante: en las pruebas el motor puede ser un doble)

    def pair(self):
        from nova.companion import server
        if not (self._co() or server.is_running(config.COMPANION_PORT)):
            return self.say("✘ El servidor no está en marcha: marca «Mientras Nova esté abierto» o «Siempre activo», pulsa Guardar y espera un par de segundos.", "err")
        try:
            p = server.pairing()
            self.app_qr.hide()
            self.app_info.hide()
            self.qr.set_link(p["link"])
        except Exception as e:  # noqa: BLE001 - sin el módulo qrcode, o sin red
            return self.say(f"✘ No pude crear el QR ({type(e).__name__}: {str(e)[:60]}). Prueba: ./run.sh --pair", "err")
        self._expires = p["expires"]
        self.qr.show()
        self.say("")
        self._countdown()
        self.tick.start(1000)

    def _countdown(self):
        left = int(self._expires - time.time())
        if left <= 0:
            return self._hide_qr()
        self.pair_info.setText(f"Escanea el QR con la cámara del celular (en la misma Wi-Fi). Vale una sola vez y caduca en {left // 60}:{left % 60:02d}. "
                               "Si el navegador avisa del certificado, es el de Nova: acéptalo.")
        if time.time() % 4 < 1:
            self.refresh_devices()  # cuando el celular se vincula, aparece en la lista (y el QR deja de servir)

    def _hide_qr(self):
        self.tick.stop()
        self.qr.hide()
        self.pair_info.setText("")

    # ---- lista de celulares
    def refresh_devices(self):
        from nova.companion import store
        while self.devs_box.count():
            w = self.devs_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        devs = store.devices()
        from nova.companion import server
        co = self._co()
        external = (not co) and server.is_running(config.COMPANION_PORT)
        ip = server.lan_ip() or "127.0.0.1"
        head = (f"Activo en https://{ip}:{co.port} (mientras Nova esté abierto)" if co else
                f"Activo en https://{ip}:{config.COMPANION_PORT} (servicio: funciona aunque Nova esté cerrada)" if external else
                "Apagado (marca una opción y guarda para activarlo)")
        self.devs_box.addWidget(_label(head + (f" · {len(devs)} celular(es) vinculado(s)" if devs else " · ninguno vinculado todavía"), DIM, True))
        for d in devs:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            seen = time.strftime("%d/%m %H:%M", time.localtime(d["last_seen"])) if d.get("last_seen") else "sin usar"
            h.addWidget(_label(f"📱 {d['name']} · visto {seen}", DIM, True), 1)
            b = chip("Quitar", "red", 80)
            b.clicked.connect(lambda _=False, did=d["id"]: self._revoke(did))
            h.addWidget(b)
            self.devs_box.addWidget(row)
        ev = list(store.EVENTS)[-4:]
        self.events.setText("\n".join(f"{time.strftime('%H:%M', time.localtime(t))}  {who}: {what}" for t, who, what in reversed(ev)))

    def show_part(self, name):
        for key, box in self.parts.items():
            box.setVisible(key == name)

    def show_app_qr(self):
        """Muestra (u oculta) el QR con la descarga de la última app publicada en GitHub."""
        if not self.app_info.isHidden():
            self.app_qr.hide()
            self.app_info.hide()
            return
        from nova.companion import appdownload
        self._hide_qr()
        self.pair_info.setText("")
        self.app_info.setText("Buscando la última versión…")
        self.app_info.show()

        def done(res):
            self.app_btn.setEnabled(True)
            if not res[0]:
                self.app_info.setText("✘ No pude preparar el enlace.")
                return
            link, text = res[1]
            self.app_qr.set_link(link)
            self.app_qr.show()
            self.app_info.setText(text)
        self.app_btn.setEnabled(False)
        run_bg(appdownload.latest, done)

    def _revoke(self, did):
        from nova.companion import store
        if store.revoke(did):
            self.say("✔ Celular quitado: ya no puede conectarse.", "ok")
        self.refresh_devices()


class CloudSection(Section):
    """La nube: un buzón cifrado y gratuito en la cuenta de Cloudflare de la persona (ver nova/companion/cfsetup.py). Todo guiado, sin terminal."""
    progress = Signal(str)

    def __init__(self):
        super().__init__("Nube: tu agenda en el celular desde cualquier red",
                         "Mira tus recordatorios, temporizadores y notas en el celular sin estar en tu Wi-Fi ni con el PC encendido, y crea recordatorios desde allí. "
                         "Es gratis: el buzón vive en TU cuenta de Cloudflare y todo va cifrado (ni Cloudflare puede leer tu agenda).", "mauve")
        from nova.companion import cloud
        self._cloud = cloud
        self.info = _label("", DIM, True)
        self.v.addWidget(self.info)
        # ---- ya configurada: comprobar, actualizar, apagar
        self.test_btn = chip("Probar", "green", 90)
        self.test_btn.clicked.connect(self._test)
        self.edit_btn = chip("Actualizar o cambiar claves…", "blue", 220)
        self.edit_btn.clicked.connect(lambda: self.steps.setVisible(self.steps.isHidden()))
        self.off_btn = chip("Apagar la nube", "red", 140)
        self.off_btn.clicked.connect(self._off)
        self.manage = QWidget()
        mh = QVBoxLayout(self.manage)
        mh.setContentsMargins(0, 0, 0, 0)
        mh.setSpacing(7)
        for b in (self.test_btn, self.edit_btn, self.off_btn):
            mh.addWidget(b, 0, Qt.AlignLeft)
        self.v.addWidget(self.manage)
        # ---- los tres pasos
        self.steps = QWidget()
        sv = QVBoxLayout(self.steps)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(7)
        sv.addWidget(_label("① Entra en Cloudflare y crea tu llave. El botón la deja preparada con los permisos justos: en esa página baja y pulsa "
                            "«Continue to summary» y «Create Token», y copia la llave que te muestra.", DIM, True))
        self.key_btn = chip("① Crear mi llave en Cloudflare", "blue", 250)
        self.key_btn.clicked.connect(lambda: open_url(self._cfsetup().token_url()))
        self.signup_btn = chip("No tengo cuenta: crear una gratis", "mauve", 270)
        self.signup_btn.clicked.connect(lambda: open_url(self._cfsetup().SIGNUP_URL))
        sv.addWidget(self.key_btn, 0, Qt.AlignLeft)
        sv.addWidget(self.signup_btn, 0, Qt.AlignLeft)
        sv.addWidget(_label("② Pega aquí la llave. Se usa solo durante este paso: Nova no la guarda.", DIM, True))
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setStyleSheet(INPUT_CSS)
        self.key.setPlaceholderText("Llave de Cloudflare")
        sv.addWidget(self.key)
        self.account = QComboBox()
        self.account.hide()
        sv.addWidget(self.account)
        self.new_keys = QCheckBox("Cambiar también las claves")
        self.new_keys.setStyleSheet(CHECK_CSS)
        sv.addWidget(self.new_keys)
        self.new_keys_help = _label("Márcalo si perdiste un celular: los demás reciben las claves nuevas solos cuando te vean en tu Wi-Fi.", DIM, True)
        sv.addWidget(self.new_keys_help)
        self.go_btn = chip("③ Crear mi buzón", "green", 190)
        self.go_btn.clicked.connect(self._go)
        sv.addWidget(self.go_btn, 0, Qt.AlignLeft)
        self.v.addWidget(self.steps)
        self.v.addWidget(self.status)
        self.progress.connect(lambda m: self.say(m, "wait"))
        self._confirm_off = False
        self.refresh()

    def _cfsetup(self):
        from nova.companion import cfsetup
        return cfsetup

    def refresh(self):
        on = self._cloud.configured()
        cfg = self._cloud.load() or {}
        self.info.setText(f"✔ Nube activa: {cfg.get('url')}\nTu celular la recibe solo la próxima vez que lo abras en tu Wi-Fi." if on else
                          "Todavía no está configurada. Son tres pasos y unos dos minutos.")
        self.manage.setVisible(on)
        self.steps.setVisible(not on)
        self.new_keys.setVisible(on)
        self.new_keys_help.setVisible(on)
        self.go_btn.setText("③ Actualizar mi buzón" if on else "③ Crear mi buzón")
        self.go_btn.setFixedWidth(max(190, QFontMetrics(self.go_btn.font()).horizontalAdvance(self.go_btn.text()) + 34))
        self._confirm_off = False
        self.off_btn.setText("Apagar la nube")

    # ---- crear / actualizar
    def _go(self):
        key = self.key.text().strip()
        if not key:
            return self.say("✘ Pega primero la llave de Cloudflare (paso ②).", "err")
        account = self.account.currentData() if not self.account.isHidden() else None
        new_keys = not self.new_keys.isHidden() and self.new_keys.isChecked()
        self.go_btn.setEnabled(False)
        self.say("Empezando…", "wait")
        run_bg(lambda: self._cloud.setup_with_cloudflare(key, progress=self.progress.emit, account_id=account, new_keys=new_keys), self._done)

    def _done(self, res):
        from nova.companion import cfsetup
        self.go_btn.setEnabled(True)
        ok, val = res
        if ok:
            self.key.clear()  # la llave de Cloudflare ya no hace falta
            self.account.hide()
            self.new_keys.setChecked(False)
            self.refresh()
            if val["ready"]:
                return self.say("✔ Listo. Abre la app del celular una vez en tu Wi-Fi y recibirá la nube sola. Ya puedes borrar la llave en Cloudflare.", "ok")
            return self.say("✔ Creado. Cloudflare aún está activando la dirección (puede tardar un par de minutos): Nova subirá la agenda sola cuando conteste.", "ok")
        if isinstance(val, cfsetup.NeedAccount):
            self.account.clear()
            for a in val.accounts:
                self.account.addItem(a["name"], a["id"])
            self.account.show()
            return self.say("Tu llave ve varias cuentas de Cloudflare: elige en cuál va el buzón y pulsa el botón otra vez.", "wait")
        if isinstance(val, cfsetup.SetupError):
            return self.say(f"✘ {val}", "err")
        self.say(f"✘ No pude terminar ({type(val).__name__}). Prueba otra vez o usa ./run.sh --cloud setup.", "err")

    # ---- probar / apagar
    def _test(self):
        self.test_btn.setEnabled(False)
        self.say("Comprobando el buzón…", "wait")
        run_bg(self._cloud.remote_status, self._tested)

    def _tested(self, res):
        self.test_btn.setEnabled(True)
        ok, st = res
        if not ok:
            return self.say(f"✘ {type(st).__name__}", "err")
        if not st["reachable"]:
            return self.say(f"✘ {st['error'] or 'El buzón no contesta.'}", "err")
        when = time.strftime("%d/%m %H:%M", time.localtime(st["updated_at"])) if st["updated_at"] else "todavía ninguna"
        if not st["commands_ok"]:
            return self.say(f"⚠ El buzón contesta (última copia: {when}) pero es de una versión antigua: pulsa «Actualizar o cambiar claves…» y «Actualizar mi buzón».", "wait")
        self.say(f"✔ El buzón contesta. Última copia que subió este PC: {when}.", "ok")

    def _off(self):
        if not self._confirm_off:  # dos pulsaciones: es lo único destructivo de esta pantalla
            self._confirm_off = True
            self.off_btn.setText("¿Seguro? Pulsa otra vez")
            return
        self._cloud.turn_off()
        self.refresh()
        self.say("✔ Nube apagada en este PC. Los celulares se olvidarán de ella cuando te vean en tu Wi-Fi. (El buzón sigue en tu Cloudflare; bórralo allí si quieres.)", "ok")


class BackupSection(Section):
    """Copia de seguridad en un .zip: tus notas, recordatorios, memoria, rutinas y ajustes. Las claves solo van si lo marcas."""

    def __init__(self):
        super().__init__("Copia de seguridad", "Guarda tus notas, recordatorios, memoria, rutinas y ajustes en un solo archivo, "
                         "para no perder nada al reinstalar o cambiar de distro.", "teal")
        self.keys = QCheckBox("Incluir mis claves (trátala como contraseña)")
        self.keys.setStyleSheet(CHECK_CSS)
        self.v.addWidget(self.keys)
        self.go_export = chip("Guardar copia…", "green", 140)
        self.go_export.clicked.connect(self._export)
        self.go_import = chip("Restaurar una copia…", "blue", 170)
        self.go_import.clicked.connect(self._import)
        self.row(self.go_export, self.go_import, stretch_first=False)
        self.v.addWidget(self.status)

    def _export(self):
        import time
        from nova.core import backup
        name = f"nova-copia-{time.strftime('%Y%m%d')}.zip"
        path, _ = QFileDialog.getSaveFileName(self, "Guardar copia de seguridad", str(Path.home() / name), "Copia de Nova (*.zip)")
        if not path:
            return
        with_keys = self.keys.isChecked()
        self.say("Guardando…", "wait")

        def done(res):
            ok, val = res
            if not ok:
                return self.say(f"✘ {val}", "err")
            self.say(f"✔ Guardada en {val[0]}" + ("" if with_keys else " (sin claves)"), "ok")
        run_bg(lambda: backup.export(path, with_keys), done)

    def _import(self):
        from nova.core import backup
        path, _ = QFileDialog.getOpenFileName(self, "Restaurar copia de seguridad", str(Path.home()), "Copia de Nova (*.zip)")
        if not path:
            return
        self.say("Restaurando…", "wait")

        def done(res):
            ok, val = res
            if not ok:
                return self.say(f"✘ {val}", "err")
            names, safe = val
            self.say(f"✔ Restaurado ({len(names)} archivos)." + (f" Lo anterior quedó en {safe}." if safe else ""), "ok")
            self.needs_restart.emit()
        run_bg(lambda: backup.restore(path), done)


class RestartBanner(GlassCard):
    def __init__(self, engine=None):
        super().__init__(14, tint="yellow")
        self.engine = engine
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 8, 10, 8)
        h.addWidget(_label("Hay cambios que se aplican al reiniciar.", "color:#f9e2af;font-size:10pt;", True), 1)
        self.btn = chip("Reiniciar ahora", "yellow")
        h.addWidget(self.btn)
        self.btn.clicked.connect(lambda: appctl.restart(self.engine))
        self.hide()


# ───────────────────────── páginas ─────────────────────────
class LeaveBar(GlassCard):
    """Aviso dentro de Ajustes cuando te vas con cambios sin guardar (sin ventanas emergentes, que Hyprland pondría en mosaico)."""

    def __init__(self):
        super().__init__(14, tint="yellow")
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 9, 12, 10)
        v.setSpacing(7)
        v.addWidget(_label("Tienes cambios sin guardar. ¿Quieres guardarlos?", "color:#f9e2af;font-size:10.5pt;font-weight:600;", True))
        h = QHBoxLayout()
        h.setSpacing(8)
        self.save, self.discard, self.stay = chip("Guardar", "green"), chip("Descartar", "red"), chip("Seguir editando", "blue")
        for b in (self.save, self.discard, self.stay):
            h.addWidget(b)
        h.addStretch()
        v.addLayout(h)
        self.hide()


def _norm(text):
    return "".join(c for c in unicodedata.normalize("NFD", (text or "").lower()) if unicodedata.category(c) != "Mn")


class Cat:
    """Una categoría de Ajustes: una tarjeta en la pantalla de inicio y una página con sus secciones."""

    def __init__(self, key, title, icon, accent, blurb, sections, keywords, status):
        self.key, self.title, self.icon, self.accent, self.blurb = key, title, icon, accent, blurb
        self.sections, self.keywords, self.status = sections, keywords, status


class CategoryCard(_Hover):
    """Tarjeta de la pantalla de inicio de Ajustes: icono, nombre y cómo está ahora (✔ listo, ⚠ falta algo). Un punto amarillo avisa de cambios sin guardar."""

    def __init__(self, cat):
        super().__init__()
        self.cat, self.text, self.kind, self.unsaved = cat, "", "dim", False
        self.setMinimumHeight(104)
        self.setToolTip(cat.blurb)

    def set_status(self, text, kind="dim", unsaved=False):
        self.text, self.kind, self.unsaved = text, kind, unsaved
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = QRectF(self.rect()).adjusted(1, 1 + (0 if self.isDown() else -self._h * 1.5), -1, -1)
        a = QColor(C[self.cat.accent])
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, qc(a, 28 + 36 * self._h))
        g.setColorAt(1, qc(a, 8 + 20 * self._h))
        p.setBrush(g)
        p.setPen(QPen(qc(a, 55 + 120 * self._h), 1))
        p.drawRoundedRect(r, 16, 16)
        # icono en una baldosa redondeada del color de la categoría (la misma forma que en las cabeceras)
        tile = QRectF(r.left() + 14, r.top() + 12, 34, 34)
        p.setPen(QPen(qc(a, 90), 1))
        p.setBrush(qc(a, 55))
        p.drawRoundedRect(tile, 11, 11)
        draw_icon(p, self.cat.icon, tile.adjusted(8, 8, -8, -8), qc(a.lighter(130)), 2.0)
        if self.unsaved:  # cambios sin guardar
            p.setBrush(qc("yellow"))
            p.drawEllipse(QRectF(r.right() - 22, r.top() + 12, 10, 10))
        else:
            p.setPen(QPen(qc("text", 120 + int(100 * self._h)), 1.8, Qt.SolidLine, Qt.RoundCap))
            x, y = r.right() - 20, r.top() + 22
            p.drawLine(int(x), int(y - 5), int(x + 5), int(y))
            p.drawLine(int(x + 5), int(y), int(x), int(y + 5))
        p.setPen(qc("text"))
        p.setFont(font(10.5, QFont.DemiBold))
        fm = QFontMetrics(p.font())
        p.drawText(QRectF(r.left() + 14, r.top() + 52, r.width() - 24, 22), Qt.AlignVCenter | Qt.AlignLeft, fm.elidedText(self.cat.title, Qt.ElideRight, int(r.width() - 28)))
        p.setPen(qc({"ok": "green", "warn": "peach"}.get(self.kind, "sub")))
        p.setFont(font(8.5))
        fm2 = QFontMetrics(p.font())
        p.drawText(QRectF(r.left() + 14, r.top() + 74, r.width() - 24, 22), Qt.AlignVCenter | Qt.AlignLeft, fm2.elidedText(self.text, Qt.ElideRight, int(r.width() - 28)))
        p.end()


class CatTab(_Hover):
    """Botón redondo con el icono de un tema, para saltar de un tema a otro sin pasar por el inicio. El del tema actual va resaltado."""

    def __init__(self, cat):
        super().__init__()
        self.cat, self.current = cat, False
        self.setFixedSize(40, 40)
        self.setToolTip(cat.title)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing)
        a = QColor(C[self.cat.accent])
        r = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        p.setBrush(qc(a, (95 if self.current else 28) + int(50 * self._h)))
        p.setPen(QPen(qc(a), 2.0) if self.current else Qt.NoPen)
        p.drawRoundedRect(r, 13, 13)
        draw_icon(p, self.cat.icon, r.adjusted(8, 8, -8, -8), qc(a.lighter(140) if self.current else a.lighter(115)), 1.9)
        p.end()


class SettingsPage(QWidget):
    """Ajustes en dos niveles: una pantalla de inicio con tarjetas por tema (y buscador) y, al pulsar una, su página con las secciones.
    Guardar y Listo están siempre arriba; los cambios sin guardar se marcan con un punto en la tarjeta."""
    closed = Signal()
    wizard_requested = Signal()
    toast = Signal(str)
    ui_changed = Signal()
    HOME_SUB = "Elige qué quieres ajustar"

    def __init__(self, engine=None):
        super().__init__()
        self._pending = self._stay = None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(8)
        self.head = head = PageHeader("gear", "Ajustes", self.HOME_SUB, "mauve")
        self.back = chip("← Volver", "mauve", 100)  # siempre a la vista en las páginas de cada tema
        self.back.setToolTip("Volver a la lista de temas (también: Esc o el botón «atrás» del ratón)")
        self.back.hide()
        self.title_lbl = head.title
        self.save_btn = chip("Guardar", "green", 80)
        self.save_btn.hide()
        self.done = done = chip("Listo", "blue", 70)  # en el inicio: salir de Ajustes
        for b in (self.back, self.save_btn, done):
            head.right.addWidget(b)
        v.addWidget(head)
        self.leave_bar = LeaveBar()
        v.addWidget(self.leave_bar)
        self.banner = RestartBanner(engine)
        v.addWidget(self.banner)
        self.switcher = QWidget()  # iconos de todos los temas: saltar de uno a otro sin volver al inicio
        self.switcher_l = QHBoxLayout(self.switcher)
        self.switcher_l.setContentsMargins(2, 0, 2, 0)
        self.switcher_l.setSpacing(4)
        self.switcher.hide()
        v.addWidget(self.switcher)
        self.stack = QStackedWidget()
        v.addWidget(self.stack, 1)
        self.footer = QWidget()  # abajo de cada tema: la salida más obvia
        fl = QHBoxLayout(self.footer)
        fl.setContentsMargins(2, 2, 2, 4)
        self.back_bottom = chip("← Volver a Ajustes", "mauve", 150)
        self.save_back = chip("Guardar y volver", "green", 140)
        self.save_back.hide()
        fl.addWidget(self.back_bottom)
        fl.addStretch()
        fl.addWidget(self.save_back)
        self.footer.hide()
        v.addWidget(self.footer)

        self.options = OptionsSection()
        self.updates = UpdatesSection()
        self.sections = [KeySection(), ProviderSection(), MicSection(), WakeSection(engine), VoiceSection(engine), CitySection(), MusicSection(), AgendaSection(),
                         TriggersSection(), PhoneSection(), CompanionSection(engine), CloudSection(), BackupSection(), self.updates, self.options]
        s = self.sections
        self.cats = [
            Cat("claves", "Claves y modelos", "lock", "blue", "Tus claves gratuitas (Groq, Gemini) y cuál responde primero.", [s[0], s[1]],
                "clave api groq gemini modelo proveedor orden inteligencia token", self._st_keys),
            Cat("voz", "Voz y audio", "mic", "teal", "Micrófono, el nombre con el que la despiertas y su voz.", [s[2], s[3], s[4]],
                "voz microfono audio nombre despertar wake detector piper hablar sonido entrada", self._st_voice),
            Cat("lugar", "Ciudad y agenda", "globe", "mauve", "Tu ciudad (clima) y tu calendario con avisos antes de cada evento.", [s[5], s[7]],
                "ciudad clima ubicacion calendario agenda ics eventos buenos dias", self._st_place),
            Cat("musica", "Música", "music", "pink", "En qué reproductor suena la música que pides y cuál controlan pausa y siguiente.", [s[6]],
                "musica reproductor spotify player canciones cancion", self._st_music),
            Cat("auto", "Automatización", "bolt", "yellow", "Rutinas que se lanzan solas cuando pasa algo (hora, wifi, cargador…).", [s[8]],
                "automatizacion disparadores rutinas triggers eventos wifi cargador monitor hora", self._st_auto),
            Cat("celular", "Avisos al celular", "send", "green", "Notificaciones a tu móvil con ntfy, control por tu Wi-Fi y tu agenda en la nube.", [s[9], s[10], s[11]],
                "celular telefono movil avisos notificaciones ntfy recordatorios temporizadores qr vincular app wifi archivos portapapeles companion nube cloudflare buzon sincronizar agenda", self._st_phone),
            Cat("update", "Actualizaciones", "sparkle", "peach", "Buscar e instalar versiones nuevas de Nova desde GitHub.", [s[13]],
                "actualizaciones actualizar version github git novedades", self._st_update),
            Cat("opciones", "Ventana y opciones", "sliders", "blue", "Modo mini, interrupciones, vigilancias, ícono, avisos al terminar y copia de seguridad.", [s[14], s[12]],
                "ventana mini opciones icono diagnostico interrumpir vigilancias barra ding algo mas terminar copia seguridad exportar importar respaldo backup", self._st_options),
        ]
        for sec in s:
            sec.needs_restart.connect(self.banner.show)
            sec.toast.connect(self.toast.emit)
            sec.changed.connect(self._refresh)
        self.options.ui_changed.connect(self.ui_changed.emit)

        # ---- inicio: buscador + tarjetas
        self.home_area, hbox = _scroll()
        self.stack.addWidget(self.home_area)
        self.search = QLineEdit()
        self.search.setStyleSheet(INPUT_CSS)
        self.search.setPlaceholderText("Buscar un ajuste…  (voz, clave, música, ciudad…)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._open_first)
        hbox.insertWidget(0, self.search)
        self.grid = QGridLayout()
        self.grid.setSpacing(10)
        gw = QWidget()
        gw.setLayout(self.grid)
        hbox.insertWidget(1, gw)
        self.nomatch = _label("Nada coincide con tu búsqueda.", DIM)
        self.nomatch.hide()
        hbox.insertWidget(2, self.nomatch)
        again = chip("Repetir el asistente de primer uso", "mauve")
        again.clicked.connect(self.wizard_requested.emit)
        hbox.insertWidget(3, again, 0, Qt.AlignLeft)
        self.cards, self.pages = {}, {}
        for cat in self.cats:
            card = CategoryCard(cat)
            card.clicked.connect(lambda _=False, k=cat.key: self.open_category(k))
            self.cards[cat.key] = card
            # ---- página de la categoría
            area, box = _scroll()
            box.insertWidget(0, _label(cat.blurb, DIM, True))
            for i, sec in enumerate(cat.sections, 1):
                box.insertWidget(i, sec)
            if cat.key == "celular":
                self._phone_tabs(box, *cat.sections)
            self.stack.addWidget(area)
            self.pages[cat.key] = area
        self.tabs = {}
        for cat in self.cats:
            tab = CatTab(cat)
            tab.clicked.connect(lambda _=False, k=cat.key: self.open_category(k))
            self.switcher_l.addWidget(tab)
            self.tabs[cat.key] = tab
        self.switcher_l.addStretch()
        self._filter("")
        self.refresh_cards()

        done.clicked.connect(lambda: self.request_leave(self.closed.emit))
        self.back.clicked.connect(self.go_home)
        self.back_bottom.clicked.connect(self.go_home)
        self.save_back.clicked.connect(lambda: self.save_all(lambda ok: self.go_home() if ok else None))
        self.save_btn.clicked.connect(self.save_all)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self._escape, context=Qt.WidgetWithChildrenShortcut)
        self.leave_bar.save.clicked.connect(self._leave_save)
        self.leave_bar.discard.clicked.connect(self._leave_discard)
        self.leave_bar.stay.clicked.connect(self._leave_stay)

    def _phone_tabs(self, box, ntfy, wifi, cloud):
        """El tema del celular en pestañas: solo se ve lo que elijas, en vez de una columna larguísima."""
        views = (("send", "Vincular", wifi, "link"), ("bolt", "Avisos", ntfy, None), ("globe", "Nube", cloud, None))
        self.phone_bar = SegmentBar([(icon, name, sec) for icon, name, sec, _ in views])

        def show(i):
            _, _, chosen, part = views[i]
            for sec in (ntfy, wifi, cloud):
                sec.setVisible(sec is chosen)
            if part:
                wifi.show_part(part)
        self.phone_bar.changed.connect(show)
        box.insertWidget(1, self.phone_bar)
        show(0)

    # ---- navegación
    @property
    def area(self):
        """El área desplazable de la página que se está viendo."""
        return self.stack.currentWidget()

    def _chrome(self, key):
        """Lo que se ve según dónde estés: en el inicio, «Listo»; dentro de un tema, «← Volver», los iconos de temas y la salida de abajo."""
        detail = key is not None
        self.back.setVisible(detail)
        self.done.setVisible(not detail)
        self.switcher.setVisible(detail)
        self.footer.setVisible(detail)
        for k, tab in self.tabs.items():
            tab.current = k == key
            tab.update()
        self.save_back.setVisible(detail and self.dirty())

    def open_category(self, key):
        cat = next(c for c in self.cats if c.key == key)
        self.stack.setCurrentWidget(self.pages[key])
        self.title_lbl.setText(cat.title)
        self.head.tile.set_icon(cat.icon, cat.accent)
        self.head.set_subtitle("")  # la descripción del tema ya va arriba de su página
        self._chrome(key)
        self.pages[key].verticalScrollBar().setValue(0)

    def go_home(self):
        self.stack.setCurrentWidget(self.home_area)
        self.title_lbl.setText("Ajustes")
        self.head.tile.set_icon("gear", "mauve")
        self.head.set_subtitle(self.HOME_SUB)
        self._chrome(None)
        self.refresh_cards()

    def _escape(self):
        """Esc: dentro de un tema, vuelve al inicio; en el inicio, borra la búsqueda."""
        if self.current_category():
            self.go_home()
        elif self.search.text():
            self.search.clear()

    def mousePressEvent(self, e):
        if e.button() == Qt.BackButton and self.current_category():  # el botón «atrás» del ratón
            self.go_home()
            return e.accept()
        super().mousePressEvent(e)

    def current_category(self):
        cur = self.stack.currentWidget()
        return next((k for k, a in self.pages.items() if a is cur), None)

    def _filter(self, text):
        """Deja solo las tarjetas que coinciden con lo escrito (en el nombre, la descripción o las palabras clave)."""
        q = _norm(text).split()
        shown = [c for c in self.cats if all(w in _norm(f"{c.title} {c.blurb} {c.keywords}") for w in q)]
        while self.grid.count():
            self.grid.takeAt(0)
        for i, c in enumerate(shown):
            self.grid.addWidget(self.cards[c.key], i // 2, i % 2)
            self.cards[c.key].show()
        for c in self.cats:
            if c not in shown:
                self.cards[c.key].hide()
        self.nomatch.setVisible(not shown)
        self._visible_cats = shown

    def _open_first(self):
        if len(self._visible_cats) >= 1 and self.stack.currentWidget() is self.home_area:
            self.open_category(self._visible_cats[0].key)

    # ---- estado de cada tarjeta (todo barato: sin red ni procesos)
    @staticmethod
    def _st_keys():
        g, m = bool(config.GROQ_API_KEY), bool(config.GEMINI_API_KEY)
        return (f"Groq {'✔' if g else '—'} · Gemini {'✔' if m else '—'}", "ok" if g else "warn") if g or m else ("Falta tu clave gratuita", "warn")

    @staticmethod
    def _st_voice():
        return f"«{config.WAKE_WORDS[0]}» · " + (config.AUDIO_INPUT_DEVICE or "mic estándar"), "dim"

    @staticmethod
    def _st_place():
        from nova.features import briefing
        city = briefing.saved_place_name().split(",")[0].strip()  # la que Nova usa de verdad (la que elegiste), no solo la del .env
        return f"{city or 'Sin ciudad'} · {'calendario conectado' if config.ICS_URL else 'sin calendario'}", "ok" if city else "warn"

    @staticmethod
    def _st_music():
        from nova.system import players
        c = players.chosen()
        return (c["label"], "ok") if c else (f"Automático ({players.tile_label()})", "dim")

    @staticmethod
    def _st_auto():
        try:
            n = len(triggers.all_triggers())
        except Exception:
            n = 0
        return (f"{n} disparador{'es' if n != 1 else ''}", "ok") if n else ("Ninguno todavía", "dim")

    @staticmethod
    def _st_phone():
        from nova.companion import cloud
        return ("Conectado", "ok") if (phone.configured() or cloud.configured()) else ("Sin configurar", "dim")

    def _st_update(self):
        info = getattr(self.updates, "info", None)
        if info is not None and info.state == "available":
            return "⬆ Hay una versión nueva", "warn"
        return "Buscar versiones nuevas", "dim"

    @staticmethod
    def _st_options():
        return ("Modo mini: " + ("sí" if uiprefs.get("mini_enabled", True) is not False else "no")), "dim"

    def refresh_cards(self):
        for c in self.cats:
            try:
                text, kind = c.status()
            except Exception:
                text, kind = "", "dim"
            self.cards[c.key].set_status(text, kind, any(sec.dirty() for sec in c.sections))

    def dirty(self):
        return any(sec.dirty() for sec in self.sections)

    def _refresh(self):
        self.save_btn.setVisible(self.dirty())
        self.save_back.setVisible(bool(self.current_category()) and self.dirty())
        self.refresh_cards()

    def save_all(self, then=None):
        def done(ok):
            self._refresh()
            self.toast.emit("Cambios guardados" if ok else "No se pudo guardar todo: revisa los mensajes en rojo")
            if then:
                then(ok)
        apply_sections(self.sections, done)

    def request_leave(self, go, stay=None):
        """Salir de Ajustes hacia `go`. Con cambios sin guardar pregunta antes; `stay` se llama si decides seguir editando."""
        if not self.dirty():
            return go()
        self._pending, self._stay = go, stay
        self.leave_bar.show()
        self.area.verticalScrollBar().setValue(0)

    def _leave_save(self):
        go, stay = self._pending, self._stay
        self.leave_bar.hide()

        def after(ok):
            if ok and go:
                go()
            elif stay:
                stay()
        self._pending = self._stay = None
        self.save_all(after)

    def _leave_discard(self):
        go = self._pending
        self.leave_bar.hide()
        self._pending = self._stay = None
        for sec in self.sections:
            sec.revert()
        self._refresh()
        if go:
            go()

    def _leave_stay(self):
        stay = self._stay
        self.leave_bar.hide()
        self._pending = self._stay = None
        if stay:
            stay()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh_cards()


class Wizard(QWidget):
    """Asistente de primer uso: claves → (orden de APIs) → micrófono → voz → ciudad → reproductor de música → extras → listo. Cada paso se puede omitir salvo conseguir una clave."""
    finished = Signal(bool)  # True si hay que reiniciar para aplicar lo elegido

    KEYS, ORDER, MIC, VOICE, CITY, MUSIC, EXTRAS, DONE = range(8)
    STEPS = (("Conecta tus claves gratis", "Nova piensa con modelos gratuitos. Pega tu clave de Groq (la principal) y, si quieres, la de Gemini (el respaldo): "
                                           "cada una se comprueba sola al pegarla. «Obtener ↗» te lleva a conseguirla gratis."),
             ("¿Cuál usa primero?", "Con las dos claves puedes elegir cuál responde primero y cuál toma el relevo si llega a su límite gratuito."),
             ("¿Te oye bien?", "Elige tu micrófono, pruébalo y, si quieres, activa el detector ligero del nombre."),
             ("Elige su voz", "Puedes cambiarla cuando quieras desde ⚙ Ajustes."),
             ("¿Dónde vives?", "Para decirte el clima y darte el resumen cada mañana."),
             ("¿Qué reproductor usas?", "Nova controla cualquier reproductor que esté sonando. Elige el tuyo (los que detecta aparecen en la lista) o escribe uno si no sale; "
                                        "el botón de música y «abre mi reproductor» lo usarán."),
             ("Más cosas (opcional)", "Tu calendario (para «qué tengo mañana» y avisos antes de cada evento) y algunas opciones. Todo se puede cambiar luego en ⚙ Ajustes."),
             ("Todo listo", ""))

    STEP_LOOK = (("lock", "blue"), ("bolt", "yellow"), ("mic", "teal"), ("volume", "pink"), ("globe", "mauve"), ("music", "pink"), ("sparkle", "peach"),
                 ("sparkle", "green"))

    def __init__(self, engine=None):
        super().__init__()
        self.engine, self.restart = engine, False
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(9)
        self.progress = ProgressSteps()
        self.step_lbl = _label("", "color:#94e2d5;font-size:9.5pt;font-weight:600;")
        self.title = _label("", "color:#cdd6f4;font-size:15pt;font-weight:800;")
        self.sub = _label("", DIM, True)
        self.step_tile = IconTile("lock", 44, "teal")
        top = QHBoxLayout()
        top.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(self.step_lbl)
        col.addWidget(self.title)
        top.addWidget(self.step_tile, 0, Qt.AlignVCenter)
        top.addLayout(col, 1)
        v.addWidget(self.progress)
        v.addLayout(top)
        v.addWidget(self.sub)
        self.stack = QStackedWidget()
        self.pages, self.step_sections = [], []
        # el paso «orden de APIs» solo tiene sentido con las dos claves; el resto se muestran siempre
        self._visible = [lambda: True, lambda: KeySection.have_saved("groq") and KeySection.have_saved("gemini")] + [lambda: True] * 6
        for content in (lambda: [KeySection()], lambda: [ProviderSection()], lambda: [MicSection(), WakeSection()], lambda: [VoiceSection(engine)],
                        lambda: [CitySection()], lambda: [MusicSection()], lambda: [AgendaSection(), OptionsSection()], lambda: []):
            page = QWidget()
            pv = QVBoxLayout(page)
            pv.setContentsMargins(0, 0, 0, 0)
            pv.setSpacing(8)
            secs = content()
            for sec in secs:
                sec.needs_restart.connect(self._need_restart)
                pv.addWidget(sec)
            self.step_sections.append(secs)
            pv.addStretch()
            self.stack.addWidget(page)
            self.pages.append(page)
        self.final = _label("", "color:#cdd6f4;font-size:10.5pt;", True)
        self.pages[-1].layout().insertWidget(0, self.final)
        area, box = _scroll()
        box.insertWidget(0, self.stack)
        v.addWidget(area, 1)
        nav = QHBoxLayout()
        self.back, self.skip, self.next = chip("Atrás", "blue", 70), chip("Omitir", "sub", 70), chip("Siguiente", "green", 110)
        nav.addWidget(self.back)
        nav.addStretch()
        nav.addWidget(self.skip)
        nav.addWidget(self.next)
        v.addLayout(nav)
        self.back.clicked.connect(lambda: self.go(self._prev_of(self.stack.currentIndex())))
        self.skip.clicked.connect(lambda: self.go(self._next_of(self.stack.currentIndex())))
        self.next.clicked.connect(self.advance)
        self.go(0)

    def _need_restart(self):
        self.restart = True

    # ---- pasos visibles (el de «orden de APIs» se salta si no hay dos claves)
    def _vis(self):
        return [j for j in range(len(self.STEPS)) if self._visible[j]()]

    def _next_of(self, i):
        return next((j for j in self._vis() if j > i), len(self.STEPS) - 1)

    def _prev_of(self, i):
        return next((j for j in reversed(self._vis()) if j < i), 0)

    @staticmethod
    def _have_any_key():
        return KeySection.have_saved("groq") or KeySection.have_saved("gemini")

    def go(self, i):
        i = max(0, min(i, len(self.STEPS) - 1))
        vis = self._vis()
        if i not in vis:
            i = self._next_of(i)
        self.stack.setCurrentIndex(i)
        title, sub = self.STEPS[i]
        last = i == len(self.STEPS) - 1
        self.step_lbl.setText(f"PASO {vis.index(i) + 1} DE {len(vis)}")
        self.progress.set(vis.index(i), len(vis))
        icon, accent = self.STEP_LOOK[i]
        self.step_tile.set_icon(icon, accent)
        self.title.setText(title)
        self.sub.setText(sub)
        self.sub.setVisible(bool(sub))
        self.back.setVisible(i != vis[0])
        # sin ninguna clave Nova no puede funcionar: en ese paso no se puede omitir
        self.skip.setVisible(not last and not (i == self.KEYS and not self._have_any_key()))
        if last:
            self.final.setText(self.summary() + "\n\nPrueba con: «Nova, ¿qué hora es?», «pon un temporizador de 5 minutos», «¿qué hay en mi pantalla?» o «buenos días».\n\n"
                               + ("Para aplicar lo que elegiste, Nova se reinicia ahora." if self.restart else "No hace falta reiniciar: ya está activo."))
            self.next.label = "Reiniciar y empezar" if self.restart else "Empezar"
            self.next.setFixedWidth(max(120, QFontMetrics(self.next.font()).horizontalAdvance(self.next.label) + 34))
        else:
            self.next.label = "Siguiente"
            self.next.setFixedWidth(110)
        self.next.update()

    def summary(self):
        """Lo que quedó configurado, para la última pantalla (lee lo guardado en el .env, que es lo que Nova usará)."""
        env = envfile.read()
        get = lambda k, d="": env.get(k) or getattr(config, k, d) or d
        groq, gem = bool(get("GROQ_API_KEY")), bool(get("GEMINI_API_KEY"))
        mic = get("AUDIO_INPUT_DEVICE")
        voice = os.path.splitext(os.path.basename(str(get("PIPER_MODEL"))))[0]
        city = ""
        try:
            from nova.features import briefing
            city = json.loads(briefing.PLACE_PATH.read_text(encoding="utf-8")).get("name", "")
        except Exception:
            city = get("CITY")
        row = lambda ok, text: ("✔ " if ok else "– ") + text
        from nova.system import players
        chosen = players.chosen()
        music = chosen["label"] if chosen else (f"automático ({players.tile_label()})" if players.effective() else "ninguno detectado (puedes escribir uno en Ajustes)")
        lines = [row(groq, "Groq (principal)" if groq else "Groq: sin clave"), row(gem, "Gemini (respaldo)" if gem else "Gemini: sin clave (opcional)")]
        if groq and gem:
            first = {"groq": "Groq", "gemini": "Gemini"}.get(str(get("PROVIDER_PRIMARY")).lower(), "automático")
            lines.append(f"✔ Responde primero: {first}")
        lines += [row(True, f"Micrófono: {mic or 'el predeterminado del sistema'}"), row(bool(voice), f"Voz: {voice or 'sin elegir'}"),
                  row(bool(city), f"Ciudad: {city}" if city else "Ciudad: sin elegir (para el clima)"),
                  row(True, f"Reproductor de música: {music}"),
                  row(bool(get("ICS_URL")), "Calendario conectado" if get("ICS_URL") else "Calendario: sin conectar (opcional)")]
        return "\n".join(lines)

    def advance(self):
        i = self.stack.currentIndex()
        if i < len(self.STEPS) - 1:  # lo elegido en este paso se guarda al pulsar Siguiente (con «Omitir» no se guarda)
            if i == self.KEYS and not self._have_any_key() and not self.step_sections[i][0].dirty():
                self.step_sections[i][0].say("Pega al menos una clave para continuar: «Obtener ↗» te lleva a conseguirla gratis.", "err")
                return
            self.next.setEnabled(False)

            def done(ok):
                self.next.setEnabled(True)
                if ok:
                    self.go(self._next_of(i))
            return apply_sections(self.step_sections[i], done)
        uiprefs.set(onboarded=True)
        self.finished.emit(self.restart)
        if self.restart:
            QTimer.singleShot(150, lambda: appctl.restart(self.engine))
