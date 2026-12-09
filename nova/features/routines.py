"""Rutinas: «modos» definidos en un archivo TOML que ejecutan una lista de pasos sin llamar al modelo (0 tokens).

Los pasos pasan por tools.run_tool, así que se aplican las mismas listas blancas que a las órdenes del modelo.
Las rutinas las activas TÚ (voz, texto o botón); nunca el modelo ni una página web, por eso no se consideran contaminadas.
"""
import json
import os
import re
import shutil
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from nova.core import config
from nova.ai import tools
from nova.core.timeparse import parse_duration

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        tomllib = None

PATH = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "asistente" / "routines.toml"
EXAMPLE = config.BASE / "ejemplos" / "routines.example.toml"
STEP_GAP = 0.25     # pausa entre pasos para que las apps se abran en orden
MAX_WAIT = 30       # tope de un paso «esperar»
ICONS = {"camera", "region", "lock", "globe", "terminal", "folder", "music", "chart", "sun", "clock", "bolt",
         "timer", "sparkle", "volume", "search", "play", "chat", "sliders"}
COLORS = {"blue", "mauve", "pink", "teal", "green", "yellow", "peach", "red"}
_LEAD = re.compile(r"^\s*(?:\d+(?:[.,]\d+)?\s*(?:horas?|hr|h|minutos?|mins?|m|segundos?|segs?|s)?(?![a-záéíóúñ])\s*)+", re.I)
MEDIA = {"play", "pause", "play-pause", "next", "previous"}


@dataclass
class Step:
    label: str            # texto para mostrar: «abrir editor»
    tool: str             # nombre de herramienta, o «wait» / «say»
    args: dict = field(default_factory=dict)


@dataclass
class Routine:
    id: str
    name: str
    icon: str = "bolt"
    color: str = "mauve"
    phrases: list = field(default_factory=list)
    say: str = ""
    steps: list = field(default_factory=list)


@dataclass
class Result:
    done: list = field(default_factory=list)      # etiquetas de pasos hechos
    failed: list = field(default_factory=list)    # (etiqueta, motivo)
    cancelled: bool = False

    @property
    def ok(self):
        return not self.failed and not self.cancelled


