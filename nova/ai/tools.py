"""Herramientas que el LLM puede llamar. Todo pasa por listas blancas: no hay shell libre."""
import glob
import itertools
import json
import os
import re
import unicodedata
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from nova.core import atomic, config, undo
from nova.notify import phonesched

TOOLS, FUNCS = [], {}
confirm_hook = lambda question: False  # main.py lo reemplaza (confirmación por voz o teclado)
need_info_hook = lambda info: None  # el motor lo reemplaza: enseña en pantalla una tarjeta para completar lo que falta (hora, día…)


def _need_info(kind, **info):
    """Avisa a la ventana de que falta un dato, con lo que ya se sabe. Nunca estorba: si no hay ventana o falla, la pregunta sigue siendo por voz."""
    try:
        need_info_hook({"kind": kind, **info})
    except Exception as e:  # noqa: BLE001
        print(f"[tarjeta] {type(e).__name__}: {e}")

STATE = Path.home() / ".local/share/asistente/timers.json"


# Herramientas cuyo resultado ya es una frase en español lista para decir (ver DIRECT_REPLIES)
DIRECT = {"trigger_manage", "agenda_query", "focus_mode", "find_files", "open_file", "convert_file", "watch_create", "watch_cancel", "sys_watch", "notes", "reminder", "music", "routine_create", "routine_delete", "phone_send", "set_timer", "set_reminder_at", "cancel_timer", "hypr_workspace", "window_action", "focus_window", "window_place", "window_misc",
          "open_app", "volume", "brightness", "screenshot"}


def tool(name, description, props=None, required=None):
    def deco(fn):
        TOOLS.append({
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {"type": "object", "properties": props or {}, "required": required or []},
            },
        })
        FUNCS[name] = fn
        return fn
    return deco


def sh(cmd, timeout=10):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or f"código {r.returncode}").strip())
    return (r.stdout or "").strip()


# Resultados que indican que la acción no se hizo (el motor y las rutinas los tratan como fallo)
BAD_RESULT = ("Error", "No encontré", "no está instalada", "No pude", "No hay control", "Pedí", "No tengo", "No hay ",
              "Bloqueado", "Herramienta", "El usuario no confirmó")

# Acciones que cambian el sistema o la memoria: se bloquean si en esta conversación se acaba de leer contenido de internet
# (una página podría traer instrucciones escondidas dirigidas al modelo).
SENSITIVE = {"trigger_manage", "focus_mode", "open_file", "convert_file", "system_power", "window_action", "window_place", "window_misc", "open_app", "caelestia_cmd", "remember", "forget", "watch_create", "watch_cancel", "sys_watch", "routine_create", "routine_delete", "phone_send", "music_player",
             "look_at_screen", "notes", "reminder", "music"}  # mirar la pantalla: una web no debe poder pedirlo y filtrar lo que se ve
UNTRUSTED = {"agenda_query", "find_files", "web_research", "research_sources", "watch_list", "look_at_screen", "read_clipboard", "read_selection", "clipboard_history"}  # watch_list trae resúmenes hechos con datos de internet  # herramientas cuyo resultado es texto que no controla el usuario
BLOCKED = ("Bloqueado por seguridad: acabo de leer contenido de internet y no es de fiar. "
           "Pídeme esa acción otra vez, con tus propias palabras.")


def run_tool(name, raw_args, tainted=False, allowed=None):
    """allowed: nombres de herramientas ofrecidas en este paso (el modelo no puede llamar a otras).
    tainted: el modelo ya leyó contenido no confiable → se bloquean las acciones sensibles."""
    if allowed is not None and name not in allowed:
        return f"Herramienta no disponible en este paso: {name}"
    if tainted and name in SENSITIVE:
        return BLOCKED
    fn = FUNCS.get(name)
    if not fn:
        return f"Herramienta desconocida: {name}"
    try:
        args = json.loads(raw_args) if raw_args else {}
        snap = undo.snapshot(name, args)  # cómo estaba todo, para poder «deshacer»
        out = fn(**args)
        undo.record(name, args, out, snap)
    except FileNotFoundError as e:
        out = f"Error: falta un programa en el sistema ({e.filename})."
    except Exception as e:
        out = f"Error: {e}"
    return str(out)[:12000]


# ───────────────────────── tiempo, temporizadores y recordatorios ─────────────────────────
def _load():
    try:
        return json.loads(STATE.read_text())
    except FileNotFoundError:
        return []
    except Exception:  # archivo corrupto: se aparta (no se pisa) para no perder los temporizadores sin dejar rastro
        try:
            os.replace(STATE, STATE.with_name(STATE.name + ".corrupto"))
        except OSError:
            pass
        return []


def _save(items):
    atomic.write_json(STATE, items)


def _update(fn):
    """Leer-modificar-escribir bajo candado: el asistente y alert.py (otro proceso) tocan el mismo archivo y no deben pisarse."""
    with atomic.locked(STATE):
        items = fn(_load())
        _save(items)
        return items


def _fmt(seconds):
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    parts = [f"{h} h" if h else "", f"{m} min" if m else "", f"{s} s" if s and not h else ""]
    return " ".join(p for p in parts if p) or "0 s"


def _run_unit(seconds, message, unit, at=None):
    """Programa el aviso en systemd (suena aunque Nova esté cerrada). Los temporizadores cuentan segundos desde ahora; un recordatorio se programa a la HORA
    de pared (`at`, un timestamp): así, si el equipo se suspende por la noche, a las 9:00 suena a las 9:00 y no 8 horas después (los segundos de systemd
    no avanzan mientras el equipo duerme)."""
    when = f"--on-active={int(max(1, seconds))}s"
    if at and at - time.time() > 2:
        when = "--on-calendar=" + datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M:%S")
    sh([
        "systemd-run", "--user", f"--unit={unit}", "--collect", when, "--timer-property=AccuracySec=1s",
        sys.executable, str(config.BASE / "scripts" / "alert.py"), unit, message,
    ])


def _prune(items):
    """Descarta lo que sonó hace más de un día; lo reciente que no sonó se conserva para avisarte."""
    now = time.time()
    return [t for t in items if t["fire_at"] > now - 86400]


_UNIT_SEQ = itertools.count()


def _schedule(seconds, message, kind="timer", fire_at=None):
    """kind: «timer» (cuenta atrás) o «reminder» (a una fecha y hora). Por dentro es lo mismo (una unidad de systemd), pero cada uno se
    enseña en su sitio: los temporizadores con cuenta atrás y los recordatorios con la fecha y la hora a la que suenan."""
    seconds = int(max(1, seconds))
    unit = f"asistente-{int(time.time() * 1000)}-{next(_UNIT_SEQ)}"  # el contador evita nombres repetidos si dos salen en el mismo milisegundo
    _run_unit(seconds, message, unit, at=fire_at if kind == "reminder" else None)
    at = fire_at or time.time() + seconds
    _update(lambda cur: [t for t in _prune(cur) if t["unit"] != unit]
            + [{"unit": unit, "message": message, "fire_at": at, "total": seconds, "kind": kind}])
    phonesched.schedule_async(kind, message, at, lambda mid: _attach_phone(unit, mid))  # en segundo plano: el servidor lo entrega aunque el PC esté apagado
    return seconds


def _attach_phone(unit, mid):
    """Anota el id del aviso programado en el servidor junto al temporizador; si el temporizador ya no existe (lo cancelaron mientras tanto), se cancela también."""
    found = []

    def mark(cur):
        for t in cur:
            if t["unit"] == unit:
                t["phone"] = mid
                found.append(1)
        return cur
    _update(mark)
    if not found:
        phonesched.cancel_async(mid)


