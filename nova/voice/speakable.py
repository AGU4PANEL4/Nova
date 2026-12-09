"""Texto → texto «hablable»: pasa a palabras lo que el sintetizador lee mal (fechas, horas, unidades, dinero, marcadores, siglas) para que SUENE natural
con cualquier voz. Ejemplos: «5 km/h» → «5 kilómetros por hora» (si no, dice «ka-eme barra hache»), «06/12/2026» → «6 de diciembre de 2026», «3:30 p. m.»
→ «las 3 y 30 de la tarde», «Ganó 3-1» → «Ganó 3 a 1», «22°C» → «22 grados», «$100» → «100 pesos».

Solo se toca lo que se reconoce con seguridad; el resto del texto queda igual. El texto que se VE en el chat no cambia: esto solo se aplica a lo que se habla.
"""
import re

MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")
_NUM = r"\d+(?:[.,]\d+)?"


def _is_one(num):
    return num.strip() in ("1", "1,0", "1.0")


# ───────── fechas (siempre con año: «3-1» es un marcador y «6/12» podría ser una fracción)
def _valid(d, m):
    return 1 <= d <= 31 and 1 <= m <= 12


def _date_dmy(m):
    d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
    return f"{d} de {MONTHS[mo - 1]} de {y if len(y) == 4 else '20' + y}" if _valid(d, mo) else m.group(0)


def _date_iso(m):
    y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
    return f"{d} de {MONTHS[mo - 1]} de {y}" if _valid(d, mo) else m.group(0)


_END = r"(?![\d/-])(?![.,]\d)"  # no sigue otra cifra ni un decimal (pero sí vale un punto de fin de frase)
_ISO = re.compile(rf"(?<![\d/-])(20\d\d|19\d\d)-(\d\d)-(\d\d){_END}")
_DMY = re.compile(rf"(?<![\d/.,-])(\d{{1,2}})[/-](\d{{1,2}})[/-](\d{{4}}|\d{{2}}){_END}")


# ───────── horas
def _time(m):
    pre, h, mi, suf = m.group(1) or "", int(m.group(2)), int(m.group(3)), (m.group(4) or "").lower()
    if h > 23 or mi > 59 or (suf and h > 12):
        return m.group(0)
    period = {"a": " de la mañana", "p": " de la tarde" if (h < 8 or h == 12) else " de la noche"}.get(suf, "")
    pre = re.sub(r"\blas?\b(\s*)$", "la " if h == 1 else "las ", pre, flags=re.I) if pre.strip() else ("la " if h == 1 else "las ")
    return f"{pre}{'una' if h == 1 else h}{f' y {mi}' if mi else ''}{period}"


_TIME = re.compile(r"(?<![\d:])((?:(?:a|de|hasta|desde|sobre|para|antes de|después de|despues de) )?las?\s+)?(\d{1,2}):(\d{2})(?!:\d)(?:\s?([ap])\.?\s?m\.?)?(?!\d)", re.I)

# ───────── unidades (solo detrás de un número)
UNITS = (  # (patrón, singular, plural)
    (r"km\s?/\s?h|kph", "kilómetro por hora", "kilómetros por hora"),
    (r"m\s?/\s?s", "metro por segundo", "metros por segundo"),
    (r"°\s?C|º\s?C|grados? C", "grado", "grados"),
    (r"°\s?F|º\s?F", "grado Fahrenheit", "grados Fahrenheit"),
    (r"km", "kilómetro", "kilómetros"), (r"cm", "centímetro", "centímetros"), (r"mm", "milímetro", "milímetros"),
    (r"kg", "kilo", "kilos"), (r"mg", "miligramo", "miligramos"), (r"ml", "mililitro", "mililitros"),
    (r"GB", "gigabyte", "gigabytes"), (r"MB", "megabyte", "megabytes"), (r"KB", "kilobyte", "kilobytes"), (r"TB", "terabyte", "terabytes"),
    (r"GHz", "gigahercio", "gigahercios"), (r"MHz", "megahercio", "megahercios"), (r"kW", "kilovatio", "kilovatios"),
    (r"min", "minuto", "minutos"), (r"seg", "segundo", "segundos"),
    (r"m", "metro", "metros"), (r"g", "gramo", "gramos"), (r"l", "litro", "litros"), (r"h", "hora", "horas"), (r"s", "segundo", "segundos"),
    (r"°", "grado", "grados"), (r"º", "grado", "grados"),
)
_UNIT_RX = [(re.compile(rf"(?<![\w.,])({_NUM})\s?(?:{pat})(?![\w/°º²³])", re.I if pat in ("min", "seg") else 0), s, p) for pat, s, p in UNITS]


