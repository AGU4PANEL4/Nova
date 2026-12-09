"""Vigilancias del sistema: «avísame cuando termine la descarga / baje la batería / acabe ese proceso / vuelva el internet…».

A diferencia de las vigilancias web (watches.py), estas son LOCALES: miran tu propio equipo, no buscan en internet y no usan ningún modelo,
así que no gastan nada de cupo. Se comprueban cada pocos segundos, avisan UNA vez y se guardan en disco (sobreviven a reiniciar Nova).

Qué se puede vigilar (kind):
    download_done   termina la descarga en curso (archivos .part/.crdownload… que se movieron hace poco en tu carpeta de descargas)
    process_exit    termina un programa (por su nombre: ffmpeg, make, rsync…)
    battery_below   la batería baja de N %          battery_above  sube de N %        battery_full  se completa la carga
    disk_above      el disco (por defecto /) pasa de N % de uso
    mem_above       la RAM pasa de N % de uso (de forma sostenida, no por un pico)
    temp_above      el equipo pasa de N °C
    net_up / net_down   vuelve / se cae el internet

Si la condición YA se cumple al crearla, no se crea: se te dice cómo está ahora (un aviso inmediato no sirve de nada).
"""
import glob
import json
import os
import re
import shutil
import socket
import threading
import time
import uuid
from pathlib import Path

PATH = Path.home() / ".local/share/asistente/sysmon.json"
MAX_ACTIVE, DEFAULT_DAYS, MAX_DAYS, KEEP_FIRED = 8, 3, 30, 5
PARTIAL = (".part", ".crdownload", ".download", ".opdownload", ".aria2", ".!qb", ".partial", ".ytdl")
FRESH = 120  # s: un archivo parcial que no se ha tocado en este tiempo es una descarga abandonada, no en curso

# kind → (cada cuántos segundos se comprueba, cuántas comprobaciones seguidas deben cumplirse antes de avisar)
KINDS = {"download_done": (5, 2), "process_exit": (5, 2), "battery_below": (20, 1), "battery_above": (20, 1), "battery_full": (20, 1),
         "disk_above": (60, 1), "mem_above": (15, 3), "temp_above": (15, 2), "net_up": (10, 1), "net_down": (10, 3)}

_lock = threading.RLock()


class SysmonError(Exception):
    """Mensaje listo para decirle al usuario (no se puede vigilar eso, o ya se cumple)."""


# ───────────────────────── lectura del equipo ─────────────────────────
def _read(path):
    return Path(path).read_text(encoding="utf-8", errors="ignore").strip()


class Probe:
    """Lo que se lee del equipo. En las pruebas se sustituye por uno falso."""

    def battery(self):
        """(porcentaje, estado) de la primera batería, o None si no hay."""
        for bat in sorted(glob.glob("/sys/class/power_supply/BAT*")):
            try:
                return int(_read(f"{bat}/capacity")), _read(f"{bat}/status")
            except (OSError, ValueError):
                continue
        return None

    def mem_percent(self):
        try:
            info = {l.split(":")[0]: int(l.split()[1]) for l in _read("/proc/meminfo").splitlines()[:6]}
            return 100.0 * (info["MemTotal"] - info["MemAvailable"]) / info["MemTotal"]
        except (OSError, KeyError, ValueError, IndexError, ZeroDivisionError):
            return None

    def disk_percent(self, path="/"):
        try:
            du = shutil.disk_usage(path)
            return 100.0 * du.used / du.total
        except OSError:
            return None

    def temp(self):
        """La temperatura más alta que informan los sensores (°C), o None si el equipo no tiene."""
        vals = []
        for p in glob.glob("/sys/class/thermal/thermal_zone*/temp") + glob.glob("/sys/class/hwmon/hwmon*/temp*_input"):
            try:
                v = int(_read(p)) / 1000
                if 0 < v < 130:
                    vals.append(v)
            except (OSError, ValueError):
                pass
        return max(vals) if vals else None

    def online(self):
        for host in (("1.1.1.1", 443), ("9.9.9.9", 443)):
            try:
                socket.create_connection(host, timeout=2).close()
                return True
            except OSError:
                pass
        return False

    def processes(self, name):
        """[(pid, nombre)] de los procesos vivos que se llaman así (por nombre de proceso o del programa/guion que ejecutan)."""
        want = str(name).strip().lower()
        if not want:
            return []
        me, out = {os.getpid(), os.getppid()}, []
        for d in os.listdir("/proc"):
            if not d.isdigit() or int(d) in me:
                continue
            try:
                stat = _read(f"/proc/{d}/stat")
                if stat.rsplit(") ", 1)[-1][:1] == "Z":  # zombi: ya terminó, solo falta que su padre lo recoja
                    continue
                names = {_read(f"/proc/{d}/comm").lower()}
                args = Path(f"/proc/{d}/cmdline").read_bytes().split(b"\0")[:3]
                names |= {os.path.basename(a.decode(errors="ignore")).lower() for a in args if a}
            except OSError:
                continue
            if any(x == want or (len(want) >= 4 and x.startswith(want)) for x in names):
                out.append((int(d), sorted(names)[0]))
        return out

    @staticmethod
    def download_dirs():
        dirs = []
        try:
            m = re.search(r'XDG_DOWNLOAD_DIR="?([^"\n]+)"?', _read(Path.home() / ".config/user-dirs.dirs"))
            if m:
                dirs.append(m.group(1).replace("$HOME", str(Path.home())))
        except OSError:
            pass
        dirs += [str(Path.home() / "Downloads"), str(Path.home() / "Descargas")]
        return [d for i, d in enumerate(dirs) if d not in dirs[:i] and os.path.isdir(d)]

    def downloads(self, now=None):
        """Los archivos parciales que se han movido hace poco (= descargas en curso)."""
        now, found = now or time.time(), []
        for d in self.download_dirs():
            try:
                for e in os.scandir(d):
                    if e.name.lower().endswith(PARTIAL) and now - e.stat().st_mtime < FRESH:
                        found.append(e.name)
            except OSError:
                pass
        return found


