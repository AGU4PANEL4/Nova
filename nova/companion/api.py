"""Las órdenes que acepta Nova desde el celular. Cada una devuelve (código HTTP, dict JSON). Todo pasa por las mismas funciones que usa la voz,
así que un temporizador creado desde el celular es EXACTAMENTE igual a uno creado hablando.

Lo que el celular NO puede hacer (a propósito): ejecutar comandos, abrir programas, leer archivos fuera de «Nova-para-el-celular», ni
hablar con el modelo con herramientas (solo hay búsqueda web). Es un mando a distancia de lo básico, no una puerta al PC."""
import json
import time

from nova.core import config, private

MAX_TEXT = 4000


def _err(msg, code=400):
    return code, {"error": msg}


def _text(body, key="text", limit=MAX_TEXT):
    v = body.get(key) if isinstance(body, dict) else None
    return " ".join(str(v).split())[:limit] if isinstance(v, (str, int, float)) else ""


def _num(body, key):
    v = body.get(key) if isinstance(body, dict) else None
    try:
        return float(v) if v is not None and not isinstance(v, bool) else None
    except (TypeError, ValueError):
        return None


def timers_payload():
    from nova.ai import tools
    now = time.time()
    return [{"id": t["unit"], "text": t["message"], "when": t["fire_at"], "remaining": max(0, int(t["fire_at"] - now)), "total": t.get("total", 0)}
            for t in tools.timers_active("timer")]


def reminders_payload():
    from nova.features import reminders
    return [{"id": i["id"], "text": i["text"], "when": i["when"], "repeat": i["repeat"], "src": i["src"]} for i in reminders.pending()]


def notes_payload(lista=None):
    from nova.features import notes
    items = notes.items(lista or None, include_done=True)
    labels = sorted({i["label"] for i in notes.items(None, include_done=True)})
    return {"items": [{"id": i["id"], "text": i["text"], "list": i["list"], "label": i["label"], "done": bool(i["done"])} for i in items], "lists": labels}


def _find_pending(rid):
    from nova.features import reminders
    return next((i for i in reminders.pending() if i["id"] == rid), None)


def handle(device, method, parts, query, body):
    """`parts`: la ruta sin «/api/» y dividida («timers», «abc»…). → (código, dict)."""
    head = parts[0] if parts else ""
    rest = parts[1:]
    fn = ROUTES.get((head, method.upper()))
    if not fn or len(rest) not in ARITY.get((head, method.upper()), (0,)):
        return _err("no existe", 404)
    try:
        return fn(device, rest, query, body)
    except ValueError as e:
        return _err(str(e) or "petición no válida")
    except Exception as e:  # noqa: BLE001 - al celular se le dice algo útil, sin detalles internos
        print(f"[celular] {head}: {type(e).__name__}: {e}", flush=True)
        return _err("falló en el PC", 500)


# ───────────────────────── estado ─────────────────────────
def ping(device, rest, query, body):
    from nova.core import updater
    return 200, {"ok": True, "name": config.NAME, "device": device["name"], "time": time.time(), "version": updater.version(config.BASE) or ""}


def status(device, rest, query, body):
    from nova.system import clip
    return 200, {"private": private.active(), "clipboard": config.COMPANION_CLIPBOARD and clip.available(), "max_mb": config.COMPANION_MAX_MB, "name": config.NAME}


def agenda(device, rest, query, body):
    return 200, {"timers": timers_payload(), "reminders": reminders_payload(), "now": time.time()}


def _memory():
    """Lo que Nova recuerda de ti (viaja cifrado con la agenda)."""
    from nova.ai.memory import MEMORY
    return [str(f.get("text") or f.get("fact") or "") if isinstance(f, dict) else str(f) for f in MEMORY.facts()][-300:]


