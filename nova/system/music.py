"""Música gratis: yt-dlp busca en YouTube y mpv reproduce solo el audio. Sin cuentas ni APIs de pago.
mpv se controla por un socket IPC propio (pausa, siguiente…), sin necesitar plugins MPRIS."""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

SOCK = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()) / "asistente-mpv.sock"
_proc = None
_err = None


class MusicError(RuntimeError):
    pass


def missing():
    return [p for p in ("mpv", "yt-dlp") if not shutil.which(p)]


def is_running():
    return _proc is not None and _proc.poll() is None


def _ipc(command, timeout=2.0):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(SOCK))
        s.sendall((json.dumps({"command": command}) + "\n").encode())
        buf = b""
        end = time.time() + timeout
        while time.time() < end:
            buf += s.recv(4096)
            for line in buf.split(b"\n"):
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if "error" in d:
                    return d
    finally:
        s.close()
    raise MusicError("mpv no responde")


def _prop(name):
    d = _ipc(["get_property", name])
    return d.get("data") if d.get("error") == "success" else None


def stop():
    global _proc
    if _proc is not None:
        try:
            _proc.terminate()
            _proc.wait(3)
        except Exception:
            try:
                _proc.kill()
            except Exception:
                pass
    _proc = None
    try:
        SOCK.unlink()
    except OSError:
        pass


def clean_query(q):
    q = " ".join("".join(c if (ord(c) >= 32 and ord(c) != 127) else " " for c in str(q)).split())[:100]
    if not q:
        raise MusicError("falta qué quieres escuchar")
    if "://" in q or q.startswith("-"):
        raise MusicError("solo busco por nombre (canción, artista o álbum), no abro enlaces")
    return q


def play(query, count=5):
    """Busca y empieza a sonar. → título de lo que suena."""
    global _proc, _err
    q = clean_query(query)
    if missing():
        raise MusicError("falta " + " y ".join(missing()) + " (sudo pacman -S mpv yt-dlp)")
    stop()
    _err = tempfile.TemporaryFile()
    _proc = subprocess.Popen(
        ["mpv", "--no-video", "--no-terminal", "--audio-display=no", "--ytdl-format=bestaudio/best", f"--input-ipc-server={SOCK}",
         f"ytdl://ytsearch{count}:{q}"], stdout=subprocess.DEVNULL, stderr=_err, start_new_session=True)
    end = time.time() + 20
    while time.time() < end:
        if _proc.poll() is not None:
            _err.seek(0)
            tail = _err.read().decode(errors="replace").strip().splitlines()[-1:] or ["mpv se cerró"]
            raise MusicError(f"no pude reproducirlo: {tail[0][:120]}")
        try:
            title = _prop("media-title")
            if title and not str(title).startswith("ytdl://"):
                return str(title)
        except (OSError, MusicError):
            pass
        time.sleep(0.5)
    stop()
    raise MusicError("tardó demasiado en empezar (¿sin conexión o yt-dlp desactualizado? prueba: yt-dlp -U)")


def get_volume():
    """Volumen de mpv (0-100) o None si no suena nada."""
    if not is_running():
        return None
    try:
        v = _prop("volume")
        return float(v) if v is not None else None
    except (OSError, MusicError, ValueError):
        return None


def set_volume(v):
    if is_running():
        _ipc(["set_property", "volume", max(0.0, min(float(v), 130.0))])


def now_playing():
    if not is_running():
        return "No está sonando nada."
    try:
        title, paused = _prop("media-title"), _prop("pause")
    except (OSError, MusicError):
        return "No está sonando nada."
    return f"{'En pausa' if paused else 'Suena'}: {title}."


def status_line():
    """«Playing. título» / «Paused. título» (el formato de playerctl, que lee la ficha del panel de Control); vacío si no suena la de Nova."""
    if not is_running():
        return ""
    try:
        title, paused = _prop("media-title"), _prop("pause")
    except (OSError, MusicError):
        return ""
    return f"{'Paused' if paused else 'Playing'}. {title or ''}".strip()


def control(action):
    """pause | resume | toggle | stop | next | previous | now"""
    if action == "now":
        return now_playing()
    if not is_running():
        return "No hay música sonando."
    if action == "stop":
        stop()
        return "Música detenida."
    try:
        if action == "pause":
            _ipc(["set_property", "pause", True])
            return "En pausa."
        if action == "resume":
            _ipc(["set_property", "pause", False])
            return "Sigue la música."
        if action == "toggle":
            _ipc(["cycle", "pause"])
            return "Hecho."
        if action in ("next", "previous"):
            d = _ipc(["playlist-next" if action == "next" else "playlist-prev", "force"])
            if d.get("error") != "success":
                return "No hay más canciones." if action == "next" else "Esta es la primera."
            time.sleep(1.2)
            return now_playing()
    except (OSError, MusicError):
        return "No pude controlar la música."
    return "No entiendo esa orden de música."