def timer_phone(unit):
    """El id del aviso programado en el servidor para este temporizador ('' si no hay): alert.py no manda otro aviso al celular si existe."""
    for t in _load():
        if t["unit"] == unit:
            return t.get("phone", "")
    return ""


def mark_fired(unit):
    """Lo llama alert.py cuando el temporizador sonó: así no se confunde con uno perdido."""
    _update(lambda cur: [t for t in cur if t["unit"] != unit])


def restore_timers():
    """Al arrancar: vuelve a programar los temporizadores futuros que el sistema perdió (reinicio, cierre de sesión) y
    devuelve los que se pasaron sin sonar: [{'message', 'late'}]."""
    now, keep, missed = time.time(), [], []
    for t in _prune(_load()):
        if t["fire_at"] > now:
            try:
                active = subprocess.run(["systemctl", "--user", "is-active", f"{t['unit']}.timer"],
                                        capture_output=True, text=True, timeout=5).stdout.strip() == "active"
                if not active:
                    _run_unit(t["fire_at"] - now, t["message"], t["unit"], at=t["fire_at"] if t.get("kind") == "reminder" else None)
            except Exception:
                pass
            keep.append(t)
        else:
            missed.append({"message": t["message"], "late": now - t["fire_at"], "kind": t.get("kind", "timer")})
    keep_units = {t["unit"] for t in keep}
    _update(lambda cur: [t for t in cur if t["unit"] in keep_units or t["fire_at"] > now])  # los vencidos se van; lo añadido entre medias se conserva
    return missed


def timers_active(kind="timer"):
    """Lo pendiente, por orden de hora. kind: «timer» (por defecto), «reminder» o None para todo."""
    return sorted((t for t in _load() if t["fire_at"] > time.time() and (kind is None or t.get("kind", "timer") == kind)), key=lambda t: t["fire_at"])


def timer_kind(unit):
    for t in _load():
        if t["unit"] == unit:
            return t.get("kind", "timer")
    return "timer"


def timer_add(seconds, message):
    return _schedule(seconds, message)


def reminder_add_at(when, message):
    """Recordatorio único a una fecha y hora (datetime local). Devuelve la hora a la que sonará (timestamp)."""
    seconds = (when - datetime.now()).total_seconds()
    if seconds <= 0:
        raise ValueError("esa hora ya pasó")
    _schedule(seconds, message, kind="reminder", fire_at=when.timestamp())  # la hora exacta que se pidió, no «ahora + segundos»
    return when.timestamp()


def timer_cancel_unit(unit):
    subprocess.run(["systemctl", "--user", "stop", f"{unit}.timer"], capture_output=True, timeout=10)
    phones = [t.get("phone") for t in _load() if t["unit"] == unit]
    _update(lambda cur: [t for t in cur if t["unit"] != unit])
    for mid in phones:
        phonesched.cancel_async(mid)  # el aviso programado en el servidor ya no debe llegar


@tool("get_time", "Devuelve la fecha y hora actuales.")
def get_time():
    return config.fecha_es()


@tool("set_timer",
      "Crea un temporizador de cuenta regresiva. Al terminar suena una alerta y sale una notificación.",
      {"hours": {"type": "number"}, "minutes": {"type": "number"}, "seconds": {"type": "number"},
       "message": {"type": "string", "description": "Texto de la alerta, ej: 'la pasta está lista'"}},
      ["message"])
def set_timer(message, hours=0, minutes=0, seconds=0):
    total = (hours or 0) * 3600 + (minutes or 0) * 60 + (seconds or 0)
    if total <= 0:
        return "Error: indica una duración mayor a cero."
    _schedule(total, message)
    return f"Temporizador creado: sonará en {_fmt(total)}."


@tool("set_reminder_at",
      "Crea un recordatorio para una fecha y hora concretas (hora local). NUNCA inventes el día ni la hora: si el usuario no dijo la hora (o el día), "
      "NO llames a esta herramienta; pregúntale lo que falta y créalo cuando responda.",
      {"datetime": {"type": "string", "description": "Formato YYYY-MM-DD HH:MM"},
       "message": {"type": "string"},
       "user_gave_date_and_time": {"type": "boolean", "description": "true SOLO si el usuario dijo explícitamente el día y la hora (o se deducen de «en 2 horas», «mañana a las 9»). false si los supones."}},
      ["datetime", "message", "user_gave_date_and_time"])
def set_reminder_at(datetime, message, user_gave_date_and_time=False):  # noqa: A002
    from datetime import datetime as dt
    if not user_gave_date_and_time:
        _need_info("reminder", text=message, repeat="once")
        return "Error: faltan el día o la hora. No los inventes: pregúntale al usuario cuándo quiere el recordatorio (día y hora) y créalo con lo que responda."
    target = dt.strptime(datetime.strip(), "%Y-%m-%d %H:%M")
    delta = (target - dt.now()).total_seconds()
    if delta <= 0:
        return "Error: esa hora ya pasó."
    _schedule(delta, message, kind="reminder", fire_at=target.timestamp())
    from nova.features import when
    return f"Recordatorio creado para {when.when_text(target.timestamp())}."


@tool("list_timers", "Lista los temporizadores y recordatorios pendientes.")
def list_timers():
    items = [t for t in _load() if t["fire_at"] > time.time()]
    if not items:
        return "No hay temporizadores ni recordatorios pendientes."
    from nova.features import when

    def line(t):
        if t.get("kind") == "reminder":  # un recordatorio se dice con su fecha y hora, no con una cuenta atrás
            return f"- Recordatorio: {t['message']} ({when.when_text(t['fire_at'])})"
        return f"- Temporizador: {t['message']} (en {_fmt(t['fire_at'] - time.time())}, a las {datetime.fromtimestamp(t['fire_at']):%H:%M})"
    return "\n".join(line(t) for t in sorted(items, key=lambda t: t["fire_at"]))


@tool("cancel_timer", "Cancela un temporizador o recordatorio buscándolo por parte de su mensaje.",
      {"text": {"type": "string"}}, ["text"])
def cancel_timer(text):
    cancelled, phones = [], []

    def drop(items):
        keep = []
        for t in items:
            if text.lower() in t["message"].lower() and t["fire_at"] > time.time():
                subprocess.run(["systemctl", "--user", "stop", f"{t['unit']}.timer"], capture_output=True, timeout=10)
                cancelled.append(t["message"])
                phones.append(t.get("phone"))
            else:
                keep.append(t)
        return keep
    _update(drop)
    for mid in phones:
        phonesched.cancel_async(mid)
    return f"Cancelado: {', '.join(cancelled)}" if cancelled else "No encontré ninguno con ese texto."


# ───────────────────────── búsqueda web ─────────────────────────
@tool("remember",
      "Guarda en la memoria permanente un dato duradero del usuario (gustos, familia, mascotas, rutinas, preferencias, "
      "ubicación, proyectos). Redáctalo en tercera persona, ej: 'Le gusta el café sin azúcar'.",
      {"fact": {"type": "string"}}, ["fact"])
def remember(fact):
    from nova.ai.memory import MEMORY
    return MEMORY.add(fact)


@tool("forget", "Borra de la memoria los datos que contengan ese texto.", {"text": {"type": "string"}}, ["text"])
def forget(text):
    from nova.ai.memory import MEMORY
    return MEMORY.forget(text)


