"""Busca aplicaciones instaladas por sus archivos .desktop, para que «abre osu» o «abre el navegador» funcionen sin lista fija."""
import configparser
import difflib
import os
import re
import shlex
import shutil
import subprocess
import unicodedata
from pathlib import Path

BROWSER_WORDS = {"navegador", "browser", "navegador web", "internet", "web", "explorador web"}
_cache = None


def norm(s):
    s = "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", "", s).strip()


def _dirs():
    home = Path.home()
    cand = [home / ".local/share/applications", home / ".local/share/flatpak/exports/share/applications",
            Path("/var/lib/flatpak/exports/share/applications"), Path("/usr/local/share/applications"),
            Path("/usr/share/applications")]
    cand += [Path(d) / "applications" for d in os.environ.get("XDG_DATA_DIRS", "").split(":") if d]
    out = []
    for d in cand:
        if d.is_dir() and d not in out:
            out.append(d)
    return out


def index():
    global _cache
    if _cache is not None:
        return _cache
    apps, ids = [], set()
    for d in _dirs():
        for f in sorted(d.glob("*.desktop")):
            if f.name in ids:
                continue
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            cp.optionxform = str  # respeta mayúsculas: Name[es]
            try:
                cp.read(f, encoding="utf-8")
            except Exception:
                continue
            if not cp.has_section("Desktop Entry"):
                continue
            e = cp["Desktop Entry"]
            if e.get("Type") != "Application" or e.get("NoDisplay", "").lower() == "true" \
                    or e.get("Hidden", "").lower() == "true":
                continue
            ids.add(f.name)
            names = [e.get("Name[es]"), e.get("Name"), e.get("GenericName"), f.stem]
            apps.append({"id": f.name, "path": str(f), "name": e.get("Name", f.stem), "categories": e.get("Categories", ""), "exec": e.get("Exec", ""),
                         "keys": [k for k in {norm(n) for n in names if n} if k]})
    _cache = apps
    return apps


def find(query):
    q = norm(query)
    if not q:
        return None
    apps = index()
    for a in apps:
        if q in a["keys"]:
            return a
    hits = [a for a in apps if any(k.startswith(q) or re.search(rf"\b{re.escape(q)}\b", k) for k in a["keys"])]
    if hits:
        return min(hits, key=lambda a: min(len(k) for k in a["keys"]))
    keymap = {k: a for a in apps for k in a["keys"]}
    m = difflib.get_close_matches(q, list(keymap), n=1, cutoff=0.7)
    return keymap[m[0]] if m else None


def suggest(query):
    keymap = {k: a["name"] for a in index() for k in a["keys"]}
    ms = difflib.get_close_matches(norm(query), list(keymap), n=3, cutoff=0.5)
    return list(dict.fromkeys(keymap[m] for m in ms))


def default_browser():
    try:
        did = subprocess.run(["xdg-settings", "get", "default-web-browser"], capture_output=True,
                             text=True, timeout=3).stdout.strip()
    except Exception:
        did = ""
    return next((a for a in index() if a["id"] == did), None)


def launch(app):
    argv = ["gio", "launch", app["path"]] if shutil.which("gio") else ["gtk-launch", app["id"]]
    try:
        from nova.system import hyprwin # Lua en Hyprland 0.55+, clásico en anteriores
        hyprwin.dispatch("exec", shlex.join(argv))
        return
    except Exception:
        pass
    # hyprctl no pudo: lanzar directo, desacoplado de este proceso
    subprocess.Popen(argv, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
