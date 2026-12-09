"""«Buenos días»: clima (Open-Meteo, gratis y sin clave) + temporizadores, recordatorios, listas y vigilancias.
El resumen se arma con plantillas: no gasta tokens del modelo."""
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from nova.core import atomic, config

PLACE_PATH = Path.home() / ".local/share/asistente/place.json"
GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
CACHE_S = 20 * 60
_cache = {"key": None, "at": 0.0, "data": None}

WMO = {0: "despejado", 1: "mayormente despejado", 2: "parcialmente nublado", 3: "nublado", 45: "con niebla", 48: "con niebla",
       51: "con llovizna", 53: "con llovizna", 55: "con llovizna", 56: "con llovizna helada", 57: "con llovizna helada",
       61: "con lluvia ligera", 63: "con lluvia", 65: "con lluvia fuerte", 66: "con lluvia helada", 67: "con lluvia helada",
       71: "con nevada ligera", 73: "con nevada", 75: "con nevada fuerte", 77: "con granizo fino", 80: "con chubascos",
       81: "con chubascos", 82: "con chubascos fuertes", 85: "con chubascos de nieve", 86: "con chubascos de nieve",
       95: "con tormenta", 96: "con tormenta y granizo", 99: "con tormenta y granizo"}


def _get_json(url, params, timeout=6):
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), headers={"User-Agent": "asistente-nova"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ───────────────────────── ciudad ─────────────────────────
def geocode(city):
    d = _get_json(GEO_URL, {"name": city, "count": 1, "language": "es", "format": "json"})
    r = (d.get("results") or [None])[0]
    if not r:
        raise ValueError(f"no encuentro la ciudad «{city}»")
    label = ", ".join(x for x in (r.get("name"), r.get("admin1"), r.get("country")) if x)
    return {"name": label, "lat": r["latitude"], "lon": r["longitude"]}


def set_city(city):
    city = " ".join(str(city).split())[:80]
    if not city:
        raise ValueError("falta el nombre de la ciudad")
    place = geocode(city)
    PLACE_PATH.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_json(PLACE_PATH, place, ensure_ascii=False)
    _cache["key"] = None
    return place


def saved_place_name():
    """Nombre de la ciudad que Nova usa para el clima, SIN red: la guardada (place.json) o, si no hay, la de CITY en el .env. Vacío si no hay ninguna."""
    try:
        name = json.loads(PLACE_PATH.read_text(encoding="utf-8")).get("name", "")
        if name:
            return name
    except Exception:
        pass
    return config.CITY or ""


def get_place():
    try:
        p = json.loads(PLACE_PATH.read_text(encoding="utf-8"))
        if "lat" in p and "lon" in p:
            return p
    except Exception:
        pass
    if config.CITY:
        try:
            return set_city(config.CITY)
        except Exception:
            return None
    return None


# ───────────────────────── clima ─────────────────────────
def forecast(place):
    key = (round(place["lat"], 2), round(place["lon"], 2))
    if _cache["key"] == key and time.time() - _cache["at"] < CACHE_S:
        return _cache["data"]
    d = _get_json(FORECAST_URL, {
        "latitude": place["lat"], "longitude": place["lon"], "timezone": "auto", "forecast_days": 3,
        "current": "temperature_2m,apparent_temperature,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
    _cache.update(key=key, at=time.time(), data=d)
    return d


def _desc(code):
    return WMO.get(int(code), "variable")


def _rain(p):
    return f", con {round(p)} % de probabilidad de lluvia" if p is not None and p >= 20 else ""


def weather_text(day="today"):
    """Texto hablado del clima. Lanza ValueError si falta la ciudad y OSError si no hay red."""
    place = get_place()
    if not place:
        raise ValueError("no sé tu ciudad: dime «mi ciudad es Santiago» (o pon CITY en .env)")
    d = forecast(place)
    daily = d["daily"]
    city = place["name"].split(",")[0]
    if day == "tomorrow":
        i = 1
        return (f"Mañana en {city}: {_desc(daily['weather_code'][i])}, entre {round(daily['temperature_2m_min'][i])} y "
                f"{round(daily['temperature_2m_max'][i])} grados{_rain(daily['precipitation_probability_max'][i])}.")
    cur = d["current"]
    feels = round(cur["apparent_temperature"])
    now = round(cur["temperature_2m"])
    return (f"Ahora en {city} hay {now} grados{'' if feels == now else f' (sensación de {feels})'}, {_desc(cur['weather_code'])}. "
            f"Hoy, máxima de {round(daily['temperature_2m_max'][0])} y mínima de {round(daily['temperature_2m_min'][0])}"
            f"{_rain(daily['precipitation_probability_max'][0])}.")


# ───────────────────────── resumen ─────────────────────────
def greeting(now=None):
    h = (now or datetime.now()).hour
    return "Buenos días" if 5 <= h < 13 else "Buenas tardes" if 13 <= h < 20 else "Buenas noches"


def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def briefing(now=None):
    """Resumen del día con lo que Nova sabe de ti. Cada parte que falla se omite sin romper el resto."""
    from nova.features import notes
    from nova.ai import tools
    from nova.features import watches
    now = now or datetime.now()
    parts = [f"{greeting(now)}. Hoy es {config.fecha_es(now).rsplit(',', 1)[0]}."]
    try:
        parts.append(weather_text("today"))
    except ValueError as e:
        parts.append(str(e).capitalize() + ".")
    except Exception:
        parts.append("No pude consultar el clima ahora.")
    try:
        rems = notes.today_reminders(now)
        if rems:
            parts.append("Recordatorios de hoy: " + "; ".join(f"a las {t} {txt}" for t, txt in rems[:4]) + ".")
        else:
            parts.append("No tienes recordatorios para hoy.")
    except Exception:
        pass
    try:
        from nova.features import agenda
        cal = agenda.brief_text(now.timestamp())
        if cal:
            parts.append(cal)
    except Exception:
        pass
    try:
        timers = [t for t in tools._load() if t["fire_at"] > time.time()]
        if timers:
            parts.append(f"Tienes {_plural(len(timers), 'temporizador activo', 'temporizadores activos')}.")
    except Exception:
        pass
    try:
        pend = notes.pending_counts()
        if pend:
            parts.append("En tus listas: " + ", ".join(f"{n} en {name}" for name, n in pend.items()) + ".")
    except Exception:
        pass
    try:
        fired = [w for w in watches.recent_fired(3) if time.time() - w["fired_at"] < 86400]
        if fired:
            parts.append("Se cumplió lo que vigilabas: " + "; ".join(w["topic"] for w in fired) + ".")
        elif watches.count_active():
            parts.append(f"Sigo vigilando {_plural(watches.count_active(), 'cosa', 'cosas')} por ti.")
    except Exception:
        pass
    return " ".join(parts)
