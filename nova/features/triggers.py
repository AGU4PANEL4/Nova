"""Rutinas por disparadores: «cuando me conecte al Wi‑Fi CasaWifi ejecuta la rutina trabajo», «cuando conecte el monitor externo ejecuta modo escritorio»,
«todos los días a las 7:30 ejecuta mi rutina de mañana», «cuando enchufe el cargador…».

Cada disparador une UN evento con UNA rutina que ya tienes (routines.toml). Nova los vigila mientras está abierta, sin modelo ni cupo:
    time              a una hora (con días: todos, de lunes a viernes, fines de semana, o días concretos)
    wifi_connect      te conectas a una red Wi‑Fi (por su nombre)      wifi_disconnect   te desconectas de ella
    monitor_connect   aparece un monitor nuevo                          monitor_disconnect  desaparece uno
    charger_plug      enchufas el cargador                              charger_unplug      lo desenchufas
    bluetooth_connect se conecta un dispositivo Bluetooth (por nombre, o cualquiera)       bluetooth_disconnect
    battery_below     la batería baja de N % (sin cargador)
    net_up / net_down vuelve / se cae el internet

Reglas para que no den sorpresas:
  · Al arrancar Nova solo se «mira» cómo está todo; nada se dispara por lo que ya estaba así.
  · Entre dos disparos del mismo disparador pasa un tiempo (60 s por defecto) para que un Wi‑Fi que parpadea no lance la rutina diez veces.
  · Los de hora solo se lanzan si ya es la hora y han pasado menos de 10 minutos (abrir Nova a las 14:00 no ejecuta lo de las 7:30), y una vez al día.
  · Si estás hablando con Nova o ella está respondiendo, espera (hasta 90 s) a que termine antes de lanzar la rutina.
  · Siempre te avisa en pantalla de qué disparador se activó.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path

PATH = Path.home() / ".local/share/asistente/triggers.json"
MAX_TRIGGERS, DEFAULT_COOLDOWN, CATCH_UP, MAX_WAIT_BUSY = 20, 60, 600, 90
KINDS = ("time", "wifi_connect", "wifi_disconnect", "monitor_connect", "monitor_disconnect", "charger_plug", "charger_unplug",
         "bluetooth_connect", "bluetooth_disconnect", "battery_below", "net_up", "net_down")
DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_lock = threading.RLock()


class TriggerError(Exception):
    """Mensaje listo para decirle al usuario."""


def _norm(s):
    s = "".join(c for c in unicodedata.normalize("NFD", str(s).lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", " ", s).strip()


# ───────────────────────── lectura del equipo ─────────────────────────
def _run(cmd, timeout=3):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return None


class Probe:
    """Lo que se lee del equipo. None = no se pudo saber (no se confunde con «no hay»). En las pruebas se sustituye."""

    def wifi(self):
        """Nombre de la red Wi‑Fi actual, "" si no hay ninguna conectada, None si no se puede saber."""
        if shutil.which("nmcli"):
            out = _run(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"])
            if out is not None:
                for line in out.splitlines():
                    if line.startswith("yes:") or line.startswith("sí:") or line.startswith("si:"):
                        return line.split(":", 1)[1].replace("\\:", ":").strip()
                return ""
        if shutil.which("iwgetid"):
            out = _run(["iwgetid", "-r"])
            if out is not None:
                return out.strip()
        return None

    def monitors(self):
        """Cuántos monitores activos hay (Hyprland), o None."""
        try:
            from nova.system import hyprwin
            mons = hyprwin._json("monitors")
            return len(mons) if isinstance(mons, list) else None
        except Exception:
            return None

    def charger(self):
        """True si el cargador está enchufado, False si no, None si el equipo no lo informa."""
        base = Path("/sys/class/power_supply")
        try:
            for d in sorted(base.iterdir()):
                try:
                    if (d / "type").read_text().strip() == "Mains":
                        return (d / "online").read_text().strip() == "1"
                except OSError:
                    continue
        except OSError:
            pass
        return None

    def bluetooth(self):
        """Nombres (en minúsculas) de los dispositivos Bluetooth conectados, o None si no hay bluetoothctl."""
        if not shutil.which("bluetoothctl"):
            return None
        out = _run(["bluetoothctl", "devices", "Connected"])
        if out is None:
            return None
        names = set()
        for line in out.splitlines():
            m = re.match(r"Device\s+([0-9A-Fa-f:]{17})\s+(.+)$", line.strip())
            if m:
                names.add(m.group(2).strip().lower())
        return names

    def battery(self):
        from nova.system import sysmon
        return sysmon.Probe().battery()

    def online(self):
        from nova.system import sysmon
        return sysmon.Probe().online()


# ───────────────────────── almacenamiento ─────────────────────────
def _load():
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("triggers"), list):
            return data
    except Exception:
        pass
    return {"triggers": []}


def _save(data):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, PATH)


def all_triggers():
    return _load()["triggers"]


# ───────────────────────── horas y días en lenguaje natural ─────────────────────────
def parse_time(text):
    """«7:30», «7», «7 y media», «7 y cuarto», «8 de la noche», «7 pm», «19:30» → "HH:MM" (o None)."""
    n = _norm(text)
    m = re.match(r"^(\d{1,2})(?: (?:y|con) (media|cuarto|\d{1,2})| ?(?:h|horas?)?(?: ?: ?| )(\d{2}))?\s*(am|pm|a m|p m|de la manana|de la tarde|de la noche|de la madrugada)?$", n)
    if not m:
        m = re.match(r"^(\d{1,2}) ?: ?(\d{2})\s*(am|pm|a m|p m|de la manana|de la tarde|de la noche|de la madrugada)?$", n)
        if not m:
            return None
        h, mi, suf = int(m.group(1)), int(m.group(2)), m.group(3)
    else:
        h, extra, mi2, suf = int(m.group(1)), m.group(2), m.group(3), m.group(4)
        mi = 30 if extra == "media" else 15 if extra == "cuarto" else int(extra) if extra else int(mi2) if mi2 else 0
    if suf:
        suf = suf.replace(" ", "")
        if suf in ("pm", "delatarde", "delanoche") and h < 12:
            h += 12
        if suf in ("am", "delamanana", "delamadrugada", "delanoche") and h == 12:
            h = 0  # «12 de la noche» es medianoche
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    return f"{h:02d}:{mi:02d}"


_DAY_IDX = {"lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "sabados": 5, "domingo": 6, "domingos": 6}


def parse_days(text):
    """«todos los días» → [] (todos); «de lunes a viernes» → [0..4]; «los fines de semana» → [5, 6]; «los lunes y miércoles» → [0, 2]. None si no se entiende."""
    n = _norm(text)
    if re.search(r"\b(todos los dias|cada dia|diari[oa]|todos los dias)\b", n):
        return []
    if re.search(r"\b(de lunes a viernes|entre semana|dias laborales|dias de semana)\b", n):
        return [0, 1, 2, 3, 4]
    if re.search(r"\bfines? de semana\b", n):
        return [5, 6]
    m = re.search(r"\bde (lunes|martes|miercoles|jueves|viernes|sabado|domingo) a (lunes|martes|miercoles|jueves|viernes|sabado|domingo)\b", n)
    if m:
        a, b = _DAY_IDX[m.group(1)], _DAY_IDX[m.group(2)]
        return [(a + i) % 7 for i in range(((b - a) % 7) + 1)]
    days = sorted({_DAY_IDX[w] for w in n.split() if w in _DAY_IDX})
    return days or None


def days_text(days):
    if not days:
        return "todos los días"
    if days == [0, 1, 2, 3, 4]:
        return "de lunes a viernes"
    if days == [5, 6]:
        return "los fines de semana"
    names = [DAYS[d] + ("s" if not DAYS[d].endswith("s") else "") for d in days]
    return "los " + (" y ".join(names) if len(names) <= 2 else ", ".join(names[:-1]) + " y " + names[-1])


# ───────────────────────── crear, listar, borrar ─────────────────────────
def describe(t):
    k, v = t["kind"], t.get("value", "")
    cond = {"time": f"{days_text(t.get('days'))} a las {v}", "wifi_connect": f"te conectes al Wi‑Fi «{v}»" if v else "te conectes a un Wi‑Fi",
            "wifi_disconnect": f"te desconectes del Wi‑Fi «{v}»" if v else "te desconectes de un Wi‑Fi",
            "monitor_connect": "conectes un monitor", "monitor_disconnect": "desconectes un monitor",
            "charger_plug": "enchufes el cargador", "charger_unplug": "desenchufes el cargador",
            "bluetooth_connect": f"se conecte «{v}» por Bluetooth" if v else "se conecte un dispositivo Bluetooth",
            "bluetooth_disconnect": f"se desconecte «{v}» del Bluetooth" if v else "se desconecte un dispositivo Bluetooth",
            "battery_below": f"la batería baje de {v} %", "net_up": "vuelva el internet", "net_down": "se caiga el internet"}[k]
    return (cond[0].upper() + cond[1:] if k == "time" else f"Cuando {cond}") + f" → rutina «{t.get('routine_name') or t['routine']}»"


def spoken(t):
    """La confirmación, para decirla: «Cuando te conectes al Wi‑Fi «Casa», ejecuto la rutina «Trabajo»»."""
    return describe(t).replace(" → rutina «", ", ejecuto la rutina «", 1) + "."


def create(kind, routine_ref, value="", days=None, cooldown=None, find=None):
    """→ (disparador, es_nuevo). `find` = routines.find (inyectable). Lanza TriggerError con el motivo."""
    if find is None:
        from nova.features import routines
        find = routines.find
    if kind not in KINDS:
        raise TriggerError("Ese disparador no lo conozco: hora, Wi‑Fi, monitor, cargador, Bluetooth, batería o internet.")
    r = find(routine_ref)
    if r is None:
        raise TriggerError(f"No tengo ninguna rutina llamada «{routine_ref}».")
    value = str(value or "").strip()
    if kind == "time":
        value = parse_time(value) or ""
        if not value:
            raise TriggerError("No entendí la hora.")
        days = list(days or [])
    elif kind in ("wifi_connect", "wifi_disconnect"):
        value = value[:60]
        if not value:
            raise TriggerError("Dime el nombre de la red Wi‑Fi.")
    elif kind == "battery_below":
        try:
            value = str(max(1, min(99, int(round(float(value))))))
        except ValueError:
            raise TriggerError("No entendí el porcentaje de batería.")
    elif kind.startswith("bluetooth"):
        value = value[:60]
    else:
        value = ""
    with _lock:
        data = _load()
        same = next((t for t in data["triggers"] if (t["kind"], t["routine"], _norm(t.get("value", "")), t.get("days") or []) == (kind, r.id, _norm(value), days or [])), None)
        if same:
            return same, False
        if len(data["triggers"]) >= MAX_TRIGGERS:
            raise TriggerError(f"Ya tienes {MAX_TRIGGERS} disparadores. Borra alguno antes de añadir otro.")
        t = {"id": uuid.uuid4().hex[:8], "kind": kind, "value": value, "days": days or [], "routine": r.id, "routine_name": r.name,
             "cooldown": DEFAULT_COOLDOWN if cooldown is None else max(0, int(cooldown)), "enabled": True, "last_fired": 0, "last_day": "", "created": time.time()}
        data["triggers"].append(t)
        _save(data)
        return t, True


def listing():
    ts = all_triggers()
    if not ts:
        return "No tienes ningún disparador."
    return "\n".join(f"{i}. {describe(t)}{'' if t.get('enabled', True) else '  (en pausa)'}" for i, t in enumerate(ts, 1))


def _pick(data, ref):
    """Un disparador por su número en la lista o por texto de su descripción."""
    ref = str(ref).strip()
    ts = data["triggers"]
    if ref.isdigit():
        i = int(ref) - 1
        return ts[i] if 0 <= i < len(ts) else None
    q = _norm(ref)
    hits = [t for t in ts if q and q in _norm(describe(t))]
    return hits[0] if len(hits) == 1 else None


def delete(ref):
    """Borra uno (por número o texto) o todos («todos»). → lista de descripciones borradas."""
    with _lock:
        data = _load()
        if _norm(ref) in ("todos", "todas"):
            gone, data["triggers"] = [describe(t) for t in data["triggers"]], []
        else:
            t = _pick(data, ref)
            if t is None:
                return []
            gone = [describe(t)]
            data["triggers"].remove(t)
        if gone:
            _save(data)
        return gone


def set_enabled(ref, on):
    with _lock:
        data = _load()
        t = _pick(data, ref)
        if t is None:
            return None
        t["enabled"] = bool(on)
        _save(data)
        return describe(t)


def routine_deleted(routine_id):
    """Disparadores que apuntan a una rutina que ya no existe."""
    return [t for t in all_triggers() if t["routine"] == routine_id]


# ───────────────────────── detectar eventos ─────────────────────────
def detect(prev, cur):
    """Compara la foto anterior con la actual → lista de (tipo de evento, detalle). Un dato que falta (None) se ignora: no es un cambio."""
    ev = []
    if prev.get("wifi") is not None and cur.get("wifi") is not None and prev["wifi"] != cur["wifi"]:
        if prev["wifi"]:
            ev.append(("wifi_disconnect", prev["wifi"]))
        if cur["wifi"]:
            ev.append(("wifi_connect", cur["wifi"]))
    if prev.get("monitors") is not None and cur.get("monitors") is not None and prev["monitors"] != cur["monitors"]:
        ev.append(("monitor_connect" if cur["monitors"] > prev["monitors"] else "monitor_disconnect", str(cur["monitors"])))
    if prev.get("charger") is not None and cur.get("charger") is not None and prev["charger"] != cur["charger"]:
        ev.append(("charger_plug" if cur["charger"] else "charger_unplug", ""))
    if prev.get("bluetooth") is not None and cur.get("bluetooth") is not None:
        ev += [("bluetooth_connect", n) for n in sorted(cur["bluetooth"] - prev["bluetooth"])]
        ev += [("bluetooth_disconnect", n) for n in sorted(prev["bluetooth"] - cur["bluetooth"])]
    pb, cb = prev.get("battery"), cur.get("battery")
    if pb and cb and cb[0] != pb[0] and cb[1].lower() not in ("charging", "full"):
        ev.append(("battery", str(cb[0])))  # cada disparador decide en matches() si cruzó SU umbral
    if prev.get("online") is not None and cur.get("online") is not None and prev["online"] != cur["online"]:
        ev.append(("net_up" if cur["online"] else "net_down", ""))
    return ev


def matches(t, event, detail, prev_battery=None):
    k, v = t["kind"], str(t.get("value", ""))
    if k in ("wifi_connect", "wifi_disconnect", "bluetooth_connect", "bluetooth_disconnect"):
        want = "wifi" if k.startswith("wifi") else "bluetooth"
        return event == k and (not v or v.lower() in detail.lower() if want == "bluetooth" else not v or v.lower() == detail.lower())
    if k == "battery_below":
        return event == "battery" and prev_battery is not None and int(detail) <= int(v) < prev_battery
    return event == k


def due_by_time(t, now):
    """¿Toca lanzar este disparador de hora ahora? (una vez al día, solo si ya es la hora y han pasado menos de CATCH_UP segundos)"""
    if t["kind"] != "time" or not t.get("enabled", True):
        return False
    d = datetime.fromtimestamp(now)
    if t.get("days") and d.weekday() not in t["days"]:
        return False
    if t.get("last_day") == d.date().isoformat():
        return False
    hh, mm = (int(x) for x in t["value"].split(":"))
    at = d.replace(hour=hh, minute=mm, second=0, microsecond=0).timestamp()
    return 0 <= now - at <= CATCH_UP


class Monitor(threading.Thread):
    """Mira el equipo cada pocos segundos y lanza `on_fire(disparador, rutina, detalle)` cuando algo coincide. `busy()` → True mientras Nova habla o escucha."""
    TICK = 5.0

    def __init__(self, on_fire, busy=lambda: False, probe=None, find=None, clock=time.time):
        super().__init__(daemon=True, name="disparadores")
        self.on_fire, self.busy, self.probe, self.clock = on_fire, busy, probe or Probe(), clock
        self.find = find
        self.prev, self.queue, self._stop_ev = None, [], threading.Event()

    def stop(self):
        self._stop_ev.set()

    def snapshot(self, kinds):
        p, snap = self.probe, {}
        need = lambda *ks: any(k in kinds for k in ks)
        if need("wifi_connect", "wifi_disconnect"):
            snap["wifi"] = p.wifi()
        if need("monitor_connect", "monitor_disconnect"):
            snap["monitors"] = p.monitors()
        if need("charger_plug", "charger_unplug"):
            snap["charger"] = p.charger()
        if need("bluetooth_connect", "bluetooth_disconnect"):
            snap["bluetooth"] = p.bluetooth()
        if need("battery_below"):
            snap["battery"] = p.battery()
        if need("net_up", "net_down"):
            snap["online"] = p.online()
        return snap

    def _routine(self, t):
        find = self.find
        if find is None:
            from nova.features import routines
            find = routines.find
        return find(t["routine"])

    def check(self, now=None):
        """Una pasada. → lista de (disparador, detalle) lanzados. Se llama cada TICK (y desde las pruebas)."""
        now = now or self.clock()
        ts = [t for t in all_triggers() if t.get("enabled", True)]
        fired = []
        cur = self.snapshot({t["kind"] for t in ts})
        events = []
        if self.prev is not None:
            events = detect(self.prev, cur)
        prev_bat = (self.prev or {}).get("battery")
        self.prev = {**(self.prev or {}), **{k: v for k, v in cur.items() if v is not None}} if cur else (self.prev or {})
        for t in ts:
            hit = None
            if t["kind"] == "time":
                hit = ("", ) if due_by_time(t, now) else None
            else:
                for ev, detail in events:
                    if matches(t, ev, detail, prev_bat[0] if prev_bat else None):
                        hit = (detail,)
                        break
            already = any(q[0] == t["id"] for q in self.queue)  # esperando a que Nova termine de hablar: no se apila otra vez
            if hit and not already and (t["kind"] == "time" or now - t.get("last_fired", 0) >= t.get("cooldown", DEFAULT_COOLDOWN)):
                self.queue.append((t["id"], hit[0], now))
        fired += self._drain(now)
        return fired

    def _drain(self, now):
        out, rest = [], []
        for tid, detail, queued in self.queue:
            t = next((x for x in all_triggers() if x["id"] == tid), None)
            if t is None:
                continue
            if self.busy() and now - queued < MAX_WAIT_BUSY:
                rest.append((tid, detail, queued))
                continue
            if self.busy():
                continue  # esperó demasiado: se deja pasar esta vez
            self._mark(tid, now)
            r = self._routine(t)
            self.on_fire(t, r, detail)
            out.append((t, detail))
        self.queue = rest
        return out

    @staticmethod
    def _mark(tid, now):
        with _lock:
            data = _load()
            for t in data["triggers"]:
                if t["id"] == tid:
                    t["last_fired"] = now
                    t["last_day"] = datetime.fromtimestamp(now).date().isoformat()
            _save(data)

    def run(self):
        while not self._stop_ev.is_set():
            try:
                self.check()
            except Exception as e:
                print(f"[disparadores] {type(e).__name__}: {e}")
            self._stop_ev.wait(self.TICK)
