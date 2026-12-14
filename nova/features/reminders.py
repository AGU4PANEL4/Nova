"""Los recordatorios, en un solo sitio: los de una fecha y hora (que por dentro son una unidad de systemd, así que suenan aunque Nova esté cerrada)
y los que se repiten (todos los lunes, todos los días…; los revisa Nova mientras está abierta). La pestaña «Recordatorios» los enseña juntos, cada uno
con la fecha y la hora a la que se activa, no con una cuenta atrás.
"""
import json
import os
import shutil
import subprocess
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from nova.features import notes, when

LAST = Path.home() / ".local/share/asistente/last_reminder.json"  # el último que sonó: «pospón eso diez minutos» sabe de cuál hablas


def pending(now=None):
    """[{id, src, text, when (timestamp), repeat (texto o '')}] por orden de hora."""
    from nova.ai import tools
    items = []
    for t in tools.timers_active("reminder"):
        items.append({"id": t["unit"], "src": "timer", "text": t["message"], "when": t["fire_at"], "repeat": ""})
    for r in notes.active_reminders():
        items.append({"id": r["id"], "src": "notes", "text": r["text"], "when": r["next_fire"], "repeat": "" if r["repeat"] == "once" else notes.describe(r)})
    return sorted(items, key=lambda i: i["when"])


def cancel(item):
    from nova.ai import tools
    if item["src"] == "timer":
        tools.timer_cancel_unit(item["id"])
    else:
        notes.cancel_id(item["id"])


def add_from_text(text, now=None):
    """Crea el recordatorio que describe la frase («mañana 9:30 llamar al banco», «todos los lunes 8:00 gimnasio»).
    Devuelve {"text", "when" (timestamp del primer aviso), "repeat"}. Lanza ValueError con un mensaje para el usuario."""
    from nova.ai import tools
    now = now or datetime.now()
    p = when.parse_when(text, now)
    if p["repeat"] == "once":
        ts = tools.reminder_add_at(p["when"], p["message"])
        return {"text": p["message"], "when": ts, "repeat": ""}
    on_date = ""
    if p["repeat"] == "monthly":
        on_date = date(now.year, now.month, min(p["dom"], 28)).isoformat()
    rem, _new = notes.add_reminder(p["message"], f"{p['when'].hour:02d}:{p['when'].minute:02d}", p["repeat"], p["days"] or None, on_date or None, now=now)
    return {"text": rem["text"], "when": rem["next_fire"], "repeat": notes.describe(rem)}


