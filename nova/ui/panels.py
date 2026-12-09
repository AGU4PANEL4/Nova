"""Paneles de la ventana: temporizadores (anillos), controles rápidos (tarjetas) y memoria (buscador)."""
import json
import re
import threading
import time

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from nova.features import notes
from nova.system import players
from nova.ui import uiprefs
from nova.ui.arrange import TileGroup, decode
from nova.ui.editmode import BAND, EditCover, SectionFrame
from nova.features import routines
from nova.ai import tools
from nova.features import watches
from nova.system import sysmon
from nova.ai.memory import MEMORY
from nova.core.timeparse import parse_duration  # noqa: F401  (vive aparte para poder usarlo sin Qt)
from nova.ui.ui_kit import (C, ChipButton, EmptyState, Equalizer, FancySlider, GlassCard, GlassInput, Glyph, IconButton, InfoPill, PageHeader,
                    RingGauge, Tile, font)

ENTRY = ("QLineEdit{background:rgba(205,214,244,0.06);border:1px solid rgba(205,214,244,0.16);border-radius:16px;"
         "padding:8px 14px;color:#cdd6f4;font-size:10pt;}"
         "QLineEdit:focus{border:1px solid #89b4fa;background:rgba(137,180,250,0.08);}")
LABEL = "color:#cdd6f4;font-size:10pt;"
DIM = "color:#7f849c;font-size:9pt;"
ACCENTS = ["mauve", "blue", "teal", "pink", "peach", "green"]

