"""Uso de las APIs gratuitas: cuántas peticiones lleva cada una hoy y cuándo llegó a su límite.

Lo escribe llm.py (cada petición y cada «límite alcanzado») y lo lee la tarjeta de ⚙ Ajustes → «APIs», que vive en el mismo proceso pero no tiene
acceso a los objetos del motor. Se guarda en disco para que los contadores del día sobrevivan a reiniciar Nova. Los tokens son una ESTIMACIÓN
(el tamaño de lo enviado); el contador exacto de cada proveedor está en su consola.
"""
import json
import os
import threading
import time
from datetime import date
from pathlib import Path

PATH = Path.home() / ".local/share/asistente/usage.json"
_lock = threading.Lock()


def _load(today):
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("day") == today:
            data.setdefault("stats", {})
            data.setdefault("limited", {})
            return data
        if isinstance(data, dict):  # otro día: los contadores vuelven a cero, pero un límite que sigue vigente se conserva
            return {"day": today, "stats": {}, "limited": data.get("limited") or {}}
    except Exception:
        pass
    return {"day": today, "stats": {}, "limited": {}}


def _save(data):
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, PATH)
    except OSError:
        pass


def _stat(data, name):
    return data["stats"].setdefault(name, {"req": 0, "tok": 0, "limits": 0})


def note_request(name, est_tokens, now=None):
    now = now or time.time()
    with _lock:
        d = _load(date.fromtimestamp(now).isoformat())
        s = _stat(d, name)
        s["req"] += 1
        s["tok"] += int(est_tokens)
        d["limited"].pop(name, None)  # si contestó, el límite ya pasó
        _save(d)


def note_limit(name, wait, message="", now=None):
    """Registra que `name` llegó a su límite y tardará `wait` s en volver. → True si parece el límite DIARIO (no el del minuto)."""
    import re
    now = now or time.time()
    daily = wait > 600 or bool(re.search(r"per day|daily|\bTPD\b|\bRPD\b|por d[ií]a|diari", str(message), re.I))
    with _lock:
        d = _load(date.fromtimestamp(now).isoformat())
        _stat(d, name)["limits"] += 1
        d["limited"][name] = {"until": now + wait, "daily": daily, "at": now}
        _save(d)
    return daily


def limited(name, now=None):
    """{"until", "daily", "at"} si `name` sigue en su límite ahora mismo; si no, None."""
    now = now or time.time()
    with _lock:
        lim = _load(date.fromtimestamp(now).isoformat())["limited"].get(name)
    return lim if lim and lim.get("until", 0) > now else None


def snapshot(now=None):
    now = now or time.time()
    with _lock:
        d = _load(date.fromtimestamp(now).isoformat())
    return {"day": d["day"], "stats": d["stats"], "limited": {k: v for k, v in d["limited"].items() if v.get("until", 0) > now}}


def fmt_wait(seconds):
    s = max(0, int(seconds))
    if s < 90:
        return f"{max(s, 1)} s"
    if s < 5400:
        return f"{round(s / 60)} min"
    return f"{s / 3600:.1f} h".replace(".0 h", " h")


def fmt_tokens(n):
    return f"{n / 1000:.0f} mil" if n >= 10_000 else f"{n / 1000:.1f} mil".replace(".0 mil", " mil") if n >= 1000 else str(n)


def status_lines(names, now=None):
    """Una línea por API para mostrar en Ajustes. `names` = [(nombre interno, texto a mostrar)]."""
    now = now or time.time()
    snap, lines = snapshot(now), []
    for name, shown in names:
        s = snap["stats"].get(name, {"req": 0, "tok": 0, "limits": 0})
        lim = snap["limited"].get(name)
        use = f"{s['req']} {'petición' if s['req'] == 1 else 'peticiones'} hoy (~{fmt_tokens(s['tok'])} tokens)" if s["req"] else "sin uso hoy"
        if lim:
            state = f"⚠ límite {'diario ' if lim.get('daily') else ''}alcanzado: vuelve en {fmt_wait(lim['until'] - now)}"
        else:
            state = "disponible" + (f" · {s['limits']} límite{'s' if s['limits'] != 1 else ''} hoy" if s["limits"] else "")
        lines.append(f"{shown}: {use} · {state}")
    return lines
