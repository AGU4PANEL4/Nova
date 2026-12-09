"""Bajar la música mientras Nova te escucha y habla, y devolverla después.
Funciona con la música de Nova (mpv, por su socket) y con cualquier reproductor MPRIS que esté sonando (playerctl: Spotify, etc.).
El volumen original se guarda en disco mientras está bajo: si Nova se cierra a medias, al arrancar se devuelve (`recover`)."""
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from nova.core import config
from nova.system import music

STATE = Path.home() / ".local/share/asistente/duck.json"


def _run(cmd, timeout=2):
    r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or b"").decode(errors="replace").strip() or f"código {r.returncode}")
    return r.stdout.decode(errors="replace")


def _persist(saved):
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(saved), encoding="utf-8")
        os.replace(tmp, STATE)
    except OSError:
        pass


def _forget():
    try:
        STATE.unlink()
    except OSError:
        pass


def _playerctl_set(v):
    _run(["playerctl", "volume", f"{max(0.0, min(v, 1.5)):.3f}"])


def recover():
    """Si la sesión anterior terminó con la música baja, la devuelve a su volumen."""
    try:
        saved = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    try:
        if "playerctl" in saved and shutil.which("playerctl"):
            _playerctl_set(float(saved["playerctl"]))
    except Exception:
        pass
    _forget()
    return True


class Ducker:
    def __init__(self, level=None, hold=None, idle=lambda: True, clock=time.time, release=None):
        self.level = config.DUCK_LEVEL if level is None else level
        self.hold = config.DUCK_HOLD if hold is None else hold          # espera máxima a que llegue la orden tras oír el nombre
        self.release = config.DUCK_RELEASE if release is None else release  # cuánto tarda en volver cuando Nova ya acabó de hablar
        self.idle = idle            # True cuando Nova no está hablando ni pensando
        self.clock = clock
        self.saved, self.until, self.keep_until, self._restoring, self._was_busy = {}, 0.0, 0.0, False, False
        self._lock = threading.Lock()

    def ducked(self):
        return bool(self.saved)

    def duck(self):
        """Baja el volumen (si algo suena) y alarga el plazo antes de devolverlo."""
        with self._lock:
            self.until = self.clock() + self.hold
            if self.saved:
                return
            saved = {}
            try:
                if music.is_running():
                    v = music.get_volume()
                    if v is not None:
                        saved["mpv"] = float(v)
                        music.set_volume(max(0.0, float(v) * self.level))
                elif shutil.which("playerctl") and _run(["playerctl", "status"]).strip() == "Playing":
                    v = float(_run(["playerctl", "volume"]))
                    saved["playerctl"] = v
                    _playerctl_set(v * self.level)
            except Exception:
                pass  # un reproductor sin control de volumen: no pasa nada, simplemente no se baja
            self.saved = saved
            if saved:
                _persist(saved)

    def keep(self, seconds):
        """Mantiene la música baja al menos `seconds` más (p. ej. tras «Dime.», mientras llega la orden), aunque Nova ya no esté hablando."""
        with self._lock:
            self.keep_until = self.clock() + seconds
            self.until = max(self.until, self.keep_until)

    def due(self):
        return bool(self.saved) and not self._restoring and self.clock() > self.until and self.idle()

    def restore(self):
        try:
            with self._lock:
                for kind, v in list(self.saved.items()):
                    try:
                        if kind == "mpv" and music.is_running():
                            music.set_volume(v)
                        elif kind == "playerctl":
                            _playerctl_set(v)
                    except Exception:
                        pass
                self.saved = {}
                _forget()
        finally:
            self._restoring = False

    def _settle(self):
        """Al pasar de «Nova ocupada» a «en silencio» (acabó de hablar o de pensar) se acorta el plazo: la música vuelve en `release` segundos,
        no cuando venza el plazo largo que se puso al empezar a hablar (eso dejaba la música baja 5-7 s de más)."""
        if not self.saved:  # nada que devolver: no hace falta mirar
            self._was_busy = False
            return
        busy = not self.idle()
        if self._was_busy and not busy:
            with self._lock:
                self.until = min(self.until, max(self.clock() + self.release, self.keep_until))
        self._was_busy = busy

    def tick(self, spawn=lambda f: f()):
        """Se llama a menudo: si ya pasó el plazo y Nova está en silencio, devuelve el volumen (por `spawn`, fuera del hilo de audio)."""
        self._settle()
        if self.due():
            self._restoring = True
            spawn(self.restore)
