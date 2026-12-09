"""Qué reproductor de música usa la persona: los que Nova detecta (instalados y sonando) y uno elegido a mano.

Nova ya controla CUALQUIER reproductor que suene (MPRIS, vía playerctl). Esto añade cuál es «el tuyo»:
  · el botón de música de la pestaña Control lo abre (antes siempre abría Spotify),
  · «abre mi reproductor» lo abre,
  · play/pausa/siguiente se aplican a ese reproductor primero (si está abierto; si no, al que suene).
La elección se guarda en las preferencias de la ventana (ui.json). Sin elegir, se usa Spotify si está instalado, y si no el primero que haya.
"""
import os
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from nova.ui import uiprefs

# (clave, etiqueta, comandos candidatos, nombre MPRIS): reproductores conocidos, para reconocerlos aunque estén cerrados
KNOWN = (
    ("spotify", "Spotify", ("spotify", "spotify-launcher"), "spotify"),
    ("rhythmbox", "Rhythmbox", ("rhythmbox",), "rhythmbox"),
    ("lollypop", "Lollypop", ("lollypop",), "Lollypop"),
    ("strawberry", "Strawberry", ("strawberry",), "strawberry"),
    ("clementine", "Clementine", ("clementine",), "clementine"),
    ("elisa", "Elisa", ("elisa",), "elisa"),
    ("amberol", "Amberol", ("amberol",), "amberol"),
    ("audacious", "Audacious", ("audacious",), "audacious"),
    ("deadbeef", "DeaDBeeF", ("deadbeef",), "deadbeef"),
    ("quodlibet", "Quod Libet", ("quodlibet",), "quodlibet"),
    ("sayonara", "Sayonara", ("sayonara",), "sayonara"),
    ("g4music", "G4Music", ("g4music",), "g4music"),
    ("tauon", "Tauon Music Box", ("tauon",), "tauon"),
    ("vlc", "VLC", ("vlc",), "vlc"),
    ("cider", "Cider", ("cider",), "cider"),
    ("tidal-hifi", "Tidal", ("tidal-hifi",), "tidal-hifi"),
    ("youtube-music", "YouTube Music", ("youtube-music", "youtube-music-desktop-app"), "youtube-music"),
    ("feishin", "Feishin", ("feishin",), "feishin"),
)
BROWSERS = {"firefox": "Firefox", "chromium": "Chromium", "chrome": "Chrome", "google-chrome": "Chrome", "brave": "Brave", "vivaldi": "Vivaldi",
            "opera": "Opera", "librewolf": "LibreWolf", "zen": "Zen", "edge": "Edge", "microsoft-edge": "Edge"}
GENERIC = {"reproductor", "mi reproductor", "reproductor de musica", "el reproductor", "reproductor de audio", "musica", "mi musica", "el reproductor de musica"}
MANUAL_NAME = re.compile(r"^[A-Za-z0-9._+-]{1,60}$")


@dataclass
class Player:
    key: str
    label: str
    cmd: str = ""      # cómo abrirlo
    mpris: str = ""    # nombre MPRIS (playerctl -p); vacío = no se sabe
    running: bool = False
    status: str = ""   # Playing / Paused / Stopped
    manual: bool = False

    def pref(self):
        return {"label": self.label, "cmd": self.cmd, "mpris": self.mpris, "manual": self.manual}


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _run(cmd, timeout=2.0):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def base_name(mpris):
    return re.sub(r"\.instance\d+$", "", mpris or "")


def mpris_running():
    """[(nombre MPRIS completo, estado)] de los reproductores abiertos ahora (vacío sin playerctl)."""
    if not shutil.which("playerctl"):
        return []
    out = []
    for name in _run(["playerctl", "-l"]).split():
        out.append((name, _run(["playerctl", "-p", name, "status"]).strip()))
    return out


def _clean_exec(execline):
    """Exec= de un .desktop sin los códigos %u %F… ni @@u de flatpak."""
    try:
        parts = shlex.split(execline or "")
    except ValueError:
        return ""
    keep = [p for p in parts if not re.fullmatch(r"%[a-zA-Z]|@@[a-zA-Z]?", p)]
    return shlex.join(keep)