@tool("list_memories", "Busca en lo que recuerdas del usuario (con 'query') o, sin ella, lista lo más reciente y cuántos datos hay.",
      {"query": {"type": "string", "description": "Tema a buscar: 'mi perro', 'trabajo', 'cumpleaños'…"}})
def list_memories(query=None):
    from nova.ai.memory import MEMORY
    return MEMORY.listing(query)


@tool("research_sources",
      "Detalle de la ÚLTIMA búsqueda web, sin volver a buscar: qué dijo cada fuente (sitio, fecha y texto). Úsala cuando pregunten «¿qué dicen las otras fuentes?», "
      "«¿en qué no coinciden?», «¿quién dice eso?», «dame más detalle», para explicar acuerdos y desacuerdos.",
      {}, [])
def research_sources():
    from nova.ai.research import last_digest
    return last_digest()


@tool("web_research",
      "Busca en internet y devuelve texto de varias fuentes independientes para comparar y hallar consenso. "
      "Úsala para noticias, datos actuales o cualquier cosa que convenga verificar.",
      {"query": {"type": "string",
                 "description": "Consulta concisa. Si piden lo último/actual/reciente, incluye el año o mes actual."},
       "num_sources": {"type": "integer", "description": "Entre 3 y 8, por defecto 5"},
       "recency": {"type": "string", "enum": ["day", "week", "month", "year"],
                   "description": "Limita a resultados recientes. Úsalo para noticias, resultados deportivos y datos de actualidad."}},
      ["query"])
def web_research(query, num_sources=5, recency=None):
    from nova.ai.research import consensus_search
    return consensus_search(query, num_sources, recency)


# ───────────────────────── vigilancias («avísame cuando…») ─────────────────────────
@tool("watch_create",
      "Vigila algo en segundo plano y avisa UNA vez cuando se cumpla («avísame cuando salga…»). Busca en la web cada cierto tiempo.",
      {"topic": {"type": "string", "description": "Nombre corto, ej: 'Capítulo nuevo de Silver Palace'"},
       "query": {"type": "string", "description": "Búsqueda web concreta para encontrar la noticia"},
       "condition": {"type": "string", "description": "Qué debe ser cierto para avisar, verificable en las fuentes"},
       "every_minutes": {"type": "integer", "description": "15 a 1440, por defecto 60"},
       "days": {"type": "integer", "description": "Días que vigila antes de rendirse, 1 a 60, por defecto 14"},
       "recency": {"type": "string", "enum": ["day", "week", "month", "year"]}},
      ["topic", "query", "condition"])
def watch_create(topic, query, condition, every_minutes=None, days=None, recency=None):
    from nova.features import watches
    if not config.WATCH:
        return "Error: las vigilancias están desactivadas (WATCH=0 en .env)."
    w, new = watches.create(topic, query, condition, every_minutes, days, recency)
    if not new:
        return f"Ya estaba vigilando «{w['topic']}»."
    left = int((w["expires"] - time.time()) / 86400 + 0.5)
    return (f"Listo, vigilo «{w['topic']}» cada {watches._fmt(w['every'] * 60)} y te aviso una vez cuando ocurra "
            f"(hasta {left} días).")


@tool("sys_watch",
      "Vigila el PROPIO equipo (sin buscar en la web ni usar el modelo) y avisa UNA vez: cuando termine la descarga en curso o un programa, "
      "baje o suba la batería, el disco/RAM/temperatura pasen de un valor, o vuelva/se caiga el internet.",
      {"kind": {"type": "string", "enum": ["download_done", "process_exit", "battery_below", "battery_above", "battery_full", "disk_above",
                                           "mem_above", "temp_above", "net_up", "net_down"]},
       "value": {"type": "number", "description": "Porcentaje (batería, disco, RAM) o grados (temperatura)"},
       "target": {"type": "string", "description": "process_exit: nombre del programa (ffmpeg, make…); disk_above: ruta (por defecto /)"},
       "days": {"type": "integer", "description": "Días que vigila, 1 a 30, por defecto 3"}},
      ["kind"])
def sys_watch(kind, value=None, target=None, days=None):
    from nova.system import sysmon
    if not config.SYSMON:
        return "Error: las vigilancias del equipo están desactivadas (SYSMON=0 en .env)."
    try:
        w, new = sysmon.create(kind, value, target, days)
    except sysmon.SysmonError as e:
        return str(e)
    return sysmon.created_text(w) if new else f"Ya estaba vigilando eso: {w['label']}."


@tool("watch_list", "Lista lo que estás vigilando y las vigilancias ya cumplidas.")
def watch_list():
    from nova.system import sysmon
    from nova.features import watches
    out = watches.listing()
    if sysmon.active() or sysmon.recent_fired():
        out = (out + "\n" if out and not out.startswith("No ") else "") + "Del equipo:\n" + sysmon.listing()
    return out


@tool("watch_cancel", "Deja de vigilar algo, buscándolo por parte de su tema o condición ('todo' cancela todas).",
      {"text": {"type": "string"}}, ["text"])
def watch_cancel(text):
    from nova.system import sysmon
    from nova.features import watches
    out = watches.cancel(text) + sysmon.cancel(text)
    return f"Dejo de vigilar: {', '.join(out)}." if out else "No encontré ninguna vigilancia con ese texto."


# ───────────────────────── notas, recordatorios, clima y música ─────────────────────────
@tool("notes", "Notas y listas (compras, tareas…). Acciones: add, list, done (tachar), remove.",
      {"action": {"type": "string", "enum": ["add", "list", "done", "remove"]},
       "text": {"type": "string", "description": "El texto de la nota (o parte de él para done/remove)"},
       "lista": {"type": "string", "description": "Nombre de la lista, ej: compras; por defecto notas"}},
      ["action"])
def notes_tool(action, text="", lista=None):
    from nova.features import notes
    if action == "list":
        return notes.render(lista)
    if not text:
        return "Error: falta el texto."
    if action == "add":
        item, new = notes.add_note(text, lista)
        return f"Anotado: {item['text']} (en {item.get('label') or item['list']})." if new else "Ya estaba anotado."
    done = notes.mark_done(text, lista) if action == "done" else notes.remove_note(text, lista)
    return (f"{'Tachado' if action == 'done' else 'Borrado'}: {', '.join(done)}." if done else "No encontré esa nota.")


@tool("reminder", "Recordatorios a una hora, únicos o recurrentes (todos los lunes a las 9). Acciones: add, list, cancel, "
                  "snooze (posponer N minutos: el que nombres o, sin texto, el último que sonó), move (cambiarle la hora y/o el día).",
      {"action": {"type": "string", "enum": ["add", "list", "cancel", "snooze", "move"]},
       "text": {"type": "string", "description": "Qué recordar (o parte del texto para cancel, snooze o move)"},
       "minutes": {"type": "number", "description": "Solo snooze: cuántos minutos posponer"},
       "time": {"type": "string", "description": "Hora en 24 h, ej: 09:00"},
       "repeat": {"type": "string", "enum": ["once", "daily", "weekdays", "weekly", "monthly"]},
       "days": {"type": "array", "items": {"type": "string"}, "description": "Solo weekly: lunes, martes…"},
       "date": {"type": "string", "description": "AAAA-MM-DD (único o día del mes)"}},
      ["action"])