def _units(text):
    for rx, sing, plur in _UNIT_RX:
        text = rx.sub(lambda m, s=sing, p=plur: f"{m.group(1)} {s if _is_one(m.group(1)) else p}", text)
    return text


# ───────── dinero
def _money(text, dollar_word):
    text = re.sub(rf"(?<![\w])(?:US\$|USD\s?\$?)\s?({_NUM})", lambda m: f"{m.group(1)} {'dólar' if _is_one(m.group(1)) else 'dólares'}", text)
    text = re.sub(rf"({_NUM})\s?(?:US\$|USD)\b", lambda m: f"{m.group(1)} {'dólar' if _is_one(m.group(1)) else 'dólares'}", text)
    text = re.sub(rf"€\s?({_NUM})|({_NUM})\s?€", lambda m: f"{m.group(1) or m.group(2)} {'euro' if _is_one(m.group(1) or m.group(2)) else 'euros'}", text)
    text = re.sub(rf"\$\s?({_NUM})", lambda m: f"{m.group(1)} {dollar_word[:-1] if _is_one(m.group(1)) and dollar_word.endswith('s') else dollar_word}", text)
    return text


# ───────── marcadores y rangos
_RANGE = re.compile(r"(?<![\d.,/:-])(\d{1,3})\s?-\s?(\d{1,3})(?![\d/:-])(?![.,]\d)")
_YEARS = re.compile(r"(?<![\d.,/:-])((?:19|20)\d\d)\s?-\s?((?:19|20)\d\d)(?![\d/:-])(?![.,]\d)")

ABBREV = (  # (patrón, reemplazo)
    (r"\bEE\.?\s?UU\.?", "Estados Unidos"), (r"\bSr\.", "señor"), (r"\bSra\.", "señora"), (r"\bSres\.", "señores"), (r"\bDr\.", "doctor"), (r"\bDra\.", "doctora"),
    (r"\betc\.", "etcétera"), (r"\bp\.\s?ej\.", "por ejemplo"), (r"\bvs\.?(?=\s)", "contra"), (r"\baprox\.", "aproximadamente"), (r"\bmáx\.", "máximo"),
    (r"\bmín\.", "mínimo"), (r"\bn\.º\s?(?=\d)", "número "), (r"\bNº\s?(?=\d)", "número "), (r"\bc/u\b", "cada uno"),
)
_ABBREV = [(re.compile(p, re.I if p.startswith(r"\bvs") else 0), r) for p, r in ABBREV]


def speakable(text, dollar_word="pesos"):
    """Devuelve `text` listo para sintetizar."""
    if not text:
        return text
    text = _ISO.sub(_date_iso, text)
    text = _TIME.sub(_time, text)
    text = _DMY.sub(_date_dmy, text)
    text = _money(text, dollar_word)
    text = _units(text)
    text = _YEARS.sub(lambda m: f"{m.group(1)} a {m.group(2)}", text)
    text = _RANGE.sub(lambda m: f"{m.group(1)} a {m.group(2)}", text)
    for rx, rep in _ABBREV:
        text = rx.sub(rep, text)
    text = re.sub(r"\s*&\s*", " y ", text)
    text = re.sub(r"\s*(?:->|→|⇒)\s*", ", ", text)
    return re.sub(r"[ \t]{2,}", " ", text)