def fmt_clock(sec):
    m, s = divmod(max(0, int(sec)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_human(sec):
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    return " ".join(x for x in (f"{h} h" if h else "", f"{m} min" if m else "", f"{s} s" if s and not h else "") if x) or "0 s"


class _Bg(QObject):
    done = Signal(str, str)  # etiqueta, resultado


_bg = None


def bg():
    global _bg
    if _bg is None:
        _bg = _Bg()
    return _bg


def run_async(tag, name, args=None):
    """Ejecuta una herramienta fuera del hilo de la ventana y devuelve el resultado por señal."""
    b = bg()
    threading.Thread(target=lambda: b.done.emit(tag, tools.run_tool(name, json.dumps(args or {}))), daemon=True).start()


def _label(text="", style=LABEL, wrap=False):
    l = QLabel(text)
    l.setStyleSheet(style)
    l.setWordWrap(wrap)
    return l


def _scroll():
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QScrollArea.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setStyleSheet("QScrollArea{background:transparent;}QWidget#inner{background:transparent;}"
                       "QScrollBar:vertical{width:6px;background:transparent;}"
                       "QScrollBar::handle:vertical{background:#45475a;border-radius:3px;}"
                       "QScrollBar::add-line,QScrollBar::sub-line{height:0;}")
    inner = QWidget()
    inner.setObjectName("inner")
    box = QVBoxLayout(inner)
    box.setContentsMargins(0, 0, 4, 0)
    box.setSpacing(10)
    box.addStretch()
    area.setWidget(inner)
    return area, box


def urgency(left):
    return ("red", "pink") if left < 10 else ("peach", "yellow") if left < 60 else ("blue", "mauve")


# ───────────────────────────── temporizadores ─────────────────────────────
class TimersPanel(QWidget):
    ring, count, toast, happy = Signal(str), Signal(int), Signal(str), Signal()

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(10)
        v.addWidget(PageHeader("timer", "Timers", "Cuenta atrás con aviso: toca un atajo o escribe el tuyo", "blue"))
        chips = QHBoxLayout()
        chips.setSpacing(6)
        for label, secs in (("1 min", 60), ("5 min", 300), ("10 min", 600), ("25 min", 1500), ("1 h", 3600)):
            c = ChipButton(f"+ {label}")
            c.clicked.connect(lambda _=False, s=secs, l=label: self.add(s, f"Temporizador de {l}"))
            chips.addWidget(c)
        v.addLayout(chips)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("ej: 7m té · 1h30 horno · 45s")
        self.entry.setStyleSheet(ENTRY)
        self.entry.returnPressed.connect(self.add_custom)
        go = IconButton("plus", 38, filled=True, accent="blue", tip="Iniciar")
        go.clicked.connect(self.add_custom)
        row.addWidget(self.entry, 1)
        row.addWidget(go)
        v.addLayout(row)

        self.hero = GlassCard(22, tint="blue")
        hl = QHBoxLayout(self.hero)
        hl.setContentsMargins(14, 12, 16, 12)
        hl.setSpacing(14)
        self.gauge = RingGauge(138, 11)
        col = QVBoxLayout()
        col.setSpacing(3)
        self.h_title = _label("", "color:#cdd6f4;font-size:13pt;font-weight:600;", True)
        self.h_sub = _label("", DIM)
        self.h_end = _label("", "color:#a6adc8;font-size:9pt;")
        self.h_cancel = IconButton("close", 30, tip="Cancelar este temporizador")
        col.addStretch()
        col.addWidget(self.h_title)
        col.addWidget(self.h_sub)
        col.addWidget(self.h_end)
        col.addSpacing(6)
        col.addWidget(self.h_cancel, 0, Qt.AlignLeft)
        col.addStretch()
        hl.addWidget(self.gauge)
        hl.addLayout(col, 1)
        v.addWidget(self.hero)

        self.area, self.box = _scroll()
        v.addWidget(self.area, 1)
        self.rows, self.known, self.first_seen, self._n, self._hero_unit = {}, {}, {}, -1, None
        self.h_cancel.clicked.connect(lambda: self._hero_unit and self.cancel(self._hero_unit))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(250)

    def add_custom(self):
        secs, msg = parse_duration(self.entry.text())
        if secs <= 0:
            self.toast.emit("Escribe una duración, ej: 7m té")
            return
        self.entry.clear()
        self.add(secs, msg or f"Temporizador de {fmt_human(secs)}")

    def add(self, seconds, message):
        try:
            tools.timer_add(seconds, message)
        except Exception as e:
            self.toast.emit(f"No pude crear el temporizador ({type(e).__name__})")
            return
        self.toast.emit(f"⏱ {fmt_human(seconds)} · {message}")
        self.happy.emit()
        self.refresh()

    def cancel(self, unit):
        tools.timer_cancel_unit(unit)
        self.known.pop(unit, None)
        self.refresh()

    def refresh(self):
        now = time.time()
        active = {t["unit"]: t for t in tools.timers_active()}
        for unit, t in list(self.known.items()):
            if unit not in active:
                del self.known[unit]
                if t["fire_at"] <= now + 0.6:  # llegó a cero (y no fue cancelado)
                    self.ring.emit(t["message"])
        self.known.update(active)
        items = list(active.items())
        # tarjeta principal: el que termina primero
        if items:
            unit, t = items[0]
            total = t.get("total") or max(1.0, t["fire_at"] - self.first_seen.setdefault(unit, now))
            left = t["fire_at"] - now
            a, b = urgency(left)
            self.gauge.set(left / total, fmt_clock(left), "restante", a, b)
            self.h_title.setText(t["message"])
            self.h_sub.setText(f"de {fmt_human(total)}")
            self.h_end.setText("Suena a las " + time.strftime("%H:%M", time.localtime(t["fire_at"])))
            self._hero_unit = unit
        else:
            self.gauge.set(0, "—", "sin timers", dim=True)
            self.h_title.setText("Sin temporizadores")
            self.h_sub.setText("Toca un atajo de arriba, escribe uno\no dile a Nova «pon un temporizador».")
            self.h_end.setText("")
            self._hero_unit = None
        self.h_cancel.setVisible(bool(items))
        # el resto, en tarjetas compactas
        rest = dict(items[1:])
        for unit in list(self.rows):
            if unit not in rest:
                self.rows.pop(unit)["w"].deleteLater()
        for i, (unit, t) in enumerate(rest.items()):
            total = t.get("total") or max(1.0, t["fire_at"] - self.first_seen.setdefault(unit, now))
            if unit not in self.rows:
                self.rows[unit] = self._make_row(unit)
                self.box.insertWidget(i, self.rows[unit]["w"])
            r, left = self.rows[unit], t["fire_at"] - now
            a, b = urgency(left)
            r["msg"].setText(t["message"])
            r["left"].setText(fmt_clock(left))
            r["ring"].set(left / total, "", "", a, b)
        if len(items) != self._n:
            self._n = len(items)
            self.count.emit(self._n)

    def _make_row(self, unit):
        w = GlassCard(16)
        h = QHBoxLayout(w)
        h.setContentsMargins(10, 8, 10, 8)
        h.setSpacing(10)
        ring, msg, left = RingGauge(40, 5), _label(), _label("", "color:#f5e0dc;font-size:12pt;font-weight:600;")
        x = IconButton("close", 28, tip="Cancelar")
        x.clicked.connect(lambda _=False, u=unit: self.cancel(u))
        h.addWidget(ring)
        h.addWidget(msg, 1)
        h.addWidget(left)
        h.addWidget(x)
        return {"w": w, "msg": msg, "left": left, "ring": ring}


# ───────────────────────────── controles rápidos ─────────────────────────────
class ControlPanel(QWidget):
    toast = Signal(str)
    routine = Signal(str)  # id de la rutina pulsada
    ask = Signal(str, str) # (pregunta, modo) para mirar un área de la pantalla elegida con el ratón (botones de pantalla)

    def __init__(self):
        super().__init__()
        self.editing, self._undo, self.covers, self._placed = False, [], {}, []  # modo editar: deshacer, capas de agarre, secciones a la vista
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 2, 0, 0)
        self.main = QWidget()
        outer.addWidget(self.main)
        mainv = QVBoxLayout(self.main)
        mainv.setContentsMargins(0, 0, 0, 0)
        mainv.setSpacing(6)
        self.head = PageHeader("sliders", "Control", self.SUB_NORMAL, "teal")
        self.edit_title = self.head.subtitle  # al editar, el subtítulo de la cabecera dice qué se puede hacer
        self.btn_edit = ChipButton("✎ Editar", "mauve")
        self.btn_edit.setFixedWidth(max(QFontMetrics(self.btn_edit.font()).horizontalAdvance(t) for t in ("✎ Editar", "✓ Listo")) + 40)
        self.btn_edit.setToolTip("Cambia el orden, oculta lo que no uses y elige el diseño, directamente sobre el panel")
        self.btn_edit.clicked.connect(lambda: self.set_editing(not self.editing))
        self.head.right.addWidget(self.btn_edit)
        mainv.addWidget(self.head)
        self.editbar = self._build_editbar()
        mainv.addWidget(self.editbar)
        self.area, self.box = _scroll()
        mainv.addWidget(self.area, 1)
        self.box.takeAt(0)  # sin estiramiento al final: las tarjetas van arriba

        def slider_card(icon, title, accent):
            card = GlassCard(18)
            v = QVBoxLayout(card)
            v.setContentsMargins(14, 10, 14, 8)
            v.setSpacing(2)
            top = QHBoxLayout()
            top.setSpacing(8)
            glyph, name, val = Glyph(icon, 18, accent), _label(title, "color:#cdd6f4;font-size:10pt;font-weight:600;"), _label("—", DIM)
            top.addWidget(glyph)
            top.addWidget(name)
            top.addStretch()
            top.addWidget(val)
            sl = FancySlider(accent)
            v.addLayout(top)
            v.addWidget(sl)
            return card, top, glyph, val, sl

        self.routine_box = QVBoxLayout()  # se rellena con las rutinas de routines.toml (ver _refresh_routines)
        self.routine_box.setSpacing(6)
        rw = QWidget()
        rw.setLayout(self.routine_box)
        self._routine_sig = None

        card, top, self.vol_glyph, self.vol_val, self.vol = slider_card("volume", "Volumen", "blue")
        self.mute = IconButton("volume_off", 28, tip="Silenciar / activar sonido")
        self.mute.clicked.connect(lambda: run_async("vol", "volume", {"action": "toggle_mute"}))
        top.addWidget(self.mute)
        vol_card = card
        card, _, _, self.bri_val, self.bri = slider_card("sun", "Brillo", "yellow")
        bri_card = card

        media = GlassCard(18, tint="pink")
        mv = QHBoxLayout(media)
        mv.setContentsMargins(12, 10, 12, 10)
        mv.setSpacing(12)
        self.art = _ArtBox()
        info = QVBoxLayout()
        info.setSpacing(1)
        self.m_title = _label("Sin reproductor activo", "color:#cdd6f4;font-size:10.5pt;font-weight:600;")
        self.m_artist = _label(f"Abre {players.tile_label()} o un vídeo", DIM)
        ctrl = QHBoxLayout()
        ctrl.setSpacing(8)
        self.b_prev, self.b_play, self.b_next = IconButton("prev", 32), IconButton("play", 40, filled=True, accent="pink"), IconButton("next", 32)
        for b, act in ((self.b_prev, "previous"), (self.b_play, "play-pause"), (self.b_next, "next")):
            b.clicked.connect(lambda _=False, a=act: run_async("media", "media", {"action": a}))
            ctrl.addWidget(b)
        ctrl.addStretch()
        info.addWidget(self.m_title)
        info.addWidget(self.m_artist)
        info.addSpacing(4)
        info.addLayout(ctrl)
        mv.addWidget(self.art)
        mv.addLayout(info, 1)

        grid = QGridLayout()
        grid.setSpacing(8)
        tiles = (("captura", "camera", "Captura", "blue", ("act", "screenshot", {})), ("region", "region", "Región", "mauve", ("act", "screenshot", {"region": True})),
                 ("bloquear", "lock", "Bloquear", "red", ("act", "system_power", {"action": "lock"})), ("estado", "chart", "Estado", "green", ("act", "system_status", {})),
                 ("web", "globe", "Web", "teal", ("act", "open_app", {"name": "navegador"})), ("terminal", "terminal", "Terminal", "peach", ("act", "open_app", {"name": "terminal"})),
                 ("archivos", "folder", "Archivos", "yellow", ("act", "open_app", {"name": "archivos"})),
                 ("musica", "music", players.tile_label(), "pink", ("act", "open_app", {"name": "reproductor"})),
                 ("mirar", "search", "Mirar área", "teal", ("ask", "¿Qué hay en esta zona de la pantalla?", "visual")),
                 ("leer", "chat", "Leer área", "blue", ("ask", "Lee y resume el texto de esta zona de la pantalla", "visual")),
                 ("traducir", "globe", "Traducir área", "mauve", ("ask", "Traducir el texto de un área de la pantalla", "translate")),
                 ("copiar", "send", "Copiar texto", "green", ("ask", "Copiar el texto de un área de la pantalla", "copy")),
                 ("responder", "sparkle", "Responder área", "pink", ("ask", "Redactar una respuesta al mensaje de un área de la pantalla", "reply")))
        self.atajos = TileGroup("tile", 4)
        self.atajos.grid = grid
        self.rutinas = TileGroup("routine", 3, prefix="rutina:")
        self.tiles, self.grid = self.atajos.tiles, grid
        for tid, icon, label, accent, call in tiles:
            t = Tile(icon, label, accent)
            if call[0] == "ask":
                t.clicked.connect(lambda _=False, q=call[1], m=call[2]: (self.toast.emit("👁 Elige el área con el ratón (Esc cancela)"), self.ask.emit(q, m)))
            else:
                t.clicked.connect(lambda _=False, c=call: run_async(*c))
            if call[0] == "act" and call[2].get("name") == "reproductor":
                self.player_tile = t  # su etiqueta sigue al reproductor que elijas en Ajustes
            self.tiles[tid] = t
            self.atajos.order.append(tid)
        self.default_tiles = list(self.atajos.order)
        gw = QWidget()
        gw.setLayout(grid)
        self.atajos.container = gw
        raw = {"rutinas": rw, "volumen": vol_card, "brillo": bri_card, "reproductor": media, "atajos": gw}
        self.sections = {sid: SectionFrame(w, self.SECTION_ACCENT[sid]) for sid, w in raw.items()}
        names = dict(self.SECTION_NAMES)
        for sid, frame in self.sections.items():  # las que llevan atajos dentro solo se agarran por la cabecera: los atajos siguen siendo agarrables
            self.covers[("section", sid)] = EditCover(frame, self, "section", sid, names[sid], self.SECTION_ACCENT[sid], band=BAND,
                                                       cover_all=sid not in ("atajos", "rutinas"), sizable=True)
        for tid, tile in self.tiles.items():
            self.covers[("tile", tid)] = EditCover(tile, self, "tile", tid, accent=tile.accent)
        for sid in self.DEFAULT_SECTIONS:
            self.box.addWidget(self.sections[sid])
        self.empty_hint = _label("Todo está oculto. Pulsa ✎ Editar para volver a mostrar cosas.", DIM, wrap=True)
        self.empty_hint.hide()
        self.box.addWidget(self.empty_hint)
        self.box.addStretch()
        self._rows = []  # (fila, [secciones]): dos secciones de medio ancho seguidas van en la misma fila
        self._load_layout()
        self._setup_drops()
        self._esc = QShortcut(QKeySequence(Qt.Key_Escape), self.main, activated=lambda: self.set_editing(False), context=Qt.WidgetWithChildrenShortcut)
        self._esc.setEnabled(False)
        self.relayout()

        self._vol_t, self._bri_t = QTimer(self), QTimer(self)
        for t, fn in ((self._vol_t, lambda: run_async("vol", "volume", {"action": "set", "percent": self.vol.value()})),
                      (self._bri_t, lambda: run_async("bri", "brightness", {"action": "set", "percent": self.bri.value()}))):
            t.setSingleShot(True)
            t.timeout.connect(fn)
        self.vol.valueChanged.connect(lambda x: (self.vol_val.setText(f"{x}%"), self._vol_t.start(180)))
        self.bri.valueChanged.connect(lambda x: (self.bri_val.setText(f"{x}%"), self._bri_t.start(600)))
        self.poll = QTimer(self)
        self.poll.timeout.connect(lambda: run_async("media", "media", {"action": "status"}))
        self._bri_checked = False
        bg().done.connect(self._done)

    # ───────────── diseño del panel: qué se ve, en qué orden y de qué ancho (se cambia con «✎ Editar», sobre el propio panel) ─────────────
    # Diseño por defecto («Compacta»): el reproductor arriba y volumen y brillo lado a lado, para no tener todo en una sola columna larga
    DEFAULT_SECTIONS = ("reproductor", "volumen", "brillo", "rutinas", "atajos")
    DEFAULT_SIZES = {"volumen": "half", "brillo": "half"}
    PRESETS = {
        "compacta": (("reproductor", "volumen", "brillo", "rutinas", "atajos"), {"volumen": "half", "brillo": "half"}),
        "columnas": (("volumen", "brillo", "rutinas", "atajos", "reproductor"), {"volumen": "half", "brillo": "half", "rutinas": "half", "atajos": "half"}),
        "clasica": (("rutinas", "volumen", "brillo", "reproductor", "atajos"), {}),
    }
    SECTION_NAMES = (("rutinas", "Rutinas"), ("volumen", "Volumen"), ("brillo", "Brillo"), ("reproductor", "Reproductor"), ("atajos", "Atajos rápidos"))

    SUB_NORMAL, SUB_EDIT = "Volumen, brillo y atajos del equipo", "Editando: arrastra, oculta o cambia el diseño"
    SECTION_ACCENT = {"rutinas": "mauve", "volumen": "blue", "brillo": "yellow", "reproductor": "pink", "atajos": "teal"}

    @property
    def tile_order(self):
        return self.atajos.order

    @tile_order.setter
    def tile_order(self, value):
        self.atajos.order = value

    @staticmethod
    def hidden():
        return set(uiprefs.get("control_hidden", []) or [])

    @classmethod
    def sizes(cls):
        """Secciones a medio ancho. Sin elegir nunca (None), las de por defecto; si las pusiste todas a ancho completo ({}), ninguna."""
        d = uiprefs.get("control_sizes")
        d = dict(cls.DEFAULT_SIZES) if d is None else d
        return {k: v for k, v in d.items() if v == "half"}

    def is_half(self, sid):
        return sid in self.sizes()

    def _load_layout(self):
        """Orden guardado de secciones y atajos; lo nuevo se añade al final y lo que ya no existe se ignora."""
        saved = [x for x in (uiprefs.get("control_order") or []) if x in self.DEFAULT_SECTIONS]
        self.section_order = list(dict.fromkeys(saved)) + [x for x in self.DEFAULT_SECTIONS if x not in saved]
        self.atajos.merge_order(uiprefs.get("control_tiles"), self.default_tiles)

    def _save_layout(self):
        uiprefs.set(control_order=list(self.section_order), control_tiles=list(self.atajos.order), control_routines=list(self.rutinas.order),
                    control_hidden=sorted(self.hidden()))

    def relayout(self):
        """Coloca secciones, atajos y rutinas según lo guardado: lo oculto desaparece y todo se recoloca sin huecos. Dos secciones de medio
        ancho seguidas van una al lado de la otra."""
        hid, half = (set() if self.editing else self.hidden()), self.sizes()  # editando se ve todo: lo oculto sale atenuado y se puede volver a mostrar
        inner = self.area.widget()
        for row, members in self._rows:  # las secciones salen de sus filas antes de borrarlas
            for w in members:
                w.setParent(inner)
            self.box.removeWidget(row)
            row.hide()
            row.deleteLater()
        self._rows = []
        for sid in self.section_order:
            self.box.removeWidget(self.sections[sid])
        shown_tiles = self.atajos.relayout(hid, 2 if "atajos" in half else 4)
        shown_routines = self.rutinas.relayout(hid, 1 if "rutinas" in half else 3)
        gone = {sid for sid in self.section_order
                if sid in hid or (sid == "atajos" and not shown_tiles) or (sid == "rutinas" and self.rutinas.order and not shown_routines)}
        visible = [sid for sid in self.section_order if sid not in gone]
        pos, i = 0, 0
        while i < len(visible):
            sid = visible[i]
            nxt = visible[i + 1] if i + 1 < len(visible) else None
            if sid in half and nxt in half:
                row = QWidget()
                hl = QHBoxLayout(row)
                hl.setContentsMargins(0, 0, 0, 0)
                hl.setSpacing(8)
                hl.addWidget(self.sections[sid], 1, Qt.AlignTop)  # arriba: la más corta no se centra
                hl.addWidget(self.sections[nxt], 1, Qt.AlignTop)
                self.box.insertWidget(pos, row)
                self._rows.append((row, [self.sections[sid], self.sections[nxt]]))
                i += 2
            else:
                self.box.insertWidget(pos, self.sections[sid])
                i += 1
            pos += 1
        for sid, w in self.sections.items():
            w.setVisible(sid in visible)
        self._placed = visible
        self.empty_hint.setVisible(not visible and not self.editing)
        self._sync_edit()

    # ---- modo editar: se edita el propio panel
    def _build_editbar(self):
        """La barra que aparece al editar: diseños ya hechos, una línea de ayuda, y Deshacer / Restablecer."""
        bar = GlassCard(16)
        v = QVBoxLayout(bar)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(_label("Diseño", "color:#a6adc8;font-size:9pt;font-weight:600;background:transparent;"))
        self.preset_chips = {}
        for key, title in (("compacta", "Compacta"), ("columnas", "Dos columnas"), ("clasica", "Clásica")):
            chip = ChipButton(title, "blue")
            chip.title = title
            chip.clicked.connect(lambda _=False, k=key: self.apply_preset(k))
            row.addWidget(chip, 1)
            self.preset_chips[key] = chip
        v.addLayout(row)
        v.addWidget(_label("Arrastra las tarjetas para ordenarlas. La ✕ oculta; toca algo atenuado para volver a mostrarlo. Se guarda solo.",
                           DIM + "background:transparent;", wrap=True))
        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.btn_undo = ChipButton("↶ Deshacer", "yellow")
        self.btn_reset = ChipButton("Restablecer", "yellow")
        for b, t in ((self.btn_undo, "↶ Deshacer"), (self.btn_reset, "Restablecer")):
            b.setFixedWidth(QFontMetrics(b.font()).horizontalAdvance(t) + 34)
            foot.addWidget(b)
        foot.addStretch()
        self.btn_undo.setToolTip("Deshace el último cambio")
        self.btn_reset.setToolTip("Vuelve al diseño de fábrica, con todo visible (se puede deshacer)")
        self.btn_undo.clicked.connect(self.undo)
        self.btn_reset.clicked.connect(self.reset_layout)
        v.addLayout(foot)
        bar.hide()
        return bar

    def set_editing(self, on):
        on = bool(on)
        if on == self.editing:
            return
        self.editing = on
        self._undo.clear()
        self._esc.setEnabled(on)
        self.btn_edit.label, self.btn_edit.accent = ("✓ Listo", "green") if on else ("✎ Editar", "mauve")
        self.btn_edit.update()
        self.head.set_subtitle(self.SUB_EDIT if on else self.SUB_NORMAL)
        self.editbar.setVisible(on)
        self._clear_indicator()
        self.relayout()

    def _sync_edit(self):
        """Pone al día las capas de edición (visibles solo al editar; atenuadas si lo de debajo está oculto) y la barra de edición."""
        hid = self.hidden()
        for sid, frame in self.sections.items():
            frame.shown_state = sid not in hid
            frame.set_editing(self.editing)
        for (kind, ident), cover in self.covers.items():
            cover.setVisible(self.editing)
            cover.set_state(self.is_shown(kind, ident))
        cur = self.current_preset()
        for key, chip in self.preset_chips.items():
            chip.label = ("✓ " if key == cur else "") + chip.title
            chip.update()
        self.btn_undo.setVisible(bool(self._undo))

    # ---- deshacer
    def _snapshot(self):
        return {"order": list(self.section_order), "tiles": list(self.atajos.order), "routines": list(self.rutinas.order),
                "hidden": sorted(self.hidden()), "sizes": uiprefs.get("control_sizes")}

    def _checkpoint(self):
        """Guarda cómo está todo antes de un cambio hecho al editar, para poder deshacerlo."""
        if self.editing:
            self._undo.append(self._snapshot())
            del self._undo[:-40]

    def undo(self):
        if not self._undo:
            return
        snap = self._undo.pop()
        self.section_order = [x for x in snap["order"] if x in self.sections]
        self.atajos.order = [x for x in snap["tiles"] if x in self.atajos.tiles]
        self.rutinas.merge_order(snap["routines"], list(self.rutinas.tiles))
        uiprefs.set(control_hidden=list(snap["hidden"]), control_sizes=snap["sizes"])
        self._save_layout()
        self.relayout()

    # ---- arrastrar: lo que se suelta sobre el panel va delante o detrás de la tarjeta más cercana
    def _setup_drops(self):
        inner = self.area.widget()
        inner.setAcceptDrops(True)  # las tarjetas no aceptan: el arrastre llega al contenedor, que decide
        inner.installEventFilter(self)
        self.indicator = QFrame(inner)
        self.indicator.setStyleSheet("background:#a6e3a1;border-radius:1px;")
        self.indicator.hide()

    def begin_drag(self, cover):
        cover.drag()
        self._clear_indicator()

    def _clear_indicator(self):
        self.indicator.hide()

    def eventFilter(self, obj, ev):
        if obj is self.area.widget():
            t = ev.type()
            if t in (QEvent.DragEnter, QEvent.DragMove):
                return self._drag_over(ev)
            if t == QEvent.DragLeave:
                self._clear_indicator()
                return True
            if t == QEvent.Drop:
                return self._drop(ev)
        return super().eventFilter(obj, ev)

    def _rects(self, kind):
        """[(id, rectángulo en el contenedor)] de las tarjetas a la vista de ese tipo, en el orden actual."""
        inner = self.area.widget()
        if kind == "section":
            widgets = {sid: self.sections[sid] for sid in self._placed}
        else:
            group = self.atajos if kind == "tile" else self.rutinas
            widgets = {tid: group.tiles[tid] for tid in group.order if tid in group.tiles}
        return [(i, QRect(w.mapTo(inner, QPoint(0, 0)), w.size())) for i, w in widgets.items() if w.isVisibleTo(inner)]

    def drop_target(self, kind, ident, pos):
        """Dónde caería `ident` si se suelta con el cursor en `pos` (coordenadas del contenedor): {dst, after, rect, horizontal, noop}, o None."""
        if not self.editing or kind not in ("section", "tile", "routine") or ident not in self._order(kind):
            return None
        rects = self._rects(kind)
        if not rects:
            return None
        hit = next((it for it in rects if it[1].contains(pos)), None)
        if hit is None:  # fuera de todas: la más cercana
            def dist(r):
                dx, dy = max(r.left() - pos.x(), 0, pos.x() - r.right()), max(r.top() - pos.y(), 0, pos.y() - r.bottom())
                return dx * dx + dy * dy
            hit = min(rects, key=lambda it: dist(it[1]))
        dst, rect = hit
        horizontal = kind != "section" or self.is_half(dst)  # los atajos y las secciones de media anchura se ponen en fila
        after = pos.x() > rect.center().x() if horizontal else pos.y() > rect.center().y()
        order = list(self._order(kind))
        rest = [x for x in order if x != ident]
        noop = ident == dst or rest.index(dst) + (1 if after else 0) == order.index(ident)
        return {"dst": dst, "after": after, "rect": rect, "horizontal": horizontal, "noop": noop}

    def _autoscroll(self, pos):
        y = self.area.widget().mapTo(self.area.viewport(), pos).y()
        bar = self.area.verticalScrollBar()
        if y < 34:
            bar.setValue(bar.value() - 22)
        elif y > self.area.viewport().height() - 34:
            bar.setValue(bar.value() + 22)

    def _drag_over(self, ev):
        info = decode(ev.mimeData())
        pos = ev.position().toPoint()
        tgt = self.drop_target(info[0], info[1], pos) if info else None
        if tgt is None:
            self._clear_indicator()
            ev.ignore()
            return True
        self._autoscroll(pos)
        r = tgt["rect"]
        if tgt["noop"]:
            self._clear_indicator()
        else:
            if tgt["horizontal"]:
                self.indicator.setGeometry(max(0, (r.right() + 5 if tgt["after"] else r.left() - 5) - 1), r.top(), 3, r.height())
            else:
                self.indicator.setGeometry(r.left(), max(0, (r.bottom() + 5 if tgt["after"] else r.top() - 5) - 1), r.width(), 3)
            self.indicator.show()
            self.indicator.raise_()
        ev.setDropAction(Qt.MoveAction)
        ev.accept()
        return True

    def _drop(self, ev):
        info = decode(ev.mimeData())
        tgt = self.drop_target(info[0], info[1], ev.position().toPoint()) if info else None
        self._clear_indicator()
        if tgt is None:
            ev.ignore()
            return True
        if not tgt["noop"]:
            self.move_next_to(info[0], info[1], tgt["dst"], tgt["after"])
        ev.setDropAction(Qt.MoveAction)
        ev.accept()
        return True

    def move_next_to(self, kind, ident, dst, after):
        """`ident` pasa a ir justo delante (o detrás) de `dst`."""
        rest = [x for x in self._order(kind) if x != ident]
        if dst in rest:
            self.move_to(kind, ident, rest.index(dst) + (1 if after else 0))

    def _order(self, kind):
        return {"section": self.section_order, "tile": self.atajos.order, "routine": self.rutinas.order}[kind]

    @staticmethod
    def _key(kind, ident):
        return "rutina:" + ident if kind == "routine" else ident

    def is_shown(self, kind, ident):
        return self._key(kind, ident) not in self.hidden()

    def set_shown(self, kind, ident, shown):
        self._checkpoint()
        hid = self.hidden()
        hid.discard(self._key(kind, ident)) if shown else hid.add(self._key(kind, ident))
        uiprefs.set(control_hidden=sorted(hid))
        self.relayout()

    def move_to(self, kind, ident, index):
        """`ident` pasa a la posición `index` (0 = la primera) de su lista."""
        order = self._order(kind)
        if ident in order:
            self._checkpoint()
            order.remove(ident)
            order.insert(max(0, min(index, len(order))), ident)
            self._save_layout()
            self.relayout()

    def set_half(self, sid, half):
        self._checkpoint()
        sizes = self.sizes()
        sizes.pop(sid, None)
        if half:
            sizes[sid] = "half"
        uiprefs.set(control_sizes=sizes)
        self.relayout()

    def apply_preset(self, name):
        """Un diseño ya hecho (Compacta, Dos columnas, Clásica): cambia el orden y los anchos de las secciones; lo oculto y el orden de dentro no."""
        order, sizes = self.PRESETS[name]
        if self.current_preset() != name:
            self._checkpoint()
        self.section_order = list(order)
        uiprefs.set(control_sizes=dict(sizes))
        self._save_layout()
        self.relayout()

    def current_preset(self):
        """El nombre del diseño que coincide con el actual, o None si lo has personalizado."""
        return next((k for k, (order, sizes) in self.PRESETS.items() if tuple(self.section_order) == tuple(order) and self.sizes() == sizes), None)

    def reset_layout(self):
        """Todo a como viene de fábrica: diseño compacto, orden original, nada oculto."""
        self._checkpoint()
        self.section_order, self.atajos.order = list(self.DEFAULT_SECTIONS), list(self.default_tiles)
        self.rutinas.order = list(self.rutinas.tiles)
        self._save_layout()
        uiprefs.set(control_hidden=[], control_sizes=None)
        self.relayout()

    def _refresh_routines(self):
        """Dibuja un botón por rutina; solo reconstruye si el archivo cambió."""
        items, problems = routines.load()
        sig = (tuple((r.id, r.name, r.icon, r.color) for r in items), bool(problems))
        if sig == self._routine_sig:
            return
        self._routine_sig = sig
        for k in [k for k in self.covers if k[0] == "routine"]:
            del self.covers[k]  # sus tarjetas se van a rehacer
        while self.routine_box.count():
            it = self.routine_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
            elif it.layout():
                while it.layout().count():
                    sub = it.layout().takeAt(0)
                    if sub.widget():
                        sub.widget().deleteLater()
        head = _label("Rutinas", "color:#a6adc8;font-size:9pt;font-weight:600;")
        self.routine_box.addWidget(head)
        if not items:
            self.rutinas.attach(None, None)
            self.rutinas.tiles.clear()
            self.rutinas.order = []
            self.relayout()
            hint = "Sin rutinas: crea " + str(routines.PATH) if not problems else problems[0]
            self.routine_box.addWidget(_label(hint, DIM, wrap=True))
            return
        grid = QGridLayout()
        grid.setSpacing(8)
        gw = QWidget()
        gw.setLayout(grid)
        self.rutinas.attach(gw, grid)
        self.rutinas.tiles.clear()
        for r in items:
            t = Tile(r.icon, r.name, r.color, horizontal=True)
            t.clicked.connect(lambda _=False, rid=r.id, name=r.name: (self.toast.emit(f"▶ {name}"), self.routine.emit(rid)))
            self.rutinas.tiles[r.id] = t
            self.covers[("routine", r.id)] = EditCover(t, self, "routine", r.id, accent=r.color)
        self.rutinas.merge_order(uiprefs.get("control_routines"), [r.id for r in items])
        self.routine_box.addWidget(gw)
        self.relayout()
        if problems:
            self.routine_box.addWidget(_label(f"⚠ {len(problems)} aviso(s) en routines.toml: ./run.sh --doctor", DIM, wrap=True))

    def refresh_player(self):
        """La ficha de música y el texto de «sin reproductor» llevan el nombre del reproductor elegido (se ve el cambio al volver de Ajustes)."""
        label = players.tile_label()
        if self.player_tile.label != label:
            self.player_tile.label = label
            self.player_tile.update()
        if self.m_title.text() == "Sin reproductor activo":
            self.m_artist.setText(f"Abre {label} o un vídeo")

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh_player()
        self._refresh_routines()
        run_async("vol", "volume", {"action": "get"})
        run_async("media", "media", {"action": "status"})
        if not self._bri_checked:
            self._bri_checked = True
            run_async("bri", "brightness", {"action": "get"})
        self.poll.start(4000)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.poll.stop()
        try:  # al cambiar de pestaña se sale de editar, para no dejarte «dentro» del modo editar
            self.set_editing(False)
        except RuntimeError:  # la ventana se está cerrando y sus piezas ya no existen
            pass

    @staticmethod
    def _set(slider, label, text):
        m = re.search(r"(\d+)", text)
        if m:
            slider.blockSignals(True)
            slider.setValue(int(m.group(1)))
            slider.blockSignals(False)
            label.setText(f"{m.group(1)}%")

    def _done(self, tag, res):
        if tag == "vol":
            self._set(self.vol, self.vol_val, res)
            muted = "silenciado" in res
            self.mute.set_icon("volume_off" if muted else "volume")
            self.vol_glyph.set_icon("volume_off" if muted else "volume")
        elif tag == "bri":
            if res.startswith(("No hay control", "Error")):
                self.bri.setEnabled(False)
                self.bri_val.setText("sin control")
                self.bri.setToolTip("Instala ddcutil (monitor externo) o usa un portátil con backlight")
            else:
                self._set(self.bri, self.bri_val, res)
        elif tag == "media":
            if res.startswith("Error") or "No players" in res or not res.strip():
                self.m_title.setText("Sin reproductor activo")
                self.m_artist.setText(f"Abre {players.tile_label()} o un vídeo")
                self.art.playing = False
                self.b_play.set_icon("play")
            else:
                status, _, meta = res.partition(". ")
                artist, sep, title = meta.partition(" - ")
                self.m_title.setText((title if sep else meta or "Reproduciendo")[:34])
                self.m_artist.setText((artist if sep else status)[:40])
                playing = status.strip().lower().startswith("playing")
                self.art.playing = playing
                self.b_play.set_icon("pause" if playing else "play")
        elif tag == "act":
            self.toast.emit(res[:90])


class _ArtBox(QWidget):
    """Carátula: cuadrado degradado con nota musical y ecualizador cuando suena."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(66, 66)
        self.playing = False
        self.eq = Equalizer(5)
        self.eq.setParent(self)
        self.eq.move(self.width() - 32, self.height() - 28)
        self.eq.setFixedSize(26, 18)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._sync)
        self.timer.start(200)

    def _sync(self):
        self.eq.active = self.playing

    def paintEvent(self, _):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QBrush, QLinearGradient, QPainter, QPen
        from nova.ui.ui_kit import draw_icon, qc
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, qc("pink", 150))
        g.setColorAt(1, qc("mauve", 150))
        p.setBrush(QBrush(g))
        p.setPen(QPen(qc("text", 60), 1))
        p.drawRoundedRect(r, 16, 16)
        draw_icon(p, "music", QRectF(r.center().x() - 13, r.center().y() - 15, 26, 26), qc("text", 230), 2.2)
        p.end()


# ───────────────────────────── memoria ─────────────────────────────
class MemoryPanel(QWidget):
    toast = Signal(str)

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(9)
        head = PageHeader("sparkle", "Memoria", "Lo que recuerdo de ti", "mauve")
        self.count = InfoPill("sparkle", "mauve")
        head.right.addWidget(self.count)
        v.addWidget(head)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar en mis recuerdos…")
        self.search.setStyleSheet(ENTRY)
        self.search.textChanged.connect(self.refresh)
        v.addWidget(self.search)
        self.area, self.box = _scroll()
        v.addWidget(self.area, 1)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("Que recuerde algo… ej: Mi perro se llama Toby")
        self.entry.setStyleSheet(ENTRY)
        self.entry.returnPressed.connect(self.save)
        add = IconButton("plus", 38, filled=True, accent="mauve", tip="Guardar")
        add.clicked.connect(self.save)
        row.addWidget(self.entry, 1)
        row.addWidget(add)
        v.addLayout(row)
        new = Tile("trash", "Empezar una conversación nueva", "red", horizontal=True)
        new.clicked.connect(self.new_conv)
        v.addWidget(new)
        self.items = []

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()

    def refresh(self, *_):
        for w in self.items:
            w.deleteLater()
        self.items = []
        allf = list(reversed(MEMORY.facts()))
        q = self.search.text().strip().lower()
        facts = [f for f in allf if q in f["text"].lower()] if q else allf
        self.count.set(f"{len(allf)} recuerdo{'s' if len(allf) != 1 else ''}", accent="mauve")
        rows = []
        if not facts:
            rows.append(EmptyState("search", "Nada coincide", "Prueba con otras palabras.", "mauve") if q else
                        EmptyState("sparkle", "Aún no sé nada de ti", "Dile «recuerda que…» o cuéntame algo sobre ti, y lo guardo aquí.", "mauve"))
        for i, f in enumerate(facts):
            card = GlassCard(14, tint=ACCENTS[i % len(ACCENTS)])
            h = QHBoxLayout(card)
            h.setContentsMargins(14, 8, 8, 8)
            h.setSpacing(8)
            lbl = _label(f["text"], LABEL, True)
            date = _label(f.get("date", ""), "color:#6c7086;font-size:8pt;")
            col = QVBoxLayout()
            col.setSpacing(0)
            col.addWidget(lbl)
            col.addWidget(date)
            x = IconButton("close", 26, tip="Olvidar esto")
            x.clicked.connect(lambda _=False, t=f["text"]: (MEMORY.delete(t), self.refresh()))
            h.addLayout(col, 1)
            h.addWidget(x, 0, Qt.AlignTop)
            rows.append(card)
        for i, w in enumerate(rows):
            self.box.insertWidget(i, w)
            self.items.append(w)

    def save(self):
        text = self.entry.text().strip()
        if text:
            self.entry.clear()
            self.toast.emit("🧠 " + MEMORY.add(text))
            self.refresh()

    def new_conv(self):
        self.engine.new_conversation()


# ───────────────────────────── vigilancias ─────────────────────────────
class WatchPanel(QWidget):
    """«Vigía»: lo que Nova vigila en segundo plano (avísame cuando…) y lo que ya se cumplió."""
    toast = Signal(str)
    count = Signal(int)

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(9)
        head = PageHeader("search", "Vigía", "Lo que vigilo por ti", "teal")
        self.pill = InfoPill("search", "teal")
        head.right.addWidget(self.pill)
        v.addWidget(head)
        self.area, self.box = _scroll()
        v.addWidget(self.area, 1)
        v.addWidget(_label("Dile a Nova: «avísame cuando salga el capítulo nuevo de…». Busca cada cierto tiempo y te avisa una vez.",
                           DIM, True))
        self.items, self._sig = [], None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()
        self.timer.start(4000)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.timer.stop()

    def cancel(self, wid, kind="web"):
        if (sysmon.cancel_id(wid) if kind == "equipo" else watches.cancel_id(wid)):
            self.toast.emit("Dejé de vigilar eso")
        self.refresh(force=True)

    def understood(self, wid, kind="web"):
        """«Entendido»: la cumplida deja de mostrarse (y del badge de la pestaña)."""
        (sysmon if kind == "equipo" else watches).acknowledge(wid)
        self.refresh(force=True)

    def understood_all(self):
        n = watches.acknowledge_all() + sysmon.acknowledge_all()
        if n:
            self.toast.emit("Listo, quité las cumplidas de la lista")
        self.refresh(force=True)

    @staticmethod
    def total():
        """Lo que pide atención en la pestaña: vigilancias activas + cumplidas sin marcar «Entendido»."""
        return watches.count_active() + sysmon.count_active() + watches.count_unseen() + sysmon.count_unseen()

    def refresh(self, force=False):
        act, done = watches.active(), watches.recent_fired(8)
        eq_act, eq_done = sysmon.active(), sysmon.recent_fired(8)
        self.count.emit(self.total())
        now = time.time()
        sig = (tuple((w["id"], w["last_check"]) for w in act), tuple(w["id"] for w in done),
               tuple(w["id"] for w in eq_act), tuple(w["id"] for w in eq_done), int(now // 60))
        if sig == self._sig and not force:
            return
        self._sig = sig
        for w in self.items:  # fuera del diseño al instante (deleteLater solo tarda en borrarlas, y se verían dobles)
            self.box.removeWidget(w)
            w.hide()
            w.setParent(None)
            w.deleteLater()
        self.items = []
        n_act = len(act) + len(eq_act)
        self.pill.set(f"{n_act} activa{'s' if n_act != 1 else ''}", accent="teal")
        rows = []
        if not (act or done or eq_act or eq_done):
            rows.append(EmptyState("search", "No vigilo nada todavía",
                                   "Pídeme algo como «avísame cuando haya un capítulo nuevo» o «avísame cuando termine la descarga».", "teal"))
        for i, w in enumerate(act):
            card = GlassCard(16, tint=ACCENTS[(i + 2) % len(ACCENTS)])
            h = QHBoxLayout(card)
            h.setContentsMargins(14, 9, 8, 9)
            h.setSpacing(8)
            col = QVBoxLayout()
            col.setSpacing(1)
            seen = f"revisada hace {watches._fmt(now - w['last_check'])}" if w["last_check"] else "aún sin revisar"
            col.addWidget(_label(w["topic"], "color:#cdd6f4;font-size:10.5pt;font-weight:600;", True))
            col.addWidget(_label(w["condition"], DIM, True))
            col.addWidget(_label(f"cada {watches._fmt(w['every'] * 60)} · {seen} · caduca en {watches._fmt(w['expires'] - now)}",
                                 "color:#6c7086;font-size:8pt;"))
            x = IconButton("close", 28, tip="Dejar de vigilar")
            x.clicked.connect(lambda _=False, i=w["id"]: self.cancel(i))
            h.addLayout(col, 1)
            h.addWidget(x, 0, Qt.AlignTop)
            rows.append(card)
        for i, w in enumerate(eq_act):  # cosas del equipo: descargas, batería, disco, temperatura, internet…
            card = GlassCard(16, tint="peach")
            h = QHBoxLayout(card)
            h.setContentsMargins(14, 9, 8, 9)
            h.setSpacing(8)
            col = QVBoxLayout()
            col.setSpacing(1)
            col.addWidget(_label(w["label"], "color:#cdd6f4;font-size:10.5pt;font-weight:600;", True))
            col.addWidget(_label(f"en tu equipo · caduca en {watches._fmt(w['expires'] - now)}", "color:#6c7086;font-size:8pt;"))
            x = IconButton("close", 28, tip="Dejar de vigilar")
            x.clicked.connect(lambda _=False, i=w["id"]: self.cancel(i, "equipo"))
            h.addLayout(col, 1)
            h.addWidget(x, 0, Qt.AlignTop)
            rows.append(card)
        fired = [("web", w) for w in done] + [("equipo", w) for w in eq_done]
        if fired:
            head = QWidget()
            hl = QHBoxLayout(head)
            hl.setContentsMargins(0, 2, 0, 0)
            hl.addWidget(_label(f"Cumplidas ({len(fired)})", "color:#a6e3a1;font-size:9.5pt;font-weight:700;"))
            hl.addStretch()
            if len(fired) > 1:
                allb = ChipButton("Entendido todas", "green")
                allb.setFixedWidth(QFontMetrics(allb.font()).horizontalAdvance("Entendido todas") + 40)
                allb.clicked.connect(self.understood_all)
                hl.addWidget(allb)
            rows.append(head)
        for kind, w in fired:
            card = GlassCard(14, tint="green")
            h = QHBoxLayout(card)
            h.setContentsMargins(14, 8, 10, 8)
            h.setSpacing(8)
            col = QVBoxLayout()
            col.setSpacing(1)
            title = w["topic"] if kind == "web" else w["label"]
            col.addWidget(_label("✓ " + title, "color:#a6e3a1;font-size:10pt;font-weight:600;", True))
            col.addWidget(_label(w.get("summary", ""), DIM, True))
            col.addWidget(_label(f"hace {watches._fmt(now - w['fired_at'])}", "color:#6c7086;font-size:8pt;"))
            ok = ChipButton("Entendido", "green")
            ok.setFixedWidth(QFontMetrics(ok.font()).horizontalAdvance("Entendido") + 36)
            ok.setToolTip("Ya me enteré: quitar de la lista")
            ok.clicked.connect(lambda _=False, i=w["id"], k=kind: self.understood(i, k))
            h.addLayout(col, 1)
            h.addWidget(ok, 0, Qt.AlignVCenter)
            rows.append(card)
        for i, w in enumerate(rows):
            self.box.insertWidget(i, w)
            self.items.append(w)


# ───────────────────────────── notas y recordatorios ─────────────────────────────
class NotesPanel(QWidget):
    """«Notas»: recordatorios (únicos y recurrentes) y listas. Toca una nota para tacharla; ✕ para borrar."""
    toast = Signal(str)
    count = Signal(int)

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(9)
        v.addWidget(PageHeader("folder", "Notas", "Notas, listas y recordatorios", "peach"))
        self.input = GlassInput("Añadir nota (a «notas»)…")
        self.input.submitted.connect(self.add)
        v.addWidget(self.input)
        self.area, self.box = _scroll()
        v.addWidget(self.area, 1)
        v.addWidget(_label("Por voz: «anota que…», «añade leche a la lista de compras», «recuérdame todos los lunes a las 9 …».", DIM, True))
        self.items, self._sig = [], None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()
        self.timer.start(4000)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.timer.stop()

    def add(self, text):
        try:
            notes.add_note(text)
        except ValueError as e:
            self.toast.emit(str(e))
        self.refresh(force=True)

    def _toggle(self, nid):
        notes.toggle_id(nid)
        self.refresh(force=True)

    def _remove(self, nid):
        notes.remove_id(nid)
        self.refresh(force=True)

    def _cancel_rem(self, rid):
        notes.cancel_id(rid)
        self.refresh(force=True)

    def refresh(self, force=False):
        rems, its = notes.active_reminders(), notes.items(include_done=True)
        self.count.emit(len(rems) + len([i for i in its if not i["done"]]))
        sig = (tuple((r["id"], r["next_fire"]) for r in rems), tuple((i["id"], i["done"]) for i in its))
        if sig == self._sig and not force:
            return
        self._sig = sig
        for w in self.items:
            self.box.removeWidget(w)
            w.hide()
            w.setParent(None)
            w.deleteLater()
        self.items = []
        rows = []
        if not rems and not its:
            rows.append(EmptyState("folder", "Aquí aparecerán tus notas", "Notas, listas y recordatorios. Prueba: «anota que debo llamar al banco».", "peach"))
        if rems:
            rows.append(_label("Recordatorios", "color:#a6adc8;font-size:9pt;font-weight:600;"))
        for i, r in enumerate(rems):
            card = GlassCard(14, tint="peach")
            h = QHBoxLayout(card)
            h.setContentsMargins(14, 8, 8, 8)
            col = QVBoxLayout()
            col.setSpacing(0)
            col.addWidget(_label("⏰ " + r["text"], "color:#cdd6f4;font-size:10.5pt;font-weight:600;", True))
            col.addWidget(_label(notes.describe(r), DIM))
            x = IconButton("close", 28, tip="Cancelar")
            x.clicked.connect(lambda _=False, i=r["id"]: self._cancel_rem(i))
            h.addLayout(col, 1)
            h.addWidget(x, 0, Qt.AlignTop)
            rows.append(card)
        by = {}
        for it in its:
            by.setdefault(it.get("label") or it["list"], []).append(it)
        for k, (name, group) in enumerate(by.items()):
            rows.append(_label(name.capitalize(), "color:#a6adc8;font-size:9pt;font-weight:600;"))
            card = GlassCard(14, tint=ACCENTS[(k + 1) % len(ACCENTS)])
            cv = QVBoxLayout(card)
            cv.setContentsMargins(12, 6, 6, 6)
            cv.setSpacing(0)
            for it in group:
                row = QHBoxLayout()
                txt = QPushButton(("☑  " if it["done"] else "☐  ") + it["text"])
                txt.setCursor(Qt.PointingHandCursor)
                txt.setFlat(True)
                txt.setStyleSheet(("QPushButton{text-align:left;border:none;padding:6px 2px;font-size:10.5pt;color:%s;}"
                                   "QPushButton:hover{color:#ffffff;}") % ("#6c7086;text-decoration:line-through" if it["done"] else "#cdd6f4"))
                txt.clicked.connect(lambda _=False, i=it["id"]: self._toggle(i))
                x = IconButton("close", 24, tip="Borrar")
                x.clicked.connect(lambda _=False, i=it["id"]: self._remove(i))
                row.addWidget(txt, 1)
                row.addWidget(x)
                cv.addLayout(row)
            rows.append(card)
        for i, w in enumerate(rows):
            self.box.insertWidget(i, w)
            self.items.append(w)
