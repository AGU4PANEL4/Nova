"""Un «ding» suave y corto: para avisar de que Nova terminó sin tener que decirlo en voz alta (FOLLOWUP_MODE=sound). Se genera una vez, sin archivos."""
import math
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

_path = None
RATE = 22050


def _tone(freq, secs, vol):
    n = int(RATE * secs)
    return [vol * math.sin(2 * math.pi * freq * i / RATE) * min(1.0, i / 300) * (1 - i / n) ** 2 for i in range(n)]  # entra y sale suave: sin «clic»


def make(path=None):
    """Escribe el sonido (dos notas ascendentes, ~0,3 s) y devuelve su ruta."""
    global _path
    if _path and Path(_path).is_file() and path is None:
        return _path
    samples = _tone(659.25, 0.13, 0.32) + _tone(880.0, 0.22, 0.30)
    target = path or tempfile.NamedTemporaryFile(suffix=".wav", prefix="nova-ding-", delete=False).name
    with wave.open(str(target), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, s)) * 32767)) for s in samples))
    if path is None:
        _path = str(target)
    return str(target)


def player():
    return next(([c] if c != "aplay" else [c, "-q"] for c in ("pw-play", "paplay", "aplay") if shutil.which(c)), None)


def play():
    """Lo toca sin esperar. True si se intentó."""
    cmd = player()
    if not cmd:
        return False
    try:
        subprocess.Popen(cmd + [make()], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False
