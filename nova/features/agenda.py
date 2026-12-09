"""Agenda por enlace .ics (Google Calendar, Outlook, Nextcloud, Proton…): «qué tengo mañana», «cuál es mi próxima reunión», eventos en el resumen
de «buenos días» y un aviso unos minutos antes de cada evento. Solo lee: no modifica tu calendario.

Dónde sacar el enlace: en Google Calendar, Configuración → tu calendario → «Integrar calendario» → «Dirección secreta en formato iCal». Ese enlace
es privado (quien lo tenga ve tu calendario): Nova lo guarda solo en tu `.env`. También vale la ruta de un archivo .ics de tu equipo. Varios
calendarios: sepáralos con coma en ICS_URL.

Entiende eventos sueltos, de todo el día, con zona horaria (TZID) o en UTC, y repeticiones diarias, semanales (BYDAY), mensuales (día del mes o «el
segundo martes») y anuales, con INTERVAL, COUNT, UNTIL, fechas excluidas (EXDATE), instancias movidas (RECURRENCE-ID) y canceladas.
"""
import json
import os
import re
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

from nova.core import atomic, config

CACHE_TTL, FETCH_TIMEOUT, MAX_BYTES, MAX_ITER = 900, 8, 5_000_000, 20_000
ALERTS_PATH = Path.home() / ".local/share/asistente/agenda_alerts.json"
_DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_WD = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}

_cache = {}  # fuente → (cuándo se leyó, [eventos crudos])
_lock = threading.Lock()


class AgendaError(Exception):
    """Mensaje listo para decirle al usuario."""


@dataclass
class Event:
    start: datetime          # con zona horaria, en la hora local
    end: datetime
    summary: str
    location: str = ""
    all_day: bool = False
    uid: str = ""

    @property
    def key(self):
        return f"{self.uid or self.summary}|{self.start.isoformat()}"


def sources():
    raw = os.environ.get("ICS_URL", getattr(config, "ICS_URL", ""))
    return [s.strip() for s in raw.split(",") if s.strip()]


def configured():
    return bool(sources())


def alert_minutes():
    try:
        return max(0, min(120, int(os.environ.get("ICS_ALERT_MIN", getattr(config, "ICS_ALERT_MIN", 10)))))
    except ValueError:
        return 10


# ───────────────────────── leer el .ics ─────────────────────────
_LINE = re.compile(r'^([A-Za-z0-9-]+)((?:;[^:;]+(?:=(?:"[^"]*"|[^:;]*))?)*):(.*)$')


def _unescape(s):
    return s.replace("\\n", " ").replace("\\N", " ").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\").strip()


def _params(s):
    out = {}
    for part in s.split(";")[1:]:
        k, _, v = part.partition("=")
        out[k.upper()] = v.strip('"')
    return out


def _parse_dt(value, params):
    """→ (datetime ingenuo = hora de pared, zona: None local | 'UTC' | ZoneInfo, ¿todo el día?)"""
    value = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or (len(value) == 8 and value.isdigit()):
        d = datetime.strptime(value[:8], "%Y%m%d")
        return d, None, True
    if value.endswith("Z"):
        return datetime.strptime(value[:-1], "%Y%m%dT%H%M%S"), "UTC", False
    wall = datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    tzid = params.get("TZID")
    if tzid and ZoneInfo:
        try:
            return wall, ZoneInfo(tzid), False
        except Exception:
            pass  # zona desconocida (p. ej. nombres de Windows): se toma como hora local
    return wall, None, False


def _aware(wall, tz):
    """Hora de pared + zona → datetime con zona, en la hora local del equipo."""
    if tz == "UTC":
        from datetime import timezone
        return wall.replace(tzinfo=timezone.utc).astimezone()
    if tz is not None:
        return wall.replace(tzinfo=tz).astimezone()
    return wall.astimezone()  # ingenuo = hora local


