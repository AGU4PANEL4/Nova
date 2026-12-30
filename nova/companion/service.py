"""El servidor del celular como SERVICIO propio: la página y la API siguen disponibles aunque Nova (la ventana y la voz) esté cerrada.

  ./run.sh --companion-service on       lo instala (servicio de usuario de systemd) y lo arranca; arranca solo al iniciar sesión
  ./run.sh --companion-service off      lo quita
  ./run.sh --companion-service status

Sin Nova abierta el servicio puede: ver y crear temporizadores y recordatorios (los programa el sistema, como siempre), manejar las notas, pasar
archivos y portapapeles, buscar en internet y dejar los avisos programados en el celular. Lo que NO hace es hablar ni sonar en el PC: los
recordatorios que se repiten solo suenan en el PC con Nova abierta (en el celular llegan igual, por ntfy).
"""
import os
import shutil
import signal
import subprocess
import threading
from pathlib import Path

from nova.core import config

UNIT_NAME = "nova-companion.service"
UNIT = Path.home() / ".config/systemd/user" / UNIT_NAME
TEMPLATE = config.BASE / "deploy" / "nova-companion.service.in"


def _systemctl(*args, timeout=20):
    try:
        r = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or r.stderr).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def available():
    return bool(shutil.which("systemctl"))


def unit_text(base=None):
    base = Path(base or config.BASE)
    return (base / "deploy" / "nova-companion.service.in").read_text(encoding="utf-8").replace("__DIR__", str(base))


def is_installed():
    return UNIT.is_file()


def is_enabled():
    return available() and UNIT.is_file() and _systemctl("is-enabled", UNIT_NAME)[0] == 0


def is_active():
    return available() and _systemctl("is-active", UNIT_NAME)[0] == 0


def install():
    """Instala y arranca el servicio. → (ok, mensaje)."""
    if not available():
        return False, "no encuentro systemctl (¿no usas systemd?)"
    try:
        UNIT.parent.mkdir(parents=True, exist_ok=True)
        UNIT.write_text(unit_text(), encoding="utf-8")
    except OSError as e:
        return False, f"no pude escribir {UNIT}: {e}"
    _systemctl("daemon-reload")
    code, out = _systemctl("enable", "--now", UNIT_NAME)
    if code != 0:
        return False, f"systemd no lo activó: {out[-160:]}"
    return True, "servicio instalado y en marcha: arranca solo al iniciar sesión"


def remove():
    """Para y quita el servicio. → (ok, mensaje)."""
    if available() and UNIT.is_file():
        _systemctl("disable", "--now", UNIT_NAME)
    try:
        UNIT.unlink()
    except FileNotFoundError:
        pass
    except OSError as e:
        return False, f"no pude borrar {UNIT}: {e}"
    if available():
        _systemctl("daemon-reload")
    return True, "servicio quitado"


def status_text():
    if not UNIT.is_file():
        return "no instalado"
    return f"{'activo' if is_active() else 'parado'}, {'arranca al iniciar sesión' if is_enabled() else 'no arranca solo'}"


# ───────────────────────── lo que corre dentro del servicio ─────────────────────────
def _desktop_notify(text, path=None):
    print(text, flush=True)
    if path is not None:  # un archivo recibido ya lo avisa files.announce (con botones, o lo abre, según COMPANION_ON_RECEIVE)
        return
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(["notify-send", "-a", "Nova", text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass


def run_headless(stop_event=None):
    """El servicio: servidor del celular + historial del portapapeles + sincronización de avisos al celular. Sin ventana, sin voz. Bloquea hasta SIGTERM/SIGINT."""
    from nova.companion import cloud
    from nova.companion import server
    from nova.features import notes
    from nova.notify import phonesched
    from nova.system import cliphist
    stop = stop_event or threading.Event()
    if stop_event is None:
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
    if server.is_running(config.COMPANION_PORT):
        print("Ya hay un servidor de Nova en marcha en ese puerto (¿Nova con COMPANION=1?). No hago nada.", flush=True)
        return 0
    co = server.Companion(on_event=_desktop_notify)
    ok, msg = co.start()
    print(("✔ " if ok else "✘ ") + msg, flush=True)
    if not ok:
        return 1
    syncer = phonesched.Syncer()  # cualquier cambio hecho desde el celular deja al día los avisos programados en ntfy
    cloud_syncer = cloud.CloudSyncer()  # la agenda cifrada también sube al buzón en la nube, si está configurado
    notes.ON_CHANGE = cloud.chain(syncer.kick, cloud_syncer.kick)
    syncer.start()
    cloud_syncer.start()
    if config.CLIP_HISTORY:
        cliphist.start()
    try:
        stop.wait()
    finally:
        notes.ON_CHANGE = None
        syncer.stop()
        cloud_syncer.stop()
        co.stop()
    print("Servicio parado.", flush=True)
    return 0


def run_cli(action):
    if action == "on":
        ok, msg = install()
        print(("✔ " if ok else "✘ ") + msg)
        if ok:
            print("  Desactiva «Permitir la conexión» dentro de Nova (COMPANION=0) para que no compita por el puerto.")
            print("  Ver el registro:  journalctl --user -u nova-companion -f")
        return 0 if ok else 1
    if action == "off":
        ok, msg = remove()
        print(("✔ " if ok else "✘ ") + msg)
        return 0 if ok else 1
    print(f"Servicio del celular: {status_text()}")
    return 0
