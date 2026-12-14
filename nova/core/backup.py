"""Copia de seguridad de lo tuyo en UN archivo .zip: notas, recordatorios, temporizadores, memoria, rutinas, disparadores, vigilancias, agenda,
ciudad, preferencias de la ventana y ajustes (.env sin claves). Para no perder nada al reinstalar o cambiar de distro.

  ./run.sh --export [carpeta o archivo.zip]     guarda la copia (por defecto en tu carpeta personal)
  ./run.sh --export --with-keys                 incluye también las claves del .env (guárdala como una contraseña)
  ./run.sh --import copia.zip                   restaura (antes guarda lo actual en ~/.local/share/asistente/backups/antes-de-importar-…)

Al importar solo se aceptan archivos conocidos, con nombres seguros y JSON/TOML válidos: un zip ajeno no puede escribir donde quiera.
"""
import io
import json
import re
import shutil
import sys
import time
import zipfile
from pathlib import Path

from nova.core import config

HOME = Path.home()
DATA = HOME / ".local/share/asistente"
CONF = HOME / ".config/asistente"
# nombre dentro del zip → dónde vive. Todo lo que el usuario CREA; nunca modelos, voces ni registros.
FILES = {
    "datos/notes.json": DATA / "notes.json",
    "datos/reminders.json": DATA / "reminders.json",
    "datos/timers.json": DATA / "timers.json",
    "datos/memory.json": DATA / "memory.json",
    "datos/triggers.json": DATA / "triggers.json",
    "datos/watches.json": DATA / "watches.json",
    "datos/place.json": DATA / "place.json",
    "datos/ui.json": DATA / "ui.json",
    "datos/focus.json": DATA / "focus.json",
    "datos/agenda_alerts.json": DATA / "agenda_alerts.json",
    "config/routines.toml": CONF / "routines.toml",
}
ENV_NAME = "ajustes/env"
MANIFEST = "nova-backup.json"
MAX_FILE = 20 * 1024 * 1024
_SECRET = re.compile(r"(?i)KEY|TOKEN|SECRET|PASSWORD|PASSWD|TOPIC|COOKIE")


class BackupError(Exception):
    pass


def _env_path():
    return config.BASE / ".env"


def _env_text(with_keys):
    p = _env_path()
    if not p.is_file():
        return None
    out = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        name = line.split("=", 1)[0].strip()
        if line.strip() and not line.lstrip().startswith("#") and "=" in line and not with_keys and _SECRET.search(name):
            continue  # las claves y el tema del celular no salen salvo que lo pidas
        out.append(line)
    return "\n".join(out) + "\n"


def export(dest=None, with_keys=False):
    """Crea la copia y devuelve (ruta, [nombres guardados])."""
    dest = Path(dest).expanduser() if dest else HOME
    if dest.is_dir() or not str(dest).lower().endswith(".zip"):
        dest.mkdir(parents=True, exist_ok=True)
        dest = dest / f"nova-copia-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    saved = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, path in FILES.items():
            if path.is_file() and path.stat().st_size <= MAX_FILE:
                z.write(path, name)
                saved.append(name)
        env = _env_text(with_keys)
        if env is not None:
            z.writestr(ENV_NAME, env)
            saved.append(ENV_NAME + (" (con claves)" if with_keys else " (sin claves)"))
        z.writestr(MANIFEST, json.dumps({"app": "nova", "created": int(time.time()), "with_keys": bool(with_keys), "files": saved}, ensure_ascii=False))
    if not saved:
        raise BackupError("no hay nada que guardar todavía")
    dest.write_bytes(buf.getvalue())
    try:
        dest.chmod(0o600)  # puede llevar tus notas y memoria
    except OSError:
        pass
    return dest, saved


def _check(name, raw):
    """¿Es un archivo conocido y válido? Lanza BackupError si no."""
    if name.endswith(".json"):
        try:
            json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise BackupError(f"«{name}» no es un JSON válido")
    elif name.endswith(".toml"):
        try:
            import tomllib
            tomllib.loads(raw.decode("utf-8"))
        except Exception:
            raise BackupError(f"«{name}» no es un TOML válido")


def inspect(zip_path):
    """Qué contiene la copia: {nombre: bytes} de lo aceptado. Lanza BackupError si no es una copia de Nova."""
    try:
        z = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile):
        raise BackupError("no es un .zip válido")
    with z:
        names = set(z.namelist())
        if MANIFEST not in names:
            raise BackupError("este zip no es una copia de Nova (falta nova-backup.json)")
        out = {}
        for name in names:
            if name == MANIFEST:
                continue
            if name not in FILES and name != ENV_NAME:
                continue  # cualquier otro nombre (rutas raras incluidas) se ignora
            info = z.getinfo(name)
            if info.file_size > MAX_FILE:
                raise BackupError(f"«{name}» es demasiado grande")
            raw = z.read(name)
            if name != ENV_NAME:
                _check(name, raw)
            out[name] = raw
    if not out:
        raise BackupError("la copia no trae nada que restaurar")
    return out


def restore(zip_path, include_env=True):
    """Restaura la copia. Antes guarda lo actual aparte. Devuelve ([restaurados], carpeta_de_seguridad)."""
    items = inspect(zip_path)
    safe = DATA / "backups" / f"antes-de-importar-{time.strftime('%Y%m%d-%H%M%S')}"
    done = []
    for name, raw in items.items():
        if name == ENV_NAME:
            if not include_env:
                continue
            target = _env_path()
            raw = _merge_env(raw.decode("utf-8", errors="replace"))
        else:
            target = FILES[name]
        if target.is_file():
            safe.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, safe / name.replace("/", "__"))
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(raw if isinstance(raw, bytes) else raw.encode("utf-8"))
        tmp.replace(target)
        done.append(name)
    return done, (safe if safe.exists() else None)


def _merge_env(text):
    """El .env de la copia NO borra las claves que ya tienes: se pisan solo los ajustes que la copia trae."""
    cur = {}
    p = _env_path()
    order = []
    if p.is_file():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k = line.split("=", 1)[0].strip()
                cur[k] = line
                order.append(k)
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k = line.split("=", 1)[0].strip()
            if k not in cur:
                order.append(k)
            cur[k] = line
    return "\n".join(cur[k] for k in order) + "\n"


def run_export(args):
    with_keys = "--with-keys" in args
    rest = [a for a in args if not a.startswith("--")]
    try:
        path, saved = export(rest[0] if rest else None, with_keys)
    except BackupError as e:
        print(f"✘ {e}")
        return 1
    print(f"✔ Copia guardada en {path}")
    print("  Incluye: " + ", ".join(n.split('/')[-1] for n in saved))
    if not with_keys:
        print("  Las claves y el tema del celular NO van dentro (usa --with-keys si las quieres; guárdala como una contraseña).")
    return 0


def run_import(path):
    try:
        done, safe = restore(path)
    except BackupError as e:
        print(f"✘ {e}")
        return 1
    print(f"✔ Restaurado: {', '.join(n.split('/')[-1] for n in done)}")
    if safe:
        print(f"  Lo que había antes quedó en {safe}")
    print("  Reinicia Nova para que use todo.")
    return 0


if __name__ == "__main__":
    sys.exit(run_import(sys.argv[1]) if len(sys.argv) > 1 else run_export([]))
