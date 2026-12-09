"""Buscar y abrir archivos por voz: «abre el PDF que descargué ayer», «busca mi contrato de arriendo en mis archivos», «abre el último archivo que descargué».

Todo local y sin modelo. Se mira por nombre (sin acentos ni mayúsculas, con raíces), por tipo (pdf, foto, video…) y por fecha (hoy, ayer, esta semana…)
dentro de tus carpetas de siempre (Documentos, Descargas, Escritorio, Imágenes, Vídeos, Música y tu carpeta personal hasta 3 niveles, sin carpetas
ocultas ni de programación como node_modules o venv). Abrir usa `xdg-open` y solo abre archivos de tu carpeta personal que no sean programas ni guiones.
"""
import os
import re
import shutil
import subprocess
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

MAX_DEPTH, TIME_BUDGET, MAX_FILES = 3, 3.0, 250_000
SKIP_DIRS = {"node_modules", "__pycache__", "venv", ".venv", "site-packages", "target", "build", "dist", "snap", "steamapps", "proc", "Trash", "go", "cargo"}
PARTIAL = (".part", ".crdownload", ".download", ".opdownload", ".aria2", ".!qb", ".partial", ".ytdl", ".tmp")
BLOCKED_EXT = {".sh", ".bash", ".zsh", ".fish", ".desktop", ".appimage", ".run", ".bin", ".exe", ".bat", ".cmd", ".jar", ".com", ".scr", ".msi",
               ".py", ".pl", ".rb", ".js", ".ps1", ".vbs", ".lnk", ".service", ".timer"}
KINDS = {
    "pdf": (".pdf",),
    "documento": (".doc", ".docx", ".odt", ".txt", ".md", ".rtf", ".pdf"),
    "hoja": (".xls", ".xlsx", ".ods", ".csv"),
    "presentacion": (".ppt", ".pptx", ".odp"),
    "imagen": (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".heic"),
    "video": (".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v"),
    "audio": (".mp3", ".flac", ".ogg", ".wav", ".m4a", ".opus", ".aac"),
    "comprimido": (".zip", ".tar", ".gz", ".xz", ".7z", ".rar", ".bz2", ".zst"),
}
# palabra que dice el usuario → tipo
KIND_WORDS = {"pdf": "pdf", "pdfs": "pdf", "documento": "documento", "documentos": "documento", "word": "documento", "texto": "documento",
              "hoja": "hoja", "hojas": "hoja", "excel": "hoja", "planilla": "hoja", "planillas": "hoja", "calculo": "hoja", "presentacion": "presentacion",
              "presentaciones": "presentacion", "diapositivas": "presentacion", "powerpoint": "presentacion", "foto": "imagen", "fotos": "imagen",
              "imagen": "imagen", "imagenes": "imagen", "captura": "imagen", "capturas": "imagen", "screenshot": "imagen", "screenshots": "imagen",
              "video": "video", "videos": "video", "pelicula": "video", "peliculas": "video", "cancion": "audio", "canciones": "audio",
              "musica": "audio", "audio": "audio", "audios": "audio", "zip": "comprimido", "comprimido": "comprimido", "comprimidos": "comprimido"}
ANY_WORDS = {"archivo", "archivos", "fichero", "ficheros"}
_STOP = set("el la los las un una unos unas de del al en y o a que mi mis tu su sus este esta ese esa esto eso lo me te se por para con sin sobre "
            "y descargue descargado descargada descargados descargadas baje bajado guarde guardado guardada edite editado abri abierto cree creado "
            "ultimo ultima ultimos ultimas reciente recientes ayer hoy anteayer semana mes pasado pasada ahora nuevo nueva".split())

LAST = []  # los últimos resultados mostrados: «abre el segundo» se refiere a ellos


class FilesError(Exception):
    """Mensaje listo para decirle al usuario."""


@dataclass
class Found:
    path: str
    mtime: float
    score: float = 0.0

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def short(self):
        home = str(Path.home())
        return "~" + self.path[len(home):] if self.path.startswith(home + os.sep) else self.path