def reminder_tool(action, text="", time=None, repeat="once", days=None, date=None, minutes=None):  # noqa: A002
    from nova.features import notes, reminders, when
    if action == "list":
        return notes.reminders_text()
    if action == "snooze":
        if not minutes or minutes <= 0:
            return "Error: faltan los minutos. Pregúntale al usuario cuánto quiere posponerlo."
        try:
            what, ts = reminders.snooze(float(minutes), text or "")
        except ValueError as e:
            return f"Error: {e}."
        return f"Pospuesto: «{what}» sonará {when.when_text(ts)}."
    if action == "move":
        if not text:
            return "Error: falta cuál recordatorio mover. Pregúntaselo al usuario."
        if not time and not date:
            return "Error: falta la nueva hora o el nuevo día. No los inventes: pregúntale al usuario."
        try:
            what, ts = reminders.move(text, time, date)
        except ValueError as e:
            return f"Error: {e}."
        return f"Cambiado: «{what}» ahora suena {when.when_text(ts)}."
    if not text:
        return "Error: falta el texto. Pregúntale al usuario qué quiere recordar."
    if action == "cancel":
        out = notes.cancel_reminder(text)
        return f"Cancelado: {', '.join(out)}." if out else "No encontré ese recordatorio."
    if not time:
        _need_info("reminder", text=text, date=date or "", repeat=repeat, days=list(days or []))
        return "Error: falta la hora. No la inventes: pregúntale al usuario a qué hora (y qué día, si no lo dijo) y créalo con lo que responda."
    if repeat == "weekly" and not days:
        return "Error: faltan los días de la semana. Pregúntale al usuario qué días quiere el recordatorio."
    rem, new = notes.add_reminder(text, time or "", repeat, days, date)
    return f"Listo: {notes.describe(rem)}, «{rem['text']}»." if new else "Ya tenía ese recordatorio."


@tool("weather", "Clima de hoy o de mañana. Si dan una ciudad, la guarda como su ciudad.",
      {"day": {"type": "string", "enum": ["today", "tomorrow"]}, "city": {"type": "string", "description": "Solo si quiere cambiar su ciudad"}})
def weather(day="today", city=None):
    from nova.features import briefing
    if city:
        briefing.set_city(city)
    return briefing.weather_text(day)


@tool("music", "Pone música (en el reproductor del usuario si lo configuró; si no, YouTube vía yt-dlp+mpv) o controla lo que suene, sea de quien sea. "
               "Acciones: play (con query; sin canción concreta, «pon música», query vacío), pause, resume, stop, next, previous, now.",
      {"action": {"type": "string", "enum": ["play", "pause", "resume", "stop", "next", "previous", "now"]},
       "query": {"type": "string", "description": "Canción, artista o álbum, solo con play"}},
      ["action"])
def music_tool(action, query=""):
    from nova.system import music, playback
    if action == "play":
        try:
            return playback.play(query)
        except music.MusicError as e:
            return f"No pude poner eso: {e}."
    return playback.control(action)


# ───────────────────────── crear y borrar rutinas ─────────────────────────
@tool("routine_create",
      "Crea o reemplaza una rutina («modo»): una lista de pasos que se ejecuta sin gastar tokens. SIEMPRE pide confirmación al usuario. "
      "Pasos (un objeto de una sola clave): abrir(app), brillo(0-100), volumen(0-100), silenciar(bool), media(play|pause|next|previous), "
      "workspace(n), temporizador('25m texto'), esperar(seg), decir(texto), resumen(true), musica(texto), bloquear(true).",
      {"name": {"type": "string", "description": "Nombre corto, ej: Trabajo"},
       "steps": {"type": "array", "items": {"type": "object"}, "description": "Ej: [{\"abrir\":\"editor\"},{\"brillo\":40}]"},
       "phrases": {"type": "array", "items": {"type": "string"}, "description": "Frases para activarla (2+ palabras); por defecto «modo <nombre>»"}},
      ["name", "steps"])
def routine_create(name, steps, phrases=None):
    from nova.features import routines
    p = routines.plan(name, steps, phrases)
    pasos = ", ".join(p["labels"][:6]) + ("…" if len(p["labels"]) > 6 else "")
    q = f"¿Guardo la rutina «{p['name']}»{' (reemplaza la que ya existe)' if p['replaces'] else ''}? {pasos}. Se activa diciendo «{p['phrases'][0]}»."
    if not confirm_hook(q):
        return "El usuario no confirmó; no se guardó la rutina."
    routines.create(p)
    return f"Listo, guardé la rutina «{p['name']}». Dila con «{p['phrases'][0]}» o toca su botón en Control."


@tool("routine_delete", "Borra una rutina por su nombre. SIEMPRE pide confirmación.", {"name": {"type": "string"}}, ["name"])
def routine_delete(name):
    from nova.features import routines
    r = routines.find(name)
    if r is None:
        return "No encontré esa rutina."
    if not confirm_hook(f"¿Borro la rutina «{r.name}»?"):
        return "El usuario no confirmó; no se borró."
    return f"Borrada la rutina «{routines.delete(name)}»."


# ───────────────────────── celular ─────────────────────────
@tool("phone_send", "Manda un mensaje corto al celular del usuario (app ntfy). Solo si lo pide («mándame … al celular»).",
      {"text": {"type": "string"}}, ["text"])
def phone_send(text):
    from nova.notify import phone
    if not phone.configured():
        return "Error: los avisos al celular no están configurados (⚙ Ajustes → Celular)."
    phone.send("Nova", text, tags=["speech_balloon"])
    return "Enviado al celular."


# ───────────────────────── portapapeles ─────────────────────────
@tool("read_clipboard", "Lee el texto que el usuario copió (su portapapeles) para resumirlo, traducirlo o explicarlo. No puede escribir en él.")
def read_clipboard():
    from nova.system import clip
    return clip.tool_text()


@tool("clipboard_history", "Busca en lo que el usuario copió hace un rato (historial del portapapeles, solo en memoria): «qué copié sobre el pedido», «el enlace que copié antes». "
                           "Solo lee; no puede escribir en el portapapeles.",
      {"query": {"type": "string", "description": "Palabra o tema a buscar; vacío = los últimos textos copiados"}})
def clipboard_history(query=""):
    from nova.system import cliphist
    return cliphist.tool_text(query or "")


@tool("read_selection", "Lee el texto que el usuario tiene seleccionado (resaltado) en cualquier app, sin que lo haya copiado, para explicarlo, resumirlo o traducirlo. "
                        "Úsala con «lo que seleccioné/marqué/resalté». No puede escribir.")
def read_selection():
    from nova.system import clip
    return clip.selection_tool_text()


# ───────────────────────── pantalla ─────────────────────────
@tool("look_at_screen",
      "Mira la pantalla (captura) y responde sobre lo que se ve, o lee su texto con OCR. Úsala para «qué hay en pantalla», "
      "«qué dice este error», «traduce esto». Se usa tras ordenar el usuario mirar; si pide leer/resumir/traducir texto largo usa mode=text.",
      {"question": {"type": "string", "description": "Lo que el usuario quiere saber de la pantalla"},
       "area": {"type": "string", "enum": ["screen", "window", "region", "last"], "description": "screen=monitor activo, window=ventana activa, region=elige con el ratón, last=la captura anterior (preguntas de seguimiento: «¿y qué dice abajo?»)"},
       "mode": {"type": "string", "enum": ["visual", "text"], "description": "visual=modelo con visión; text=solo OCR local, devuelve el texto"}},
      ["question"])
def look_at_screen(question, area="screen", mode="visual"):
    from nova.system import vision
    return vision.look(question, area, mode)


# ───────────────────────── Hyprland ─────────────────────────
def hypr(*args):
    from nova.system import hyprwin # habla Lua en Hyprland 0.55+ y la sintaxis clásica en versiones anteriores
    return hyprwin.dispatch(*args)


