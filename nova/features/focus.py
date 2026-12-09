"""Modo concentración (pomodoro): «activa el modo concentración 45 minutos», «pomodoro de 25 con descanso de 5, cuatro rondas».

Durante cada tramo de concentración silencia las notificaciones del escritorio y, si lo pides, pone música de fondo; en los descansos todo vuelve a
la normalidad y Nova te avisa (voz, notificación y celular) al empezar y terminar cada tramo. Es local y no usa ningún modelo.

Silenciar notificaciones: se detecta mako, dunst o swaync. Si usas otro gestor (p. ej. el de Caelestia), pon tus propios comandos en el .env:
    FOCUS_DND_ON="tu-comando activar"   FOCUS_DND_OFF="tu-comando desactivar"
Si no hay ninguno, el temporizador y la música funcionan igual y Nova te lo dice.
"""
import json
import os
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path

from nova.core import atomic, config

STATE = Path.home() / ".local/share/asistente/focus.json"
MAX_MIN = 240


class FocusError(Exception):
    """Mensaje listo para decirle al usuario."""


class DND:
    """Activar/desactivar «no molestar» en el gestor de notificaciones que haya."""

    def __init__(self):
        self.on_cmd, self.off_cmd, self.name = None, None, None
        custom_on, custom_off = getattr(config, "FOCUS_DND_ON", ""), getattr(config, "FOCUS_DND_OFF", "")
        if custom_on and custom_off:
            self.on_cmd, self.off_cmd, self.name = shlex.split(custom_on), shlex.split(custom_off), "tu comando"
        elif shutil.which("makoctl"):
            self.on_cmd, self.off_cmd, self.name = ["makoctl", "mode", "-a", "do-not-disturb"], ["makoctl", "mode", "-r", "do-not-disturb"], "mako"
        elif shutil.which("dunstctl"):
            self.on_cmd, self.off_cmd, self.name = ["dunstctl", "set-paused", "true"], ["dunstctl", "set-paused", "false"], "dunst"
        elif shutil.which("swaync-client"):
            self.on_cmd, self.off_cmd, self.name = ["swaync-client", "-dn"], ["swaync-client", "-df"], "swaync"

    @property
    def available(self):
        return bool(self.on_cmd)

    def _run(self, cmd):
        try:
            return subprocess.run(cmd, capture_output=True, timeout=4).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def on(self):
        ok = self.available and self._run(self.on_cmd)
        if ok:
            _write_state({"dnd_set": True})  # por si Nova se cierra a la fuerza con las notificaciones silenciadas
        return ok

    def off(self):
        ok = self.available and self._run(self.off_cmd)
        _write_state({"dnd_set": False})
        return ok


def _write_state(d):
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        atomic.write_json(STATE, d)
    except OSError:
        pass


def restore_after_crash(dnd=None):
    """Al arrancar: si Nova se cerró a la fuerza en medio de una concentración, deja las notificaciones como estaban. → True si hubo que arreglarlo."""
    try:
        was_set = json.loads(STATE.read_text(encoding="utf-8")).get("dnd_set")
    except Exception:
        return False
    if was_set:
        (dnd or DND()).off()
        _write_state({"dnd_set": False})
        return True
    return False


def _fmt(seconds):
    m = max(0, round(seconds / 60))
    return f"{m} minuto{'s' if m != 1 else ''}" if seconds >= 60 else f"{max(1, int(seconds))} segundos"