def _desktop_players():
    """Aplicaciones de música instaladas según sus .desktop (categorías Audio/Music + Player)."""
    try:
        from nova.system import apps
        index = apps.index()
    except Exception:
        return []
    out = []
    for a in index:
        cats = {c for c in (a.get("categories") or "").split(";") if c}
        if "Player" in cats and ({"Audio", "Music"} & cats):
            cmd = _clean_exec(a.get("exec", ""))
            stem = a["id"].removesuffix(".desktop").split(".")[-1]
            if cmd:
                out.append(Player(key=_norm(stem) or _norm(a["name"]), label=a["name"], cmd=cmd, mpris=stem.lower()))
    return out


def _same(base, p):
    n = _norm(base)
    return bool(n) and n in {_norm(p.key), _norm(p.mpris), _norm(os.path.basename(p.cmd.split()[0])) if p.cmd else ""}


def detect():
    """Todo lo que se puede elegir: reproductores conocidos instalados, apps de música de tu sistema y lo que está sonando/abierto ahora."""
    found = []
    for key, label, cmds, mpris in KNOWN:
        cmd = next((c for c in cmds if shutil.which(c)), None)
        if cmd:
            found.append(Player(key, label, cmd, mpris))
    for p in _desktop_players():
        if not any(_same(p.key, q) or _same(p.mpris, q) for q in found):
            found.append(p)
    for name, status in mpris_running():
        base = base_name(name)
        hit = next((p for p in found if _same(base, p)), None)
        if hit:
            hit.running, hit.status, hit.mpris = True, status, base
            continue
        browser = BROWSERS.get(base.lower())
        cmd = base.lower() if shutil.which(base.lower()) else ""
        found.append(Player(key=_norm(base), label=(f"{browser} (navegador)" if browser else base), cmd=cmd, mpris=base, running=True, status=status))
    found.sort(key=lambda p: (p.status != "Playing", not p.running, p.label.lower()))  # sonando, luego abiertos, luego instalados
    return found


# ───────────────────────── lo elegido ─────────────────────────
def chosen():
    """Lo que la persona eligió (dict con label/cmd/mpris) o None si usa el modo automático."""
    d = uiprefs.get("music_player")
    return d if isinstance(d, dict) and d.get("label") else None


def _who():
    """Quién pidió el cambio (para el registro: si el reproductor «se desconfigura», se sabrá por dónde fue)."""
    import inspect
    frames = [f for f in inspect.stack()[2:7] if not f.filename.endswith("players.py")]
    return " ← ".join(f"{Path(f.filename).name}:{f.function}" for f in frames[:3]) or "?"


def set_chosen(p):
    pref = p.pref() if isinstance(p, Player) else dict(p)
    uiprefs.set(music_player=pref)
    print(f"  🎵 reproductor elegido: {pref.get('label')} ({_who()})", flush=True)


def clear():
    uiprefs.set(music_player=None)
    print(f"  🎵 reproductor → modo automático ({_who()})", flush=True)


def effective():
    """Lo elegido o, sin elegir, Spotify si está instalado y si no el primer reproductor conocido. None si no hay ninguno."""
    c = chosen()
    if c:
        return c
    for key, label, cmds, mpris in KNOWN:
        cmd = next((x for x in cmds if shutil.which(x)), None)
        if cmd:
            return {"label": label, "cmd": cmd, "mpris": mpris, "manual": False}
    return None


def tile_label():
    e = effective()
    return e["label"] if e else "Música"


def launch_command():
    e = effective()
    return e["cmd"] if e and e.get("cmd") else None


def mpris_args():
    """Argumentos de playerctl para apuntar al reproductor elegido SI está abierto; si no, vacío (el que suene, como siempre)."""
    c = chosen()
    if not c or not c.get("mpris") or not shutil.which("playerctl"):
        return []
    for name in _run(["playerctl", "-l"]).split():
        if base_name(name).lower() == c["mpris"].lower():
            return ["-p", name]
    return []