@tool("open_app",
      "Abre una aplicación instalada por su nombre (spotify, steam, osu, discord, terminal, archivos...). "
      "Para el navegador por defecto usa 'navegador'.",
      {"name": {"type": "string"}}, ["name"])
def open_app(name):
    from nova.system import apps
    from nova.system import players
    key = name.strip().lower()
    if apps.norm(key) in players.GENERIC or (players.chosen() and apps.norm(key) == apps.norm(players.chosen()["label"])):
        cmd = players.launch_command()
        if not cmd:
            return "No encontré ningún reproductor de música instalado. Elige o escribe el tuyo en ⚙ Ajustes → Reproductor de música."
        hypr("exec", cmd)
        return f"Abriendo {players.tile_label()}."
    if key in apps.BROWSER_WORDS:
        app = apps.default_browser()
        if not app:
            return "No pude saber cuál es tu navegador predeterminado."
    elif key in config.APPS and config.first_available(config.APPS[key]):
        hypr("exec", config.first_available(config.APPS[key]))
        return f"Abriendo {name}."
    else:
        app = apps.find(name)
    if not app:
        near = apps.suggest(name)
        return f"No encontré ninguna aplicación instalada llamada {name}." + \
               (f" ¿Quizás {', '.join(near)}?" if near else "")
    apps.launch(app)
    return f"Abriendo {re.sub(r'\s*[(\[].*?[)\]]', '', app['name']).strip() or app['name']}."


@tool("hypr_workspace", "Cambia al workspace indicado o mueve la ventana activa a otro workspace.",
      {"number": {"type": "integer"}, "move_active_window": {"type": "boolean"}}, ["number"])
def hypr_workspace(number, move_active_window=False):
    hypr("movetoworkspace" if move_active_window else "workspace", int(number))
    return "Hecho."


@tool("window_action", "Acción sobre la ventana activa.",
      {"action": {"type": "string",
                  "enum": ["fullscreen", "float", "close", "focus_left", "focus_right", "focus_up", "focus_down"]}},
      ["action"])
def window_action(action):
    if action == "close":
        if not confirm_hook("¿Cierro la ventana activa?"):
            return "El usuario no confirmó; no se cerró."
        hypr("killactive")
    elif action == "fullscreen":
        hypr("fullscreen", 0)
    elif action == "float":
        hypr("togglefloating")
    else:
        hypr("movefocus", {"focus_left": "l", "focus_right": "r", "focus_up": "u", "focus_down": "d"}[action])
    return "Hecho."


@tool("window_place",
      "Coloca la ventana activa: mitad izquierda/derecha/arriba/abajo, una esquina, el centro, maximizada, o la devuelve al mosaico. Quita la pantalla completa si hace falta.",
      {"position": {"type": "string", "enum": ["left", "right", "top", "bottom", "top_left", "top_right", "bottom_left", "bottom_right", "center",
                                               "maximize", "tile"]}},
      ["position"])
def window_place(position):
    from nova.system import winctl
    try:
        return winctl.place(position)
    except winctl.WinError as e:
        return str(e)


@tool("window_misc",
      "Otras acciones sobre la ventana activa: fijarla en todos los espacios, moverla en el mosaico, enviarla a otro monitor o al scratchpad, "
      "mostrar/ocultar el scratchpad, pasar a la ventana siguiente/anterior.",
      {"action": {"type": "string", "enum": ["pin", "unpin", "float", "move_left", "move_right", "move_up", "move_down", "next_monitor", "prev_monitor",
                                             "scratchpad_send", "scratchpad_toggle", "next_window", "prev_window"]}},
      ["action"])
def window_misc(action):
    from nova.system import winctl
    try:
        return winctl.misc(action)
    except winctl.WinError as e:
        return str(e)


@tool("find_files",
      "Busca archivos del usuario por nombre, tipo (pdf, foto, video…) y fecha (hoy, ayer, esta semana). Con open=true abre el mejor resultado.",
      {"request": {"type": "string", "description": "Lo que pide el usuario, con sus palabras: 'el pdf que descargué ayer', 'contrato de arriendo'"},
       "open": {"type": "boolean", "description": "Abrirlo si hay un resultado claro"}}, ["request"])
def find_files(request, open=False):
    from nova.system import files
    try:
        spoken, chat = files.run(request, bool(open))
    except files.FilesError as e:
        return str(e)
    return f"{spoken}\n{chat}".strip()


@tool("open_file", "Abre uno de los archivos que acabas de mostrar (por su número en la lista).",
      {"number": {"type": "integer"}}, ["number"])
def open_file(number):
    from nova.system import files
    try:
        return f"Abriendo {files.open_nth(str(int(number)))}."
    except (files.FilesError, ValueError) as e:
        return str(e)


@tool("convert_file",
      "Convierte un archivo del usuario a otro formato (pdf, docx, odt, txt, pptx, xlsx, png, jpg…), todo en su equipo. Lo busca por nombre, tipo y fecha, o por su número en la última lista.",
      {"request": {"type": "string", "description": "El archivo, con las palabras del usuario: 'el informe en word que descargué ayer'"},
       "to": {"type": "string", "description": "Formato de destino: pdf, docx, odt, txt, pptx, xlsx, png, jpg, webp…"},
       "number": {"type": "integer", "description": "Número del archivo en la última lista mostrada (si el usuario dice 'el segundo')"}}, ["to"])
def convert_file(to, request="", number=None):
    from nova.system import convert, files
    try:
        if number:
            if not files.LAST or not 1 <= int(number) <= len(files.LAST):
                return "No encontré ese número en la lista. Dime qué archivo quieres convertir."
            path = files.LAST[int(number) - 1]
        else:
            req = files.parse_request(request or "")
            found = files.search(req, limit=4)
            files.set_last(found)
            if not found:
                return "No encontré ningún archivo así."
            if not files.confident(found, req):
                top = ", ".join(f"{i}: {files.spoken_name(f)}" for i, f in enumerate(found[:3], 1))
                return f"No pude elegir uno solo: encontré {len(found)}. {top}. Dime cuál convierto."
            path = found[0].path
        out = convert.convert(path, to)
    except convert.NeedsPassword:
        return ("No pude convertirlo: tiene contraseña. Ábrelo en Control → Convertir y escríbela ahí; no me la digas por voz ni por chat, "
                "así se queda solo en tu equipo.")
    except convert.ConvertError as e:
        return f"No pude convertirlo: {e}"
    except Exception as e:
        return f"No pude convertirlo: {type(e).__name__}"
    home = str(Path.home())
    shown = "~" + str(out)[len(home):] if str(out).startswith(home + os.sep) else str(out)
    return f"Listo, lo guardé en {shown}. Todo se hizo en tu equipo."


@tool("focus_mode",
      "Modo concentración (pomodoro): silencia las notificaciones y cuenta el tiempo, con descansos y música de fondo opcional. Acciones: start, stop, status, skip.",
      {"action": {"type": "string", "enum": ["start", "stop", "status", "skip"]},
       "minutes": {"type": "integer", "description": "Minutos de concentración (por defecto 25)"},
       "break_minutes": {"type": "integer", "description": "Minutos de descanso (por defecto 5)"},
       "cycles": {"type": "integer", "description": "Rondas (por defecto 1; un pomodoro clásico son 4)"},
       "music": {"type": "boolean", "description": "Música de fondo durante la concentración"}}, ["action"])
def focus_mode(action, minutes=25, break_minutes=5, cycles=1, music=False):
    from nova.features import focus
    f = focus.get()
    try:
        if action == "start":
            return f.start(minutes, break_minutes, cycles, music)
    except focus.FocusError as e:
        return str(e)
    return {"stop": f.stop, "status": f.status, "skip": f.skip}.get(action, f.status)()