class Focus:
    """Una sesión de concentración a la vez. `on_event(kind, text)` avisa de cada cambio (start, break, focus, done, stopped)."""

    def __init__(self, on_event=None, dnd=None, music=None, clock=time.time):
        self.on_event, self.dnd, self.clock = on_event or (lambda k, t: None), dnd or DND(), clock
        self.music = music  # módulo con play(query) y stop(); None = sin música
        self.lock = threading.RLock()
        self.phase = "idle"         # idle | focus | break
        self.cycle = self.cycles = 0
        self.focus_s = self.break_s = 0
        self.ends_at = 0.0
        self.use_music = False
        self.focused = 0.0          # segundos de concentración acumulados
        self._phase_started = 0.0
        self._wake, self._thread = threading.Event(), None
        self._stopping = False

    # ---- estado
    @property
    def active(self):
        return self.phase != "idle"

    def status(self):
        with self.lock:
            if not self.active:
                return "No hay ninguna sesión de concentración en marcha."
            left = self.ends_at - self.clock()
            what = "de concentración" if self.phase == "focus" else "de descanso"
            more = f" (ronda {self.cycle} de {self.cycles})" if self.cycles > 1 else ""
            return f"Quedan {_fmt(left)} {what}{more}."

    # ---- controlar
    def start(self, minutes=25, break_min=5, cycles=1, music=False, threaded=True):
        """Empieza una sesión. → texto para el usuario. Lanza FocusError si los datos no valen."""
        minutes, break_min, cycles = _int(minutes, 25), _int(break_min, 5), _int(cycles, 1)
        if not 1 <= minutes <= MAX_MIN or not 0 <= break_min <= MAX_MIN or not 1 <= cycles <= 12:
            raise FocusError(f"Los tiempos no cuadran: concentración de 1 a {MAX_MIN} minutos, descanso de 0 a {MAX_MIN}, de 1 a 12 rondas.")
        with self.lock:
            if self.active:
                raise FocusError(f"Ya hay una sesión en marcha. {self.status()} Dime «termina la concentración» si quieres cambiarla.")
            self.focus_s, self.break_s, self.cycles, self.cycle = minutes * 60, break_min * 60, cycles, 0
            self.use_music, self.focused, self._stopping = bool(music) and self.music is not None, 0.0, False
            notes = self._begin_focus()
        if threaded:
            self._wake.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="concentracion")
            self._thread.start()
        extra = ""
        if not self.dnd.available:
            extra = " No encontré un gestor de notificaciones que silenciar (mako, dunst o swaync), pero el temporizador va igual."
        elif notes["dnd"] is False:
            extra = " No pude silenciar las notificaciones."
        plural = f", {cycles} rondas con descansos de {break_min} minutos" if cycles > 1 else (f", y luego {break_min} de descanso" if break_min else "")
        return f"Concentración de {minutes} minutos{plural}.{' Con música de fondo.' if self.use_music else ''}{extra}"

    def stop(self, announce=True):
        """Termina la sesión y deja todo como estaba. → texto para el usuario."""
        with self.lock:
            if not self.active:
                return "No hay ninguna sesión de concentración en marcha."
            self._add_time(self.clock())
            minutes = round(self.focused / 60)
            self._stopping = True
            self._cleanup()
            self.phase = "idle"
        self._wake.set()
        text = f"Sesión terminada. Te concentraste {minutes} minutos." if minutes else "Sesión cancelada."
        if announce:
            self.on_event("stopped", text)
        return text

    def skip(self):
        """Salta el tramo actual (p. ej. el descanso: «ya estoy listo»)."""
        with self.lock:
            if not self.active:
                return "No hay ninguna sesión de concentración en marcha."
            self._advance(self.clock(), forced=True)
        self._wake.set()
        return self.status() if self.active else "Sesión terminada."

    def tick(self, now=None):
        """Avanza de tramo si ya terminó. Lo llama el hilo cada segundo (y las pruebas, con la hora que quieran)."""
        with self.lock:
            if self.active and (now or self.clock()) >= self.ends_at:
                self._advance(now or self.clock())

    # ---- internos
    def _loop(self):
        while True:
            with self.lock:
                if not self.active or self._stopping:
                    return
                wait = max(0.2, min(1.0, self.ends_at - self.clock()))
            self._wake.wait(wait)
            self._wake.clear()
            self.tick()

    def _add_time(self, now):
        if self.phase == "focus":
            self.focused += max(0.0, min(now, self.ends_at) - self._phase_started)

    def _begin_focus(self):
        now = self.clock()
        self.cycle += 1
        self.phase, self._phase_started, self.ends_at = "focus", now, now + self.focus_s
        dnd_ok = self.dnd.on() if self.dnd.available else None
        if self.use_music:
            self._music(True)
        return {"dnd": dnd_ok}

    def _begin_break(self):
        now = self.clock()
        self.phase, self._phase_started, self.ends_at = "break", now, now + self.break_s
        if self.dnd.available:
            self.dnd.off()
        if self.use_music:
            self._music(False)

    def _cleanup(self):
        if self.dnd.available:
            self.dnd.off()
        if self.use_music:
            self._music(False)

    def _music(self, on):
        try:
            if on:
                self.music.play(getattr(config, "FOCUS_MUSIC", "") or "lofi hip hop")
            else:
                self.music.stop()
        except Exception as e:
            print(f"[concentración] música: {e}")
            self.use_music = False if on else self.use_music

    def _advance(self, now, forced=False):
        if self.phase == "focus":
            self._add_time(min(now, self.ends_at))
            if self.cycle >= self.cycles or self.break_s == 0:
                if self.cycle >= self.cycles:
                    return self._finish(now)
                self._begin_focus_next(now)
                return
            self._begin_break()
            self.on_event("break", f"Terminó la concentración. Descansa {_fmt(self.break_s)}." + (f" Llevas {self.cycle} de {self.cycles} rondas." if self.cycles > 1 else ""))
        else:
            self._begin_focus()
            self.on_event("focus", f"Se acabó el descanso. Ronda {self.cycle} de {self.cycles}: {_fmt(self.focus_s)} de concentración." if self.cycles > 1
                          else f"Se acabó el descanso. {_fmt(self.focus_s)} más de concentración.")

    def _begin_focus_next(self, now):
        self._begin_focus()
        self.on_event("focus", f"Ronda {self.cycle} de {self.cycles}: {_fmt(self.focus_s)} de concentración.")

    def _finish(self, now):
        minutes = round(self.focused / 60)
        self._stopping = True
        self._cleanup()
        self.phase = "idle"
        self.on_event("done", f"¡Sesión completa! Te concentraste {minutes} minutos" + (f" en {self.cycles} rondas." if self.cycles > 1 else "."))


def _int(v, default):
    try:
        return int(round(float(v))) if v not in (None, "") else default
    except (TypeError, ValueError):
        raise FocusError("No entendí los números de la sesión.")


_instance = None


def get():
    """La sesión única de Nova (la crea el motor con sus avisos; sin motor, una sin avisos ni música)."""
    global _instance
    if _instance is None:
        _instance = Focus()
    return _instance


def set_instance(f):
    global _instance
    _instance = f
