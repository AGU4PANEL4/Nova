"""Mascota animada: cuerpo con antena y manos, auriculares, utilería y trucos idle aleatorios (leer, tomar té, hacer malabares…)."""
import datetime
import math
import random
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QWidget

from nova.core import config

PALETTE = {  # Catppuccin Mocha
    "loading": "#6c7086", "idle": "#89b4fa", "muted": "#585b70", "listening": "#94e2d5",
    "hearing": "#a6e3a1", "thinking": "#fab387", "speaking": "#f5c2e7",
}
LABEL = {
    "loading": "Despertando…", "idle": "En espera", "muted": "Micrófono silenciado", "listening": "Te escucho…",
    "hearing": "Escuchando…", "thinking": "Pensando…", "speaking": "Hablando",
}
EMOTION_TINT = {"sad": "#74a0d8", "ring": "#f9e2af", "love": "#f5a6c8", "happy": "#a6e3a1"}
CONFETTI = ["#cba6f7", "#a6e3a1", "#f9e2af", "#f5c2e7", "#89b4fa", "#fab387"]
INK, PINK = QColor("#1e1e2e"), QColor(243, 139, 168)
REST_L, REST_R = (-1.12, 0.42), (1.12, 0.42)

GAGS = {  # truco: duración en segundos
    "wave": 2.4, "stretch": 3.2, "read": 5.2, "tea": 4.6, "juggle": 5.0, "firefly": 5.6,
    "bubbles": 4.6, "dance": 5.0, "peekaboo": 3.6, "spin": 2.8, "clock": 3.8, "sneeze": 3.2,
}


# ───────────── utilidades ─────────────
def _mix(a, b, k):
    return QColor(int(a.red() + (b.red() - a.red()) * k), int(a.green() + (b.green() - a.green()) * k),
                  int(a.blue() + (b.blue() - a.blue()) * k))


def _alpha(c, a):
    c = QColor(c)
    c.setAlpha(max(0, min(255, int(a))))
    return c


def ramp(u, a, b):
    return max(0.0, min(1.0, (u - a) / (b - a)))


def ease(x):
    return x * x * (3 - 2 * x)


def bump(u, a, b):
    return math.sin(math.pi * ramp(u, a, b))


def mixp(a, b, k):
    return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)


def kf(u, frames):
    """Interpolación suave entre fotogramas clave [(t, (x, y)), …]."""
    if u <= frames[0][0]:
        return frames[0][1]
    for (t0, p0), (t1, p1) in zip(frames, frames[1:]):
        if u <= t1:
            return mixp(p0, p1, ease((u - t0) / (t1 - t0)))
    return frames[-1][1]


def heart_path(cx, cy, s):
    p = QPainterPath()
    p.moveTo(cx, cy + s * 0.95)
    p.cubicTo(cx - s * 1.7, cy - s * 0.05, cx - s * 0.8, cy - s * 1.35, cx, cy - s * 0.45)
    p.cubicTo(cx + s * 0.8, cy - s * 1.35, cx + s * 1.7, cy - s * 0.05, cx, cy + s * 0.95)
    return p


def star_path(r, n=4):
    p = QPainterPath()
    for k in range(n * 2):
        a, rr = k * math.pi / n - math.pi / 2, r if k % 2 == 0 else r * 0.36
        pt = QPointF(math.cos(a) * rr, math.sin(a) * rr)
        p.moveTo(pt) if k == 0 else p.lineTo(pt)
    p.closeSubpath()
    return p


def gear_path(r, teeth=8):
    p = QPainterPath()
    for k in range(teeth * 2):
        a0, rr = k * math.pi / teeth, r if k % 2 == 0 else r * 0.74
        for da in (-0.17, 0.17):
            pt = QPointF(math.cos(a0 + da) * rr, math.sin(a0 + da) * rr)
            p.moveTo(pt) if (k == 0 and da < 0) else p.lineTo(pt)
    p.closeSubpath()
    return p