# ───────────────────────── almacenamiento ─────────────────────────
def _load():
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("watches"), list):
            return data
    except Exception:
        pass
    return {"watches": []}


def _save(data):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, PATH)


def _norm(s):
    import unicodedata
    s = "".join(c for c in unicodedata.normalize("NFD", str(s).lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", " ", s).strip()


def _fmt_days(seconds):
    d = max(1, round(seconds / 86400))
    return f"{d} día{'s' if d != 1 else ''}"


def _label(kind, value, target):
    return {"download_done": "La descarga en curso", "process_exit": f"El programa «{target}»",
            "battery_below": f"Batería por debajo de {value} %", "battery_above": f"Batería por encima de {value} %",
            "battery_full": "Batería cargada del todo", "disk_above": f"Disco {target} por encima de {value} %",
            "mem_above": f"RAM por encima de {value} %", "temp_above": f"Temperatura por encima de {value} °C",
            "net_up": "Vuelta del internet", "net_down": "Caída del internet"}[kind]


# ───────────────────────── evaluar una condición ─────────────────────────
def _evaluate(w, p, now):
    """→ (¿se cumple ahora?, frase del aviso)."""
    k, v, t = w["kind"], w.get("value"), w.get("target")
    if k == "download_done":
        return not p.downloads(now), "La descarga terminó."
    if k == "process_exit":
        return not p.processes(t), f"«{t}» terminó."
    if k.startswith("battery"):
        b = p.battery()
        if b is None:
            return False, ""
        cap, st = b[0], b[1].lower()
        if k == "battery_below":
            return cap <= v and st not in ("charging", "full"), f"La batería bajó al {cap} %."
        if k == "battery_above":
            return cap >= v, f"La batería llegó al {cap} %."
        return st == "full" or cap >= 100, "La batería está cargada al 100 %."
    if k == "disk_above":
        d = p.disk_percent(t)
        return d is not None and d >= v, f"El disco {t} está al {d:.0f} % de uso." if d is not None else ""
    if k == "mem_above":
        m = p.mem_percent()
        return m is not None and m >= v, f"La RAM está al {m:.0f} % de uso." if m is not None else ""
    if k == "temp_above":
        c = p.temp()
        return c is not None and c >= v, f"El equipo está a {c:.0f} °C." if c is not None else ""
    if k == "net_up":
        return p.online(), "Ya hay internet otra vez."
    if k == "net_down":
        return not p.online(), "Se cayó el internet."
    return False, ""


# ───────────────────────── crear, listar, cancelar ─────────────────────────
def create(kind, value=None, target=None, days=None, probe=None, now=None):
    """→ (vigilancia, es_nueva). Lanza SysmonError con el motivo (en español, para decirlo) si no se puede o ya se cumple."""
    p, now = probe or Probe(), now or time.time()
    if kind not in KINDS:
        raise SysmonError("Eso no lo sé vigilar en el equipo. Puedo: descargas, programas, batería, disco, RAM, temperatura e internet.")
    if kind in ("battery_below", "battery_above"):
        value = _num(value, 1, 100, "el porcentaje de batería")
    elif kind in ("disk_above", "mem_above"):
        value = _num(value, 1, 99, "el porcentaje")
    elif kind == "temp_above":
        value = _num(value, 30, 120, "la temperatura en grados")
    else:
        value = None
    target = str(target or "").strip()[:60]
    if kind == "process_exit":
        if not target:
            raise SysmonError("¿Qué programa quieres que vigile? Dime su nombre.")
    elif kind == "disk_above":
        target = target or "/"
        if not os.path.isdir(target):
            raise SysmonError(f"No encuentro la ruta {target}.")
    else:
        target = ""

    # si ya se cumple, no se crea: se dice cómo está
    w = {"kind": kind, "value": value, "target": target}
    if kind == "download_done" and not p.downloads(now):
        raise SysmonError("No veo ninguna descarga en curso en tu carpeta de descargas. Si es de otro programa, dime cómo se llama y vigilo ese programa.")
    if kind == "process_exit" and not p.processes(target):
        raise SysmonError(f"No veo ningún programa llamado «{target}» ejecutándose ahora mismo.")
    if kind.startswith("battery"):
        b = p.battery()
        if b is None:
            raise SysmonError("Este equipo no tiene batería.")
        if _evaluate(w, p, now)[0]:
            raise SysmonError(f"La batería ya está al {b[0]} %.")
    if kind == "temp_above" and p.temp() is None:
        raise SysmonError("Este equipo no me informa de su temperatura.")
    if kind in ("disk_above", "mem_above", "temp_above", "net_up", "net_down"):
        ok, _ = _evaluate(w, p, now)
        if ok:
            raise SysmonError({"disk_above": f"El disco {target} ya pasa de {value} %.", "mem_above": f"La RAM ya pasa de {value} %.",
                               "temp_above": f"El equipo ya pasa de {value} °C.", "net_up": "Ya hay internet.",
                               "net_down": "Ahora mismo no hay internet."}[kind])

    with _lock:
        data = _load()
        live = [x for x in data["watches"] if x.get("status") == "active"]
        same = next((x for x in live if (x["kind"], x["value"], _norm(x["target"])) == (kind, value, _norm(target))), None)
        if same:
            return same, False
        if len(live) >= MAX_ACTIVE:
            raise SysmonError(f"Ya vigilo {MAX_ACTIVE} cosas del equipo. Cancela alguna antes de añadir otra.")
        days = max(1, min(int(days or DEFAULT_DAYS), MAX_DAYS))
        w.update(id=uuid.uuid4().hex[:8], label=_label(kind, value, target), created=now, expires=now + days * 86400,
                 next=now + KINDS[kind][0], hits=0, status="active")
        data["watches"].append(w)
        _save(data)
        return w, True


def created_text(w):
    k, v, t = w["kind"], w.get("value"), w.get("target")
    what = {"download_done": "termine la descarga", "process_exit": f"termine «{t}»", "battery_below": f"la batería baje de {v} %",
            "battery_above": f"la batería llegue a {v} %", "battery_full": "la batería esté cargada del todo",
            "disk_above": f"el disco {t} pase de {v} % de uso", "mem_above": f"la RAM pase de {v} % de uso",
            "temp_above": f"el equipo pase de {v} °C", "net_up": "vuelva el internet", "net_down": "se caiga el internet"}[k]
    return f"Listo, te aviso cuando {what}." if k != "disk_above" and k != "mem_above" and k != "temp_above" and k != "net_down" \
        else f"Listo, te aviso si {what}."


def _num(v, lo, hi, what):
    try:
        n = int(round(float(v)))
    except (TypeError, ValueError):
        raise SysmonError(f"No entendí {what}.")
    if not lo <= n <= hi:
        raise SysmonError(f"{what.capitalize()} tiene que estar entre {lo} y {hi}.")
    return n


def active():
    return [w for w in _load()["watches"] if w.get("status") == "active"]


def count_active():
    return len(active())


def recent_fired(limit=KEEP_FIRED):
    return [w for w in _load()["watches"] if w.get("status") == "fired"][-limit:]


def count_unseen():
    return len(recent_fired(100))


def acknowledge(wid):
    """«Entendido»: una cumplida del equipo deja de mostrarse. → True si existía."""
    with _lock:
        data = _load()
        for w in data["watches"]:
            if w.get("id") == wid and w.get("status") == "fired":
                w["status"] = "seen"
                _save(data)
                return True
    return False


def acknowledge_all():
    with _lock:
        data = _load()
        n = 0
        for w in data["watches"]:
            if w.get("status") == "fired":
                w["status"] = "seen"
                n += 1
        if n:
            _save(data)
    return n


def cancel_id(wid):
    """Deja de vigilar una cosa del equipo por su id (desde la pestaña Vigía). → True si existía."""
    with _lock:
        data = _load()
        keep = [w for w in data["watches"] if not (w.get("id") == wid and w.get("status") == "active")]
        if len(keep) != len(data["watches"]):
            data["watches"] = keep
            _save(data)
            return True
    return False


def listing(now=None):
    now = now or time.time()
    lines = [f"- {w['label']} (caduca en {_fmt_days(w['expires'] - now)})" for w in active()]
    lines += [f"- ✔ {w['label']}: {w.get('summary', 'cumplida')}" for w in recent_fired()]
    return "\n".join(lines) if lines else "No vigilo nada del equipo ahora mismo."


def cancel(text):
    """Cancela las vigilancias del equipo cuya descripción contenga el texto ('todo' = todas). → lista de etiquetas."""
    q, gone = _norm(text), []
    with _lock:
        data = _load()
        keep = []
        for w in data["watches"]:
            hay = _norm(w["label"] + " " + w["kind"].replace("_", " ") + " " + w["target"])
            if w.get("status") == "active" and (q in ("todo", "todas", "todos") or (q and q in hay)):
                gone.append(w["label"])
            else:
                keep.append(w)
        if gone:
            data["watches"] = keep
            _save(data)
    return gone


# ───────────────────────── comprobar ─────────────────────────
def due(now=None):
    now = now or time.time()
    return [w for w in active() if w["next"] <= now or w["expires"] <= now]


def run_check(wid, probe=None, now=None):
    """Comprueba una vigilancia. → {"kind": "met"|"expired", "watch": w, "summary": str} cuando hay algo que contar, si no None."""
    p, now = probe or Probe(), now or time.time()
    with _lock:
        data = _load()
        w = next((x for x in data["watches"] if x["id"] == wid and x.get("status") == "active"), None)
        if w is None:
            return None
        if w["expires"] <= now:
            data["watches"] = [x for x in data["watches"] if x["id"] != wid]
            _save(data)
            return {"kind": "expired", "watch": w, "summary": ""}
        every, need = KINDS[w["kind"]]
        try:
            ok, summary = _evaluate(w, p, now)
        except Exception:
            ok, summary = False, ""
        w["hits"] = w.get("hits", 0) + 1 if ok else 0
        w["next"] = now + every
        event = None
        if w["hits"] >= need and summary:
            w.update(status="fired", fired_at=now, summary=summary)
            fired = [x for x in data["watches"] if x.get("status") == "fired"]
            for old in fired[:-KEEP_FIRED]:
                data["watches"].remove(old)
            event = {"kind": "met", "watch": w, "summary": summary}
        _save(data)
        return event


def find_process(name, probe=None):
    """¿Hay algún programa vivo con ese nombre? (lo usa el reconocedor de frases para no confundir «cuando termine X»)"""
    try:
        return bool((probe or Probe()).processes(name))
    except OSError:
        return False


class Monitor(threading.Thread):
    """Cada pocos segundos mira qué vigilancias del equipo tocan comprobar. Mientras Nova esté abierta."""
    TICK = 5

    def __init__(self, on_event, probe=None):
        super().__init__(daemon=True, name="vigilancias-sistema")
        self.on_event, self.probe, self._stop_ev = on_event, probe, threading.Event()

    def stop(self):
        self._stop_ev.set()

    def run(self):
        while not self._stop_ev.is_set():
            try:
                for w in due():
                    if self._stop_ev.is_set():
                        break
                    ev = run_check(w["id"], self.probe)
                    if ev:
                        self.on_event(ev)
            except Exception as e:
                print(f"[vigilancia del sistema] {type(e).__name__}: {e}")
            self._stop_ev.wait(self.TICK)
