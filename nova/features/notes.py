"""Notas, listas («compras», «tareas»…) y recordatorios recurrentes («todos los lunes a las 9»).
Todo local, en texto plano editable (~/.local/share/asistente/notes.json y reminders.json), sin gastar tokens al dispararse."""
import functools
import json
import os
import re
import threading
import time
import unicodedata
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

DIR = Path.home() / ".local/share/asistente"
NOTES = DIR / "notes.json"
REMS = DIR / "reminders.json"
MAX_PER_LIST, MAX_LISTS, MAX_REMINDERS = 100, 12, 30
MISSED_WINDOW = 6 * 3600  # un recordatorio perdido (equipo apagado) se avisa si fue hace menos de 6 h
DAYS = {"lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6,
        "lun": 0, "mar": 1, "mie": 2, "jue": 3, "vie": 4, "sab": 5, "dom": 6}
DAY_NAMES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
REPEATS = ("once", "daily", "weekdays", "weekly", "monthly")
_lock = threading.RLock()


def norm(s):
    return "".join(c for c in unicodedata.normalize("NFD", str(s).lower()) if unicodedata.category(c) != "Mn")


def _clean(text, limit=200):
    t = "".join(c if (ord(c) >= 32 and ord(c) != 127) else " " for c in str(text))
    return " ".join(t.split())[:limit]


def _read(path):
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and isinstance(d.get("items"), list) else {"items": []}
    except Exception:
        return {"items": []}


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


# ───────────────────────── notas y listas ─────────────────────────
def list_key(name):
    """«la lista de la compra», «Compras» → «compra». Las variantes en plural y con artículos son la misma lista."""
    n = norm(_clean(name or "notas", 40))
    n = re.sub(r"^(mi |mis |la |las |el |los |lista de |lista )+", "", n).strip() or "notas"
    return n[:-1] if len(n) > 3 and n.endswith("s") else n


def list_label(name):
    t = _clean(name or "notas", 40).lower()
    return re.sub(r"^(mi |mis |la |las |el |los |lista de la |lista de |lista )+", "", t).strip() or "notas"


def add_note(text, list_name=None):
    text, key = _clean(text), list_key(list_name)
    if not text:
        raise ValueError("falta el texto de la nota")
    with _lock:
        data = _read(NOTES)
        same = [i for i in data["items"] if i["list"] == key]
        lists = {i["list"] for i in data["items"]}
        if key not in lists and len(lists) >= MAX_LISTS:
            raise ValueError(f"ya hay {MAX_LISTS} listas: borra alguna")
        if len(same) >= MAX_PER_LIST:
            raise ValueError("esa lista está llena")
        for i in same:
            if norm(i["text"]) == norm(text) and not i["done"]:
                return i, False
        item = {"id": uuid.uuid4().hex[:8], "text": text, "list": key, "label": list_label(list_name), "done": False,
                "created": time.time()}
        data["items"].append(item)
        _write(NOTES, data)
        return item, True


def items(list_name=None, include_done=False):
    key = list_key(list_name) if list_name else None
    with _lock:
        out = [i for i in _read(NOTES)["items"] if (key is None or i["list"] == key) and (include_done or not i["done"])]
    return out


def _match(text, list_name, pred=None):
    t, key = norm(_clean(text)), list_key(list_name) if list_name else None
    return [i for i in _read(NOTES)["items"] if t and t in norm(i["text"]) and (key is None or i["list"] == key) and (pred is None or pred(i))]


def mark_done(text, list_name=None):
    with _lock:
        data = _read(NOTES)
        hits = {i["id"] for i in _match(text, list_name, lambda i: not i["done"])}
        out = []
        for i in data["items"]:
            if i["id"] in hits:
                i["done"] = True
                out.append(i["text"])
        if out:
            _write(NOTES, data)
        return out


def toggle_id(item_id):
    with _lock:
        data = _read(NOTES)
        for i in data["items"]:
            if i["id"] == item_id:
                i["done"] = not i["done"]
                _write(NOTES, data)
                return True
    return False


def remove_note(text, list_name=None):
    with _lock:
        data = _read(NOTES)
        hits = {i["id"] for i in _match(text, list_name)}
        out = [i["text"] for i in data["items"] if i["id"] in hits]
        if hits:
            data["items"] = [i for i in data["items"] if i["id"] not in hits]
            _write(NOTES, data)
        return out


def remove_id(item_id):
    with _lock:
        data = _read(NOTES)
        n = len(data["items"])
        data["items"] = [i for i in data["items"] if i["id"] != item_id]
        if len(data["items"]) != n:
            _write(NOTES, data)
            return True
    return False


def clear_done(list_name=None):
    key = list_key(list_name) if list_name else None
    with _lock:
        data = _read(NOTES)
        n = len(data["items"])
        data["items"] = [i for i in data["items"] if not (i["done"] and (key is None or i["list"] == key))]
        _write(NOTES, data)
        return n - len(data["items"])


