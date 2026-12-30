"""Enlace de descarga de la app móvil: el APK de la versión `app-vX.Y.Z` más alta publicada en el GitHub de este Nova."""
import json
import re
import subprocess
import urllib.request

from nova.core import config

DEFAULT_REPO = "AGU4PANEL4/Nova"
TAG = re.compile(r"^app-v(\d+)\.(\d+)\.(\d+)$")  # sin sufijo: las betas no se ofrecen


def repo(run=subprocess.run):
    """«dueño/repo» del remoto de git (así un fork ofrece SU app); si no se sabe, el oficial."""
    try:
        url = run(["git", "-C", str(config.BASE), "remote", "get-url", "origin"], capture_output=True, text=True, timeout=4).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        url = ""
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url)
    return f"{m.group(1)}/{m.group(2)}" if m else DEFAULT_REPO


def pick(releases, name):
    """De la lista de GitHub → (versión, url del APK) o None."""
    best = None
    for r in releases:
        m = TAG.match(r.get("tag_name") or "")
        if not m or r.get("draft") or r.get("prerelease"):
            continue
        for a in r.get("assets") or []:
            url = a.get("browser_download_url") or ""
            if url.endswith(".apk") and url.startswith(f"https://github.com/{name}/releases/download/"):
                key = tuple(map(int, m.groups()))
                if not best or key > best[0]:
                    best = (key, url)
    return (".".join(map(str, best[0])), best[1]) if best else None


def latest(opener=urllib.request.urlopen):
    """→ (enlace, texto). Si GitHub no contesta, el enlace es la página de versiones. Nunca lanza."""
    name = repo()
    page = f"https://github.com/{name}/releases"
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{name}/releases?per_page=30",
                                     headers={"User-Agent": "Nova", "Accept": "application/vnd.github+json"})
        with opener(req, timeout=8) as resp:
            found = pick(json.load(resp), name)
    except (OSError, ValueError, AttributeError):
        return page, "No pude preguntar a GitHub: el QR abre la página de versiones (elige el .apk de la más nueva «app-v»)."
    if not found:
        return page, "Aún no veo un APK publicado: el QR abre la página de versiones."
    return found[1], f"App {found[0]}. Escanea con la cámara del celular: se descarga el APK; ábrelo y pulsa «Instalar»."
