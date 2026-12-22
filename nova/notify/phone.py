"""Avisos al celular con ntfy.sh: gratis, sin cuenta y sin app propia (instalas la app «ntfy» y te suscribes a tu tema).

Cómo funciona: Nova publica un mensaje JSON en un «tema» de ntfy y tu celular, suscrito a ese tema, lo muestra como notificación.
Qué conviene saber:
  · El tema funciona como una contraseña: quien lo sepa puede leer tus avisos y mandarte los suyos. Nova genera uno largo y aleatorio.
  · Los mensajes pasan por el servidor de ntfy (https, pero no cifrados de extremo a extremo): no mandes lo que no quieras que pase por ahí,
    o usa tu propio servidor ntfy (NTFY_SERVER) con token (NTFY_TOKEN).
  · Hay un tope de mensajes por hora para que un fallo (una vigilancia que se repite, por ejemplo) no te inunde el celular."""
import ipaddress
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque

from nova.core import config

KINDS = {"watch": "PHONE_WATCH", "reminder": "PHONE_REMINDERS", "timer": "PHONE_TIMERS", "long": "PHONE_LONG", "task": None, "manual": None}
MAX_PER_HOUR = 20
RETRY_DELAY = 5.0
_sent = deque()
_lock = threading.Lock()


class PhoneError(RuntimeError):
    pass


def new_topic():
    """Un tema largo y aleatorio (≈ 120 bits): adivinarlo no es práctico."""
    return "nova-" + secrets.token_urlsafe(15)


def valid_topic(t):
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{8,64}", t or ""))


def configured():
    return valid_topic(config.NTFY_TOPIC)


def default_server():
    """Adonde se publica: el servidor propio de Nova (en este mismo PC) si el modo directo está activo; si no, NTFY_SERVER."""
    if config.NTFY_LOCAL:
        return f"http://127.0.0.1:{config.NTFY_LOCAL_PORT}"
    return config.NTFY_SERVER or "https://ntfy.sh"


def _clean(text, limit):
    t = "".join(c if (ord(c) >= 32 and ord(c) != 127) else " " for c in str(text))
    t = " ".join(t.split())
    return t[:limit].rsplit(" ", 1)[0] + "…" if len(t) > limit else t


def server_ok(server):
    """https siempre; http solo hacia tu propia red (localhost o direcciones privadas), nunca por internet abierta."""
    u = urllib.parse.urlparse(server)
    if u.scheme == "https" and u.hostname:
        return True
    if u.scheme == "http" and u.hostname:
        if u.hostname in ("localhost",) or u.hostname.endswith(".local"):
            return True
        try:
            ip = ipaddress.ip_address(u.hostname)
            return ip.is_private or ip.is_loopback
        except ValueError:
            return False
    return False


def send(title, message, priority=3, tags=(), topic=None, server=None, token=None, timeout=8, delay=None):
    """Publica un aviso. Lanza PhoneError con el motivo si no se pudo. `delay` (timestamp unix) lo deja PROGRAMADO en el servidor, que lo entrega a esa
    hora aunque este PC esté apagado. Devuelve la respuesta del servidor (con el `id` del mensaje, que sirve para cancelarlo)."""
    topic = topic if topic is not None else config.NTFY_TOPIC
    server = (server or default_server()).strip().rstrip("/")
    token = ("" if (config.NTFY_LOCAL and server == default_server()) else config.NTFY_TOKEN) if token is None else token
    if not valid_topic(topic):
        raise PhoneError("el tema no es válido (8 a 64 letras, números, - o _)")
    if not server_ok(server):
        raise PhoneError("el servidor debe ser https:// (http:// solo en tu red local)")
    body = {"topic": topic, "title": _clean(title, 100), "message": _clean(message, 900) or "(vacío)",
            "priority": int(max(1, min(5, priority))), "tags": [re.sub(r"[^a-z0-9_]", "", str(t).lower())[:30] for t in tags if t]}
    if delay:
        body["delay"] = str(int(delay))
    headers = {"Content-Type": "application/json; charset=utf-8", "User-Agent": "asistente-nova"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(server, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        why = {400: "el servidor rechazó el mensaje", 401: "falta o no vale el token", 403: "sin permiso para ese tema (revisa el token)",
               404: "el servidor no existe en esa dirección", 429: "el servidor dice que mandaste demasiados mensajes"}.get(
            e.code, "el servidor falló" if e.code >= 500 else f"error {e.code}")
        raise PhoneError(f"{why} ({e.code})") from e
    except (urllib.error.URLError, OSError) as e:
        raise PhoneError("sin conexión con el servidor") from e
    try:
        out = json.loads(raw.decode("utf-8"))
        return out if isinstance(out, dict) else {}
    except ValueError:
        return {}


def cancel_message(message_id, topic=None, server=None, token=None, timeout=8):
    """Cancela un aviso PROGRAMADO que todavía no llegó (DELETE /tema/id). Lanza PhoneError si no se pudo (p. ej. un servidor propio antiguo)."""
    topic = topic if topic is not None else config.NTFY_TOPIC
    server = (server or default_server()).strip().rstrip("/")
    token = (("" if (config.NTFY_LOCAL and server == default_server()) else config.NTFY_TOKEN) if token is None else token)
    if not valid_topic(topic) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(message_id or "")) or not server_ok(server):
        raise PhoneError("datos no válidos para cancelar")
    headers = {"User-Agent": "asistente-nova"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{server}/{topic}/{message_id}", headers=headers, method="DELETE")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
    except urllib.error.HTTPError as e:
        raise PhoneError(f"el servidor no pudo cancelarlo ({e.code})") from e
    except (urllib.error.URLError, OSError) as e:
        raise PhoneError("sin conexión con el servidor") from e


_sched_sent = deque()
MAX_SCHEDULED_PER_HOUR = 60


def allow_scheduling():
    """Tope propio para PROGRAMAR avisos (un lote de recordatorios que se repiten son varios mensajes de golpe; no es lo mismo que un aviso suelto)."""
    now = time.time()
    with _lock:
        while _sched_sent and now - _sched_sent[0] > 3600:
            _sched_sent.popleft()
        if len(_sched_sent) >= MAX_SCHEDULED_PER_HOUR:
            return False
        _sched_sent.append(now)
        return True


def _allow():
    now = time.time()
    with _lock:
        while _sent and now - _sent[0] > 3600:
            _sent.popleft()
        if len(_sent) >= MAX_PER_HOUR:
            return False
        _sent.append(now)
        return True


def notify(kind, title, message, priority=3, tags=(), wait=False):
    """Avisa al celular si está configurado y ese tipo de aviso está activado. NUNCA lanza ni frena a quien llama.
    → True si se intentó enviar. Con wait=True espera (lo usa el script de los temporizadores, que termina enseguida)."""
    if not configured():
        return False
    flag = KINDS.get(kind)
    if flag and not getattr(config, flag, False):
        return False
    if not _allow():
        print(f"[celular] tope de {MAX_PER_HOUR} avisos por hora alcanzado: no mando este", flush=True)
        return False

    def go():
        for attempt in (1, 2):
            try:
                send(title, message, priority, tags)
                return
            except PhoneError as e:
                if attempt == 2 or "conexión" not in str(e):  # solo se reintenta una vez, y solo si fue la red
                    print(f"[celular] no pude avisar: {e}", flush=True)
                    return
                time.sleep(RETRY_DELAY)
    if wait:
        go()
    else:
        threading.Thread(target=go, daemon=True).start()
    return True