@tool("agenda_query", "Consulta el calendario (.ics) del usuario: lo de hoy, mañana, pasado mañana, la semana o el próximo evento.",
      {"when": {"type": "string", "enum": ["today", "tomorrow", "after", "week", "next"]}}, ["when"])
def agenda_query(when="today"):
    from nova.features import agenda
    return agenda.answer(when)


@tool("trigger_manage",
      "Disparadores: ejecutar una rutina que el usuario YA tiene cuando pasa algo (se conecta a un Wi‑Fi, conecta un monitor/cargador/Bluetooth, baja la batería, "
      "se cae/vuelve el internet) o a una hora con días. Acciones: create, list, delete (ref = número o «todos»), pause, resume.",
      {"action": {"type": "string", "enum": ["create", "list", "delete", "pause", "resume"]},
       "kind": {"type": "string", "enum": ["time", "wifi_connect", "wifi_disconnect", "monitor_connect", "monitor_disconnect", "charger_plug", "charger_unplug",
                                           "bluetooth_connect", "bluetooth_disconnect", "battery_below", "net_up", "net_down"]},
       "routine": {"type": "string", "description": "Nombre de una rutina existente"},
       "value": {"type": "string", "description": "time: hora (7:30); wifi: nombre de la red; bluetooth: parte del nombre; battery_below: porcentaje"},
       "days": {"type": "string", "description": "Solo con time: 'todos los días', 'de lunes a viernes', 'los fines de semana', 'los lunes y miércoles'"},
       "ref": {"type": "string", "description": "delete/pause/resume: número del disparador en la lista, o 'todos'"}}, ["action"])
def trigger_manage(action, kind=None, routine=None, value="", days=None, ref=None):
    from nova.features import routines
    from nova.features import triggers
    try:
        if action == "list":
            return triggers.listing()
        if action == "create":
            if not kind or not routine:
                return "Falta qué evento y qué rutina."
            parsed_days = triggers.parse_days(days) if days else []
            if days and parsed_days is None:
                return "No entendí los días."
            t, new = triggers.create(kind, routine, value, days=parsed_days)
            return ("Listo. " if new else "Ya estaba así. ") + triggers.spoken(t)
        if action == "delete":
            gone = triggers.delete(ref or "")
            return ("Borrado: " + "; ".join(gone)) if gone else "No encontré ese disparador."
        if action in ("pause", "resume"):
            d = triggers.set_enabled(ref or "", action == "resume")
            return (("Activado: " if action == "resume" else "En pausa: ") + d) if d else "No encontré ese disparador."
    except triggers.TriggerError as e:
        return str(e) + (f" Tus rutinas: {', '.join(r.name for r in routines.load()[0])}." if "ninguna rutina" in str(e) else "")
    return "Acción no válida."


@tool("list_windows", "Lista las ventanas abiertas (clase, título y workspace).")
def list_windows():
    clients = json.loads(sh(["hyprctl", "clients", "-j"]))
    rows = [f"- {c['class']}: {c['title'][:60]} (workspace {c['workspace']['id']})" for c in clients if c.get("mapped")]
    return "\n".join(rows) or "No hay ventanas abiertas."


@tool("focus_window", "Da foco a una ventana por su clase (ej: firefox, kitty).",
      {"window_class": {"type": "string"}}, ["window_class"])
def focus_window(window_class):
    hypr("focuswindow", f"class:{window_class}")
    return "Hecho."


# ───────────────────────── audio, brillo, multimedia ─────────────────────────
SINK = "@DEFAULT_AUDIO_SINK@"


@tool("volume", "Controla el volumen del sistema.",
      {"action": {"type": "string", "enum": ["set", "up", "down", "mute", "unmute", "toggle_mute", "get"]},
       "percent": {"type": "number", "description": "Nivel (set) o paso (up/down, por defecto 5)"}},
      ["action"])
def volume(action, percent=None):
    if action == "set":
        if percent is None:
            return "Error: falta el porcentaje."
        sh(["wpctl", "set-volume", "-l", "1.0", SINK, f"{max(0, min(100, int(percent))) / 100:.2f}"])
    elif action in ("up", "down"):
        sh(["wpctl", "set-volume", "-l", "1.0", SINK, f"{int(percent or 5)}%{'+' if action == 'up' else '-'}"])
    elif action == "mute":
        sh(["wpctl", "set-mute", SINK, "1"])
    elif action == "unmute":
        sh(["wpctl", "set-mute", SINK, "0"])
    elif action == "toggle_mute":
        sh(["wpctl", "set-mute", SINK, "toggle"])
    out = sh(["wpctl", "get-volume", SINK])  # "Volume: 0.40" o "Volume: 0.40 [MUTED]"
    level = int(round(float(out.split()[1]) * 100))
    return f"Volumen al {level} por ciento" + (", silenciado." if "MUTED" in out else ".")


def _bl_backend():
    """'backlight' (portátil), 'ddc' (monitor externo con ddcutil) o None. Nunca toca LEDs de teclado/red."""
    if shutil.which("brightnessctl"):
        try:
            out = sh(["brightnessctl", "-c", "backlight", "-m"])
            if out.count(",") >= 3:
                return "backlight"
        except Exception:
            pass
    return "ddc" if shutil.which("ddcutil") else None


def _ddc(*args):
    disp = ["--display", config.DDC_DISPLAY] if config.DDC_DISPLAY else []
    return sh(["ddcutil", *disp, *args], timeout=15)


@tool("brightness", "Controla el brillo de la pantalla.",
      {"action": {"type": "string", "enum": ["set", "up", "down", "get"]},
       "percent": {"type": "number"}}, ["action"])
def brightness(action, percent=None):
    backend = _bl_backend()
    if backend is None:
        return "No hay control de brillo: no tienes pantalla con backlight y falta instalar ddcutil."
    if backend == "backlight":
        dev = ["-d", config.BRIGHTNESS_DEVICE] if config.BRIGHTNESS_DEVICE else ["-c", "backlight"]
        target = None
        if action == "set" and percent is not None:
            target = int(percent)
            sh(["brightnessctl", *dev, "set", f"{target}%"])
        elif action == "up":
            sh(["brightnessctl", *dev, "set", f"+{int(percent or 10)}%"])
        elif action == "down":
            sh(["brightnessctl", *dev, "set", f"{int(percent or 10)}%-"])
        time.sleep(0.15)
        now = int(sh(["brightnessctl", *dev, "-m"]).split(",")[3].rstrip("%"))
        if target is not None and abs(now - target) > 3:
            return f"Pedí {target} por ciento pero el sistema reporta {now}."
        return f"Brillo al {now} por ciento."
    # monitor externo por DDC/CI (cada llamada tarda ~0.5-2 s según el monitor)
    if action == "set" and percent is not None:
        value = max(0, min(100, int(percent)))
    else:
        parts = _ddc("getvcp", "10", "--brief").split()  # "VCP 10 C 45 100" = actual 45 de 100
        cur, mx = int(parts[3]), int(parts[4])
        if action == "get":
            return f"Brillo al {round(cur * 100 / mx)} por ciento."
        step = int(percent or 10)
        value = max(0, min(100, round(cur * 100 / mx) + (step if action == "up" else -step)))
    _ddc("setvcp", "10", str(value), "--noverify")
    return f"Brillo al {value} por ciento."