# peticiones que no nombran una canción: «pon música», «pon algo», «mi música»… → se le da al play de TU reproductor
GENERIC_QUERY = {"musica", "mi musica", "algo", "algo de musica", "lo que sea", "cualquier cosa", "cualquier musica", "mis canciones", "mi lista",
                 "mi playlist", "mis favoritas", "mis favoritos", "mi biblioteca"}


def is_generic_query(q):
    n = re.sub(r"\s+", " ", _norm_words(q)).strip()
    return not n or n in GENERIC_QUERY


def _norm_words(s):
    import unicodedata
    s = unicodedata.normalize("NFD", (s or "").lower())
    return re.sub(r"[^a-z0-9 ]+", " ", "".join(c for c in s if unicodedata.category(c) != "Mn"))


def ensure_open(timeout=12.0):
    """Argumentos de playerctl para el reproductor elegido, abriéndolo si hace falta y esperando a que aparezca. [] si no se pudo."""
    args = mpris_args()
    if args:
        return args
    c = chosen()
    if not c or not c.get("cmd") or not c.get("mpris"):
        return []
    try:
        subprocess.Popen(shlex.split(c["cmd"]), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except (OSError, ValueError):
        return []
    end = time.time() + timeout
    while time.time() < end:
        time.sleep(0.5)
        args = mpris_args()
        if args:
            time.sleep(0.8)  # recién abierto aún no atiende órdenes
            return args
    return []


# ───────────────────────── elegir ─────────────────────────
def validate_manual(cmd, mpris=""):
    """Comando escrito a mano → (ok, mensaje, Player). Debe existir en tu sistema; el nombre MPRIS por defecto es el del programa."""
    cmd = (cmd or "").strip()
    if not cmd:
        return False, "Escribe el comando con el que se abre tu reproductor.", None
    try:
        parts = shlex.split(cmd)
    except ValueError:
        return False, "Hay unas comillas sin cerrar en el comando.", None
    exe = parts[0]
    if not (shutil.which(exe) or (os.path.isabs(exe) and os.access(exe, os.X_OK))):
        return False, f"No encuentro «{exe}» en tu sistema. Escribe el comando tal como lo usarías en una terminal.", None
    name = os.path.basename(exe)
    mp = (mpris or "").strip() or name
    label = name[:1].upper() + name[1:]
    return True, "", Player(key=_norm(name), label=label, cmd=cmd, mpris=mp, manual=True)


def choose_by_name(name):
    """Para el asistente (voz/chat): elige entre lo DETECTADO por su nombre, o un programa instalado dicho por su nombre (sin argumentos).
    Nunca acepta un comando arbitrario: para eso está el campo manual de Ajustes."""
    q = _norm(name)
    if not q:
        return False, "No me dijiste cuál reproductor.", None
    players = detect()
    hit = next((p for p in players if q in {_norm(p.key), _norm(p.label), _norm(p.mpris)}), None)
    if not hit:
        hit = next((p for p in players if q in _norm(p.label) or _norm(p.label) in q), None)
    if hit:
        set_chosen(hit)
        return True, f"Listo: tu reproductor es {hit.label}.", hit
    if MANUAL_NAME.match(name.strip()) and shutil.which(name.strip()):
        ok, _, p = validate_manual(name.strip())
        if ok:
            set_chosen(p)
            return True, f"Listo: tu reproductor es {p.label}.", p
    seen = ", ".join(p.label for p in players) or "ninguno"
    return False, (f"No detecté un reproductor llamado {name.strip()}. Veo: {seen}. "
                   "Si usas otro, escríbelo en ⚙ Ajustes → Reproductor de música (comando manual)."), None


def describe(players=None):
    """Texto corto con lo detectado y lo elegido, para el asistente."""
    players = detect() if players is None else players
    eff = chosen()
    lines = [f"{p.label}" + (" (sonando)" if p.status == "Playing" else " (abierto)" if p.running else "") for p in players]
    cur = (f"Tu reproductor: {eff['label']}." if eff else f"Sin elegir (uso {tile_label()}).")
    return cur + " Detectados: " + (", ".join(lines) if lines else "ninguno") + "."