class Orb(QWidget):
    clicked = Signal()
    DURATIONS = {"happy": 1.7, "sad": 2.3, "surprised": 1.1, "love": 2.6, "perk": 0.9, "ring": 9.0}

    def __init__(self):
        super().__init__()
        self.setMinimumSize(290, 300)
        self.setMouseTracking(True)
        self.setToolTip("Clic: despertar · Clic derecho: truco")
        self.rnd = random.Random()
        self.state, self.target, self.level = "loading", 0.0, 0.0
        self.t, self.birth = 0.0, 0.0
        self.color = QColor(PALETTE["loading"])
        self._last = time.time()
        self.emotion, self.emo_t, self.emo_dur = None, 0.0, 1.0
        self.eye_open, self.eye_w, self.smile, self.mouth, self.cheek = 0.5, 1.0, 0.4, 0.0, 0.0
        self.style, self.brow, self.glasses = "round", 0.0, 0.0
        self.gaze, self.gaze_tgt = [0.0, 0.0], [0.0, 0.0]
        self.next_gaze, self.next_blink, self.blink_t = 1.0, 1.5, 9.0
        self.next_micro, self.micro, self.micro_t = 6.0, None, 0.0
        self.idle_time, self.sleepy, self.next_z = 0.0, 0.0, 0.0
        self.mouse, self.fx, self.body = None, [], (0, 0, 0, 1, 1)
        # personaje: manos (con muelle), antena y trucos
        self.hand = [list(REST_L), list(REST_R)]
        self.hvel = [[0.0, 0.0], [0.0, 0.0]]
        self.hand_r = 1.0
        self.tip, self.tipv = [0.0, -1.55], [0.0, 0.0]
        self.antenna_glow = 0.5
        self.gag, self.last_gags, self.next_gag = None, [], 5.0
        self.pg, self.prop_a = None, 0.0  # utilería que se desvanece al terminar o cancelarse un truco
        self.kick_t = -9.0
        rnd = random.Random(7)
        self.motes = [(rnd.uniform(-0.92, 0.92), rnd.uniform(-0.9, 0.85), rnd.uniform(0.25, 0.7), rnd.uniform(0.2, 0.55),
                       rnd.random() * 6.28, rnd.uniform(1.1, 2.4)) for _ in range(14)]
        self.stars = [(rnd.uniform(-1, 1), rnd.uniform(-1, 0.1), rnd.uniform(1, 3), rnd.random() * 6) for _ in range(16)]
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        self.timer.start(16)

    # ───────────── API ─────────────
    def set_state(self, s):
        if s != "idle" and self.state == "idle" and self.sleepy > 0.3:
            self.react("perk")  # se despierta de golpe
        if s != self.state:
            self.kick_t = self.t  # «boing» al cambiar de estado
        if s != "idle":
            self.gag = None
        if s == "muted":
            self.idle_time = 0.0
        self.state = s

    def set_level(self, v):
        self.target = max(0.0, min(1.0, v))

    def react(self, name):
        self.gag = None
        self.emotion, self.emo_t, self.emo_dur = name, 0.0, self.DURATIONS.get(name, 1.5)
        R = self._R()
        if name in ("happy", "perk"):
            self._burst(18 if name == "happy" else 6)
        elif name == "sad":
            self.fx.append(dict(k="drop", x=R * 0.62, y=-R * 0.35, vx=0, vy=R * 0.25, g=R * 0.5, life=1.8, age=0, size=R * 0.07))

    def play_gag(self, name=None):
        """Lanza un truco (aleatorio si no se indica). Solo tiene sentido en espera."""
        name = name or self.rnd.choice([g for g in GAGS if g not in self.last_gags[-3:]])
        self.gag = dict(name=name, u=0.0, dur=GAGS[name], n=0.0, fired=False)
        self.pg = self.gag  # la utilería sigue visible (y se desvanece) aunque el truco se cancele
        self.last_gags = (self.last_gags + [name])[-6:]
        self.micro = None

    # ───────────── geometría / entrada ─────────────
    def _R(self):
        return min(self.width(), self.height()) * 0.2

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self.idle_time, self.sleepy = 0.0, 0.0  # también despierta si estaba dormido
            self.play_gag()
        elif e.button() == Qt.LeftButton:
            self.react("perk")
            self.clicked.emit()

    def mouseMoveEvent(self, e):
        self.mouse = (e.position().x(), e.position().y())

    def leaveEvent(self, _):
        self.mouse = None

    # ───────────── efectos ─────────────
    def _burst(self, n, at=(0.0, 0.0)):
        R = self._R()
        for _ in range(n):
            a, sp = self.rnd.random() * 6.283, R * self.rnd.uniform(1.2, 2.6)
            self.fx.append(dict(k="star", x=at[0] * R + math.cos(a) * R * 0.9, y=at[1] * R + math.sin(a) * R * 0.9,
                                vx=math.cos(a) * sp, vy=math.sin(a) * sp - R * 0.8, g=R * 2.4,
                                life=self.rnd.uniform(0.9, 1.5), age=0, size=R * self.rnd.uniform(0.05, 0.10),
                                rot=self.rnd.random() * 6.28, vr=self.rnd.uniform(-6, 6), col=self.rnd.choice(CONFETTI)))

    def _spawn_ambient(self, dt):
        R = self._R()
        if self.emotion == "love" and self.rnd.random() < dt * 6:
            self.fx.append(dict(k="heart", x=self.rnd.uniform(-R * 0.9, R * 0.9), y=-R * 0.5, vx=self.rnd.uniform(-R * 0.15, R * 0.15),
                                vy=-R * 0.95, g=0, life=1.7, age=0, size=R * self.rnd.uniform(0.07, 0.12)))
        if self.sleepy > 0.5 and self.t >= self.next_z:
            self.next_z = self.t + 1.7
            self.fx.append(dict(k="z", x=R * 0.75, y=-R * 0.7, vx=R * 0.12, vy=-R * 0.38, g=0, life=2.6, age=0, size=R * 0.2))
        if self.micro == "sparkle" and self.micro_t < 0.05 and not any(f["k"] == "spark" for f in self.fx):
            for _ in range(3):
                a, d = self.rnd.random() * 6.283, R * self.rnd.uniform(1.25, 1.6)
                self.fx.append(dict(k="spark", x=math.cos(a) * d, y=math.sin(a) * d, vx=0, vy=0, g=0,
                                    life=self.rnd.uniform(0.8, 1.2), age=-self.rnd.uniform(0, 0.4), size=R * 0.11))

    def _puff(self, at=(0.1, 0.34)):
        R = self._R()
        self.fx.append(dict(k="puff", x=R * at[0], y=R * at[1], vx=R * 0.3, vy=-R * 0.1, g=0, life=0.9, age=0, size=R * 0.1))

    def _release_bubbles(self, ring, strong=False):
        """Suelta pompas del aro: una grande y unas pocas pequeñas, o una ráfaga de muchas pequeñas."""
        R = self._R()
        n = 9 if strong else 4
        for i in range(n):
            big = (i == 0 and not strong)
            size = 0.27 if big else (self.rnd.uniform(0.05, 0.13) if strong else self.rnd.uniform(0.06, 0.12))
            self.fx.append(dict(k="bubble", x=R * (ring[0] + (0.42 if big else 0.25)), y=R * (ring[1] + (0 if big else self.rnd.uniform(-0.18, 0.18))),
                                vx=R * (self.rnd.uniform(0.3, 0.5) if big else self.rnd.uniform(0.5, 1.4 if strong else 0.9)),
                                vy=-R * self.rnd.uniform(0.1, 0.45), g=0, life=self.rnd.uniform(2.4, 3.6), age=-0.04 * i,
                                size=R * size, ph=self.rnd.random() * 6))

    def _emit(self, kind, g, rate, dt, **kw):
        """Emite partículas de un truco a `rate` por segundo."""
        g["n"] += dt * rate
        while g["n"] >= 1:
            g["n"] -= 1
            R = self._R()
            if kind == "bubble":
                self.fx.append(dict(k="bubble", x=R * 0.05, y=R * 0.38, vx=self.rnd.uniform(R * 0.35, R * 0.85), vy=-R * self.rnd.uniform(0.45, 0.8),
                                    g=0, life=self.rnd.uniform(2.2, 3.2), age=0, size=R * self.rnd.uniform(0.08, 0.2), ph=self.rnd.random() * 6))
            elif kind == "note":
                self.fx.append(dict(k="note", x=self.rnd.choice([-1, 1]) * R * 1.3, y=-R * 0.4, vx=self.rnd.uniform(-R * 0.2, R * 0.2),
                                    vy=-R * 0.8, g=0, life=1.8, age=0, size=R * 0.22, ch=self.rnd.choice("♪♫"), col=self.rnd.choice(CONFETTI)))
            elif kind == "spray":
                self.fx.append(dict(k="drop", x=R * 0.22, y=R * 0.32, vx=self.rnd.uniform(R * 0.5, R * 1.8), vy=self.rnd.uniform(-R * 0.5, R * 0.4),
                                    g=R * 1.2, life=0.7, age=0, size=R * 0.05, white=True))

    # ───────────── trucos: pose por instante ─────────────
    def _gag_pose(self, name, u, g, dt):
        P = {}
        if name == "wave":
            k = ramp(u, 0, 0.3) * (1 - ramp(u, 2.0, 2.4))
            P["hr"] = mixp(REST_R, (1.4 + math.sin(u * 12) * 0.17, -0.6), k)
            P.update(smile=0.4 + 0.55 * k, open=1.0 + 0.12 * k, ang=3 * k)
        elif name == "stretch":
            up = ease(ramp(u, 0, 0.9)) * (1 - ease(ramp(u, 2.0, 2.8)))
            P["hl"], P["hr"] = mixp(REST_L, (-0.62, -1.6), up), mixp(REST_R, (0.62, -1.6), up)
            P.update(sy=1 + 0.14 * up, sx=1 - 0.08 * up, oy=-0.08 * up, smile=0.3 if up > 0.4 else 0.6)
            if up > 0.4:
                P.update(style="line", mouth=0.95 * bump(u, 0.9, 2.0))
            P["ox"] = math.sin(u * 32) * 0.025 * bump(u, 1.9, 2.5)
        elif name == "read":
            k = ramp(u, 0, 0.5) * (1 - ramp(u, 4.7, 5.2))
            P["hl"], P["hr"] = mixp(REST_L, (-0.46, 0.68), k), mixp(REST_R, (0.46, 0.68), k)
            P.update(open=1.0 - 0.22 * k, smile=0.25, glasses=k, ang=2 * k,
                     gaze=(math.sin(u * 1.9) * 0.8, 0.8))
        elif name == "tea":
            cup = kf(u, [(0, (0.95, 0.75)), (0.8, (0.42, 0.66)), (1.1, (0.34, 0.5)), (1.9, (0.34, 0.5)), (2.3, (0.22, 0.38)),
                         (3.0, (0.22, 0.38)), (3.5, (0.42, 0.66)), (4.0, (0.42, 0.66)), (4.6, (0.95, 0.75))])
            k = ramp(u, 0, 0.6) * (1 - ramp(u, 4.0, 4.6))
            g["cup"] = cup
            P["hr"] = mixp(REST_R, (cup[0] + 0.22, cup[1] + 0.07), k)     # una mano sostiene la taza…
            P["hl"] = mixp(REST_L, (cup[0] - 0.28, cup[1] + 0.20), k)     # …y la otra el platillo
            blow = 1.1 <= u < 1.9
            sip = ramp(u, 2.0, 2.3) * (1 - ramp(u, 2.9, 3.2))
            P.update(smile=0.35, gaze=(0.3, 0.55), ang=-4 * sip + (2 if blow else 0))
            if blow:  # sopla el té para enfriarlo
                P.update(mouth=0.2 + 0.12 * math.sin(u * 11), smile=0.0, cheek=0.5)
            if sip > 0.5:
                P.update(style="line", smile=0.4)
            if 3.2 <= u < 4.2:
                P.update(style="arc", smile=0.9, cheek=0.9)
            if not g["fired"] and u >= 3.15:
                g["fired"] = True
                self._puff()  # «aaah»
        elif name == "juggle":
            k = ramp(u, 0, 0.4) * (1 - ramp(u, 4.5, 5.0))
            P["hl"] = mixp(REST_L, (-0.62, 0.52 + math.sin(u * 6.8 + math.pi) * 0.06), k)
            P["hr"] = mixp(REST_R, (0.62, 0.52 + math.sin(u * 6.8) * 0.06), k)
            top = math.cos(u * 3.4)
            P.update(smile=0.6, gaze=(top * 0.7 * k, -0.8 * k), oy=-abs(math.sin(u * 6.8)) * 0.03 * k)
        elif name == "firefly":
            p0 = (math.cos(u * 1.25 + 0.6) * 1.9, math.sin(u * 1.9) * 0.9 - 0.35)
            conv = ramp(u, 3.2, 4.2)
            dot = mixp(p0, (1.28, -0.2), ease(conv)) if u < 4.3 else (1.28, -0.2)
            if u >= 4.7:
                r = u - 4.7
                dot = (1.28 + r * 0.9, -0.2 - r * 2.4)
            g["dot"] = dot
            g["hidden"] = 4.3 <= u < 4.7
            hand = (dot[0] * 0.85, dot[1] * 0.85) if u < 4.3 else (1.25, -0.2)
            P["hr"] = mixp(REST_R, hand, ramp(u, 0.6, 1.2) * (1 - ramp(u, 5.0, 5.5)))
            P["gaze"] = (max(-1, min(1, dot[0] / 1.5)), max(-1, min(1, dot[1] / 1.2)))
            P["smile"] = 0.3
            if 4.3 <= u < 4.8:
                P.update(style="arc", smile=0.9, cheek=0.8)
            if not g["fired"] and u >= 4.3:
                g["fired"] = True
                self._burst(7, (1.25, -0.2))
        elif name == "bubbles":
            k = ramp(u, 0.0, 0.6) * (1 - ramp(u, 4.1, 4.7))
            g["ring"] = ring = (1.34, 0.12)                          # el aro, a un brazo de distancia
            P["hr"] = mixp(REST_R, (1.0, 0.78), k)
            P["hl"] = mixp(REST_L, (-0.95, 0.5), 0.4 * k)
            blowing = 0.9 <= u < 4.1
            cyc = (u - 0.9) / 1.5                                    # ciclos: soplo suave → pompa grande; soplo fuerte → ráfaga
            idx, ph = int(cyc), cyc % 1
            strong = idx % 2 == 1
            g["blow"] = blowing and ph < 0.7
            g["infl"] = ramp(ph, 0.0, 0.7) if (blowing and not strong) else 0.0
            P.update(ang=5 * k, smile=0.15, gaze=(0.9 * k, 0.1 * k), open=1.0 - 0.1 * k, cheek=0.8 * k if g["blow"] else 0.0)
            if g["blow"]:
                P.update(mouth=0.2 + 0.12 * math.sin(ph * 30), smile=0.0)
            if blowing and ph >= 0.72 and g.get("rel", -1) != idx:
                g["rel"] = idx
                self._release_bubbles(ring, strong)
        elif name == "dance":
            k = ramp(u, 0, 0.5) * (1 - ramp(u, 4.4, 5.0))
            s = math.sin(u * 4.2)
            P.update(ox=s * 0.2 * k, ang=s * 9 * k, oy=-abs(s) * 0.1 * k, sx=1 + 0.05 * math.cos(u * 8.4) * k,
                     sy=1 - 0.05 * math.cos(u * 8.4) * k, smile=1.0, cheek=0.8 * k)
            if k > 0.5:
                P["style"] = "arc"
            P["hl"] = mixp(REST_L, (-1.2, -0.2 + math.sin(u * 8.4 + math.pi) * 0.5), k)
            P["hr"] = mixp(REST_R, (1.2, -0.2 + math.sin(u * 8.4) * 0.5), k)
            if 0.5 < u < 4.5:
                self._emit("note", g, 2.2, dt)
        elif name == "peekaboo":
            cover = (0.3, -0.05)
            hl = kf(u, [(0, REST_L), (0.5, (-cover[0], cover[1])), (1.8, (-cover[0], cover[1])), (2.0, (-1.35, -0.45)), (2.7, (-1.35, -0.45)), (3.6, REST_L)])
            hr = kf(u, [(0, REST_R), (0.5, cover), (1.8, cover), (2.0, (1.35, -0.45)), (2.7, (1.35, -0.45)), (3.6, REST_R)])
            P.update(hl=hl, hr=hr, hand_r=1 + 0.5 * bump(u, 0.3, 2.0))
            if 2.0 <= u < 2.9:
                P.update(open=1.5, mouth=0.7, smile=0.0, oy=-0.22 * math.exp(-(u - 2.0) * 4) * abs(math.sin((u - 2.0) * 9)))
            elif u >= 2.9:
                P.update(style="arc", smile=1.0, cheek=1.0)
            if not g["fired"] and u >= 2.0:
                g["fired"] = True
                self._burst(8)
        elif name == "spin":
            sp = ramp(u, 0.3, 1.3)
            P.update(ang=720 * ease(sp), oy=-0.42 * math.sin(math.pi * sp) if 0.3 < u < 1.3 else 0.0)
            if u < 0.3:
                P.update(sy=1 - 0.15 * ramp(u, 0, 0.3), sx=1 + 0.1 * ramp(u, 0, 0.3))
            if 0.3 <= u < 1.5:
                P["hl"], P["hr"] = (-1.4, -0.1), (1.4, -0.1)
                P.update(open=1.3, mouth=0.4)
            if 1.3 <= u < 1.6:
                P.update(sy=0.85, sx=1.12)
            if u >= 1.5:
                dz = 1 - ramp(u, 1.8, 2.8)
                P.update(style="swirl", smile=-0.15, mouth=0.15 * dz, ox=math.sin(u * 5) * 0.12 * dz)
        elif name == "clock":
            hl = kf(u, [(0, REST_L), (0.5, (-0.7, 0.1)), (2.0, (-0.7, 0.1)), (2.4, (-1.35, 0.3)), (3.0, (-1.35, 0.3)), (3.8, REST_L)])
            hr = kf(u, [(0, REST_R), (2.0, REST_R), (2.4, (1.35, 0.3)), (3.0, (1.35, 0.3)), (3.8, REST_R)])
            P.update(hl=hl, hr=hr, gaze=(-0.9, -0.7) if u < 2.2 else (0, 0.1), smile=0.3 if u < 2.2 else -0.2,
                     sy=1 - 0.05 * bump(u, 2.2, 3.2))
        elif name == "sneeze":
            tis = ramp(u, 0.6, 1.0) * (1 - ramp(u, 2.9, 3.3))
            hr = mixp(REST_R, (0.16, 0.27), tis)                    # saca un pañuelo y se lo lleva a la nariz
            if 2.3 <= u < 2.9:                                      # y se suena
                hr = (0.16 + math.sin((u - 2.3) * 16) * 0.07, 0.27)
            P["hr"] = hr
            if u < 1.35:                                            # toma aire: «ah… ahh…» (dos pulsos)
                b = ramp(u, 0, 1.3)
                pulse = 0.5 + 0.5 * math.sin(u * 9)
                P.update(ang=-(3 + 7 * b) - 2 * pulse, oy=-0.05 * b, sy=1 + 0.04 * b, open=1 - 0.6 * b,
                         mouth=(0.25 + 0.45 * b) * (0.7 + 0.3 * pulse), smile=0.0, ox=math.sin(u * 26) * 0.012 * b)
            elif u < 1.65:                                          # ¡ACHÍS! (cabeza hacia delante, ojos apretados)
                r = ramp(u, 1.35, 1.5)
                P.update(ang=-10 + 26 * r, oy=0.06 * r, sx=1 + 0.2 * r, sy=1 - 0.18 * r, style="squeeze", mouth=1.0, smile=0.0)
                if not g["fired"]:
                    g["fired"] = True
                    self.tipv[0] += 5.0                             # la antena sale disparada
                    self._puff((0.2, 0.3))
                self._emit("spray", g, 110, dt)
            else:                                                   # rebote, sorbe y se recompone
                d = math.exp(-(u - 1.65) * 4.5)
                P.update(ang=16 * d * math.cos((u - 1.65) * 14), sx=1 + 0.06 * d, sy=1 - 0.05 * d,
                         oy=-0.03 * bump(u, 2.05, 2.2) - 0.03 * bump(u, 2.3, 2.45))
                if u > 2.0:
                    P.update(open=1.1, smile=0.15, cheek=0.7)
        return P

    # ───────────── pose por estado / emoción ─────────────
    def _state_pose(self):
        st, e, t, lvl = self.state, self.emotion, self.t, self.level
        sway = math.sin(t * 1.6) * 0.03
        L, Rr, hr_scale = (REST_L[0], REST_L[1] + sway), (REST_R[0], REST_R[1] - sway), 1.0
        p = self.emo_t / self.emo_dur if e else 0.0
        if e == "happy":
            gap = 0.12 + 0.12 * abs(math.sin(t * 14))
            L, Rr = (-gap, 0.55), (gap, 0.55)
        elif e == "sad":
            L, Rr = (-0.98, 0.98), (0.98, 0.98)
        elif e == "surprised":
            L, Rr = (-1.3, -0.8), (1.3, -0.8)
        elif e == "love":
            L, Rr = (-0.68, 0.28), (0.68, 0.28)
        elif e == "perk":
            Rr = (1.4 + math.sin(t * 16) * 0.12, -0.55)
        elif e == "ring":
            L, Rr = (-1.2 + math.sin(t * 34) * 0.1, -1.0), (1.2 + math.sin(t * 34) * 0.1, -1.0)
        elif st == "hearing":
            Rr = (1.0, -0.22 + math.sin(t * 5) * 0.03)
        elif st == "thinking":
            Rr, L = (0.3, 0.52 + math.sin(t * 6) * 0.03), (0.62, 0.9)
            if (t % 7) > 5.6:  # a ratos se rasca la cabeza
                Rr = (0.55 + math.sin(t * 14) * 0.08, -0.92)
        elif st == "speaking":
            ph = t * 3.1
            L = (-1.15, 0.25 - lvl * 0.6 + math.sin(ph) * 0.14)
            Rr = (1.15, 0.25 - lvl * 0.6 + math.sin(ph + 2.2) * 0.14)
        elif st == "muted":
            Rr = (0.1, 0.4)  # «shhh»
        elif st == "listening":
            L, Rr = (-0.98, 0.5), (0.98, 0.5)
        elif st == "loading":
            up = 0.5 + 0.5 * math.sin(t * 1.4)
            L, Rr = (-0.7, 0.4 - 1.6 * up), (0.7, 0.4 - 1.6 * up)
        return dict(hl=L, hr=Rr)

    # ───────────── cara ─────────────
    def _targets(self, blink, pose):
        st, e, lvl, sl, t = self.state, self.emotion, self.level, self.sleepy, self.t
        T = dict(open=1.0, w=1.0, smile=0.45, mouth=0.0, cheek=0.0, style="round", brow=0.0)
        if st == "idle":
            T.update(open=1.0 - 0.82 * sl, smile=0.45 - 0.4 * sl)
        elif st == "listening":
            T.update(open=1.12, smile=0.2)
        elif st == "hearing":
            T.update(open=1.28, smile=0.05, mouth=0.1 + lvl * 0.35)
        elif st == "thinking":
            T.update(open=0.92, smile=-0.05)
        elif st == "speaking":
            T.update(smile=0.3, mouth=min(1.0, lvl * 1.15))
        elif st == "muted":
            T.update(open=0.1, smile=0.0, style="line")
        elif st == "loading":
            T.update(open=0.55, smile=0.15)
        if self.micro == "hum":
            T.update(smile=0.95, cheek=0.7)
        if st == "idle" and not e:
            for k in ("open", "w", "smile", "mouth", "cheek", "style"):
                if k in pose:
                    T[k] = pose[k]
        if e == "happy":
            T.update(style="arc", smile=1.0, cheek=1.0)
        elif e == "sad":
            T.update(open=0.85, smile=-0.9, brow=1.0, mouth=0.0)
        elif e == "surprised":
            T.update(open=1.5, w=1.15, smile=0.0, mouth=0.85)
        elif e == "love":
            T.update(style="heart", smile=0.9, cheek=1.0)
        elif e == "perk":
            T.update(open=1.45, smile=0.6)
        elif e == "ring":
            T.update(open=1.3, smile=0.0, mouth=0.5 + 0.3 * math.sin(t * 30))
        if st == "speaking" and e in ("happy", "love", "perk"):
            T["mouth"] = min(1.0, lvl * 1.1)
        T["open"] *= (1 - blink)
        return T

    # ───────────── simulación ─────────────
    def advance(self, dt=None):
        now = time.time()
        dt = min(0.05, now - self._last) if dt is None else dt
        self._last = now
        self.t += dt
        t, R = self.t, self._R()
        self.birth = min(1.0, self.birth + dt / 0.9)
        self.level += (self.target - self.level) * (0.55 if self.target > self.level else 0.12)
        self.target *= 0.96 if self.state == "speaking" else 0.88

        if self.emotion:
            self.emo_t += dt
            if self.emo_t >= self.emo_dur:
                self.emotion = None
        emo_p = min(1.0, self.emo_t / self.emo_dur) if self.emotion else 0.0
        goal = QColor(PALETTE.get(self.state, PALETTE["idle"]))
        tint = EMOTION_TINT.get(self.emotion)
        if self.emotion == "happy":
            goal = goal.lighter(114)  # se ilumina (mezclar con verde lo dejaba gris)
        elif tint:
            goal = _mix(goal, QColor(tint), 0.85 if self.emotion == "ring" else 0.45)
        self.color = _mix(self.color, goal, 0.12)

        self.idle_time = self.idle_time + dt if (self.state == "idle" and not self.emotion) else 0.0
        self.sleepy += (min(1.0, max(0.0, (self.idle_time - config.SLEEP_AFTER) / 12)) - self.sleepy) * min(1.0, dt * 1.5)

        if t >= self.next_blink:
            self.blink_t = 0.0
            self.next_blink = t + (0.28 if self.rnd.random() < 0.18 else self.rnd.uniform(1.8, 5.5))
        self.blink_t += dt
        blink = max(0.0, 1 - abs(self.blink_t - 0.08) / 0.08) if self.blink_t < 0.16 else 0.0

        # trucos idle aleatorios
        idle_ok = self.state == "idle" and not self.emotion and self.sleepy < 0.3
        if self.gag:
            self.gag["u"] += dt
            if self.gag["u"] >= self.gag["dur"] or not idle_ok:
                self.gag, self.next_gag = None, t + self.rnd.uniform(config.GAG_MIN, max(config.GAG_MIN + 0.1, config.GAG_MAX))
        elif config.IDLE_GAGS and idle_ok and t >= self.next_gag and self.birth >= 1:
            self.play_gag()
        prop_goal = 1.0 if self.gag else 0.0
        self.prop_a += (prop_goal - self.prop_a) * min(1.0, dt * (12 if prop_goal else 7))
        if not self.gag and self.prop_a < 0.02:
            self.pg = None
        pose = self._gag_pose(self.gag["name"], self.gag["u"], self.gag, dt) if self.gag else {}

        # micro-acciones ligeras (cuando no hay truco)
        if self.micro:
            self.micro_t += dt
            if self.micro_t > 1.5:
                self.micro = None
        if idle_ok and not self.gag and t >= self.next_micro and not self.micro:
            self.micro, self.micro_t = self.rnd.choice(["tilt", "sparkle", "hum", "look"]), 0.0
            self.next_micro = t + self.rnd.uniform(5, 11)

        # mirada
        if self.mouse:
            w, h = self.width(), self.height()
            self.gaze_tgt = [max(-1, min(1, (self.mouse[0] - w / 2) / (w * 0.3))), max(-1, min(1, (self.mouse[1] - h / 2) / (h * 0.3)))]
        elif "gaze" in pose:
            self.gaze_tgt = list(pose["gaze"])
        elif self.state == "thinking":
            self.gaze_tgt = [0.55 * math.sin(t * 1.7), -0.7]
        elif self.state in ("listening", "hearing", "speaking"):
            self.gaze_tgt = [0.12 * math.sin(t * 2.1), 0.0]
        elif self.micro == "look":
            self.gaze_tgt = [math.sin(self.micro_t * 4.5) * 0.95, -0.15]
        elif t >= self.next_gaze:
            self.gaze_tgt = [self.rnd.uniform(-0.9, 0.9), self.rnd.uniform(-0.5, 0.4)]
            self.next_gaze = t + self.rnd.uniform(1.4, 4.0)
        k = min(1.0, dt * 8)
        self.gaze = [self.gaze[0] + (self.gaze_tgt[0] - self.gaze[0]) * k, self.gaze[1] + (self.gaze_tgt[1] - self.gaze[1]) * k]

        # cara
        T = self._targets(blink, pose)
        self.style, self.brow = T["style"], T["brow"]
        kf_ = 1 - math.exp(-dt * 14)
        self.eye_open += (T["open"] - self.eye_open) * kf_
        self.eye_w += (T["w"] - self.eye_w) * kf_
        self.smile += (T["smile"] - self.smile) * kf_
        self.mouth += (T["mouth"] - self.mouth) * (1 - math.exp(-dt * 24))
        self.cheek += (T["cheek"] - self.cheek) * (1 - math.exp(-dt * 8))
        self.glasses += (pose.get("glasses", 0.0) - self.glasses) * min(1.0, dt * 10)

        # manos (muelle) y antena
        sp = self._state_pose()
        goals = (pose.get("hl") or sp["hl"], pose.get("hr") or sp["hr"])
        self.hand_r += (pose.get("hand_r", 1.0) - self.hand_r) * min(1.0, dt * 12)
        for i in (0, 1):
            for ax in (0, 1):
                self.hvel[i][ax] += (goals[i][ax] - self.hand[i][ax]) * 220 * dt
                self.hvel[i][ax] *= math.exp(-14 * dt)
                self.hand[i][ax] += self.hvel[i][ax] * dt
        st, lvl = self.state, self.level
        if self.emotion == "sad" or self.sleepy > 0.5:
            tip = (0.38, -1.15)
        elif self.emotion == "surprised":
            tip = (0.0, -1.75)
        elif st == "thinking":
            tip = (math.cos(t * 5) * 0.16, -1.5 + math.sin(t * 5) * 0.08)
        elif self.gag and self.gag["name"] == "dance":
            tip = (math.sin(t * 8.4) * 0.3, -1.5)
        else:
            tip = (math.sin(t * 1.3) * 0.12 + (self.body[0] / max(R, 1)) * -0.8, -1.55)
        for ax in (0, 1):
            self.tipv[ax] += (tip[ax] - self.tip[ax]) * 90 * dt
            self.tipv[ax] *= math.exp(-9 * dt)
            self.tip[ax] += self.tipv[ax] * dt
        glow = {"listening": 0.6 + 0.3 * math.sin(t * 3), "hearing": 0.5 + lvl, "speaking": 0.4 + lvl,
                "thinking": 0.7 + 0.3 * math.sin(t * 9), "muted": 0.1}.get(st, 0.45 + 0.2 * math.sin(t * 1.4))
        self.antenna_glow += (glow - self.antenna_glow) * min(1.0, dt * 8)

        # cuerpo
        sl, e, mp = self.sleepy, self.emotion, min(1.0, self.micro_t / 1.5)
        ox = pose.get("ox", 0.0) * R
        oy = pose.get("oy", 0.0) * R
        ang = pose.get("ang", 0.0)
        sx, sy = pose.get("sx", 1.0), pose.get("sy", 1.0)
        br = 1 + 0.015 * math.sin(t * (1.3 - 0.6 * sl))
        sx, sy = sx * br, sy * br
        oy += math.sin(t * 1.6) * R * 0.035 * (1 - 0.6 * sl)
        if e == "happy":
            oy -= abs(math.sin(emo_p * math.pi * 3)) * (1 - emo_p) * R * 0.28
        elif e == "sad":
            ox += math.sin(t * 38) * R * 0.035 * (1 - emo_p)
        elif e == "ring":
            ox += math.sin(t * 34) * R * 0.06
            ang += math.sin(t * 34) * 3
        elif e == "surprised":
            sq = (1 - emo_p) ** 2
            sx, sy = sx * (1 + 0.16 * sq), sy * (1 - 0.12 * sq)
        elif e == "perk":
            pop = 1 + 0.09 * math.sin(min(1.0, emo_p * 2) * math.pi)
            sx, sy = sx * pop, sy * pop
        if self.micro == "tilt":
            ang += math.sin(mp * math.pi) * 8
        if st == "hearing":
            ang += (lvl - 0.3) * 6 * math.sin(t * 3.0) + 4
        if st == "speaking":
            sx, sy, ang = sx * (1 + lvl * 0.07), sy * (1 + lvl * 0.07), ang + math.sin(t * 2.6) * 1.8
        if st == "thinking":
            ang += math.sin(t * 1.1) * 3
        bo = math.exp(-6 * (t - self.kick_t)) * math.sin(15 * (t - self.kick_t)) if t - self.kick_t < 1.2 else 0.0
        sx, sy = sx * (1 + 0.09 * bo), sy * (1 - 0.09 * bo)
        if self.mouse:
            ox, oy = ox + self.gaze[0] * R * 0.06, oy + self.gaze[1] * R * 0.04
        self.body = (ox, oy, ang, sx, sy)

        self._spawn_ambient(dt)
        for f in self.fx:
            f["age"] += dt
            if f["age"] > 0:
                f["vy"] += f["g"] * dt
                f["x"] += f["vx"] * dt
                f["y"] += f["vy"] * dt
                f["rot"] = f.get("rot", 0) + f.get("vr", 0) * dt
        for f in self.fx:
            if f["k"] == "bubble" and f["age"] >= f["life"]:
                px = f["x"] + math.sin(f["age"] * 2.4 + f["ph"]) * f["size"] * 0.7
                py = f["y"] + math.sin(f["age"] * 1.7 + f["ph"]) * f["size"] * 0.3
                self.fx.append(dict(k="pop", x=px, y=py, vx=0, vy=0, g=0, life=0.28, age=0, size=f["size"], ph=self.rnd.random() * 3))
        self.fx = [f for f in self.fx if f["age"] < f["life"]]
        calm = self.state == "idle" and not self.emotion and not self.fx and not self.micro and not self.gag
        self.timer.setInterval(33 if calm else 16)
        self.update()

    # ───────────── dibujo ─────────────
    def _energy(self):
        st, t = self.state, self.t
        if st in ("thinking", "loading"):
            e = 0.20 + 0.08 * math.sin(t * 3.0)
        elif st == "idle":
            e = 0.05 + 0.03 * math.sin(t * 1.3)
        elif st == "muted":
            e = 0.015
        elif st == "listening":
            e = 0.10 + 0.04 * math.sin(t * 2.0) + self.level * 0.6
        else:
            e = self.level
        return max(0.0, min(1.0, e))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        cx, cy, t, st, c = w / 2, h / 2 - 6, self.t, self.state, self.color
        ease_in = 1 - (1 - self.birth) ** 3
        R = self._R() * ease_in
        e = self._energy()
        p.setPen(Qt.NoPen)

        if self.sleepy > 0.5:  # noche: luna y estrellas
            a = (self.sleepy - 0.5) * 2
            for sx_, sy_, sz, ph in self.stars:
                p.setBrush(_alpha(QColor("#f9e2af"), 200 * a * (0.5 + 0.5 * math.sin(t * 1.5 + ph))))
                p.drawEllipse(QPointF(cx + sx_ * w * 0.46, cy + sy_ * h * 0.46), sz * 0.8, sz * 0.8)
            p.setBrush(_alpha(QColor("#f9e2af"), 230 * a))
            p.drawEllipse(QPointF(cx + w * 0.32, cy - h * 0.33), R * 0.3, R * 0.3)
            p.setBrush(_alpha(QColor(30, 30, 46), 255 * a))
            p.drawEllipse(QPointF(cx + w * 0.32 + R * 0.14, cy - h * 0.33 - R * 0.05), R * 0.27, R * 0.27)

        for i in range(4):  # halo
            r = min(R * (1.4 + i * 0.45) * (1 + e * 0.3 + 0.03 * math.sin(t * 1.1 + i)), cy - 2, h - cy - 2)
            g = QRadialGradient(QPointF(cx, cy), r)
            g.setColorAt(0, _alpha(c, 70 * (1 - i / 4) * (0.5 + e) * (1 - 0.5 * self.sleepy)))
            g.setColorAt(1, _alpha(c, 0))
            p.setBrush(QBrush(g))
            p.drawEllipse(QPointF(cx, cy), r, r)

        for x0, y0, fx_, fy_, ph, sz in self.motes:  # motas que flotan sin rumbo y titilan (ya no dan vueltas)
            tw = (0.5 + 0.5 * math.sin(t * 0.7 + ph * 3)) ** 2
            x = cx + x0 * w * 0.48 + math.sin(t * fx_ + ph) * R * 0.45
            y = cy + y0 * h * 0.46 + math.cos(t * fy_ * 1.3 + ph * 1.7) * R * 0.35
            p.setBrush(_alpha(c.lighter(140), 150 * tw * ease_in * (0.5 + 0.5 * e)))
            p.drawEllipse(QPointF(x, y), sz, sz)

        self._state_fx(p, cx, cy, R, e)

        ox, oy, ang, sx, sy = self.body
        lift = min(1.0, max(0.0, -oy / max(R, 1)))
        fx_, fy = cx + ox * 0.4, cy + R * 1.66
        p.save()  # resplandor del suelo (círculo aplastado)
        p.translate(fx_, fy)
        p.scale(1, 0.2)
        gl = QRadialGradient(QPointF(0, 0), R * 2.0)
        gl.setColorAt(0, _alpha(c, 90 * ease_in * (0.6 + e)))
        gl.setColorAt(1, _alpha(c, 0))
        p.setBrush(QBrush(gl))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(0, 0), R * 2.0, R * 2.0)
        p.restore()
        sh = 1 - 0.3 * lift  # plataforma: sombra, borde y anillo interior
        p.setBrush(QColor(0, 0, 0, int(70 * ease_in)))
        p.drawEllipse(QPointF(fx_, fy), R * sh, R * 0.15 * sh)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_alpha(c.lighter(130), 135 * ease_in), 1.6))
        p.drawEllipse(QPointF(fx_, fy), R * 1.45, R * 0.24)
        p.setPen(QPen(_alpha(c, 62 * ease_in), 1.2))
        p.drawEllipse(QPointF(fx_, fy), R * 1.05, R * 0.17)
        if st in ("speaking", "hearing", "listening"):  # ondas que se abren por el suelo
            for k in range(2):
                ph = (t * 0.9 + k * 0.5) % 1
                p.setPen(QPen(_alpha(c.lighter(120), 130 * (1 - ph)), 1.4))
                p.drawEllipse(QPointF(fx_, fy), R * (1.05 + ph * 1.2), R * (0.17 + ph * 0.2))
        p.setPen(Qt.NoPen)

        p.save()
        p.translate(cx + ox, cy + oy)
        p.rotate(ang)
        p.scale(sx, sy)
        self._antenna(p, R, c)
        self._arms_behind(p, R, c)
        self._body(p, R, c, e)
        self._face(p, R)
        if self.pg and self.prop_a > 0.02:
            p.setOpacity(self.prop_a)
            self._props(p, R)
            p.setOpacity(1.0)
        self._hands(p, R, c)
        p.restore()

        for f in self.fx:
            self._draw_fx(p, cx, cy, f)

    # --- partes del personaje ---
    def _antenna(self, p, R, c):
        tipx, tipy = self.tip[0] * R, self.tip[1] * R
        path = QPainterPath()
        path.moveTo(0, -R * 0.93)
        path.quadTo(tipx * 0.15, (tipy - R * 0.93) * 0.55 - R * 0.35, tipx, tipy)
        pen = QPen(c.darker(150), max(2.0, R * 0.045))
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        g = QRadialGradient(QPointF(tipx, tipy), R * 0.34)
        g.setColorAt(0, _alpha(c.lighter(170), 230 * self.antenna_glow + 20))
        g.setColorAt(1, _alpha(c, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(QPointF(tipx, tipy), R * 0.34, R * 0.34)
        p.setBrush(c.lighter(120 + int(60 * self.antenna_glow)))
        p.setPen(QPen(c.darker(160), 1.2))
        p.drawEllipse(QPointF(tipx, tipy), R * 0.095, R * 0.095)
        if self.state in ("listening", "hearing"):  # la antena «capta señal»: ondas que salen de la bombilla
            for k in range(3):
                ph = (self.t * 1.15 + k / 3) % 1
                r = R * (0.16 + ph * 0.46)
                pen = QPen(_alpha(c.lighter(150), 210 * (1 - ph) * (0.55 + self.level)), max(1.6, R * 0.035))
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                p.drawArc(QRectF(tipx - r, tipy - r, 2 * r, 2 * r), 35 * 16, 110 * 16)
                p.drawArc(QRectF(tipx - r, tipy - r, 2 * r, 2 * r), 215 * 16, 110 * 16)

    def _shoulder(self, R, i):
        return QPointF((-1 if i == 0 else 1) * R * 0.86, R * 0.22)

    def _arms_behind(self, p, R, c):
        pen = QPen(c.darker(135), R * 0.15)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        for i in (0, 1):
            s, hnd = self._shoulder(R, i), QPointF(self.hand[i][0] * R, self.hand[i][1] * R)
            side = -1 if i == 0 else 1
            ctrl = QPointF((s.x() + hnd.x()) / 2 + side * R * 0.14, (s.y() + hnd.y()) / 2 + R * 0.16)
            path = QPainterPath(s)
            path.quadTo(ctrl, hnd)
            p.drawPath(path)

    def _hands(self, p, R, c):
        for i in (0, 1):
            hx, hy = self.hand[i][0] * R, self.hand[i][1] * R
            r = R * 0.135 * self.hand_r
            g = QRadialGradient(QPointF(hx - r * 0.3, hy - r * 0.35), r * 1.6)
            g.setColorAt(0, c.lighter(185))
            g.setColorAt(1, c.lighter(115))
            p.setBrush(QBrush(g))
            p.setPen(QPen(c.darker(150), 1.3))
            p.drawEllipse(QPointF(hx, hy), r, r)

    def _body(self, p, R, c, e):
        t = self.t
        pts = []
        for i in range(96):
            th = 2 * math.pi * i / 96
            r = R * (1 + 0.05 * math.sin(3 * th + t * 1.7) + 0.04 * math.sin(5 * th - t * 2.3)
                     + e * 0.16 * math.sin(7 * th + t * 5.5) + e * 0.08 * math.sin(11 * th - t * 7))
            pts.append(QPointF(math.cos(th) * r, math.sin(th) * r))
        g = QRadialGradient(QPointF(-R * 0.28, -R * 0.32), R * 1.6)
        g.setColorAt(0, c.lighter(175))
        g.setColorAt(0.5, c)
        g.setColorAt(1, c.darker(190))
        p.setBrush(QBrush(g))
        p.setPen(QPen(_alpha(c.lighter(150), 120), 1.4))
        p.drawPolygon(QPolygonF(pts))
        p.setPen(Qt.NoPen)
        p.setBrush(_alpha(QColor("white"), 60))
        p.drawEllipse(QPointF(-R * 0.4, -R * 0.55), R * 0.2, R * 0.09)

    def _face(self, p, R):
        gx, gy = self.gaze
        ew, eh = R * 0.135 * self.eye_w, R * 0.205
        ey = -R * 0.04 + gy * R * 0.04
        style, op = self.style, max(0.0, self.eye_open)
        for side in (-1, 1):
            x = side * R * 0.33 + gx * R * 0.05
            p.setPen(Qt.NoPen)
            p.setBrush(INK)
            if style == "round":
                hh = max(R * 0.022, eh * op)
                p.drawEllipse(QPointF(x, ey), ew, hh)
                if hh > R * 0.08:
                    p.setBrush(QColor(255, 255, 255, 235))
                    p.drawEllipse(QPointF(x - ew * 0.28 + gx * R * 0.02, ey - hh * 0.32), ew * 0.30, ew * 0.30)
                    p.setBrush(QColor(255, 255, 255, 130))
                    p.drawEllipse(QPointF(x + ew * 0.32, ey + hh * 0.30), ew * 0.14, ew * 0.14)
            elif style == "heart":
                p.setBrush(PINK)
                p.drawPath(heart_path(x, ey, ew * 1.05))
                p.setBrush(QColor(255, 255, 255, 200))
                p.drawEllipse(QPointF(x - ew * 0.4, ey - ew * 0.35), ew * 0.22, ew * 0.22)
            elif style == "swirl":  # mareado
                pen = QPen(INK, R * 0.04)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                path = QPainterPath()
                for k in range(40):
                    a = k * 0.45 + self.t * 6 * side
                    r = ew * 1.15 * k / 40
                    pt = QPointF(x + math.cos(a) * r, ey + math.sin(a) * r)
                    path.moveTo(pt) if k == 0 else path.lineTo(pt)
                p.drawPath(path)
            elif style == "squeeze":  # ojos apretados > <
                pen = QPen(INK, R * 0.065)
                pen.setCapStyle(Qt.RoundCap)
                pen.setJoinStyle(Qt.RoundJoin)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                path = QPainterPath(QPointF(x + side * ew, ey - eh * 0.55))
                path.lineTo(x - side * ew * 0.7, ey)
                path.lineTo(x + side * ew, ey + eh * 0.55)
                p.drawPath(path)
            else:
                pen = QPen(INK, R * 0.07)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                path = QPainterPath()
                if style == "arc":
                    path.moveTo(x - ew * 1.15, ey + eh * 0.28)
                    path.quadTo(x, ey - eh * 1.1, x + ew * 1.15, ey + eh * 0.28)
                else:
                    path.moveTo(x - ew, ey)
                    path.quadTo(x, ey + eh * 0.45, x + ew, ey)
                p.drawPath(path)
            if self.brow > 0.05:
                pen = QPen(INK, R * 0.045)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.drawLine(QPointF(x - side * ew * 1.2, ey - eh * 1.75), QPointF(x + side * ew * 1.2 - side * ew * 0.3, ey - eh * 1.25))
            if self.glasses > 0.03:  # gafas de lectura
                pen = QPen(_alpha(QColor("#cdd6f4"), 235 * self.glasses), R * 0.035)
                p.setPen(pen)
                p.setBrush(_alpha(QColor(255, 255, 255), 28 * self.glasses))
                p.drawEllipse(QPointF(x, ey), ew * 1.75, ew * 1.75)
        if self.glasses > 0.03:
            p.setPen(QPen(_alpha(QColor("#cdd6f4"), 235 * self.glasses), R * 0.035))
            p.drawLine(QPointF(-R * 0.33 + ew * 1.75, ey), QPointF(R * 0.33 - ew * 1.75, ey))
        p.setPen(Qt.NoPen)
        if self.cheek > 0.03:
            p.setBrush(QColor(243, 139, 168, int(110 * self.cheek)))
            for side in (-1, 1):
                p.drawEllipse(QPointF(side * R * 0.6, R * 0.2), R * 0.12, R * 0.08)
        my = R * 0.33
        if self.mouth > 0.08:
            mw, mh = R * 0.20 * (0.9 + 0.5 * self.mouth), R * 0.30 * self.mouth
            p.setBrush(INK)
            p.drawEllipse(QPointF(0, my + mh * 0.15), mw, mh)
            p.setBrush(QColor(243, 139, 168, 210))
            p.drawEllipse(QPointF(0, my + mh * 0.55), mw * 0.6, mh * 0.38)
        else:
            pen = QPen(INK, R * 0.05)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            path = QPainterPath()
            path.moveTo(-R * 0.16, my)
            path.quadTo(0, my + self.smile * R * 0.24, R * 0.16, my)
            p.drawPath(path)
        if self.sleepy > 0.9 and self.state == "idle":  # burbuja de ronquido
            k = 0.6 + 0.4 * math.sin(self.t * 1.3)
            p.setPen(QPen(_alpha(QColor("#cdd6f4"), 200), 1.6))
            p.setBrush(_alpha(QColor("#cdd6f4"), 40))
            p.drawEllipse(QPointF(R * 0.22, my + R * 0.05), R * 0.14 * k, R * 0.14 * k)

    # --- efectos de fondo según el estado ---
    def _state_fx(self, p, cx, cy, R, e):
        t, st, lvl, c = self.t, self.state, self.level, self.color
        p.setBrush(Qt.NoBrush)
        if st in ("listening", "hearing"):  # ondas que convergen hacia ti
            for k in range(3):
                ph = (t * 0.7 + k / 3) % 1
                r = R * (2.15 - ph * 1.0)
                p.setPen(QPen(_alpha(c.lighter(120), 150 * ph * (0.5 + lvl)), 2))
                p.drawEllipse(QPointF(cx, cy), r, r)
        if st == "hearing":  # medidor de voz bajo los pies
            n = 11
            for i in range(n):
                v = max(0.08, min(1.0, lvl * (0.5 + 0.5 * math.sin(i * 1.3 + t * 9)) * 1.4 + 0.05))
                x = cx + (i - (n - 1) / 2) * R * 0.2
                pen = QPen(_alpha(c.lighter(130), 200), 4)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.drawLine(QPointF(x, cy + R * 1.95), QPointF(x, cy + R * 1.95 - v * R * 0.55))
        if st == "speaking":  # ondas de sonido que salen de la boca
            for k in range(3):
                ph = (t * 1.5 + k / 3) % 1
                r = R * (1.15 + ph * 0.9)
                p.setPen(QPen(_alpha(c.lighter(125), 190 * (1 - ph) * min(1.0, lvl * 2 + 0.2)), 3))
                for a0 in (-38, 142):
                    p.drawArc(QRectF(cx - r, cy + R * 0.1 - r, 2 * r, 2 * r), int((a0) * 16), 76 * 16)
        if st in ("thinking", "loading"):  # burbuja de pensamiento con icono que cambia
            bx, by, br = cx + R * 1.55, cy - R * 1.45, R * 0.52
            p.setPen(Qt.NoPen)
            for k, (dx, dy, rr) in enumerate(((0.95, -0.95, 0.07), (1.2, -1.15, 0.11), (1.4, -1.35, 0.15))):
                p.setBrush(_alpha(QColor("#cdd6f4"), 190))
                p.drawEllipse(QPointF(cx + R * dx * 0.93, cy + R * dy * 0.93), R * rr, R * rr)
            p.setBrush(_alpha(QColor("#cdd6f4"), 225))
            p.drawEllipse(QPointF(bx, by), br * 1.05, br * 0.88)
            icon = int(t / 2.0) % 3
            p.save()
            p.translate(bx, by)
            if icon == 0:
                p.rotate(t * 70)
                p.setBrush(QColor("#fab387"))
                p.drawPath(gear_path(br * 0.62))
                p.setBrush(QColor("#cdd6f4"))
                p.drawEllipse(QPointF(0, 0), br * 0.2, br * 0.2)
            elif icon == 1:
                p.setPen(QColor("#1e1e2e"))
                p.setFont(QFont("sans", max(10, int(br * 0.9)), QFont.Bold))
                p.drawText(QRectF(-br, -br, 2 * br, 2 * br), Qt.AlignCenter, "?")
            else:
                p.setBrush(QColor("#1e1e2e"))
                for k in range(3):
                    s = br * (0.13 + 0.07 * max(0.0, math.sin(t * 5 - k * 1.1)))
                    p.drawEllipse(QPointF((k - 1) * br * 0.5, 0), s, s)
            p.restore()
        if self.emotion == "ring":  # campana que suena + ondas
            for k in range(3):
                ph = (t * 1.1 + k / 3) % 1
                p.setPen(QPen(_alpha(QColor("#f9e2af"), 200 * (1 - ph)), 3))
                rr = R * (1.25 + ph * 0.95)
                p.drawEllipse(QPointF(cx, cy), rr, rr)
            p.save()
            p.translate(cx, cy - R * 1.95)
            p.rotate(math.sin(t * 22) * 22)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#f9e2af"))
            bell = QPainterPath()
            bell.moveTo(-R * 0.26, R * 0.2)
            bell.cubicTo(-R * 0.26, -R * 0.36, R * 0.26, -R * 0.36, R * 0.26, R * 0.2)
            bell.closeSubpath()
            p.drawPath(bell)
            p.drawEllipse(QPointF(0, R * 0.27), R * 0.06, R * 0.06)
            p.restore()
        p.setPen(Qt.NoPen)

    # --- utilería de los trucos ---
    def _props(self, p, R):
        g = self.pg
        name, u = g["name"], g["u"]
        H = lambda i: QPointF(self.hand[i][0] * R, self.hand[i][1] * R)
        p.setPen(Qt.NoPen)
        if name == "read":
            self._book(p, R, u)
        elif name == "tea" and "cup" in g:
            cx_, cy_ = g["cup"][0] * R, g["cup"][1] * R
            sip = ramp(u, 2.0, 2.3) * (1 - ramp(u, 2.9, 3.2))
            blow = 1.1 <= u < 1.9
            p.save()
            p.translate(cx_, cy_)
            p.scale(1.25, 1.25)
            p.translate(-cx_, -cy_)
            p.setBrush(QColor("#cdd6f4"))                                  # platillo
            p.setPen(QPen(QColor("#9399b2"), 1.2))
            p.drawEllipse(QPointF(cx_, cy_ + R * 0.19), R * 0.27, R * 0.05)
            p.save()
            p.translate(cx_, cy_)
            p.rotate(-34 * sip)                                           # se inclina al beber
            p.setBrush(QColor("#f5e0dc"))
            p.setPen(QPen(QColor("#cba6f7"), 1.5))
            p.drawRoundedRect(QRectF(-R * 0.17, -R * 0.11, R * 0.34, R * 0.28), R * 0.07, R * 0.07)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor("#f5e0dc"), R * 0.045))                  # asa
            p.drawArc(QRectF(R * 0.1, -R * 0.07, R * 0.22, R * 0.17), -90 * 16, 180 * 16)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#a6733a"))                                 # té
            p.drawEllipse(QPointF(0, -R * 0.09), R * 0.15, R * 0.035)
            p.restore()
            for k in range(3):                                            # vapor (se dobla cuando sopla)
                ph = (u * 0.8 + k * 0.33) % 1
                bend = R * 0.08 * math.sin(u * 3 + k) + (R * 0.22 * ph if blow else 0.0)
                x0 = cx_ + (k - 1) * R * 0.07
                p.setPen(QPen(_alpha(QColor("#cdd6f4"), 160 * (1 - ph) * (1 - sip)), 2))
                path = QPainterPath(QPointF(x0, cy_ - R * 0.15))
                path.cubicTo(x0 + bend * 0.5, cy_ - R * 0.26 - ph * R * 0.2, x0 - bend * 0.3 + bend, cy_ - R * 0.36 - ph * R * 0.2,
                             x0 + bend, cy_ - R * 0.5 - ph * R * 0.25)
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
            p.restore()
        elif name == "juggle":
            for k in range(3):
                ph = (u * 1.7 + k * 2 / 3) % 2
                leg, s = int(ph), ph % 1
                a, b = (H(1), H(0)) if leg == 0 else (H(0), H(1))
                x, y = a.x() + (b.x() - a.x()) * s, a.y() + (b.y() - a.y()) * s - 4 * s * (1 - s) * R * 1.3 - R * 0.1
                p.setBrush(QColor(CONFETTI[k]))
                p.setPen(QPen(QColor(255, 255, 255, 120), 1.2))
                p.drawEllipse(QPointF(x, y), R * 0.12, R * 0.12)
        elif name == "firefly" and not g.get("hidden") and "dot" in g:
            d = g["dot"]
            x, y = d[0] * R, d[1] * R
            g = QRadialGradient(QPointF(x, y), R * 0.34)
            g.setColorAt(0, QColor(249, 226, 175, 230))
            g.setColorAt(1, QColor(249, 226, 175, 0))
            p.setBrush(QBrush(g))
            p.drawEllipse(QPointF(x, y), R * 0.34, R * 0.34)
            p.setBrush(QColor("#fffbe6"))
            p.drawEllipse(QPointF(x, y), R * 0.06, R * 0.06)
            wing = 0.5 + 0.5 * math.sin(u * 45)
            p.setBrush(QColor(205, 214, 244, 150))
            for s in (-1, 1):
                p.drawEllipse(QPointF(x + s * R * 0.07, y - R * 0.05), R * 0.07 * wing + R * 0.02, R * 0.04)
        elif name == "bubbles" and "ring" in g:
            rx, ry, ringr = g["ring"][0] * R, g["ring"][1] * R, R * 0.2
            hand = H(1)
            end = QPointF(rx - ringr * 0.15, ry + ringr * 0.99)
            pen = QPen(QColor("#b4a0e6"), R * 0.055)                       # varita (mango con brillo)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(hand, end)
            p.setPen(QPen(QColor("#e6d9ff"), R * 0.018))
            p.drawLine(QPointF(hand.x() - R * 0.012, hand.y()), QPointF(end.x() - R * 0.012, end.y()))
            film = QRadialGradient(QPointF(rx - ringr * 0.3, ry - ringr * 0.3), ringr * 1.5)  # película de jabón
            film.setColorAt(0, QColor(137, 220, 235, 80))
            film.setColorAt(1, QColor(245, 194, 231, 45))
            p.setBrush(QBrush(film))
            p.setPen(QPen(QColor("#f9e2af"), R * 0.045))
            p.drawEllipse(QPointF(rx, ry), ringr, ringr)
            infl = g.get("infl", 0.0)
            if infl > 0.02:                                               # la pompa se infla desde el aro hacia donde sopla
                r = ringr * 0.4 + R * 0.28 * ease(infl)
                bx, by = rx + ringr * 0.5 + r * 0.85, ry - r * 0.04
                bg = QRadialGradient(QPointF(bx, by), r)
                bg.setColorAt(0, QColor(137, 220, 235, 0))
                bg.setColorAt(0.75, QColor(137, 220, 235, 40))
                bg.setColorAt(1, QColor(245, 194, 231, 120))
                p.setBrush(QBrush(bg))
                p.setPen(QPen(_alpha(QColor("#cdd6f4"), 210), 1.5))
                p.drawEllipse(QPointF(bx, by), r * (1 + 0.05 * math.sin(u * 22)), r * (1 - 0.03 * math.sin(u * 22)))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 190))
                p.drawEllipse(QPointF(bx - r * 0.35, by - r * 0.38), r * 0.2, r * 0.13)
            if g.get("blow"):                                             # el soplido: rayitas que viajan de la boca al aro
                for i in range(3):
                    sp = (u * 2.4 + i / 3) % 1
                    x0, y0 = R * 0.42 + (rx - ringr * 1.2 - R * 0.42) * sp, R * 0.34 + (ry - R * 0.34) * sp + math.sin(sp * 9 + i) * R * 0.04
                    p.setPen(QPen(_alpha(QColor("#cdd6f4"), 230 * (1 - sp) * ramp(sp, 0, 0.12)), max(1.5, R * 0.03)))
                    p.drawLine(QPointF(x0, y0), QPointF(x0 + R * 0.13, y0 + (ry - R * 0.34) * 0.1))
            p.setPen(Qt.NoPen)
        elif name == "clock":
            pop = ease(ramp(u, 0.3, 0.7)) * (1 - ease(ramp(u, 2.6, 3.0)))
            if pop > 0.02:
                p.save()
                p.translate(-R * 1.5, -R * 1.1)
                p.scale(pop, pop)
                p.setBrush(QColor("#cdd6f4"))
                p.setPen(QPen(QColor("#45475a"), R * 0.05))
                p.drawEllipse(QPointF(0, 0), R * 0.42, R * 0.42)
                p.setPen(QPen(QColor("#6c7086"), R * 0.035))
                for k in range(12):  # marcas de las horas
                    a = math.radians(k * 30)
                    r0 = R * (0.3 if k % 3 == 0 else 0.35)
                    p.drawLine(QPointF(math.cos(a) * r0, math.sin(a) * r0), QPointF(math.cos(a) * R * 0.38, math.sin(a) * R * 0.38))
                now = datetime.datetime.now()
                for hh, ln, wd, ang in ((1, 0.22, 0.05, (now.hour % 12 + now.minute / 60) * 30),
                                        (1, 0.33, 0.035, now.minute * 6 + now.second * 0.1)):
                    a = math.radians(ang - 90)
                    p.setPen(QPen(QColor("#1e1e2e"), R * wd))
                    p.drawLine(QPointF(0, 0), QPointF(math.cos(a) * R * ln, math.sin(a) * R * ln))
                p.restore()
        elif name == "spin" and u > 1.5:
            fade = 1 - ramp(u, 2.4, 2.8)
            for k in range(3):
                a = u * 5 + k * 2.094
                p.setBrush(_alpha(QColor(CONFETTI[k]), 255 * fade))
                p.save()
                p.translate(math.cos(a) * R * 0.6, -R * 1.25 + math.sin(a) * R * 0.14)
                p.drawPath(star_path(R * 0.1))
                p.restore()
        elif name == "sneeze":
            tis = ramp(u, 0.6, 1.0) * (1 - ramp(u, 2.9, 3.3))
            if tis > 0.05:                                                # pañuelo
                h_ = H(1)
                p.setOpacity(self.prop_a * min(1.0, tis * 3))
                p.save()
                p.translate(h_.x(), h_.y() - R * 0.05)
                p.rotate(-15)
                p.setBrush(QColor("#fdfdfd"))
                p.setPen(QPen(QColor("#bac2de"), 1.2))
                p.drawRoundedRect(QRectF(-R * 0.13, -R * 0.15, R * 0.26, R * 0.24), R * 0.05, R * 0.05)
                p.setPen(QPen(QColor("#dfe3f0"), 1))
                p.drawLine(QPointF(-R * 0.08, -R * 0.08), QPointF(R * 0.08, -R * 0.1))
                p.drawLine(QPointF(-R * 0.08, -R * 0.01), QPointF(R * 0.08, -R * 0.03))
                p.restore()
                p.setOpacity(self.prop_a)
            if 0.35 < u < 1.3:                                            # «ah… ahh…»
                p.setPen(_alpha(QColor("#cdd6f4"), 220 * ramp(u, 0.35, 0.55) * (1 - ramp(u, 1.1, 1.3))))
                p.setFont(QFont("sans", max(8, int(R * 0.2)), QFont.Bold, True))
                p.drawText(QRectF(R * 0.45, -R * 1.5, R * 1.8, R * 0.5), Qt.AlignLeft | Qt.AlignVCenter, "ah… ahh…")
            if 1.4 < u < 2.5:                                             # ¡ACHÍS! con rebote
                pop = 1 + 0.6 * math.exp(-(u - 1.4) * 9)
                p.save()
                p.translate(R * 1.05, -R * 1.25)
                p.rotate(math.sin(u * 38) * 4 * math.exp(-(u - 1.4) * 3))
                p.scale(pop, pop)
                p.setFont(QFont("sans", max(9, int(R * 0.3)), QFont.Black))
                fade = 1 - ramp(u, 2.1, 2.5)
                p.setPen(_alpha(QColor("#1e1e2e"), 255 * fade))
                for dx, dy in ((-1.2, 0), (1.2, 0), (0, -1.2), (0, 1.2)):
                    p.drawText(QRectF(-R * 0.7 + dx, -R * 0.25 + dy, R * 1.4, R * 0.5), Qt.AlignCenter, "¡ACHÍS!")
                p.setPen(_alpha(QColor("#f9e2af"), 255 * fade))
                p.drawText(QRectF(-R * 0.7, -R * 0.25, R * 1.4, R * 0.5), Qt.AlignCenter, "¡ACHÍS!")
                p.restore()
            p.setPen(Qt.NoPen)

    def _book(self, p, R, u):
        cy = R * 0.66
        p.setBrush(QColor("#cba6f7"))
        p.drawRoundedRect(QRectF(-R * 0.54, cy - R * 0.3, R * 1.08, R * 0.62), R * 0.05, R * 0.05)
        for side in (-1, 1):
            p.setBrush(QColor("#f5e0dc"))
            p.drawRoundedRect(QRectF(0 if side == 1 else -R * 0.5, cy - R * 0.26, R * 0.5, R * 0.54), R * 0.03, R * 0.03)
            p.setPen(QPen(_alpha(QColor("#9399b2"), 170), 1.2))
            for ln in range(4):
                y = cy - R * 0.16 + ln * R * 0.11
                p.drawLine(QPointF(side * R * 0.07, y), QPointF(side * R * 0.42, y))
            p.setPen(Qt.NoPen)
        for t0 in (1.9, 3.5):  # pasar la página
            f = ramp(u, t0, t0 + 0.45)
            if 0 < f < 1:
                x = math.cos(f * math.pi) * R * 0.5
                p.setBrush(QColor("#fff6f2"))
                p.drawPolygon(QPolygonF([QPointF(0, cy - R * 0.26), QPointF(x, cy - R * 0.3 - math.sin(f * math.pi) * R * 0.06),
                                         QPointF(x, cy + R * 0.24 - math.sin(f * math.pi) * R * 0.06), QPointF(0, cy + R * 0.28)]))

    # --- partículas ---
    def _draw_fx(self, p, cx, cy, f):
        if f["age"] < 0:
            return
        fr = f["age"] / f["life"]
        a = 255 * min(1.0, (1 - fr) * 2.2)
        p.save()
        p.translate(cx + f["x"], cy + f["y"])
        p.setPen(Qt.NoPen)
        k = f["k"]
        if k == "star":
            p.rotate(math.degrees(f["rot"]))
            p.setBrush(_alpha(QColor(f["col"]), a))
            p.drawPath(star_path(f["size"]))
        elif k == "spark":
            s = f["size"] * math.sin(math.pi * fr)
            p.rotate(math.degrees(fr * 2))
            p.setBrush(QColor("#f9e2af"))
            p.drawPath(star_path(max(0.1, s)))
        elif k == "heart":
            p.setBrush(_alpha(PINK, a))
            p.drawPath(heart_path(0, 0, f["size"]))
        elif k == "drop":
            p.setBrush(_alpha(QColor("white") if f.get("white") else QColor("#89dceb"), a))
            p.drawEllipse(QPointF(0, 0), f["size"] * 0.8, f["size"] * (1.0 if f.get("white") else 1.2))
        elif k == "puff":
            p.setBrush(_alpha(QColor("#f5e0dc"), a * 0.33))
            p.drawEllipse(QPointF(0, 0), f["size"] * (1 + fr * 2.2), f["size"] * (0.8 + fr * 1.6))
        elif k == "bubble":
            sz, al = f["size"], a / 255
            p.translate(math.sin(f["age"] * 2.4 + f["ph"]) * sz * 0.7, math.sin(f["age"] * 1.7 + f["ph"]) * sz * 0.3)
            bg = QRadialGradient(QPointF(0, 0), sz)
            bg.setColorAt(0, QColor(137, 220, 235, 0))
            bg.setColorAt(0.72, QColor(137, 220, 235, int(42 * al)))
            bg.setColorAt(1, QColor(245, 194, 231, int(125 * al)))
            p.setBrush(QBrush(bg))
            p.setPen(QPen(_alpha(QColor("#cdd6f4"), a * 0.85), 1.4))
            p.drawEllipse(QPointF(0, 0), sz, sz)
            p.setPen(Qt.NoPen)
            p.setBrush(_alpha(QColor("white"), a * 0.85))
            p.drawEllipse(QPointF(-sz * 0.36, -sz * 0.38), sz * 0.22, sz * 0.14)
            p.setBrush(_alpha(QColor("#f9e2af"), a * 0.5))
            p.drawEllipse(QPointF(sz * 0.4, sz * 0.4), sz * 0.1, sz * 0.07)
        elif k == "pop":
            sz = f["size"] * (0.8 + fr * 1.1)
            p.setPen(QPen(_alpha(QColor("#cdd6f4"), a * 0.9), 1.5))
            for i in range(8):
                ang = i * math.pi / 4 + f["ph"]
                p.drawLine(QPointF(math.cos(ang) * sz * 0.8, math.sin(ang) * sz * 0.8), QPointF(math.cos(ang) * sz * 1.25, math.sin(ang) * sz * 1.25))
            p.setPen(Qt.NoPen)
        elif k == "note":
            p.setPen(_alpha(QColor(f["col"]), a))
            p.setFont(QFont("sans", max(8, int(f["size"])), QFont.Bold))
            p.drawText(QPointF(0, 0), f["ch"])
        elif k == "z":
            p.setPen(_alpha(QColor("#cdd6f4"), a))
            p.setFont(QFont("sans", max(8, int(f["size"] * (0.7 + 0.5 * fr))), QFont.Bold))
            p.drawText(QPointF(0, 0), "z")
        p.restore()
