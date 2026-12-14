"""Fecha y hora de los recordatorios: cómo se muestran («Hoy 18:30», «Mañana 09:00», «Lun 14 dic») y cómo se entienden frases como
«mañana 9:30 llamar al banco», «el lunes a las 8 gimnasio», «15/12 10:00 pagar la luz» o «todos los lunes 9:00 reunión».

Sin Qt ni red: son funciones puras, fáciles de probar.
"""
import re
import unicodedata
from datetime import date, datetime, timedelta

DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
DAYS_SHORT = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
MONTHS_SHORT = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


class NeedsInfo(ValueError):
    """Falta un dato (la hora, el día, qué recordar). El mensaje es la pregunta para el usuario: nunca se inventa lo que falta."""


# ───────────────────────── mostrar ─────────────────────────
def day_label(d, today=None):
    """«Hoy», «Mañana», «Miércoles» (dentro de la semana) o «14 dic» (más allá; con el año si no es este)."""
    today = today or date.today()
    delta = (d - today).days
    if delta == 0:
        return "Hoy"
    if delta == 1:
        return "Mañana"
    if 2 <= delta <= 6:
        return DAYS[d.weekday()].capitalize()
    base = f"{DAYS_SHORT[d.weekday()].capitalize()} {d.day} {MONTHS_SHORT[d.month - 1]}"
    return base if d.year == today.year else f"{base} {d.year}"


def when_parts(ts, now=None):
    """(etiqueta del día, hora «18:30», fecha completa «sáb 12 dic») de un instante."""
    now = now or datetime.now()
    dt = datetime.fromtimestamp(ts)
    full = f"{DAYS_SHORT[dt.weekday()]} {dt.day} {MONTHS_SHORT[dt.month - 1]}" + ("" if dt.year == now.year else f" {dt.year}")
    return day_label(dt.date(), now.date()), f"{dt:%H:%M}", full


def when_text(ts, now=None):
    """«hoy a las 18:30», «mañana a las 09:00», «el lunes 14 dic a las 09:00»."""
    now = now or datetime.now()
    dt = datetime.fromtimestamp(ts)
    label, hhmm, full = when_parts(ts, now)
    if label == "Hoy":
        return f"hoy a las {hhmm}"
    if label == "Mañana":
        return f"mañana a las {hhmm}"
    return f"el {full} a las {hhmm}"


# ───────────────────────── entender ─────────────────────────
def _plain(s):
    """Minúsculas sin acentos, con la misma longitud (para poder volver a la frase original)."""
    return "".join(unicodedata.normalize("NFD", c)[0] for c in s.lower())


_DAY_RE = r"lunes|martes|miercoles|jueves|viernes|sabado|domingo"
_WEEKDAY = {"lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6}
_MONTH = {m[:3]: i + 1 for i, m in enumerate(["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"])}


class _Text:
    """La frase, de la que se van quitando las partes que ya se entendieron (fecha, hora, repetición); lo que queda es el mensaje."""

    def __init__(self, raw):
        self.raw = raw
        self.plain = _plain(raw)
        self.cut = []
        self.weekday = False

    def find(self, pattern):
        m = re.search(pattern, self.plain)
        if m and not any(a < m.end() and m.start() < b for a, b in self.cut):
            return m
        return None

    def take(self, m):
        self.cut.append((m.start(), m.end()))

    def message(self):
        keep, last = [], 0
        for a, b in sorted(self.cut):
            keep.append(self.raw[last:a])
            last = b
        keep.append(self.raw[last:])
        msg = " ".join("".join(keep).split())
        for _ in range(3):  # «recuérdame que…», «avísame de…», «mañana a las 9 de llamar…»
            m = re.match(r"(?:recuerda(?:me|lo|nos)?|recordarme|acuerda(?:me)?|avisa(?:me)?|recordatorio|que|de|para|a)\b\s*", _plain(msg))
            if not m or m.end() == 0:
                break
            msg = msg[m.end():]
        return msg.strip(" ,.;:-–—")


def _time_in(t):
    """(hora, minuto) de lo que parezca una hora: 18:30, 9:05, 7pm, 'a las 9', '8 de la noche'. None si no hay hora."""
    m = t.find(r"\b(?:a\s+las?\s+|a\s+la\s+)?(\d{1,2})[:.h](\d{2})\s*(am|pm|a\.m\.|p\.m\.)?(?:\s+de\s+la\s+(manana|tarde|noche|madrugada))?")
    if not m:
        m = t.find(r"\b(?:a\s+las?\s+|a\s+la\s+)(\d{1,2})()\s*(am|pm|a\.m\.|p\.m\.)?(?:\s+de\s+la\s+(manana|tarde|noche|madrugada))?")
    if not m:
        m = t.find(r"\b(\d{1,2})()\s*(am|pm|a\.m\.|p\.m\.)(?:\s+de\s+la\s+(manana|tarde|noche|madrugada))?")
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2) or 0)
    mer = (m.group(3) or "").replace(".", "")
    part = m.group(4) or ""
    if mm > 59 or hh > 24:
        return None
    if (mer == "pm" or part in ("tarde", "noche")) and hh < 12:
        hh += 12
    elif (mer == "am" or part in ("manana", "madrugada")) and hh == 12:
        hh = 0
    if hh > 23:
        return None
    t.take(m)
    return hh, mm


