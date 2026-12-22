"""Historial del portapapeles: qué copiaste hace un rato, para recuperarlo por voz («pega lo anterior», «¿qué copié sobre el pedido?»).

Privacidad (esto guarda lo que copias, así que va con cuidado):
  · Solo en MEMORIA (los últimos MAX_ENTRIES textos): al cerrar Nova se borra. Nada va a disco.
  · No se anota nada que venga de un gestor de contraseñas (marca `x-kde-passwordManagerHint`), ni lo que parezca una clave, una llave privada o una
    contraseña suelta (una sola «palabra» larga con mayúsculas, minúsculas y números/símbolos).
  · En modo privado no se anota nada y se vacía.
  · Recuperar un texto (ponerlo otra vez en el portapapeles) solo lo hace una orden TUYA directa, nunca el modelo (igual que clip.py).
Se apaga con CLIP_HISTORY=0.
"""
import re
import shutil
import subprocess
import threading
import time
from collections import deque

from nova.core import private
from nova.system import clip

MAX_ENTRIES = 30
STORE_MAX = 2000
_LOCK = threading.Lock()
_items = deque(maxlen=MAX_ENTRIES)  # el más nuevo AL FINAL: {"text", "at"}


def looks_like_password(text):
    """Una sola «palabra» (sin espacios) larga y mezclada: casi seguro una contraseña o un token."""
    t = text.strip()
    if " " in t or "\n" in t or not 12 <= len(t) <= 128 or "://" in t or t.count("/") >= 2:
        return False
    classes = sum(bool(re.search(p, t)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^\w\s]"))
    return classes >= 3


def add(text, at=None):
    """Anota un texto copiado (si procede). → True si se guardó."""
    if private.active() or not text:
        return False
    t = clip._clean(text, STORE_MAX)
    if len(t) < 2 or clip._SECRET.search(text) or looks_like_password(t):
        return False
    with _LOCK:
        for old in [i for i in _items if i["text"] == t]:
            _items.remove(old)  # lo mismo copiado otra vez sube arriba, sin duplicarse
        _items.append({"text": t, "at": at or time.time()})
    return True


def entries():
    """Del más nuevo al más viejo."""
    with _LOCK:
        return list(reversed(_items))


def clear():
    with _LOCK:
        _items.clear()


def age(ts, now=None):
    s = int((now or time.time()) - ts)
    if s < 60:
        return "hace un momento"
    if s < 3600:
        return f"hace {s // 60} min"
    return f"hace {s // 3600} h" + (f" {s % 3600 // 60} min" if s % 3600 >= 60 and s < 6 * 3600 else "")


def preview(text, n=70):
    one = " ".join(text.split())
    return one if len(one) <= n else one[:n].rsplit(" ", 1)[0] + " …"


def search(query):
    words = [w for w in re.split(r"\W+", query.lower()) if len(w) >= 3]
    if not words:
        return entries()
    return [i for i in entries() if all(w in i["text"].lower() for w in words)]


def get(n):
    """El número `n` (1 = el último copiado, 2 = el anterior…) o None."""
    e = entries()
    return e[n - 1] if 1 <= n <= len(e) else None


def copy_back(n):
    """Vuelve a poner en el portapapeles el texto número `n`. SOLO desde una orden directa del usuario."""
    item = get(n)
    if not item:
        raise clip.ClipError("no tengo tantos textos copiados")
    clip.write(item["text"])
    return item


def tool_text(query="", limit=8):
    """Para la herramienta `clipboard_history` (el modelo solo LEE): los textos con su antigüedad, marcados como datos."""
    found = search(query) if query else entries()
    if not found:
        return "No tengo textos copiados" + (f" que mencionen «{query}»." if query else " todavía.")
    lines = [f"{i}. ({age(it['at'])}) {preview(it['text'], 300)}" for i, it in enumerate(found[:limit], 1)]
    return clip.MARKER + "\n" + "\n".join(lines)


# ───────────────────────── el vigilante (wl-paste --watch) ─────────────────────────
def capture():
    """Lee el portapapeles actual y lo anota si procede."""
    if private.active():
        return False
    try:
        return add(clip.read(limit=STORE_MAX * 2))
    except (clip.ClipError, subprocess.SubprocessError, OSError):
        return False  # vacío, imagen, de un gestor de contraseñas…: no se anota


class Watcher(threading.Thread):
    """`wl-paste --watch echo c` imprime una línea cada vez que cambia el portapapeles: sin sondear cada segundo."""

    def __init__(self):
        super().__init__(daemon=True, name="cliphist")
        self.proc = None
        self.stop_flag = threading.Event()

    def run(self):
        if not (shutil.which("wl-paste") and shutil.which("echo")):
            return
        while not self.stop_flag.is_set():
            try:
                self.proc = subprocess.Popen(["wl-paste", "--watch", "echo", "c"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                for _ in self.proc.stdout:
                    capture()
            except OSError:
                return
            if self.stop_flag.wait(5):  # si wl-paste se cae (sesión nueva), se reintenta
                return

    def stop(self):
        self.stop_flag.set()
        if self.proc:
            self.proc.terminate()


_watcher = None


def start():
    """Arranca el vigilante (una sola vez). → True si arrancó."""
    global _watcher
    if _watcher or not clip.available():
        return False
    _watcher = Watcher()
    _watcher.start()
    return True