def build_snapshot(days=14):
    """La agenda completa tal como la necesita la app (y la nube): temporizadores, recordatorios con las próximas veces de cada uno y notas.
    `rev` es una huella del contenido: si no cambia nada, no cambia."""
    import hashlib
    from nova.features import notes
    from nova.notify import phonesched
    days = max(1, min(60, int(days)))
    now = time.time()
    horizon = now + days * 86400
    by_id = {r["id"]: r for r in notes.active_reminders()}
    reminders = []
    for item in _pending():
        rem = by_id.get(item["id"]) if item["src"] == "notes" else None
        occ = phonesched.occurrences(rem, now, horizon) if rem else ([item["when"]] if item["when"] >= now else [])
        reminders.append({"id": item["id"], "text": item["text"], "repeat": (rem or {}).get("repeat") or "once", "time": (rem or {}).get("time", ""),
                          "days": (rem or {}).get("days", []), "occurrences": [round(t, 1) for t in occ[:200]]})
    timers = [{"id": t["id"], "text": t["text"], "when": t["when"]} for t in timers_payload()]
    from nova.companion import cloud as cl
    # `cmds`: qué pasó con las órdenes que el celular dejó en la nube (así la app sabe cuándo ya no hay nada «pendiente»)
    body_ = {"timers": timers, "reminders": reminders, "notes": notes_payload(None), "memory": _memory(), "days": days, "cmds": cl.applied_log()}
    rev = hashlib.sha256(json.dumps(body_, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
    return {"version": 1, "rev": rev, "now": now, "horizon": horizon, **body_}


def sync(device, rest, query, body):
    """Todo lo que la app necesita para funcionar SIN el PC: temporizadores, recordatorios (con las próximas veces de cada uno) y notas.
    `?days=N` (1-60, por defecto 14) = hasta cuándo calcular las veces de los recordatorios que se repiten.
    `?since=REV`: si no ha cambiado nada desde esa revisión, responde solo {unchanged: true} (barato para sondear a menudo)."""
    try:
        days = int((query.get("days") or ["14"])[0])
    except ValueError:
        raise ValueError("«days» debe ser un número")
    snap = build_snapshot(days)
    if (query.get("since") or [""])[0] == snap["rev"]:
        return 200, {"unchanged": True, "rev": snap["rev"], "now": snap["now"]}
    return 200, snap


def cloud(device, rest, query, body):
    """La configuración de la nube (buzón cifrado), para que el celular la reciba por la conexión local ya vinculada y pinneada.
    Si no hay nube, {enabled: false}: la app se olvida de la que tuviera."""
    from nova.companion import cloud as cl
    from nova.companion import store
    cfg = cl.load()
    if not cl.configured(cfg):
        return 200, {"enabled": False}
    store.log(device["name"], "recibió la configuración de la nube")
    return 200, {"enabled": True, "url": cfg["url"], "token": cfg["token"], "key": cfg["key"]}


def _pending():
    from nova.features import reminders
    return reminders.pending()


def unpair(device, rest, query, body):
    from nova.companion import store
    store.revoke(device["id"])
    store.log(device["name"], "se desvinculó")
    return 200, {"ok": True}


# ───────────────────────── temporizadores y recordatorios ─────────────────────────
def timers_add(device, rest, query, body):
    from nova.ai import tools
    from nova.companion import store
    secs = (_num(body, "hours") or 0) * 3600 + (_num(body, "minutes") or 0) * 60 + (_num(body, "seconds") or 0)
    if not 1 <= secs <= 24 * 3600:
        raise ValueError("indica la duración: entre 1 segundo y 24 horas")
    msg = _text(body, "message", 120) or "Temporizador"
    tools.timer_add(int(secs), msg)
    store.log(device["name"], f"temporizador «{msg}» de {int(secs)} s")
    return 201, {"timers": timers_payload()}


def timers_delete(device, rest, query, body):
    from nova.ai import tools
    from nova.companion import store
    unit = rest[0] if rest else ""
    t = next((t for t in tools.timers_active(None) if t["unit"] == unit), None)
    if not t:
        return _err("ya no existe", 404)
    tools.timer_cancel_unit(unit)
    store.log(device["name"], f"canceló «{t['message']}»")
    return 200, {"timers": timers_payload(), "reminders": reminders_payload()}


def make_reminder(body):
    """Crea el recordatorio que describe `body`: frase libre («mañana 9:30 llamar al banco») o estructurado {text, time, date?, repeat?, days?}.
    → {"text", "when", "repeat"}. ValueError con la razón («¿a qué hora?», «esa hora ya pasó»…)."""
    from nova.features import reminders
    text = _text(body, "text", 300)
    if not text:
        raise ValueError("falta qué recordar")
    hhmm = _text(body, "time", 8)
    if hhmm:
        phrase = reminders.phrase_for({"text": text, "date": _text(body, "date", 10), "repeat": _text(body, "repeat", 10) or "once",
                                       "days": body.get("days") if isinstance(body.get("days"), list) else []}, _text(body, "day", 20) or None, hhmm)
    else:
        phrase = text
    return reminders.add_from_text(phrase)


def reminders_add(device, rest, query, body):
    """Frase libre («mañana 9:30 llamar al banco») o estructurado: {text, time, date?, repeat?, days?}."""
    from nova.companion import store
    made = make_reminder(body)
    store.log(device["name"], f"recordatorio «{made['text']}»")
    return 201, {"created": made, "reminders": reminders_payload()}


def reminders_delete(device, rest, query, body):
    from nova.companion import store
    from nova.features import reminders
    item = _find_pending(rest[0] if rest else "")
    if not item:
        return _err("ya no existe", 404)
    reminders.cancel(item)
    store.log(device["name"], f"canceló «{item['text']}»")
    return 200, {"timers": timers_payload(), "reminders": reminders_payload()}


def reminders_snooze(device, rest, query, body):
    from nova.companion import store
    from nova.features import reminders
    item = _find_pending(rest[0] if rest else "")
    minutes = _num(body, "minutes")
    minutes = 10.0 if minutes is None else minutes
    if not item:
        return _err("ya no existe", 404)
    if not 1 <= minutes <= 24 * 60:
        raise ValueError("entre 1 minuto y 24 horas")
    reminders.shift(item, minutes)
    store.log(device["name"], f"pospuso «{item['text']}» {minutes:g} min")
    return 200, {"reminders": reminders_payload()}


# ───────────────────────── notas ─────────────────────────
def notes_list(device, rest, query, body):
    return 200, notes_payload((query.get("lista") or [""])[0])


def notes_add(device, rest, query, body):
    from nova.companion import store
    from nova.features import notes
    item, _new = notes.add_note(_text(body, "text", 200), _text(body, "lista", 40) or None)
    store.log(device["name"], f"nota «{item['text']}»")
    return 201, notes_payload(None)


def notes_toggle(device, rest, query, body):
    from nova.features import notes
    if not notes.toggle_id(rest[0] if rest else ""):
        return _err("ya no existe", 404)
    return 200, notes_payload(None)


def notes_delete(device, rest, query, body):
    from nova.features import notes
    if not notes.remove_id(rest[0] if rest else ""):
        return _err("ya no existe", 404)
    return 200, notes_payload(None)


# ───────────────────────── portapapeles ─────────────────────────
def _clip_allowed():
    from nova.system import clip
    if not config.COMPANION_CLIPBOARD:
        raise ValueError("el portapapeles está desactivado en el PC (COMPANION_CLIPBOARD=0)")
    if not clip.available():
        raise ValueError("falta wl-clipboard en el PC")


def clipboard_get(device, rest, query, body):
    from nova.system import clip
    _clip_allowed()
    try:
        return 200, {"text": clip.read(limit=MAX_TEXT)}
    except clip.ClipError as e:
        return _err(str(e))


def clipboard_set(device, rest, query, body):
    from nova.companion import store
    from nova.system import clip
    _clip_allowed()
    text = str(body.get("text", ""))[:MAX_TEXT] if isinstance(body, dict) else ""
    if not text.strip():
        raise ValueError("no hay texto")
    clip.write(text)
    store.log(device["name"], f"te envió {len(text)} caracteres al portapapeles")
    return 200, {"ok": True, "chars": len(text)}


def clipboard_history(device, rest, query, body):
    from nova.system import cliphist
    _clip_allowed()
    return 200, {"items": [] if private.active() else [{"text": e["text"], "at": e["at"]} for e in cliphist.entries()[:15]]}


# ───────────────────────── archivos ─────────────────────────
def files_list(device, rest, query, body):
    from nova.companion import files
    return 200, {"files": files.listing()}


def files_delete(device, rest, query, body):
    from nova.companion import files
    return (200, {"files": files.listing()}) if files.remove(rest[0] if rest else "") else _err("ya no existe", 404)


# ───────────────────────── búsqueda ─────────────────────────
def search(device, rest, query, body):
    from nova.ai import tools
    from nova.companion import store
    q = _text(body, "query", 300)
    if len(q) < 3:
        raise ValueError("escribe qué buscar")
    store.log(device["name"], f"búsqueda «{q[:50]}»")
    return 200, {"answer": str(tools.web_research(q))[:12000]}


# cuántos trozos puede llevar la ruta detrás del nombre (p. ej. «reminders/ID/snooze» = 2): lo demás es «no existe»
ARITY = {("timers", "DELETE"): (1,), ("reminders", "POST"): (0, 2), ("reminders", "DELETE"): (1,), ("notes", "POST"): (0, 2), ("notes", "DELETE"): (1,),
         ("clipboard", "GET"): (0, 1), ("files", "DELETE"): (1,)}

ROUTES = {
    ("ping", "GET"): ping, ("status", "GET"): status, ("agenda", "GET"): agenda, ("sync", "GET"): sync, ("cloud", "GET"): cloud, ("unpair", "POST"): unpair,
    ("timers", "POST"): timers_add, ("timers", "DELETE"): timers_delete,
    ("reminders", "POST"): lambda d, r, q, b: reminders_snooze(d, r[:1], q, b) if len(r) == 2 and r[1] == "snooze" else reminders_add(d, r, q, b),
    ("reminders", "DELETE"): reminders_delete,
    ("notes", "GET"): notes_list, ("notes", "POST"): lambda d, r, q, b: notes_toggle(d, r[:1], q, b) if len(r) == 2 and r[1] == "toggle" else notes_add(d, r, q, b),
    ("notes", "DELETE"): notes_delete,
    ("clipboard", "GET"): lambda d, r, q, b: clipboard_history(d, r, q, b) if r[:1] == ["history"] else clipboard_get(d, r, q, b),
    ("clipboard", "POST"): clipboard_set,
    ("files", "GET"): files_list, ("files", "DELETE"): files_delete,
    ("search", "POST"): search,
}