def norm(s):
    s = "".join(c for c in unicodedata.normalize("NFD", str(s).lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def stems(text):
    return [w[:5] for w in norm(text).split() if len(w) >= 3 and w not in _STOP and w not in KIND_WORDS and w not in ANY_WORDS]


# ───────────────────────── carpetas y recorrido ─────────────────────────
def _xdg(name, default):
    try:
        text = (Path.home() / ".config/user-dirs.dirs").read_text(encoding="utf-8")
        m = re.search(rf'XDG_{name}_DIR="?([^"\n]+)"?', text)
        if m:
            return m.group(1).replace("$HOME", str(Path.home()))
    except OSError:
        pass
    return str(Path.home() / default)


def download_dirs():
    out = [_xdg("DOWNLOAD", "Downloads"), str(Path.home() / "Downloads"), str(Path.home() / "Descargas")]
    return [d for i, d in enumerate(out) if d not in out[:i] and os.path.isdir(d)]


def roots():
    """Dónde se busca, por orden de prioridad."""
    out = [_xdg("DOWNLOAD", "Downloads"), _xdg("DOCUMENTS", "Documents"), _xdg("DESKTOP", "Desktop"), _xdg("PICTURES", "Pictures"),
           _xdg("VIDEOS", "Videos"), _xdg("MUSIC", "Music"), str(Path.home() / "Descargas"), str(Path.home() / "Documentos"), str(Path.home())]
    return [d for i, d in enumerate(out) if d not in out[:i] and os.path.isdir(d)]


def _walk(root, deadline, seen, counter):
    stack = [(root, 0)]
    while stack:
        if time.time() > deadline or counter[0] > MAX_FILES:
            return
        d, depth = stack.pop()
        try:
            real = os.path.realpath(d)
            if real in seen:
                continue
            seen.add(real)
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if depth < MAX_DEPTH and not e.name.startswith(".") and e.name not in SKIP_DIRS:
                        stack.append((e.path, depth + 1))
                elif e.is_file(follow_symlinks=False) and not e.name.startswith("."):
                    counter[0] += 1
                    yield e.path, e.stat().st_mtime
            except OSError:
                continue


# ───────────────────────── fechas ─────────────────────────
def parse_when(text, now=None):
    """«ayer», «hoy», «esta semana»… → (inicio, fin) en segundos, o None si no hay referencia de fecha."""
    n = norm(text)
    now = now or time.time()
    day0 = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    ts = lambda d: d.timestamp()
    if re.search(r"\b(anteayer|antes de ayer|antier)\b", n):
        return ts(day0 - timedelta(days=2)), ts(day0 - timedelta(days=1))
    if re.search(r"\bayer\b", n):
        return ts(day0 - timedelta(days=1)), ts(day0)
    if re.search(r"\bhoy\b", n):
        return ts(day0), ts(day0 + timedelta(days=1))
    if re.search(r"\b(la )?semana pasada\b", n):
        monday = day0 - timedelta(days=day0.weekday())
        return ts(monday - timedelta(days=7)), ts(monday)
    if re.search(r"\best[ae] semana\b|\bultimos dias\b", n):
        return ts(day0 - timedelta(days=day0.weekday())), ts(day0 + timedelta(days=1))
    if re.search(r"\bel mes pasado\b", n):
        first = day0.replace(day=1)
        return ts((first - timedelta(days=1)).replace(day=1)), ts(first)
    if re.search(r"\best[ae] mes\b", n):
        return ts(day0.replace(day=1)), ts(day0 + timedelta(days=1))
    return None


# ───────────────────────── interpretar lo que pide el usuario ─────────────────────────
@dataclass
class Request:
    kind: str = ""          # pdf, imagen, video… ("" = cualquiera)
    when: tuple = None      # (inicio, fin) o None
    downloads: bool = False # «que descargué»: solo en Descargas
    latest: bool = False    # «el último»: el más reciente
    query: str = ""         # el resto: palabras del nombre
    marked: bool = False    # ¿habla claramente de archivos? (si no, «abre X» puede ser un programa)


def parse_request(text, now=None):
    n = norm(text)
    words = n.split()
    req = Request()
    kinds = [KIND_WORDS[w] for w in words if w in KIND_WORDS]
    req.kind = kinds[0] if kinds else ""
    req.when = parse_when(text, now)
    req.downloads = bool(re.search(r"\b(descargu\w*|baj(e|amos|ado|ados|ada|adas)|descargad\w*)\b", n))
    req.latest = bool(re.search(r"\b(ultimo|ultima|ultimos|ultimas|mas reciente|reciente|recientes)\b", n))
    req.marked = bool(kinds or any(w in ANY_WORDS for w in words) or req.downloads  # (una fecha sola no basta: «busca noticias de hoy» es la web)
                      or re.search(r"\ben (mis archivos|mi pc|mi computador\w*|mis documentos|mis descargas|descargas|el escritorio)\b", n))
    cleaned = re.sub(r"\ben (mis archivos|mi pc|mi computador\w*|mis documentos|mis descargas|descargas|el escritorio)\b", " ", n)
    req.query = " ".join(w for w in cleaned.split() if w not in KIND_WORDS and w not in ANY_WORDS)
    return req


# ───────────────────────── buscar ─────────────────────────
def search(req, limit=6, now=None, root_list=None):
    """→ [Found] ordenados de mejor a peor. Lanza FilesError si no se puede buscar."""
    now = now or time.time()
    qs = stems(req.query)
    exts = KINDS.get(req.kind)
    deadline = time.time() + TIME_BUDGET
    seen, counter, hits = set(), [0], {}
    dl = [os.path.realpath(d) for d in download_dirs()] if req.downloads else None
    for root in (root_list if root_list is not None else roots()):
        if dl is not None and os.path.realpath(root) not in dl:
            continue
        for path, mtime in _walk(root, deadline, seen, counter):
            low = path.lower()
            if low.endswith(PARTIAL):
                continue
            if exts and not low.endswith(exts):
                continue
            if req.when and not (req.when[0] <= mtime < req.when[1]):
                continue
            if dl is not None and not any(os.path.realpath(path).startswith(d + os.sep) for d in dl):
                continue
            base, full = norm(os.path.basename(path)), norm(os.path.dirname(path))
            if qs:
                in_name = sum(1 for q in qs if q in base)
                in_path = sum(1 for q in qs if q in base or q in full)
                if in_path < len(qs):  # todas las palabras tienen que aparecer (en el nombre o en las carpetas)
                    continue
                score = 10 * in_name + 3 * (in_path - in_name) + (5 if in_name == len(qs) else 0)
            else:
                score = 0
            if path not in hits:
                hits[path] = Found(path, mtime, score)
    found = list(hits.values())
    if req.latest or not qs:
        found.sort(key=lambda f: f.mtime, reverse=True)
    else:
        found.sort(key=lambda f: (f.score, f.mtime), reverse=True)
    return found[:limit]


def confident(found, req):
    """¿Se puede abrir el primero sin preguntar? Uno solo, o «el último», o uno que gana claramente a los demás."""
    if not found:
        return False
    if len(found) == 1 or req.latest:
        return True
    return found[0].score >= found[1].score + 8


# ───────────────────────── abrir ─────────────────────────
def open_path(path):
    """Abre con el programa por defecto. Solo archivos de tu carpeta personal que no sean programas ni guiones."""
    p = os.path.realpath(path)
    home = os.path.realpath(str(Path.home()))
    if not p.startswith(home + os.sep):
        raise FilesError("Solo abro archivos de tu carpeta personal.")
    if not os.path.isfile(p):
        raise FilesError("Ese archivo ya no está.")
    if os.path.splitext(p)[1].lower() in BLOCKED_EXT or os.access(p, os.X_OK):
        raise FilesError("Ese es un programa o un guion; por seguridad no lo abro desde aquí.")
    if not shutil.which("xdg-open"):
        raise FilesError("Falta xdg-open para abrir archivos (xdg-utils).")
    subprocess.Popen(["xdg-open", p], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


ORDINALS = {"primero": 0, "primer": 0, "1": 0, "segundo": 1, "2": 1, "tercero": 2, "tercer": 2, "3": 2, "cuarto": 3, "4": 3, "quinto": 4, "5": 4, "sexto": 5, "6": 5}


def set_last(found):
    LAST[:] = [f.path for f in found]


def open_nth(word):
    """«abre el segundo» → abre el segundo de lo último que se mostró."""
    if not LAST:
        raise FilesError("No acabo de mostrarte ningún archivo. Dime qué buscar.")
    i = len(LAST) - 1 if word in ("ultimo", "ultima") else ORDINALS.get(word)
    if i is None or i >= len(LAST):
        raise FilesError("Ese número no está en la lista.")
    open_path(LAST[i])
    return os.path.basename(LAST[i])


def spoken_name(f, limit=60):
    name = os.path.splitext(f.name)[0].replace("_", " ").replace("-", " ")
    return name if len(name) <= limit else name[:limit].rsplit(" ", 1)[0] + "…"


def run(text, open_it=True, now=None, root_list=None):
    """De la frase del usuario a una respuesta. → (texto hablado, texto del chat). Lo usan las frases locales y la herramienta."""
    req = parse_request(text, now)
    found = search(req, now=now, root_list=root_list)
    set_last(found)
    if not found:
        shown = " ".join(w for w in req.query.split() if w not in _STOP)
        what = (req.kind or "archivo") + (f" «{shown}»" if shown else "")
        return f"No encontré ningún {what} así.", ""
    chat = "\n".join(f"{i}. {f.short}  ({datetime.fromtimestamp(f.mtime):%d/%m/%Y})" for i, f in enumerate(found, 1))
    if open_it and confident(found, req):
        open_path(found[0].path)
        return f"Abriendo {spoken_name(found[0])}.", chat
    if not open_it:
        if len(found) == 1:
            return f"Encontré uno: {spoken_name(found[0])}.", chat
        top = ", ".join(f"{i}: {spoken_name(f)}" for i, f in enumerate(found[:3], 1))
        return f"Encontré {len(found)}. Los primeros: {top}.", chat
    top = ", ".join(f"{i}: {spoken_name(f)}" for i, f in enumerate(found[:3], 1))
    return f"Encontré {len(found)} que coinciden. {top}. Dime cuál abro.", chat