@tool("media", "Controla la reproducción multimedia (Spotify, navegador, etc.).",
      {"action": {"type": "string", "enum": ["play", "pause", "play-pause", "next", "previous", "status"]}},
      ["action"])
def media(action):
    from nova.system import music, playback
    if playback.route() in ("nova", "both") and music.is_running():  # suena la música interna de Nova: se controla por su propio mpv
        if action == "status":
            return music.status_line()  # con el formato de playerctl, que es el que lee la ficha del panel de Control
        return music.control({"play": "resume", "play-pause": "toggle"}.get(action, action))
    if action != "status":
        playback.drop_orphan()  # manda tu reproductor: un mpv en pausa que quedó de antes no debe quitarle la orden
    from nova.system import players
    target = players.mpris_args()  # el reproductor que elegiste, si está abierto; si no, el que suene
    if action != "status":
        sh(["playerctl", *target, action])
    st = sh(["playerctl", *target, "status"])
    try:
        meta = sh(["playerctl", *target, "metadata", "--format", "{{artist}} - {{title}}"])
    except Exception:
        meta = ""
    return f"{st}. {meta}".strip()


@tool("music_player", "Muestra o cambia el reproductor de música del usuario (el que abre «mi reproductor» y el que controlan play/pausa/siguiente). "
                      "action=list: lo detectado y lo elegido; set y clear CAMBIAN la configuración: úsalos SOLO si el usuario pide expresamente elegir o quitar su reproductor "
                      "(«mi reproductor es…», «vuelve al automático»); NUNCA para pausar, seguir, cambiar de canción ni abrir música (eso es music/media). "
                      "set: elegir uno por su nombre (Spotify, Rhythmbox, VLC…); clear: volver al modo automático.",
      {"action": {"type": "string", "enum": ["list", "set", "clear"]}, "name": {"type": "string", "description": "nombre del reproductor (solo con set)"}},
      ["action"])
def music_player(action, name=""):
    from nova.system import players
    if action == "list":
        return players.describe()
    if action == "clear":
        players.clear()
        return f"Hecho: vuelvo al modo automático (uso {players.tile_label()})."
    ok, msg, _ = players.choose_by_name(name)
    return msg if ok else f"No encontré ese reproductor. {msg}"


@tool("screenshot", "Toma una captura de pantalla (completa o de una región) y la guarda en ~/Pictures/Screenshots.",
      {"region": {"type": "boolean", "description": "true para elegir una región con el ratón"}})
def screenshot(region=False):
    d = Path.home() / "Pictures" / "Screenshots"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"captura-{datetime.now():%Y%m%d-%H%M%S}.png"
    if region:
        sh(["grim", "-g", sh(["slurp"], timeout=30), str(f)])
    else:
        sh(["grim", str(f)])
    if shutil.which("wl-copy"):
        with open(f, "rb") as fh:
            subprocess.run(["wl-copy", "--type", "image/png"], stdin=fh, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, start_new_session=True)
    return f"Captura guardada en {f} y copiada al portapapeles."


# ───────────────────────── sistema ─────────────────────────
@tool("system_power", "Bloquear, suspender, reiniciar, apagar o cerrar sesión. Todo excepto bloquear pide confirmación.",
      {"action": {"type": "string", "enum": ["lock", "suspend", "reboot", "shutdown", "logout"]}}, ["action"])
def system_power(action):
    if action == "lock":
        try:
            sh(["caelestia", "shell", "lock", "lock"])
        except Exception:
            sh(["loginctl", "lock-session"])
        return "Pantalla bloqueada."
    names = {"suspend": "suspender", "reboot": "reiniciar", "shutdown": "apagar", "logout": "cerrar la sesión"}
    if not confirm_hook(f"¿Seguro que quieres {names[action]} el equipo?"):
        return "El usuario no confirmó; no se hizo nada."
    cmds = {"suspend": ["systemctl", "suspend"], "reboot": ["systemctl", "reboot"],
            "shutdown": ["systemctl", "poweroff"], "logout": ["hyprctl", "dispatch", "exit"]}
    subprocess.Popen(cmds[action])
    return "Ejecutando."


@tool("caelestia_cmd",
      "Ejecuta el CLI de Caelestia (solo subcomandos: scheme, wallpaper, toggle). Ej: 'scheme set -n catppuccin', "
      "'wallpaper -r', 'toggle specialws'.",
      {"args": {"type": "string"}}, ["args"])
def caelestia_cmd(args):
    parts = shlex.split(args)
    if not parts or parts[0] not in ("scheme", "wallpaper", "toggle"):
        return "Solo se permiten los subcomandos: scheme, wallpaper, toggle."
    return sh(["caelestia", *parts], timeout=20) or "Hecho."


@tool("system_status", "Estado del equipo: batería, RAM, carga de CPU y disco.")
def system_status():
    out = []
    for bat in glob.glob("/sys/class/power_supply/BAT*"):
        cap = Path(bat, "capacity").read_text().strip()
        st = Path(bat, "status").read_text().strip()
        out.append(f"Batería {cap}% ({st})")
    mem = {l.split(":")[0]: int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines()[:5]}
    out.append(f"RAM: {(mem['MemTotal'] - mem['MemAvailable']) / 1048576:.1f} de {mem['MemTotal'] / 1048576:.1f} GB en uso")
    out.append("Carga CPU (1/5/15 min): " + " ".join(f"{x:.2f}" for x in os.getloadavg()))
    du = shutil.disk_usage("/")
    out.append(f"Disco /: {du.used / 1e9:.0f} de {du.total / 1e9:.0f} GB usados")
    return "\n".join(out)