def _duration(s):
    m = re.fullmatch(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", s.strip())
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    w, d, h, mi, sec = (int(x or 0) for x in m.groups()[1:])
    return sign * timedelta(weeks=w, days=d, hours=h, minutes=mi, seconds=sec)


def parse_ics(text):
    """Texto .ics → lista de eventos crudos (dicts). Lo que no se entiende se ignora sin romper el resto."""
    lines = re.sub(r"\r?\n[ \t]", "", text).splitlines()
    events, cur = [], None
    for line in lines:
        if line.startswith("BEGIN:VEVENT"):
            cur = {"exdates": [], "rrule": None, "recurrence_id": None, "status": "", "summary": "", "location": "", "uid": ""}
        elif line.startswith("END:VEVENT") and cur is not None:
            if cur.get("start") is not None:
                events.append(cur)
            cur = None
        elif cur is not None:
            m = _LINE.match(line)
            if not m:
                continue
            name, par, value = m.group(1).upper(), _params(m.group(2)), m.group(3)
            try:
                if name == "DTSTART":
                    cur["start"], cur["tz"], cur["all_day"] = _parse_dt(value, par)
                elif name == "DTEND":
                    cur["end"] = _parse_dt(value, par)[0]
                elif name == "DURATION":
                    cur["duration"] = _duration(value)
                elif name == "SUMMARY":
                    cur["summary"] = _unescape(value)
                elif name == "LOCATION":
                    cur["location"] = _unescape(value)
                elif name == "UID":
                    cur["uid"] = value.strip()
                elif name == "STATUS":
                    cur["status"] = value.strip().upper()
                elif name == "RRULE":
                    cur["rrule"] = dict(p.split("=", 1) for p in value.split(";") if "=" in p)
                elif name == "EXDATE":
                    for v in value.split(","):
                        cur["exdates"].append(_aware(*_parse_dt(v, par)[:2]) if len(v.strip()) > 8 else _parse_dt(v, par)[0].date())
                elif name == "RECURRENCE-ID":
                    w, tz, all_day = _parse_dt(value, par)
                    cur["recurrence_id"] = w.date() if all_day else _aware(w, tz)
            except (ValueError, KeyError):
                continue
    return events


# ───────────────────────── repeticiones ─────────────────────────
def _until(rule, tz, all_day):
    u = rule.get("UNTIL")
    if not u:
        return None
    try:
        if len(u) == 8:
            return _aware(datetime.strptime(u, "%Y%m%d") + timedelta(days=1), None)
        w, z, _ = _parse_dt(u, {})
        return _aware(w, z if z == "UTC" else tz)
    except ValueError:
        return None


def _add_months(d, months):
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    return d.replace(year=y, month=m + 1, day=1)


def _nth_weekday(first_of_month, nth, wd):
    """El n-ésimo (o -1 = último) día de la semana `wd` de ese mes, o None."""
    d = first_of_month
    days = [d + timedelta(days=i) for i in range(31) if (d + timedelta(days=i)).month == d.month and (d + timedelta(days=i)).weekday() == wd]
    try:
        return days[nth - 1] if nth > 0 else days[nth]
    except IndexError:
        return None


def _walls(ev, limit_end):
    """Las horas de pared de cada repetición, en orden, hasta pasar `limit_end` (datetime con zona) o agotar COUNT/UNTIL."""
    start, rule = ev["start"], ev["rrule"]
    if not rule:
        yield start
        return
    freq, interval = rule.get("FREQ", ""), max(1, int(rule.get("INTERVAL", "1") or 1))
    count = int(rule["COUNT"]) if rule.get("COUNT", "").isdigit() else None
    until = _until(rule, ev.get("tz"), ev["all_day"])
    t0 = start.time()
    byday = []
    for part in filter(None, rule.get("BYDAY", "").split(",")):
        m = re.fullmatch(r"([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)", part.strip())
        if m:
            byday.append((int(m.group(1)) if m.group(1) else 0, _WD[m.group(2)]))
    bymonthday = [int(x) for x in rule.get("BYMONTHDAY", "").split(",") if re.fullmatch(r"-?\d+", x)]
    emitted, k = 0, 0

    def days():
        nonlocal k
        d0 = start.date()
        while k < MAX_ITER:
            if freq == "DAILY":
                yield d0 + timedelta(days=k * interval)
            elif freq == "WEEKLY":
                monday = d0 - timedelta(days=d0.weekday()) + timedelta(weeks=k * interval)
                for wd in sorted({w for _, w in byday} or {d0.weekday()}):
                    yield monday + timedelta(days=wd)
            elif freq == "MONTHLY":
                first = _add_months(d0.replace(day=1), k * interval)
                found = []
                if byday:
                    for nth, wd in byday:
                        if nth:
                            d = _nth_weekday(first, nth, wd)
                            if d:
                                found.append(d)
                        else:
                            found += [first + timedelta(days=i) for i in range(31) if (first + timedelta(days=i)).month == first.month
                                      and (first + timedelta(days=i)).weekday() == wd]
                else:
                    for md in bymonthday or [d0.day]:
                        try:
                            found.append(first.replace(day=md) if md > 0 else _nth_weekday_last_day(first, md))
                        except ValueError:
                            pass  # ese mes no tiene ese día (31 en abril)
                yield from sorted(found)
            elif freq == "YEARLY":
                try:
                    yield d0.replace(year=d0.year + k * interval)
                except ValueError:
                    pass  # 29 de febrero en año no bisiesto
            else:
                return
            k += 1

    for d in days():
        wall = datetime.combine(d, t0)
        if wall < start:
            continue
        a = _aware(wall, ev.get("tz"))
        if until is not None and a >= until:
            return
        if limit_end is not None and a > limit_end:
            return
        yield wall
        emitted += 1
        if count is not None and emitted >= count:
            return


def _nth_weekday_last_day(first, md):
    nxt = _add_months(first, 1) - timedelta(days=1)
    return nxt + timedelta(days=md + 1)


def expand(raw_events, win_start, win_end):
    """Eventos crudos → [Event] que tocan la ventana [win_start, win_end), ordenados."""
    overrides = {}  # uid → instancias originales que se movieron o cancelaron
    for ev in raw_events:
        if ev.get("recurrence_id") is not None:
            overrides.setdefault(ev["uid"], []).append(ev["recurrence_id"])
    out = []
    for ev in raw_events:
        if ev.get("status") == "CANCELLED" and ev.get("recurrence_id") is None and not ev.get("rrule"):
            continue
        dur = ev.get("duration")
        if dur is None and ev.get("end") is not None:
            dur = ev["end"] - ev["start"]
        if dur is None or dur < timedelta(0):
            dur = timedelta(days=1) if ev["all_day"] else timedelta(0)
        skip = overrides.get(ev["uid"], []) if ev.get("recurrence_id") is None else []
        for wall in _walls(ev, win_end):
            s = _aware(wall, ev.get("tz"))
            e = s + dur
            if e <= win_start and not (dur == timedelta(0) and s >= win_start):
                continue
            if s >= win_end:
                break
            key = wall.date() if ev["all_day"] else s
            if key in ev["exdates"] or key in skip or (ev["all_day"] and wall.date() in [x for x in skip if isinstance(x, date)]):
                continue
            if ev.get("status") == "CANCELLED":
                continue
            out.append(Event(s, e, ev["summary"] or "(sin título)", ev["location"], ev["all_day"], ev["uid"]))
    out.sort(key=lambda x: (x.start, x.summary))
    return out


# ───────────────────────── descargar ─────────────────────────
def _read_source(src):
    if src.startswith("webcal://"):
        src = "https://" + src[len("webcal://"):]
    if src.startswith(("http://", "https://")):
        req = urllib.request.Request(src, headers={"User-Agent": "Nova-agenda/1"})
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as r:
            data = r.read(MAX_BYTES + 1)
    else:
        with open(os.path.expanduser(src), "rb") as f:
            data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise AgendaError("El calendario es demasiado grande.")
    return data.decode("utf-8", errors="replace")


def load(now=None, force=False, fetcher=None):
    """Eventos crudos de todas las fuentes, con caché de CACHE_TTL segundos; si falla la red usa lo último que se pudo leer."""
    now = now or time.time()
    allev, errors = [], []
    for src in sources():
        with _lock:
            hit = _cache.get(src)
        if hit and not force and now - hit[0] < CACHE_TTL:
            allev += hit[1]
            continue
        try:
            raw = parse_ics((fetcher or _read_source)(src))
            with _lock:
                _cache[src] = (now, raw)
            allev += raw
        except (OSError, ValueError, AgendaError) as e:
            errors.append(str(e) or type(e).__name__)
            if hit:
                allev += hit[1]
    if errors and not allev and not any(_cache.get(s) for s in sources()):
        raise AgendaError("No pude leer tu calendario: " + errors[0][:100])
    return allev


def events_between(start, end, now=None, fetcher=None):
    return expand(load(now, fetcher=fetcher), start, end)


def clear_cache():
    with _lock:
        _cache.clear()


# ───────────────────────── frases ─────────────────────────
def _day_bounds(day):
    s = datetime.combine(day, datetime.min.time()).astimezone()
    return s, datetime.combine(day + timedelta(days=1), datetime.min.time()).astimezone()


def _time(ev):
    return ev.start.strftime("%H:%M").lstrip("0") if ev.start.minute else f"{ev.start.hour}"


def _clock(dt):
    return f"{dt.hour}:{dt.minute:02d}"


def _label(day, today):
    if day == today:
        return "hoy"
    if day == today + timedelta(days=1):
        return "mañana"
    if day == today + timedelta(days=2):
        return "pasado mañana"
    return f"el {_DAYS[day.weekday()]} {day.day}"


def describe(ev, with_day_from=None):
    place = f", en {ev.location}" if ev.location and len(ev.location) <= 40 else ""
    when = "todo el día" if ev.all_day else f"a las {_clock(ev.start)}"
    day = f" {_label(ev.start.date(), with_day_from)}" if with_day_from else ""
    return f"{ev.summary}{day}, {when}{place}" if with_day_from else (f"{when}: {ev.summary}{place}" if not ev.all_day else f"todo el día: {ev.summary}{place}")


def day_text(day, now=None, fetcher=None):
    """Lo que hay un día, listo para decir."""
    today = (datetime.fromtimestamp(now) if now else datetime.now()).date()
    s, e = _day_bounds(day)
    evs = events_between(s, e, now, fetcher)
    label = _label(day, today)
    if not evs:
        return f"No tienes eventos {label}."
    n = len(evs)
    head = f"{label.capitalize()} tienes {n} evento{'s' if n != 1 else ''}: "
    return head + "; ".join(describe(ev) for ev in evs[:6]) + (f"; y {n - 6} más." if n > 6 else ".")


def week_text(now=None, fetcher=None):
    today = (datetime.fromtimestamp(now) if now else datetime.now()).date()
    s, _ = _day_bounds(today)
    evs = events_between(s, s + timedelta(days=7), now, fetcher)
    if not evs:
        return "No tienes eventos en los próximos 7 días."
    lines = [describe(ev, with_day_from=today) for ev in evs[:8]]
    return f"En los próximos 7 días tienes {len(evs)} evento{'s' if len(evs) != 1 else ''}: " + "; ".join(lines) + (f"; y {len(evs) - 8} más." if len(evs) > 8 else ".")


def next_text(now=None, fetcher=None):
    nowdt = datetime.fromtimestamp(now).astimezone() if now else datetime.now().astimezone()
    evs = [e for e in events_between(nowdt, nowdt + timedelta(days=30), now, fetcher) if not e.all_day and e.end > nowdt]
    if not evs:
        return "No veo eventos próximos en tu calendario (miré los próximos 30 días)."
    ev = evs[0]
    return f"Tu próximo evento es {describe(ev, with_day_from=nowdt.date())}."


def brief_text(now=None):
    """Para el resumen de «buenos días»: '' si no hay calendario configurado o no se puede leer."""
    if not configured():
        return ""
    try:
        today = (datetime.fromtimestamp(now) if now else datetime.now()).date()
        s, e = _day_bounds(today)
        evs = events_between(s, e, now)
    except Exception:
        return ""
    if not evs:
        return "No tienes eventos en tu calendario hoy."
    return "En tu calendario hoy: " + "; ".join(describe(ev) for ev in evs[:4]) + (f"; y {len(evs) - 4} más." if len(evs) > 4 else ".")


NOT_CONFIGURED = ("Todavía no tengo tu calendario. Pon el enlace .ics en ⚙ Ajustes → Agenda "
                  "(en Google Calendar: Configuración → tu calendario → Integrar calendario → «Dirección secreta en formato iCal»).")


def answer(what, now=None):
    """what: 'today' | 'tomorrow' | 'after' | 'week' | 'next'. → texto; si algo falla, el motivo."""
    if not configured():
        return NOT_CONFIGURED
    today = (datetime.fromtimestamp(now) if now else datetime.now()).date()
    try:
        if what == "week":
            return week_text(now)
        if what == "next":
            return next_text(now)
        return day_text(today + timedelta(days={"today": 0, "tomorrow": 1, "after": 2}.get(what, 0)), now)
    except AgendaError as e:
        return str(e)


# ───────────────────────── avisos antes de cada evento ─────────────────────────
class Alerts(threading.Thread):
    """Cada minuto mira si algún evento empieza en los próximos ICS_ALERT_MIN minutos y avisa UNA vez."""

    def __init__(self, on_event, tick=60.0):
        super().__init__(daemon=True, name="agenda")
        self.on_event, self.tick_s, self._stop_ev = on_event, tick, threading.Event()
        self.done = self._load()

    def stop(self):
        self._stop_ev.set()

    @staticmethod
    def _load():
        try:
            d = json.loads(ALERTS_PATH.read_text(encoding="utf-8"))
            return {k for k, t in d.items() if time.time() - t < 2 * 86400}
        except Exception:
            return set()

    def _save(self):
        try:
            ALERTS_PATH.parent.mkdir(parents=True, exist_ok=True)
            atomic.write_json(ALERTS_PATH, {k: time.time() for k in self.done})
        except OSError:
            pass

    def check(self, now=None, fetcher=None):
        """→ lista de avisos nuevos (ya entregados a on_event)."""
        mins = alert_minutes()
        if not mins or not configured():
            return []
        nowdt = datetime.fromtimestamp(now).astimezone() if now else datetime.now().astimezone()
        evs = events_between(nowdt - timedelta(minutes=1), nowdt + timedelta(minutes=mins + 1), now, fetcher)
        sent = []
        for ev in evs:
            if ev.all_day or ev.key in self.done:
                continue
            left = (ev.start - nowdt).total_seconds()
            if -60 <= left <= mins * 60:
                self.done.add(ev.key)
                m = max(0, round(left / 60))
                when = "ahora" if m == 0 else f"en {m} minuto{'s' if m != 1 else ''}"
                place = f" ({ev.location})" if ev.location and len(ev.location) <= 40 else ""
                text = f"{ev.summary.capitalize() if ev.summary.islower() else ev.summary}, {when}{place}."
                sent.append(text)
                self.on_event("alert", text)
        if sent:
            self._save()
        return sent

    def run(self):
        while not self._stop_ev.is_set():
            try:
                self.check()
            except Exception as e:
                print(f"[agenda] {type(e).__name__}: {e}")
            self._stop_ev.wait(self.tick_s)