def pending_counts():
    out = {}
    for i in items():
        k = i.get("label") or i["list"]
        out[k] = out.get(k, 0) + 1
    return out


def render(list_name=None):
    its = items(list_name)
    if not its:
        return f"La lista «{list_key(list_name)}» está vacía." if list_name else "No tienes notas pendientes."
    by = {}
    for i in its:
        by.setdefault(i.get("label") or i["list"], []).append(i["text"])
    return "\n".join(f"{name}: " + "; ".join(txts) for name, txts in by.items())


# ───────────────────────── recordatorios recurrentes ─────────────────────────
def parse_time(s):
    m = re.fullmatch(r"\s*(\d{1,2})(?:[:.h](\d{2}))?\s*", str(s))
    if not m or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59:
        raise ValueError(f"no entiendo la hora «{s}» (usa 24 h, ej: 09:00 o 18:30)")
    return f"{int(m.group(1)):02d}:{int(m.group(2) or 0):02d}"


def parse_days(days):
    out = set()
    for d in days or []:
        if isinstance(d, int) and 0 <= d <= 6:
            out.add(d)
        else:
            k = norm(d).strip()
            k = k if k in DAYS else k[:3]
            if k in DAYS:
                out.add(DAYS[k])
            else:
                raise ValueError(f"día desconocido «{d}»")
    return sorted(out)


def next_fire(rem, after):
    """Primer momento posterior a `after` (datetime) en que toca el recordatorio, o None si ya no vuelve a tocar."""
    hh, mm = (int(x) for x in rem["time"].split(":"))
    base = after.date()
    for i in range(0, 800):
        d = base + timedelta(days=i)
        cand = datetime(d.year, d.month, d.day, hh, mm)
        if cand <= after:
            continue
        r = rem["repeat"]
        if r == "once":
            if rem.get("date") and d.isoformat() != rem["date"]:
                if d.isoformat() > rem["date"]:
                    return None
                continue
            return cand
        if r == "daily" or (r == "weekdays" and d.weekday() < 5) or (r == "weekly" and d.weekday() in rem["days"]) \
                or (r == "monthly" and d.day == rem["dom"]):
            return cand
    return None


def add_reminder(text, time_str, repeat="once", days=None, on_date=None, now=None):
    text = _clean(text)
    if not text:
        raise ValueError("falta qué recordar")
    repeat = repeat if repeat in REPEATS else "once"
    hhmm, dl = parse_time(time_str), parse_days(days)
    if repeat == "weekly" and not dl:
        raise ValueError("para repetir cada semana dime qué días (ej: lunes y jueves)")
    now = now or datetime.now()
    on_date = (str(on_date).strip() or "") if on_date else ""
    dom = 0
    if on_date:
        try:
            d = date.fromisoformat(on_date)
        except ValueError:
            raise ValueError(f"no entiendo la fecha «{on_date}» (usa AAAA-MM-DD)")
        dom = d.day
    if repeat == "monthly" and not dom:
        dom = now.day
    rem = {"id": uuid.uuid4().hex[:8], "text": text, "time": hhmm, "repeat": repeat, "days": dl, "date": on_date if repeat == "once" else "",
           "dom": dom, "active": True, "created": time.time(), "last_fired": 0, "next_fire": 0}
    nxt = next_fire(rem, now)
    if nxt is None:
        raise ValueError("esa fecha ya pasó")
    rem["next_fire"] = nxt.timestamp()
    with _lock:
        data = _read(REMS)
        act = [r for r in data["items"] if r["active"]]
        for r in act:
            if r["text"].lower() == text.lower() and r["time"] == hhmm and r["repeat"] == repeat and r["days"] == dl:
                return r, False
        if len(act) >= MAX_REMINDERS:
            raise ValueError(f"ya hay {MAX_REMINDERS} recordatorios: cancela alguno")
        data["items"].append(rem)
        _write(REMS, data)
    return rem, True


def reschedule(rid, when):
    """Mueve un recordatorio ÚNICO a otro día y hora (`when`: datetime). Devuelve el recordatorio o None si no existe."""
    with _lock:
        data = _read(REMS)
        for r in data["items"]:
            if r["id"] == rid and r["active"] and r["repeat"] == "once":
                r["time"], r["date"], r["next_fire"] = f"{when:%H:%M}", when.date().isoformat(), when.timestamp()
                _write(REMS, data)
                return dict(r)
    return None


def set_time(rid, time_str, now=None):
    """Cambia la hora de un recordatorio que se repite (el próximo aviso se recalcula). Devuelve el recordatorio o None."""
    hhmm = parse_time(time_str)
    now = now or datetime.now()
    with _lock:
        data = _read(REMS)
        for r in data["items"]:
            if r["id"] == rid and r["active"] and r["repeat"] != "once":
                r["time"] = hhmm
                nxt = next_fire(r, now)
                if nxt is None:
                    return None
                r["next_fire"] = nxt.timestamp()
                _write(REMS, data)
                return dict(r)
    return None