def norm(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


# ───────────────────────── lectura del archivo ─────────────────────────
def compile_step(raw):
    """{'abrir': 'editor'} → Step. Lanza ValueError con un mensaje claro si el paso no es válido."""
    if not isinstance(raw, dict) or len(raw) != 1:
        raise ValueError("cada paso debe tener una sola clave, ej: { abrir = \"editor\" }")
    (key, val), = raw.items()

    def num(lo, hi):
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not lo <= val <= hi:
            raise ValueError(f"«{key}» debe ser un número entre {lo} y {hi}")
        return int(val)

    if key == "abrir":
        if not isinstance(val, str) or not val.strip():
            raise ValueError("«abrir» necesita el nombre de una app")
        return Step(f"abrir {val.strip()}", "open_app", {"name": val.strip()})
    if key == "brillo":
        return Step(f"brillo {num(0, 100)}%", "brightness", {"action": "set", "percent": num(0, 100)})
    if key == "volumen":
        return Step(f"volumen {num(0, 100)}%", "volume", {"action": "set", "percent": num(0, 100)})
    if key == "silenciar":
        if not isinstance(val, bool):
            raise ValueError("«silenciar» es true o false")
        return Step("silenciar" if val else "activar sonido", "volume", {"action": "mute" if val else "unmute"})
    if key == "media":
        if val not in MEDIA:
            raise ValueError(f"«media» debe ser uno de: {', '.join(sorted(MEDIA))}")
        return Step(f"música: {val}", "media", {"action": val})
    if key == "workspace":
        return Step(f"escritorio {num(1, 99)}", "hypr_workspace", {"number": num(1, 99)})
    if key == "temporizador":
        if not isinstance(val, str):
            raise ValueError("«temporizador» es un texto como \"25m Pomodoro\"")
        lead = _LEAD.match(val)  # solo cuenta la duración del principio: «25m Pomodoro, descansa 5 minutos» = 25 min
        secs, msg = parse_duration(lead.group(0)) if lead else (0, "")
        msg = val[lead.end():].strip(" -:,.") if lead else ""
        if secs <= 0:
            raise ValueError(f"no entiendo la duración de «{val}» (usa 25m, 1h30, 45s…)")
        return Step(f"temporizador {tools._fmt(secs)}", "set_timer", {"seconds": secs, "message": msg or "Temporizador"})
    if key == "esperar":
        return Step(f"esperar {num(1, MAX_WAIT)} s", "wait", {"seconds": num(1, MAX_WAIT)})
    if key == "decir":
        if not isinstance(val, str) or not val.strip():
            raise ValueError("«decir» necesita un texto")
        return Step("decir", "say", {"text": val.strip()})
    if key == "resumen":
        if val is not True:
            raise ValueError("«resumen» solo admite true")
        return Step("resumen del día", "briefing", {})
    if key == "musica":
        if not isinstance(val, str) or not val.strip():
            raise ValueError("«musica» necesita qué reproducir, ej: { musica = \"lofi\" }")
        return Step(f"música: {val.strip()}", "music", {"action": "play", "query": val.strip()})
    if key == "bloquear":
        if val is not True:
            raise ValueError("«bloquear» solo admite true")
        return Step("bloquear pantalla", "system_power", {"action": "lock"})
    if key == "caelestia":
        if not isinstance(val, str) or val.split()[:1] not in (["scheme"], ["wallpaper"], ["toggle"]):
            raise ValueError("«caelestia» solo admite: scheme, wallpaper, toggle")
        return Step(f"caelestia {val}", "caelestia_cmd", {"args": val})
    raise ValueError(f"paso desconocido «{key}» (abrir, brillo, volumen, silenciar, media, workspace, temporizador, "
                     f"esperar, decir, resumen, musica, bloquear, caelestia)")


def parse(text):
    """Texto TOML → (rutinas, problemas). Un paso inválido se descarta y se anota; el resto de la rutina sigue."""
    if tomllib is None:
        return [], ["Falta leer TOML: usa Python 3.11+ o instala «tomli» (pip install tomli)"]
    try:
        data = tomllib.loads(text)
    except Exception as e:
        return [], [f"routines.toml no es válido: {e}"]
    routines, problems = [], []
    for rid, body in data.items():
        if not isinstance(body, dict):
            problems.append(f"[{rid}] debe ser una sección con campos")
            continue
        name = str(body.get("nombre") or rid).strip()
        icon, color = body.get("icono", "bolt"), body.get("color", "mauve")
        if icon not in ICONS:
            problems.append(f"[{rid}] icono «{icon}» desconocido; uso «bolt»")
            icon = "bolt"
        if color not in COLORS:
            problems.append(f"[{rid}] color «{color}» desconocido; uso «mauve»")
            color = "mauve"
        phrases = body.get("frases", [name])
        phrases = [str(p) for p in phrases] if isinstance(phrases, list) else [str(phrases)]
        steps = []
        raw_steps = body.get("pasos", [])
        if not isinstance(raw_steps, list):
            problems.append(f"[{rid}] «pasos» debe ser una lista")
            raw_steps = []
        for i, raw in enumerate(raw_steps, 1):
            try:
                steps.append(compile_step(raw))
            except ValueError as e:
                problems.append(f"[{rid}] paso {i}: {e}")
        if not steps:
            problems.append(f"[{rid}] no tiene pasos válidos; la ignoro")
            continue
        routines.append(Routine(rid, name, icon, color, [p for p in phrases if norm(p).strip()],
                                str(body.get("decir", "")).strip(), steps))
    return routines, problems


_cache = {"mtime": None, "routines": [], "problems": []}


def ensure_file():
    """La primera vez deja el archivo de ejemplo en ~/.config/asistente/ para que lo edites."""
    if not PATH.exists() and EXAMPLE.exists():
        try:
            PATH.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(EXAMPLE, PATH)
        except OSError:
            pass


def load():
    """(rutinas, problemas). Se relee solo cuando el archivo cambia."""
    ensure_file()
    try:
        mtime = PATH.stat().st_mtime_ns
    except OSError:
        _cache.update(mtime=None, routines=[], problems=[])
        return [], []
    if mtime != _cache["mtime"]:
        try:
            routines, problems = parse(PATH.read_text(encoding="utf-8"))
        except OSError as e:
            routines, problems = [], [f"no pude leer {PATH}: {e}"]
        _cache.update(mtime=mtime, routines=routines, problems=problems)
    return _cache["routines"], _cache["problems"]


def get(rid):
    return next((r for r in load()[0] if r.id == rid), None)


# ───────────────────────── crear y borrar rutinas (por voz, con confirmación) ─────────────────────────
MAX_ROUTINES, MAX_STEPS, MAX_PHRASES = 20, 12, 5
_NUM_KEYS, _BOOL_KEYS = ("brillo", "volumen", "workspace", "esperar"), ("silenciar", "bloquear", "resumen")


def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", norm(name)).strip("_")[:24] or "rutina"


def _coerce(raw):
    """El modelo a veces manda «40» o «true» como texto: se pasan a número/booleano antes de validar."""
    if isinstance(raw, dict) and len(raw) == 1:
        (k, v), = raw.items()
        if isinstance(v, str):
            s = v.strip()
            if k in _NUM_KEYS and re.fullmatch(r"\d+(?:\.\d+)?", s):
                v = int(float(s))
            elif k in _BOOL_KEYS and s.lower() in ("true", "false"):
                v = s.lower() == "true"
        return {k: v}
    return raw


def find(ref):
    n = norm(str(ref)).strip()
    return next((x for x in load()[0] if x.id == n or norm(x.name).strip() == n or x.id == slug(ref)), None)


def plan(name, steps, phrases=None, icon="bolt", color="mauve", say=""):
    """Valida TODO antes de tocar el archivo. → dict con lo que se guardaría. Lanza ValueError con el motivo si algo no vale."""
    name = " ".join(str(name or "").split())[:40]
    if not name:
        raise ValueError("falta el nombre de la rutina")
    if not isinstance(steps, list) or not steps:
        raise ValueError("faltan los pasos")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"demasiados pasos (máximo {MAX_STEPS})")
    raws, labels, errors = [], [], []
    for i, raw in enumerate(steps, 1):
        raw = _coerce(raw)
        try:
            labels.append(compile_step(raw).label)
            raws.append(raw)
        except ValueError as e:
            errors.append(f"paso {i}: {e}")
    if errors:
        raise ValueError("; ".join(errors))
    rid = slug(name)
    current = load()[0]
    replaces = any(x.id == rid for x in current)
    if not replaces and len(current) >= MAX_ROUTINES:
        raise ValueError(f"ya hay {MAX_ROUTINES} rutinas: borra alguna")
    good = []
    for p in (phrases if isinstance(phrases, list) else []) or []:
        p = " ".join(str(p).split())[:50]
        if len(norm(p).split()) >= 2 and len(norm(p)) >= 8 and p.lower() not in good:  # una sola palabra («hola») secuestraría la conversación
            good.append(p.lower())
    good = good[:MAX_PHRASES] or [f"modo {name.lower()}"]
    for x in current:
        if x.id != rid:
            clash = next((p for p in good if norm(p).strip() in {norm(q).strip() for q in x.phrases}), None)
            if clash:
                raise ValueError(f"la frase «{clash}» ya activa la rutina «{x.name}»")
    return {"id": rid, "name": name, "phrases": good, "steps": raws, "labels": labels, "replaces": replaces, "say": " ".join(str(say or "").split())[:120],
            "icon": icon if icon in ICONS else "bolt", "color": color if color in COLORS else "mauve"}


