"""Dispositivos vinculados y códigos de vinculación. Todo en ~/.local/share/asistente/companion/ (solo tu usuario puede leerlo).

  · Código de vinculación: aleatorio de 128 bits, de UN solo uso y caduca en unos minutos (COMPANION_PAIR_MINUTES). Se guarda solo su huella (sha256).
  · Clave del dispositivo: aleatoria de 256 bits, distinta para cada celular; el celular la guarda y aquí solo queda su huella. Se puede revocar.
  · Nunca se repite un código ni una clave: salen de `secrets` y un código usado se borra al instante.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections import deque
from pathlib import Path

from nova.core import atomic, config

DIR = Path.home() / ".local/share/asistente/companion"
DEVICES = DIR / "devices.json"
PAIRING = DIR / "pairing.json"
MAX_DEVICES = 10
MAX_ACTIVE_CODES = 3
_lock = threading.RLock()
EVENTS = deque(maxlen=60)  # (hora, dispositivo, texto): lo que hizo cada celular, solo en memoria


def log(device, text):
    EVENTS.append((time.time(), device, text))


def digest(secret):
    return hashlib.sha256(str(secret).encode("utf-8")).hexdigest()


def _read(path, key):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        items = data.get(key, [])
        return [i for i in items if isinstance(i, dict)]
    except (OSError, ValueError, AttributeError):
        return []


def _write(path, key, items):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    atomic.write_json(path, {key: items})
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


# ───────────────────────── vinculación ─────────────────────────
def new_pairing(minutes=None):
    """Crea un código de vinculación de un solo uso. → (código en claro, caduca_en_timestamp). El código en claro solo existe aquí y en el QR."""
    minutes = minutes or config.COMPANION_PAIR_MINUTES
    code = secrets.token_urlsafe(16)
    now = time.time()
    with _lock:
        live = [c for c in _read(PAIRING, "codes") if c.get("expires", 0) > now]
        live = live[-(MAX_ACTIVE_CODES - 1):] + [{"hash": digest(code), "expires": now + minutes * 60}]
        _write(PAIRING, "codes", live)
    return code, now + minutes * 60


def consume_code(code):
    """¿Es un código vigente? Si lo es, se gasta (no vale una segunda vez)."""
    if not isinstance(code, str) or not 8 <= len(code) <= 64:
        return False
    h, now, ok = digest(code), time.time(), False
    with _lock:
        live = []
        for c in _read(PAIRING, "codes"):
            if c.get("expires", 0) <= now:
                continue
            if hmac.compare_digest(str(c.get("hash", "")), h):
                ok = True  # (se compara con todos, sin cortar, para no dar pistas por el tiempo)
                continue
            live.append(c)
        _write(PAIRING, "codes", live)
    return ok


def pending_codes():
    now = time.time()
    return [c for c in _read(PAIRING, "codes") if c.get("expires", 0) > now]


def clear_codes():
    with _lock:
        _write(PAIRING, "codes", [])


# ───────────────────────── dispositivos ─────────────────────────
def _clean_name(name):
    name = "".join(ch for ch in str(name or "") if ch.isprintable()).strip()
    return name[:40] or "Celular"


def add_device(name, ip=""):
    """Da de alta un dispositivo. → (id, clave en claro). La clave solo se devuelve ahora; aquí queda su huella."""
    token = secrets.token_urlsafe(32)
    dev = {"id": secrets.token_hex(4), "name": _clean_name(name), "hash": digest(token), "created": time.time(), "last_seen": 0.0, "ip": str(ip)[:45]}
    with _lock:
        devs = _read(DEVICES, "devices")
        if len(devs) >= MAX_DEVICES:
            raise ValueError(f"ya hay {MAX_DEVICES} celulares vinculados: quita alguno")
        devs.append(dev)
        _write(DEVICES, "devices", devs)
    return dev["id"], token


def find_device(token):
    """El dispositivo al que pertenece esta clave, o None."""
    if not isinstance(token, str) or not 20 <= len(token) <= 128:
        return None
    h, found = digest(token), None
    for d in _read(DEVICES, "devices"):
        if hmac.compare_digest(str(d.get("hash", "")), h):
            found = d
    return found


def touch(dev, ip):
    """Anota cuándo y desde dónde se vio el dispositivo (como mucho una vez por minuto, para no escribir en cada petición)."""
    if time.time() - dev.get("last_seen", 0) < 60 and dev.get("ip") == ip:
        return
    with _lock:
        devs = _read(DEVICES, "devices")
        for d in devs:
            if d.get("id") == dev.get("id"):
                d["last_seen"], d["ip"] = time.time(), str(ip)[:45]
        _write(DEVICES, "devices", devs)
    dev["last_seen"], dev["ip"] = time.time(), ip


def devices():
    """Los vinculados, sin huellas."""
    return [{k: v for k, v in d.items() if k != "hash"} for d in _read(DEVICES, "devices")]


def revoke(device_id):
    with _lock:
        devs = _read(DEVICES, "devices")
        keep = [d for d in devs if d.get("id") != device_id]
        if len(keep) == len(devs):
            return False
        _write(DEVICES, "devices", keep)
    return True


# ───────────────────────── límites de uso ─────────────────────────
class RateLimiter:
    """Ventana deslizante en memoria: `allow(clave, máximo, segundos)`."""

    def __init__(self):
        self._hits, self._lock = {}, threading.Lock()

    def allow(self, key, limit, window):
        now = time.time()
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            if len(self._hits) > 2000:  # no crecer sin fin con IPs que no vuelven
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] > window]:
                    self._hits.pop(k, None)
            return True