# ───────────────────────── posponer y mover ─────────────────────────
def remember_fired(text, kind="reminder"):
    """Anota cuál fue el último recordatorio que sonó (lo llaman Nova y scripts/alert.py, que es otro proceso)."""
    try:
        LAST.parent.mkdir(parents=True, exist_ok=True)
        tmp = LAST.with_suffix(".tmp")
        tmp.write_text(json.dumps({"text": text, "kind": kind, "at": time.time()}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, LAST)
    except OSError:
        pass


def last_fired(max_age=2 * 3600):
    try:
        d = json.loads(LAST.read_text(encoding="utf-8"))
        if time.time() - float(d["at"]) <= max_age and d.get("text"):
            return d
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def find(text):
    """Los recordatorios pendientes que contienen `text` (sin tildes ni mayúsculas), por orden de hora."""
    t = notes.norm(notes._clean(text or ""))
    if not t:
        return []
    return [i for i in pending() if t in notes.norm(i["text"])]


def _add_once(when_dt, text):
    from nova.ai import tools
    return tools.reminder_add_at(when_dt, text)


def shift(item, minutes, now=None):
    """Retrasa `minutes` el próximo aviso de este recordatorio. Si se repite, la serie sigue igual y se crea un aviso único para la nueva hora.
    Devuelve el timestamp de la nueva hora."""
    now = now or datetime.now()
    new = max(datetime.fromtimestamp(item["when"]), now) + timedelta(minutes=minutes)
    if item["src"] == "timer":
        from nova.ai import tools
        tools.timer_cancel_unit(item["id"])
        return _add_once(new, item["text"])
    if not item["repeat"] and notes.reschedule(item["id"], new):
        return new.timestamp()
    return _add_once(new, item["text"])


def snooze(minutes, text="", now=None):
    """Pospone un recordatorio: el que nombras, o (sin nombre) el último que sonó. Devuelve (texto, timestamp). Lanza ValueError si no hay a cuál."""
    now = now or datetime.now()
    if minutes <= 0:
        raise ValueError("dime cuántos minutos")
    if text:
        hits = find(text)
        if len(hits) > 1:
            raise ValueError("hay varios con ese texto: " + "; ".join(h["text"] for h in hits[:4]))
        if hits:
            return hits[0]["text"], shift(hits[0], minutes, now)
    fired = last_fired()
    if fired and (not text or notes.norm(text) in notes.norm(fired["text"])):
        return fired["text"], _add_once(now + timedelta(minutes=minutes), fired["text"])
    raise ValueError("no encuentro ese recordatorio" if text else "no hay ningún recordatorio reciente que posponer")


def move(text, new_time=None, new_date=None, now=None):
    """Cambia la hora y/o el día de un recordatorio pendiente. Devuelve (texto, timestamp del próximo aviso). Lanza ValueError con la razón."""
    now = now or datetime.now()
    hits = find(text)
    if not hits:
        raise ValueError("no encuentro ese recordatorio")
    if len(hits) > 1:
        raise ValueError("hay varios con ese texto: " + "; ".join(h["text"] for h in hits[:4]))
    item = hits[0]
    old = datetime.fromtimestamp(item["when"])
    hhmm = notes.parse_time(new_time) if new_time else f"{old:%H:%M}"
    hh, mm = (int(x) for x in hhmm.split(":"))
    if item["repeat"]:  # se repite: solo cambia la hora del día
        if not new_time:
            raise ValueError("a ese recordatorio solo se le puede cambiar la hora (se repite)")
        rem = notes.set_time(item["id"], hhmm, now) if item["src"] == "notes" else None
        if not rem:
            raise ValueError("no pude cambiarle la hora")
        return rem["text"], rem["next_fire"]
    try:
        day = date.fromisoformat(new_date) if new_date else old.date()
    except ValueError:
        raise ValueError(f"no entiendo la fecha «{new_date}» (usa AAAA-MM-DD)")
    target = datetime(day.year, day.month, day.day, hh, mm)
    if target <= now:
        raise ValueError("esa hora ya pasó")
    if item["src"] == "timer":
        from nova.ai import tools
        tools.timer_cancel_unit(item["id"])
        return item["text"], _add_once(target, item["text"])
    notes.reschedule(item["id"], target)
    return item["text"], target.timestamp()


# ───────────────────────── notificación con «Posponer» ─────────────────────────
def notify_with_snooze(title, msg, minutes=None):
    """Notificación de escritorio con los botones «Posponer N min» y «Entendido». Devuelve el proceso (que espera al clic) o None si el
    escritorio no admite botones: entonces sale la notificación normal."""
    from nova.core import config
    minutes = minutes or config.SNOOZE_MINUTES
    if not shutil.which("notify-send"):
        return None
    base = ["notify-send", "-u", "critical", "-a", "Asistente", title, msg]
    try:
        p = subprocess.Popen(["notify-send", "-A", f"snooze=Posponer {minutes} min", "-A", "ok=Entendido", "-u", "critical", "-a", "Asistente", title, msg],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            rc = p.wait(1.0)  # si acaba enseguida y mal, este notify-send no sabe de botones
        except subprocess.TimeoutExpired:
            return p
        if rc == 0:
            return None  # (el escritorio ya la descartó o no tiene botones: no hay clic que esperar)
    except OSError:
        pass
    try:
        subprocess.Popen(base, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
    return None


def snooze_if_clicked(proc, msg, kind="reminder", minutes=None, timeout=120):
    """Espera (hasta `timeout` s) a ver si pulsaste «Posponer»; si sí, vuelve a programarlo. Devuelve el timestamp nuevo o None."""
    from nova.core import config
    minutes = minutes or config.SNOOZE_MINUTES
    if proc is None:
        return None
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        return None
    except Exception:  # noqa: BLE001
        return None
    if (out or "").strip() != "snooze":
        return None
    new = datetime.now() + timedelta(minutes=minutes)
    if kind == "reminder":
        return _add_once(new, msg)
    from nova.ai import tools
    tools.timer_add(minutes * 60, msg)
    return new.timestamp()


def phrase_for(info, day=None, hhmm="09:00"):
    """La frase que entiende `add_from_text` para completar lo que faltaba. info: {text, date, repeat, days}. day: «hoy», «mañana», «el lunes»…"""
    text, repeat, days = info.get("text", ""), info.get("repeat") or "once", info.get("days") or []
    if repeat == "daily":
        return f"todos los días {hhmm} {text}"
    if repeat == "weekdays":
        return f"de lunes a viernes {hhmm} {text}"
    if repeat == "weekly" and days:
        names = [notes.DAY_NAMES[d] if isinstance(d, int) else str(d) for d in notes.parse_days(days)]
        return f"todos los {' y '.join(names)} {hhmm} {text}"
    if info.get("date"):
        return f"{info['date']} {hhmm} {text}"
    return f"{day or 'hoy'} {hhmm} {text}"