def _val(v):
    return "true" if v is True else "false" if v is False else str(v) if isinstance(v, (int, float)) else json.dumps(str(v), ensure_ascii=False)


def _section_text(p):
    lines = [f"[{p['id']}]", f"nombre = {json.dumps(p['name'], ensure_ascii=False)}", f'icono = "{p["icon"]}"', f'color = "{p["color"]}"',
             "frases = [" + ", ".join(json.dumps(x, ensure_ascii=False) for x in p["phrases"]) + "]"]
    if p["say"]:
        lines.append(f"decir = {json.dumps(p['say'], ensure_ascii=False)}")
    lines.append("pasos = [")
    for raw in p["steps"]:
        (k, v), = raw.items()
        lines.append(f"  {{ {k} = {_val(v)} }},")
    lines.append("]")
    return "\n".join(lines)


def _remove_section(text, rid):
    lines = text.split("\n")
    start = next((i for i, ln in enumerate(lines) if ln.strip() == f"[{rid}]"), None)
    if start is None:
        return text
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"^\s*\[[^\]]+\]\s*$", lines[i])), len(lines))
    while start > 0 and not lines[start - 1].strip():  # también los renglones en blanco que la separaban de la anterior
        start -= 1
    return "\n".join(lines[:start] + lines[end:]).rstrip("\n") + "\n"


