"""Preferencias de la ventana y de Nova que no son secretos ni ajustes del motor: modo mini, reproductor elegido, ajuste de cada voz, orden del panel de Control…

Guardadas en ~/.local/share/asistente/ui.json. Cuidado con perderlas: antes, si el archivo no se podía leer (o dos cosas escribían a la vez), se leía como «vacío»
y el siguiente guardado BORRABA todo lo demás (reproductor, ajustes de voz, orden del panel…). Ahora:
· cada cambio se hace bajo candado (entre hilos y entre procesos) y el archivo se escribe de forma atómica;
· antes de cada cambio se guarda una copia (ui.json.bak) de la última versión buena;
· si ui.json está dañado se aparta (ui.json.corrupto), se avisa en el registro y se recupera de la copia: como mucho se pierde el último cambio, no todo.
"""
import json
import shutil
import threading
from pathlib import Path

from nova.core import atomic

PATH = Path.home() / ".local/share/asistente/ui.json"
_lock = threading.RLock()


def _bak():
    return PATH.with_name(PATH.name + ".bak")


def _load(path):
    d = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(d, dict):
        raise ValueError("no es un diccionario")
    return d


def _read():
    try:
        return _load(PATH)
    except FileNotFoundError:
        try:
            return _load(_bak())  # falta el principal pero hay copia (p. ej. se apartó uno dañado): no se parte de cero
        except Exception:
            return {}
    except Exception as e:  # dañado: se aparta (no se pisa), y se usa la copia de seguridad si la hay
        try:
            PATH.replace(PATH.with_name(PATH.name + ".corrupto"))
        except OSError:
            pass
        try:
            d = _load(_bak())
            print(f"  ⚠ ui.json estaba dañado ({type(e).__name__}): recuperé tus preferencias de la copia de seguridad.", flush=True)
            return d
        except Exception:
            print(f"  ⚠ ui.json estaba dañado ({type(e).__name__}) y no hay copia: guardé el archivo como ui.json.corrupto.", flush=True)
            return {}


def get(key, default=None):
    with _lock:
        return _read().get(key, default)


def set(**values):  # noqa: A001
    with _lock, atomic.locked(PATH):
        d = _read()
        if d:  # copia de la última versión buena antes de cambiarla
            try:
                shutil.copy2(PATH, _bak()) if PATH.exists() else atomic.write_json(_bak(), d, ensure_ascii=False, indent=1)
            except OSError:
                pass
        d.update(values)
        atomic.write_json(PATH, d, ensure_ascii=False, indent=1)
