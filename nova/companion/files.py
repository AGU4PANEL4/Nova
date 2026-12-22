"""Archivos entre el PC y el celular, en DOS carpetas acotadas (el celular nunca ve el resto de tu disco):

  · «Nova-del-celular»  (entrada): lo que manda el celular. Nunca pisa un archivo existente.
  · «Nova-para-el-celular» (salida): lo único que el celular puede listar y bajar. Lo pones tú (o `./run.sh --send-to-phone ARCHIVO`).
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

from nova.core import config

CHUNK = 256 * 1024
NAME_MAX = 120


def _downloads():
    try:
        out = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=3).stdout.strip()
        if out and Path(out).is_dir() and Path(out) != Path.home():
            return Path(out)
    except (OSError, subprocess.SubprocessError):
        pass
    return Path.home() / "Downloads"


def _dir(configured, default_name):
    d = Path(configured).expanduser() if configured else _downloads() / default_name
    d.mkdir(parents=True, exist_ok=True)
    return d


def inbox():
    return _dir(config.COMPANION_INBOX, "Nova-del-celular")


def outbox():
    return _dir(config.COMPANION_OUTBOX, "Nova-para-el-celular")


def safe_name(name):
    """Un nombre de archivo seguro: sin rutas, sin caracteres de control, sin empezar por punto, con un largo razonable. '' si no queda nada."""
    name = os.path.basename(str(name or "").replace("\\", "/"))
    name = "".join(c for c in name if c.isprintable() and c not in '<>:"|?*\0')
    name = re.sub(r"\s+", " ", name).strip(" .")
    if len(name) > NAME_MAX:
        stem, dot, ext = name.rpartition(".")
        name = (stem[:NAME_MAX - len(ext) - 1] + "." + ext) if dot and len(ext) <= 10 else name[:NAME_MAX]
    return name


def _unique_fd(directory, name):
    """Abre un archivo NUEVO (O_EXCL: nunca pisa uno existente); si el nombre está ocupado prueba «nombre (1).ext»."""
    stem, dot, ext = name.rpartition(".") if "." in name.strip(".") else (name, "", "")
    for n in range(0, 1000):
        cand = name if n == 0 else f"{stem} ({n}){dot}{ext}"
        try:
            fd = os.open(directory / cand, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            return fd, directory / cand
        except FileExistsError:
            continue
    raise OSError("demasiados archivos con ese nombre")


class TooBig(Exception):
    pass


def receive(read, length, name, max_bytes):
    """Guarda lo que llega por `read(n)` (hasta `length` bytes) en la carpeta de entrada. → Path. Lanza TooBig / ValueError / OSError."""
    name = safe_name(name)
    if not name:
        raise ValueError("falta el nombre del archivo")
    if length <= 0:
        raise ValueError("el archivo está vacío")
    if length > max_bytes:
        raise TooBig(f"el archivo pesa más de {max_bytes // (1024 * 1024)} MB")
    fd, path = _unique_fd(inbox(), name)
    got = 0
    try:
        with os.fdopen(fd, "wb") as f:
            while got < length:
                chunk = read(min(CHUNK, length - got))
                if not chunk:
                    raise OSError("la subida se cortó")
                got += len(chunk)
                if got > max_bytes:
                    raise TooBig("el archivo es demasiado grande")
                f.write(chunk)
        os.chmod(path, 0o644)
    except BaseException:
        try:
            path.unlink()
        except OSError:
            pass
        raise
    return path


def listing():
    """Lo que el celular puede bajar, lo más nuevo primero."""
    out = []
    for p in outbox().iterdir():
        try:
            if p.is_file() and not p.is_symlink() and not p.name.startswith("."):
                st = p.stat()
                out.append({"name": p.name, "size": st.st_size, "modified": st.st_mtime})
        except OSError:
            continue
    return sorted(out, key=lambda f: f["modified"], reverse=True)[:200]


def resolve(name):
    """La ruta de un archivo de la carpeta de salida, o None. Rechaza rutas, enlaces simbólicos y cualquier cosa fuera de la carpeta."""
    name = str(name or "")
    if not name or name != os.path.basename(name) or name.startswith(".") or "\0" in name or "/" in name or "\\" in name:
        return None
    base = outbox().resolve()
    p = base / name
    try:
        if p.is_symlink() or not p.is_file() or p.resolve().parent != base:
            return None
    except OSError:
        return None
    return p


def remove(name):
    p = resolve(name)
    if not p:
        return False
    p.unlink()
    return True


def share(path):
    """Deja una copia de un archivo en la carpeta de salida para que el celular lo baje. → Path de la copia."""
    src = Path(path).expanduser()
    if not src.is_file():
        raise ValueError(f"no existe el archivo {src}")
    size = src.stat().st_size
    if size > config.COMPANION_MAX_MB * 1024 * 1024:
        raise ValueError(f"pesa más de {config.COMPANION_MAX_MB} MB")
    name = safe_name(src.name) or "archivo"
    fd, dest = _unique_fd(outbox(), name)
    os.close(fd)
    shutil.copyfile(src, dest)
    return dest
