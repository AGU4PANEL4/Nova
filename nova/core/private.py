"""Modo privado: mientras está activo, Nova NO deja rastro de lo que hablas.

  · no guarda la conversación (al salir del modo, se olvida lo hablado dentro; lo anterior sigue como estaba)
  · no guarda datos en la memoria a largo plazo
  · no escribe lo que oye en el registro (nova.log), ni lo anota en «frases ignoradas»
  · no guarda las capturas de pantalla para preguntas de seguimiento, ni el historial del portapapeles (tampoco el del servicio del celular)
Lo que PIDES expresamente (una nota, un recordatorio, un temporizador) sí se guarda: es lo que has pedido hacer.

No se mantiene al reiniciar Nova: arrancar siempre sale del modo privado. Solo la librería estándar: lo usan módulos que cargan muy pronto.

Otros procesos de Nova (el servicio del celular) se enteran por un archivo con el PID de quien activó el modo: si ese Nova se cierra o se cae, el archivo
deja de valer solo (no puede quedar «privado» para siempre por error).
"""
import json
import os
import time
from pathlib import Path

FLAG = Path.home() / ".local/share/asistente/private.flag"
_until = 0.0  # hasta cuándo (timestamp) en ESTE proceso; inf = hasta que lo quites
_started = 0.0
_ext = (None, 0.0, 0)  # lo último leído del archivo: (mtime, hasta, pid)


def _write(until):
    try:
        FLAG.parent.mkdir(parents=True, exist_ok=True)
        tmp = FLAG.with_suffix(".tmp")
        tmp.write_text(json.dumps({"until": None if until == float("inf") else until, "pid": os.getpid()}), encoding="utf-8")
        os.replace(tmp, FLAG)
    except OSError:
        pass  # sin el archivo el modo sigue valiendo en este proceso


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (ProcessLookupError, OSError):
        return False


def _external():
    """¿Otro proceso de Nova está en modo privado?"""
    global _ext
    try:
        m = FLAG.stat().st_mtime
    except OSError:
        _ext = (None, 0.0, 0)
        return False
    if _ext[0] != m:
        try:
            d = json.loads(FLAG.read_text(encoding="utf-8"))
            until = float("inf") if d.get("until") is None else float(d["until"])
            _ext = (m, until, int(d.get("pid", 0)))
        except (OSError, ValueError, TypeError):
            _ext = (m, 0.0, 0)
    _, until, pid = _ext
    return pid != os.getpid() and pid > 0 and time.time() < until and _alive(pid)


def active():
    return time.time() < _until or _external()


def start(minutes=None):
    """Activa el modo privado `minutes` minutos (None = hasta que lo quites)."""
    global _until, _started
    _started = time.time()
    _until = float("inf") if not minutes else _started + float(minutes) * 60
    _write(_until)


def stop():
    global _until
    _until = 0.0
    try:
        if json.loads(FLAG.read_text(encoding="utf-8")).get("pid") == os.getpid():
            FLAG.unlink()
    except (OSError, ValueError):
        pass


def remaining():
    """Segundos que le quedan a ESTE Nova en modo privado (inf si no tiene fin), o 0 si no está activo."""
    return max(0.0, _until - time.time())


def label():
    r = remaining()
    if not r:
        return ""
    return "Privado" if r == float("inf") else f"Privado · {max(1, round(r / 60))} min"