def _repeat_in(t):
    """(repetición, días) si dice «todos los días», «de lunes a viernes», «cada lunes y jueves», «cada mes»."""
    m = t.find(r"\b(?:todos\s+los\s+dias|cada\s+dia|diari[oa]s?|a\s+diario)\b")
    if m:
        t.take(m)
        return "daily", []
    m = t.find(r"\b(?:de\s+lunes\s+a\s+viernes|entre\s+semana|dias\s+laborables)\b")
    if m:
        t.take(m)
        return "weekdays", []
    m = t.find(rf"\b(?:todos\s+los|cada)\s+((?:{_DAY_RE})(?:\s*(?:,|y)\s*(?:{_DAY_RE}))*)\b")
    if m:
        t.take(m)
        days = sorted({_WEEKDAY[d] for d in re.findall(_DAY_RE, m.group(1))})
        return "weekly", days
    m = t.find(r"\b(?:cada\s+mes|mensual(?:es)?|todos\s+los\s+meses)\b")
    if m:
        t.take(m)
        return "monthly", []
    return "once", []


def _date_in(t, now):
    """La fecha que diga: hoy, mañana, pasado mañana, el lunes, 15/12, 15/12/2027, 2027-12-15, «el 15 de diciembre». None si no dice."""
    today = now.date()
    m = t.find(r"\b(\d{4})-(\d{2})-(\d{2})\b")
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            raise ValueError("esa fecha no existe")
        t.take(m)
        return d
    m = t.find(r"\b(?:el\s+)?(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")
    if m:
        day, mon = int(m.group(1)), int(m.group(2))
        year = int(m.group(3)) if m.group(3) else today.year
        year += 2000 if year < 100 else 0
        try:
            d = date(year, mon, day)
        except ValueError:
            raise ValueError("esa fecha no existe")
        if not m.group(3) and d < today:
            d = date(year + 1, mon, day)
        t.take(m)
        return d
    m = t.find(r"\b(?:el\s+)?(\d{1,2})\s+de\s+(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)(?:\s+(?:de|del)\s+(\d{4}))?\b")
    if m:
        year = int(m.group(3)) if m.group(3) else today.year
        try:
            d = date(year, _MONTH[m.group(2)[:3]], int(m.group(1)))
        except ValueError:
            raise ValueError("esa fecha no existe")
        if not m.group(3) and d < today:
            d = date(year + 1, d.month, d.day)
        t.take(m)
        return d
    m = t.find(r"\bpasado\s+manana\b")
    if m:
        t.take(m)
        return today + timedelta(days=2)
    m = t.find(r"\bmanana\b(?!\s+(?:por|en)\s+la\s+(?:manana|tarde|noche))")
    if m:
        t.take(m)
        return today + timedelta(days=1)
    m = t.find(r"\bhoy\b")
    if m:
        t.take(m)
        return today
    m = t.find(rf"\b(?:(?:el|este|proximo|el\s+proximo)\s+)?({_DAY_RE})\b")
    if m:
        t.take(m)
        t.weekday = True  # si ese día y hora ya pasaron (es hoy mismo), se pasa a la semana siguiente
        return today + timedelta(days=(_WEEKDAY[m.group(1)] - today.weekday()) % 7)
    return None


def parse_when(text, now=None):
    """Entiende una frase de recordatorio. Devuelve {"message", "when": datetime, "repeat", "days"}.
    Lanza ValueError con un texto para el usuario si falta la hora, el mensaje o ya pasó."""
    now = now or datetime.now()
    raw = " ".join(str(text or "").split())
    if not raw:
        raise ValueError("escribe qué quieres recordar y cuándo")
    t = _Text(raw)
    rel = t.find(r"\ben\s+(\d{1,3}|una|un|media|dos|tres|cinco|diez|quince)\s*(?:y\s+media\s+)?(minutos?|min|horas?|h|dias?)\b")
    if rel:
        words = {"una": 1, "un": 1, "dos": 2, "tres": 3, "cinco": 5, "diez": 10, "quince": 15}
        n = 0.5 if rel.group(1) == "media" else words.get(rel.group(1)) or int(rel.group(1))
        unit = rel.group(2)
        delta = timedelta(minutes=n) if unit.startswith("min") else timedelta(hours=n) if unit.startswith("h") else timedelta(days=n)
        t.take(rel)
        msg = t.message()
        if not msg:
            raise NeedsInfo("falta qué recordar")
        return {"message": msg, "when": (now + delta).replace(second=0, microsecond=0), "repeat": "once", "days": []}
    repeat, days = _repeat_in(t)
    hm = _time_in(t)
    d = _date_in(t, now)
    msg = t.message()
    if not msg:
        raise NeedsInfo("falta qué recordar")
    if repeat == "once" and hm is None and d is None:
        raise NeedsInfo("dime cuándo: por ejemplo «mañana 9:30 llamar al banco» o «en 2 horas sacar la ropa»")
    if hm is None:  # dijo el día pero no la hora: se pregunta, no se pone una hora cualquiera
        raise NeedsInfo("¿a qué hora? Por ejemplo «a las 9:30»")
    hh, mm = hm
    if repeat != "once":
        first = datetime(now.year, now.month, now.day, hh, mm)
        return {"message": msg, "when": first, "repeat": repeat, "days": days, "dom": (d or now.date()).day}
    day = d or now.date()
    when = datetime(day.year, day.month, day.day, hh, mm)
    if when <= now:
        if d is None:
            when += timedelta(days=1)  # «a las 8» y ya pasaron: mañana
        elif t.weekday:
            when += timedelta(days=7)  # «el lunes 8:00» dicho un lunes a las 9: el siguiente
        else:
            raise ValueError("esa fecha y hora ya pasaron")
    return {"message": msg, "when": when, "repeat": "once", "days": []}
