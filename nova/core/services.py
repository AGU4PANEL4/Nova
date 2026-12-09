"""Servicios auxiliares que arrancan junto al asistente (best effort, nunca bloquean)."""
import shutil
import subprocess
import time

import requests

from nova.core import config

COMPOSE = config.BASE / "deploy" / "docker-compose.yml"  # SearXNG local (opcional)


def ensure_desktop_entry(force=False, absolute=False, home=None, repoint=False):
    """Crea o repara ~/.local/share/applications/asistente.desktop (lo que ve el buscador de aplicaciones) y instala el logo en el tema de íconos.
    Si ya existía sin ícono (versiones anteriores), solo le añade la línea Icon=; el resto lo respeta. `force` reescribe la línea Icon= aunque
    ya exista; `absolute` pone la ruta del archivo en vez del nombre (para lanzadores que no lo encuentran por nombre); `repoint` hace que el
    menú abra ESTA carpeta (útil al instalar una copia nueva si ya había otra: el Exec antiguo apuntaba a la vieja)."""
    from pathlib import Path
    from nova.ui import branding
    try:
        branding.install_icons(home)
    except Exception:
        pass
    icon = str(branding.ICONS / "256.png") if absolute else branding.ICON_NAME
    p = Path(home or Path.home()) / ".local/share/applications/asistente.desktop"
    try:
        if p.exists():
            text = p.read_text()
            lines = text.splitlines()
            run = f"{config.BASE}/run.sh"
            if repoint:
                lines = [f"Exec={chr(34) + run + chr(34) if ' ' in run else run}" if ln.startswith("Exec=") else ln for ln in lines]
            if any(ln.startswith("Icon=") for ln in lines):
                if not force and not repoint:
                    return
                if force:
                    lines = [f"Icon={icon}" if ln.startswith("Icon=") else ln for ln in lines]
            else:
                lines.append(f"Icon={icon}")
            p.write_text("\n".join(lines) + "\n")
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        run = f"{config.BASE}/run.sh"
        p.write_text(f"[Desktop Entry]\nType=Application\nName={config.NAME}\nGenericName=Asistente de voz\nComment=Asistente de voz con IA\n"
                     f"Exec={chr(34) + run + chr(34) if ' ' in run else run}\nIcon={icon}\nTerminal=false\nCategories=Utility;\n"
                     f"Keywords=asistente;voz;ia;nova;\nStartupWMClass=asistente\n")
        branding.refresh_desktop(home)
    except OSError:
        pass


def _searx_up():
    try:
        return requests.get(config.SEARXNG_URL, timeout=1.5).status_code < 500
    except Exception:
        return False


def ensure_searxng(notice=print):
    """Si SearXNG no está activo y hay docker/podman utilizable sin sudo, lo levanta con deploy/docker-compose.yml."""
    if not config.SEARXNG_URL:
        return
    if _searx_up():
        notice("Buscador local SearXNG activo.")
        return
    if config.AUTO_SEARXNG != "1" or not COMPOSE.exists():
        return
    runner = next((c for c in (["docker", "compose"], ["podman", "compose"], ["podman-compose"]) if shutil.which(c[0])), None)
    if runner is None:
        notice("SearXNG no está activo (no hay docker ni podman). Busco con DuckDuckGo.")
        return
    try:
        if runner[0] == "docker" and subprocess.run(["docker", "info"], capture_output=True, timeout=8).returncode != 0:
            notice("Docker necesita permisos (grupo docker) o no está iniciado. Busco con DuckDuckGo.")
            return
        notice("Iniciando SearXNG (la primera vez descarga la imagen)…")
        r = subprocess.run([*runner, "-f", str(COMPOSE), "up", "-d"], cwd=COMPOSE.parent, capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            notice("No pude iniciar SearXNG. Busco con DuckDuckGo.")
            return
        for _ in range(20):
            if _searx_up():
                notice("Buscador local SearXNG listo.")
                return
            time.sleep(1)
        notice("SearXNG tarda en responder; mientras tanto busco con DuckDuckGo.")
    except Exception as e:
        notice(f"SearXNG no se pudo iniciar ({type(e).__name__}). Busco con DuckDuckGo.")