def _write(text):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_name(PATH.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, PATH)
    _cache["mtime"] = None


def create(p):
    """Guarda (o reemplaza) la rutina del plan. El archivo se valida ya con la rutina dentro: si no se lee bien, no se escribe."""
    ensure_file()
    try:
        text = PATH.read_text(encoding="utf-8")
    except OSError:
        text = ""
    if p["replaces"]:
        text = _remove_section(text, p["id"])
    new = (text.rstrip("\n") + "\n\n" if text.strip() else "") + _section_text(p) + "\n"
    items, problems = parse(new)
    if not any(x.id == p["id"] for x in items) or any(f"[{p['id']}]" in pr for pr in problems):
        raise ValueError("no pude escribir esa rutina de forma segura")
    if PATH.exists():
        shutil.copyfile(PATH, PATH.with_name(PATH.name + ".bak"))
    _write(new)


def delete(ref):
    """Borra una rutina por nombre o id. → su nombre. Lanza ValueError si no existe."""
    r = find(ref)
    if r is None:
        raise ValueError("no encuentro esa rutina")
    if PATH.exists():
        shutil.copyfile(PATH, PATH.with_name(PATH.name + ".bak"))
    _write(_remove_section(PATH.read_text(encoding="utf-8"), r.id))
    return r.name


# ───────────────────────── reconocer la frase ─────────────────────────
QUESTION_RE = re.compile(r"^(que|cual|cuales|como|cuando|donde|por que|para que|quien|cuantos?)\b")
NEGATION_RE = re.compile(r"\b(no|desactiva\w*|termina\w*|apaga\w*|cancela\w*|quita\w*|deten\w*|sal|salir|salgo|crea\w*|borra\w*|elimina\w*|guarda\w*|haz|hazme|arma\w*)\b")
LIST_RE = re.compile(r"\b(que|cuales|dime|lista\w*|muestra\w*|tengo)\b.*\b(rutinas?|modos)\b|^(rutinas|modos)$")


# Palabras de cortesía que pueden rodear la frase de una rutina sin cambiar lo que pides: «nova, ponte en modo estudio ya», «activa el modo noche por favor».
# Cualquier OTRA palabra alrededor («pausa la canción», «voy a jugar con mis amigos») significa que dijiste otra cosa: eso lo decide Nova o el modelo.
POLITE = frozenset("nova por favor gracias activa activar pon ponme ponte poner inicia iniciar empieza empezar ejecuta ejecutar lanza lanzar quiero quisiera "
                   "en el la los las un una modo rutina ya ahora de del me te se vamos a al entra entrar cambia cambiar pasa pasar".split())


