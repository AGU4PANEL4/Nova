"""Registro de lo que Nova escribe en la consola (lo que oyó, qué orden se activó, avisos y errores), guardado en ~/.local/share/asistente/nova.log.

Sirve para el reporte (`./run.sh --report`): así los últimos minutos están a mano aunque no hayas dejado la terminal abierta. Cada línea lleva su hora,
se tapan las claves y el archivo se rota al llegar a ~400 KB (se guarda uno anterior: nova.log.1).
"""
import re
import sys
import threading
import time
from pathlib import Path

from nova.core import private

LOG = Path.home() / ".local/share/asistente/nova.log"
MAX_BYTES = 400_000

_SECRETS = [
    (re.compile(r"\b(gsk_|AIza|sk-|ghp_|github_pat_|xox[bp]-)[A-Za-z0-9_\-]{12,}"), r"\1…(oculta)"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{12,}"), r"\1 …(oculta)"),
    (re.compile(r"(?i)\b([A-Z_]*(?:API[_-]?KEY|TOKEN|SECRET|PASSWORD|PASSWD|TOPIC)[A-Z_]*)\s*([=:])\s*\S+"), r"\1\2…(oculta)"),
]


def redact(text):
    """Tapa claves y tokens en un texto (para el registro y para el reporte)."""
    for rx, rep in _SECRETS:
        text = rx.sub(rep, text)
    return text


class _Tee:
    """Escribe en la salida original y, línea a línea, en el archivo de registro."""

    def __init__(self, orig, tag=""):
        self.orig, self.tag, self._buf, self._lock = orig, tag, "", threading.Lock()

    def write(self, s):
        n = self.orig.write(s)
        try:
            with self._lock:
                self._buf += s
                while "\n" in self._buf:
                    line, self._buf = self._buf.split("\n", 1)
                    if line.strip() and not private.active():  # modo privado: lo que oye y dices no va al registro
                        with open(LOG, "a", encoding="utf-8") as f:
                            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {self.tag}{redact(line)}\n")
        except Exception:
            pass  # el registro nunca debe romper el asistente
        return n

    def flush(self):
        self.orig.flush()

    def __getattr__(self, name):
        return getattr(self.orig, name)


def install():
    """Empieza a registrar stdout y stderr (una sola vez)."""
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > MAX_BYTES:
            LOG.replace(LOG.with_name(LOG.name + ".1"))
    except OSError:
        return False
    if not isinstance(sys.stdout, _Tee):
        sys.stdout = _Tee(sys.stdout)
        sys.stderr = _Tee(sys.stderr, "[err] ")
    return True


def tail(n=80):
    """Las últimas `n` líneas del registro (vacío si no hay)."""
    try:
        return LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except OSError:
        return []
