"""Duraciones escritas a mano («7m té», «1h30 horno», «45s», «10 pasta»). Sin dependencias de Qt."""
import re

_UNITS = {"h": 3600, "hr": 3600, "hora": 3600, "horas": 3600, "m": 60, "min": 60, "mins": 60, "minuto": 60,
          "minutos": 60, "s": 1, "seg": 1, "segs": 1, "segundo": 1, "segundos": 1}
_DUR = re.compile(r"(\d+(?:[.,]\d+)?)\s*(horas?|hr|h|minutos?|mins?|m|segundos?|segs?|s)?(?![a-záéíóúñ])")


def parse_duration(text):
    """«7m té», «1h30 horno», «45s», «10 pasta» → (segundos, mensaje). Un número solo cuenta como minutos."""
    t, total, out, last = text.lower().strip(), 0.0, [], 0
    for m in _DUR.finditer(t):
        total += float(m.group(1).replace(",", ".")) * _UNITS[m.group(2) or "m"]
        out.append(t[last:m.start()])
        last = m.end()
    out.append(t[last:])
    msg = re.sub(r"^\W*(para|de|por)\b\s*", "", " ".join(" ".join(out).split()).strip(" -:,."))
    return int(total), msg
