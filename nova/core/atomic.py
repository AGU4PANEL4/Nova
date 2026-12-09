"""Escritura atómica de archivos de estado: se escribe a un temporal y se renombra, así un corte (o dos procesos a la vez) nunca deja un JSON a medias."""
import contextlib
import fcntl
import json
import os
from pathlib import Path


def write_text(path, text, encoding="utf-8"):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding=encoding)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


def write_json(path, data, **kw):
    write_text(path, json.dumps(data, **kw))


@contextlib.contextmanager
def locked(path):
    """Candado entre PROCESOS (el asistente y alert.py) para leer-modificar-escribir un archivo sin pisarse."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