def match(text):
    """Frase del usuario → Routine, o None si no es una orden de rutina (entonces la atiende Nova o el modelo).
    Reglas prudentes: la frase debe aparecer entera, sin preguntas ni negaciones, y a su alrededor solo palabras de cortesía (POLITE)."""
    n = norm(text).strip(" ¿?¡!.,;:")
    if not n or QUESTION_RE.match(n) or NEGATION_RE.search(n):
        return None
    best, best_len = None, 0
    for r in load()[0]:
        for p in r.phrases:
            pn = norm(p).strip()
            if not pn or len(pn) <= best_len:
                continue
            for m in re.finditer(rf"\b{re.escape(pn)}\b", n):
                around = (n[:m.start()] + " " + n[m.end():]).replace(",", " ").split()
                if len(around) <= 5 and all(w in POLITE for w in around):
                    best, best_len = r, len(pn)
                    break
    return best


_FILLER = re.compile(r"^(?:(?:nova|por favor|activa|activar|pon|ponme|ponte|inicia|empieza|ejecuta|lanza|quiero),?\s+)+")


def says_exactly(routine, text):
    """¿Lo que dijiste ES la frase de la rutina (con «nova», «por favor», «activa»…)? Si solo aparece dentro de otra orden, no."""
    n = norm(text).strip(" ¿?¡!.,;:")
    n = re.sub(r",?\s+(?:por favor|nova)$", "", _FILLER.sub("", n)).strip()
    return any(norm(p).strip() == n for p in routine.phrases)


def list_query(text):
    """«¿qué rutinas tienes?» → frase con la lista, o None si no es esa pregunta."""
    n = norm(text).strip(" ¿?¡!.,;:")
    if not LIST_RE.search(n):
        return None
    routines, _ = load()
    if not routines:
        return "No tengo rutinas todavía. Se definen en el archivo routines.toml de tu carpeta de configuración."
    names = [f"{r.name.lower()}" for r in routines]
    return "Tengo estas rutinas: " + ", ".join(names[:-1]) + (" y " if len(names) > 1 else "") + names[-1] + "."


# ───────────────────────── ejecución ─────────────────────────
def run(routine, say=lambda t: None, cancel=None, on_step=None, runner=None, sleep=time.sleep):
    """Ejecuta los pasos en orden. Un paso que falla se anota y la rutina sigue con los demás."""
    runner = runner or tools.run_tool
    res = Result()
    if routine.say:
        say(routine.say)
    for i, st in enumerate(routine.steps):
        if cancel is not None and cancel.is_set():
            res.cancelled = True
            break
        if i:
            sleep(STEP_GAP)
        if on_step:
            on_step(st.label)
        if st.tool == "say":
            say(st.args["text"])
            res.done.append(st.label)
        elif st.tool == "wait":
            end = time.time() + st.args["seconds"]
            while time.time() < end and not (cancel is not None and cancel.is_set()):
                sleep(min(0.2, max(0.0, end - time.time())))
            res.done.append(st.label)
        else:
            import json
            if st.tool == "briefing":  # el resumen lo dice la rutina; no es una herramienta del modelo
                from nova.features import briefing
                say(briefing.briefing())
                res.done.append(st.label)
                continue
            out = runner(st.tool, json.dumps(st.args))
            if out.startswith(tools.BAD_RESULT):
                res.failed.append((st.label, out))
            else:
                res.done.append(st.label)
    return res


def summary(routine, res):
    """Texto para el chat y la voz tras ejecutar una rutina."""
    if res.cancelled:
        return f"{routine.name}: interrumpida."
    if not res.failed:
        return f"{routine.name}: listo ({len(res.done)} pasos)."
    bad = "; ".join(f"{lbl}" for lbl, _ in res.failed)
    return f"{routine.name}: hecho, pero falló: {bad}."