def active_reminders():
    with _lock:
        return sorted((r for r in _read(REMS)["items"] if r["active"]), key=lambda r: r["next_fire"])


def cancel_reminder(text):
    t = norm(_clean(text))
    with _lock:
        data = _read(REMS)
        out = []
        for r in data["items"]:
            if r["active"] and (t in norm(r["text"]) or t in ("todo", "todos", "todas")):
                r["active"] = False
                out.append(r["text"])
        if out:
            _write(REMS, data)
        return out


def cancel_id(rid):
    with _lock:
        data = _read(REMS)
        for r in data["items"]:
            if r["id"] == rid and r["active"]:
                r["active"] = False
                _write(REMS, data)
                return True
    return False


def describe(rem):
    t, r = rem["time"], rem["repeat"]
    if r == "daily":
        return f"todos los días a las {t}"
    if r == "weekdays":
        return f"de lunes a viernes a las {t}"
    if r == "weekly":
        names = [DAY_NAMES[d] for d in rem["days"]]
        return f"cada {' y '.join(names) if len(names) < 3 else ', '.join(names)} a las {t}"
    if r == "monthly":
        return f"el día {rem['dom']} de cada mes a las {t}"
    nxt = datetime.fromtimestamp(rem["next_fire"])
    when = "hoy" if nxt.date() == date.today() else "mañana" if nxt.date() == date.today() + timedelta(days=1) \
        else f"el {DAY_NAMES[nxt.weekday()]} {nxt.day}/{nxt.month}"
    return f"{when} a las {t}"


def reminders_text():
    rs = active_reminders()
    return "\n".join(f"- {r['text']} ({describe(r)})" for r in rs) or "No tienes recordatorios programados."


def today_reminders(now=None):
    """[(hora, texto)] de lo que aún toca hoy, en orden."""
    now = now or datetime.now()
    out = []
    for r in active_reminders():
        n = datetime.fromtimestamp(r["next_fire"])
        if n.date() == now.date() and n >= now - timedelta(minutes=1):
            out.append((r["time"], r["text"]))
    return sorted(out)


def fire(rem_id, now=None):
    """Marca un recordatorio como disparado y programa el siguiente (o lo da por hecho si era único)."""
    now = now or datetime.now()
    with _lock:
        data = _read(REMS)
        for r in data["items"]:
            if r["id"] == rem_id and r["active"]:
                r["last_fired"] = now.timestamp()
                nxt = next_fire(r, now) if r["repeat"] != "once" else None
                if nxt:
                    r["next_fire"] = nxt.timestamp()
                else:
                    r["active"] = False
                _write(REMS, data)
                return dict(r)
    return None


def due(now=None):
    now = (now or datetime.now()).timestamp()
    return [r for r in active_reminders() if r["next_fire"] <= now]


class ReminderScheduler(threading.Thread):
    """Revisa cada TICK segundos si toca algún recordatorio. Al arrancar avisa de los que se perdieron hace poco."""
    TICK = 20
    START_DELAY = 8

    def __init__(self, on_fire):
        super().__init__(daemon=True, name="recordatorios")
        self.on_fire, self._stop_ev = on_fire, threading.Event()

    def stop(self):
        self._stop_ev.set()

    def sweep(self, now=None, first=False):
        now = now or datetime.now()
        for r in due(now):
            late = now.timestamp() - r["next_fire"]
            if first and late > MISSED_WINDOW:  # muy antiguo: se reprograma sin molestar
                fire(r["id"], now)
                continue
            done = fire(r["id"], now)
            if done:
                self.on_fire(r, late > 180)

    def run(self):
        if self._stop_ev.wait(self.START_DELAY):
            return
        first = True
        while not self._stop_ev.is_set():
            try:
                self.sweep(first=first)
            except Exception as e:
                print(f"[recordatorios] {type(e).__name__}: {e}")
            first = False
            self._stop_ev.wait(self.TICK)


# ───────────────────────── aviso de cambios (para el celular) ─────────────────────────
ON_CHANGE = None  # el asistente lo conecta: cada vez que cambia un recordatorio, se pone al día el servidor de avisos del celular


def _announce_change(fn):
    @functools.wraps(fn)
    def wrapper(*a, **k):
        out = fn(*a, **k)
        cb = ON_CHANGE
        if cb:
            try:
                cb()
            except Exception:  # noqa: BLE001 - avisar del cambio nunca debe romper el cambio
                pass
        return out
    return wrapper


for _name in ("add_reminder", "reschedule", "set_time", "cancel_reminder", "cancel_id", "fire"):
    globals()[_name] = _announce_change(globals()[_name])