# ───────── esquemas livianos: menos tokens por llamada (importa con los límites por minuto del plan gratuito) ─────────
_SHORT = {
    "get_time": "Fecha y hora actuales.",
    "set_timer": "Temporizador de cuenta regresiva con aviso (hours/minutes/seconds + message).",
    "set_reminder_at": "Recordatorio a fecha y hora local (datetime: YYYY-MM-DD HH:MM).",
    "list_timers": "Lista temporizadores y recordatorios pendientes.",
    "cancel_timer": "Cancela un temporizador por parte de su mensaje.",
    "web_research": "Busca en internet y devuelve varias fuentes para contrastar. recency limita a lo reciente; num_sources 3-8.",
    "remember": "Guarda un dato duradero del usuario, en tercera persona.",
    "forget": "Borra de la memoria los datos que contengan ese texto.",
    "list_memories": "Lista lo que recuerdas del usuario.",
    "open_app": "Abre una app instalada por nombre ('navegador' = el predeterminado).",
    "hypr_workspace": "Cambia de workspace, o mueve la ventana activa a otro (move_active_window).",
    "window_action": "Acción sobre la ventana activa.",
    "trigger_manage": "Disparadores: lanzar una rutina existente cuando pasa algo o a una hora (action: create|list|delete|pause|resume).",
    "agenda_query": "Calendario del usuario (when: today|tomorrow|after|week|next).",
    "focus_mode": "Modo concentración/pomodoro (action: start|stop|status|skip; minutes, break_minutes, cycles, music).",
    "find_files": "Busca/abre archivos del usuario por nombre, tipo y fecha (request en sus palabras; open=true abre el mejor).",
    "open_file": "Abre uno de los archivos mostrados por su número.",
    "convert_file": "Convierte un archivo a otro formato en local (to: pdf|docx|odt|txt|pptx|xlsx|png|jpg…; request en sus palabras, o number de la lista).",
    "window_place": "Coloca la ventana activa (position: left|right|top|bottom|top_left|top_right|bottom_left|bottom_right|center|maximize|tile).",
    "window_misc": "Fija/mueve la ventana activa, la envía a otro monitor o al scratchpad, o cambia de ventana.",
    "list_windows": "Lista las ventanas abiertas.",
    "focus_window": "Da foco a una ventana por su clase.",
    "volume": "Controla el volumen (percent = nivel en set, paso en up/down).",
    "brightness": "Controla el brillo de la pantalla.",
    "media": "Controla la reproducción multimedia.",
    "screenshot": "Captura de pantalla (region=true para elegir una región).",
    "system_power": "Bloquear, suspender, reiniciar, apagar o cerrar sesión (pide confirmación salvo bloquear).",
    "caelestia_cmd": "CLI de Caelestia (solo: scheme, wallpaper, toggle).",
    "system_status": "Batería, RAM, carga de CPU y disco.",
    "watch_create": "Vigila algo en segundo plano y avisa una vez cuando ocurra (topic, query de búsqueda, condition, every_minutes, days).",
    "routine_create": "Crea/reemplaza una rutina (name, steps=[{abrir:app}|{brillo:n}|…], phrases). Pide confirmación.",
    "routine_delete": "Borra una rutina por nombre. Pide confirmación.",
    "phone_send": "Manda un mensaje corto al celular del usuario (solo si lo pide).",
    "music_player": "Muestra (list) o CAMBIA el reproductor elegido (set/clear): set y clear SOLO si el usuario pide expresamente elegir o quitar su reproductor; NUNCA para pausar, seguir, cambiar de canción ni poner música (eso es music/media).",
    "read_clipboard": "Lee lo que el usuario copió (para resumir, traducir o explicar). No escribe.",
    "read_selection": "Lee el texto que el usuario tiene seleccionado (sin copiarlo) para explicarlo, resumirlo o traducirlo. No escribe.",
    "clipboard_history": "Busca en los textos que copió hace un rato (query vacío = los últimos). Solo lee.",
    "notes": "Notas y listas: action add|list|done|remove, text, lista (compras, tareas…).",
    "reminder": "Recordatorios únicos o recurrentes: action add|list|cancel, text, time 24h, repeat once|daily|weekdays|weekly|monthly, days, date.",
    "weather": "Clima de hoy o mañana (day); city para cambiar su ciudad.",
    "music": "Música gratis: action play(query)|pause|resume|stop|next|previous|now.",
    "look_at_screen": "Mira la pantalla y responde (mode=text: solo OCR local; area: screen|window|region; last=reusar la captura anterior).",
    "sys_watch": "Vigila el propio equipo y avisa una vez (kind: download_done|process_exit|battery_below|battery_above|battery_full|disk_above|mem_above|temp_above|net_up|net_down; value %/°C; target programa o ruta).",
    "watch_list": "Lista lo que vigilas.",
    "watch_cancel": "Deja de vigilar algo por parte de su tema ('todo' = todas).",
}


def _slim():
    for t in TOOLS:
        f = t["function"]
        f["description"] = _SHORT.get(f["name"], f["description"])
        for prm in f["parameters"].get("properties", {}).values():
            prm.pop("description", None)


_slim()

# ── Herramientas opcionales: solo se envían al modelo cuando la frase (o la charla reciente) las menciona.
# Cada herramienta pesa ~90 tokens en CADA petición, y en el plan gratuito los tokens por minuto son el límite.
OPTIONAL = {"look_at_screen": "screen", "trigger_manage": "triggers", "agenda_query": "agenda", "focus_mode": "focus", "find_files": "files", "open_file": "files", "convert_file": "convert", "sys_watch": "sysw", "watch_create": "watch", "watch_list": "watch", "watch_cancel": "watch",
            "notes": "notes", "reminder": "reminder", "weather": "weather", "music": "music", "read_clipboard": "clip", "read_selection": "clip", "clipboard_history": "clip", "routine_create": "routine", "routine_delete": "routine", "phone_send": "phone", "music_player": "player", "research_sources": "sources"}
TRIGGERS = {
    "player": r"reproductor|\bplayer\b",
    "sources": r"fuente|coincid|concuerd|contradic|discrep|desacuerd|difieren|diferencia|quien dice|que dicen|otras|otros (sitios|medios|paginas)|segun|mas detalle|mas informacion|detalle",
    "screen": r"pantalla|ventana|\blee\b|\bleer\b|traduc|\bmira|error|captura|\bve\b|\bves\b|esto\b",
    "watch": r"avisa|vigila|cuando (salga|haya|termine|empiece|llegue|se|sea|este)|pendiente de|me entere",
    "triggers": r"disparador|automatiza|cada vez que|cuando me conecte|cuando conecte|cuando enchufe|todos los dias a las|de lunes a viernes a las",
    "agenda": r"agenda|calendario|evento|reunion|\bcita\b|citas|compromiso|proxima|proximo",
    "focus": r"concentra|pomodoro|enfoque|\bfoco\b|estudiar|no molestar",
    "files": r"archivo|documento|\bpdf|descarg|\bfoto|imagen|video|carpeta|contrato|donde (deje|guarde)",
    "convert": r"convierte|convertir|convertid|conversion|pasa(lo|la)? a (pdf|word|docx|odt|texto|txt|powerpoint|pptx|excel|xlsx|png|jpg|jpeg|webp)|exporta|\ba (pdf|word|docx)\b",
    "sysw": r"bateria|descarga|proceso|programa|compil|disco|\bram\b|memoria|temperatura|internet|wifi|conexion|\bred\b|cargador|cargad|termine|acabe|avisa|vigila",
    "notes": r"\bnota|anota|apunta|\blista|compra|tarea|pendiente|tacha|borra|quita|elimina",
    "reminder": r"recuerd|recordatorio|todos los|\bcada\b|lunes|martes|miercoles|jueves|viernes|sabado|domingo|diari|semanal|mensual|avisa",
    "routine": r"rutina|(crea|crear|haz|hazme|arma|armame|guarda|borra|elimina|quita)\w*.*\bmodo\b|\bmodo\b.*(crea|crear|nuevo|nueva|borra|elimina)",
    "phone": r"celular|telefono|movil|ntfy",
    "clip": r"copi|portapapeles|\bpega\b|pegu|seleccion|marque|marcad|resalt|subray|historial",
    "weather": r"clima|tiempo|llov|temperatura|ciudad|\bfrio|calor|grados|pronostico|paraguas|abrigo",
    "music": r"music|cancion|reproduc|escuch|\bpon\b|ponme|suena|disco|album|playlist|artista|pausa|siguiente|anterior|\botra\b|canta",
}
_TRIG = {g: re.compile(rx) for g, rx in TRIGGERS.items()}


def select(user_text, history=()):
    """Lista de herramientas para esta petición, o None (= todas) si la frase es tan corta que no se sabe qué quiere."""
    n = "".join(c for c in unicodedata.normalize("NFD", user_text.lower()) if unicodedata.category(c) != "Mn")
    groups = {g for g, rx in _TRIG.items() if rx.search(n)}
    for m in list(history)[-8:]:  # lo usado hace poco conserva su grupo: «¿y mañana?» tras preguntar el clima
        for c in m.get("tool_calls") or []:
            g = OPTIONAL.get(c["function"]["name"])
            if g:
                groups.add(g)
            if c["function"]["name"] == "web_research":
                groups.add("sources")  # tras buscar, «¿y qué dicen las otras?» necesita el detalle de la búsqueda
    if not groups and len(n.split()) <= 3:
        return None
    return [t for t in TOOLS if OPTIONAL.get(t["function"]["name"]) in (None, *groups)]
