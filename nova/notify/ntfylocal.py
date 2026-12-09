"""Avisos directos de Nova a tu celular, SIN servidor externo: Nova lanza el servidor oficial de ntfy en tu propio PC.

Cómo funciona:
  · Nova arranca `ntfy serve` (el servidor oficial, de código abierto) escuchando en tu red local y le publica los avisos.
  · La app «ntfy» de Android se conecta DIRECTAMENTE a tu PC (entrega instantánea con una conexión persistente; con un servidor propio
    la app no usa Firebase ni a Google). Un QR con un enlace `ntfy://…` suscribe la app en un toque.
  · El servidor guarda unas horas de mensajes: si el celular estaba apagado o fuera de la red, los recibe al volver.
Límites que conviene tener claros:
  · Solo llega mientras el celular pueda alcanzar tu PC: misma red Wi-Fi, o una VPN propia (Tailscale, WireGuard…) con NTFY_LOCAL_HOST.
  · En iPhone no hay entrega instantánea con un servidor propio sin pasar por ntfy.sh (iOS solo admite el push de Apple), así que
    esta opción es para Android.
  · Quien esté en tu red y conozca el tema puede leer los avisos: el tema es largo y aleatorio, pero no compartas el QR.
El binario se descarga del repositorio oficial (GitHub) y se verifica con su suma SHA-256 antes de usarlo."""
import hashlib
import http.client
import os
import platform
import re
import shutil
import socket
import subprocess
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from nova.core import config

BIN = config.BASE / "bin" / "ntfy"
DATA = Path.home() / ".local/share/asistente/ntfy"
REPO_HOST, REPO_PATH = "github.com", "/binwiederhier/ntfy/releases"
ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64", "armv7l": "armv7", "armv6l": "armv6"}
MAX_DOWNLOAD = 120 * 1024 * 1024


class LocalError(RuntimeError):
    pass


# ───────────────────────── el binario ─────────────────────────
def is_server(path):
    """¿Es el servidor de ntfy (y no la herramienta de Python que en el AUR se llama igual)? Lo comprueba pidiéndole la ayuda de «serve»."""
    try:
        r = subprocess.run([str(path), "serve", "--help"], capture_output=True, timeout=6)
        return r.returncode == 0 and b"listen-http" in (r.stdout + r.stderr)
    except (OSError, subprocess.SubprocessError):
        return False


def binary():
    """Ruta del servidor de ntfy que se puede usar, o None."""
    for cand in (BIN, shutil.which("ntfy")):
        if cand and os.access(str(cand), os.X_OK) and is_server(cand):
            return Path(cand)
    return None


def latest_tag(timeout=10):
    """Última versión publicada, leyendo la redirección de /releases/latest (la API de GitHub limita a 60 consultas por hora y por IP)."""
    try:
        conn = http.client.HTTPSConnection(REPO_HOST, timeout=timeout)
        conn.request("HEAD", REPO_PATH + "/latest", headers={"User-Agent": "asistente-nova"})
        loc = conn.getresponse().getheader("location") or ""
        conn.close()
    except (OSError, http.client.HTTPException) as e:
        raise LocalError(f"no pude consultar la última versión ({type(e).__name__})") from e
    m = re.search(r"/tag/(v[\d.]+)$", loc)
    if not m:
        raise LocalError("GitHub no devolvió una versión reconocible")
    return m.group(1)


def _get(url, timeout=30, limit=MAX_DOWNLOAD):
    req = urllib.request.Request(url, headers={"User-Agent": "asistente-nova"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise LocalError("la descarga es más grande de lo esperado")
    return data


def download(progress=lambda s: None, dest=None):
    """Descarga el servidor oficial a bin/ntfy y verifica su SHA-256. → ruta. Lanza LocalError si algo no cuadra."""
    dest = Path(dest or BIN)
    arch = ARCH.get(platform.machine().lower())
    if not arch:
        raise LocalError(f"no hay binario oficial para tu arquitectura ({platform.machine()})")
    progress("Buscando la última versión…")
    tag = latest_tag()
    ver = tag.lstrip("v")
    name = f"ntfy_{ver}_linux_{arch}.tar.gz"
    base = f"https://{REPO_HOST}{REPO_PATH}/download/{tag}"
    try:
        sums = _get(f"{base}/checksums.txt", limit=200_000).decode("utf-8", "replace")
        expected = next((ln.split()[0] for ln in sums.splitlines() if ln.split()[-1:] == [name]), None)
        if not expected or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise LocalError(f"no encuentro la suma de verificación de {name}")
        progress(f"Descargando {name}…")
        blob = _get(f"{base}/{name}")
    except LocalError:
        raise
    except (OSError, ValueError) as e:
        raise LocalError(f"no pude descargar el servidor ({type(e).__name__})") from e
    if hashlib.sha256(blob).hexdigest() != expected:
        raise LocalError("la suma de verificación NO coincide: descarga descartada")
    progress("Verificado. Instalando…")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    try:
        with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as f:
            f.write(blob)
            tar_path = f.name
        with tarfile.open(tar_path) as tar:
            member = next((m for m in tar.getmembers() if m.isfile() and m.name.rsplit("/", 1)[-1] == "ntfy"), None)
            if member is None:
                raise LocalError("el paquete no trae el programa ntfy")
            src = tar.extractfile(member)
            tmp.write_bytes(src.read())  # solo se extrae ESE archivo y a una ruta nuestra: nada de rutas del paquete
        os.chmod(tmp, 0o755)
        os.replace(tmp, dest)
    finally:
        for p in (locals().get("tar_path"), tmp):
            try:
                if p:
                    os.unlink(p)
            except OSError:
                pass
    if not is_server(dest):
        raise LocalError("el programa descargado no arranca como servidor ntfy")
    return dest


# ───────────────────────── red y enlace ─────────────────────────
def lan_ip():
    """La dirección de este PC en tu red local (la de la interfaz con salida), o None."""
    for target in (("192.0.2.1", 9), ("10.255.255.255", 1)):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(target)  # UDP: no se envía nada; solo se elige la interfaz
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        except OSError:
            pass
        finally:
            s.close()
    try:
        ip = socket.gethostbyname(socket.gethostname())
        return None if ip.startswith("127.") else ip
    except OSError:
        return None


def phone_host():
    """Dirección que usará el celular: la tuya de VPN/dominio si la pusiste, o la de la red local."""
    return (config.NTFY_LOCAL_HOST or "").strip() or lan_ip()


def deep_link(host, port, topic, display="Nova"):
    """Enlace que la app ntfy de Android abre para suscribirse sola. `secure=false` = http (sin TLS), que es lo normal dentro de tu red."""
    return f"ntfy://{host}:{port}/{topic}?secure=false&display={urllib.parse.quote_plus(display)}"


def cloud_link(topic, display="Nova"):
    return f"ntfy://ntfy.sh/{topic}?display={urllib.parse.quote_plus(display)}"


def qr_matrix(text):
    """Matriz de módulos del QR (True = negro), sin margen."""
    import qrcode
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0)
    qr.add_data(text)
    qr.make(fit=True)
    return qr.get_matrix()


def qr_ascii(text, quiet=2):
    """El QR para pintarlo en la terminal (dos filas por línea con medios bloques)."""
    m = qr_matrix(text)
    n = len(m)
    grid = [[False] * (n + 2 * quiet) for _ in range(quiet)] + [[False] * quiet + row + [False] * quiet for row in m] + \
           [[False] * (n + 2 * quiet) for _ in range(quiet)]
    if len(grid) % 2:
        grid.append([False] * len(grid[0]))
    glyph = {(False, False): " ", (True, False): "▀", (False, True): "▄", (True, True): "█"}
    return "\n".join("".join(glyph[(grid[r][c], grid[r + 1][c])] for c in range(len(grid[0]))) for r in range(0, len(grid), 2))


def port_free(port, host="0.0.0.0"):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


# ───────────────────────── el servidor ─────────────────────────
class Server:
    """El proceso `ntfy serve` de Nova: arranca, se comprueba que responde, se reinicia si se cae y se detiene al cerrar."""

    def __init__(self, port=None, host="0.0.0.0", data_dir=None):
        self.port = port or config.NTFY_LOCAL_PORT
        self.host, self.data_dir = host, Path(data_dir or DATA)
        self.proc = None

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def healthy(self, timeout=1.5):
        try:
            with urllib.request.urlopen(f"{self.url}/v1/health", timeout=timeout) as r:
                return b'"healthy":true' in r.read().replace(b" ", b"")
        except (OSError, ValueError):
            return False

    def start(self, port=None, wait=8.0):
        """Lo deja funcionando (no hace nada si ya lo está). Lanza LocalError con el motivo si no se puede."""
        if port and port != self.port:
            self.stop()
            self.port = port
        if self.running() and self.healthy():
            return True
        self.stop()
        exe = binary()
        if exe is None:
            raise LocalError("falta el servidor ntfy: pulsa «Instalar servidor» en ⚙ Ajustes (o ejecuta ./install.sh)")
        if not port_free(self.port, self.host):
            raise LocalError(f"el puerto {self.port} ya está en uso por otro programa (cambia NTFY_LOCAL_PORT)")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        logf = open(self.data_dir / "server.log", "ab")
        self.proc = subprocess.Popen(
            [str(exe), "serve", "--listen-http", f"{self.host}:{self.port}", "--cache-file", str(self.data_dir / "cache.db"),
             "--cache-duration", "24h", "--log-level", "warn"],
            stdout=logf, stderr=logf, stdin=subprocess.DEVNULL, start_new_session=True)
        logf.close()
        end = time.time() + wait
        while time.time() < end:
            if self.proc.poll() is not None:
                break
            if self.healthy():
                return True
            time.sleep(0.15)
        tail = ""
        try:
            tail = (self.data_dir / "server.log").read_text(errors="replace").strip().splitlines()[-1][:120]
        except (OSError, IndexError):
            pass
        self.stop()
        raise LocalError("el servidor no arrancó" + (f": {tail}" if tail else ""))

    def ensure(self):
        """Para el vigilante: si se cayó, lo vuelve a levantar. → True si está funcionando."""
        try:
            return self.start()
        except LocalError as e:
            print(f"[celular] {e}", flush=True)
            return False

    def stop(self):
        p, self.proc = self.proc, None
        if p is not None:
            try:
                p.terminate()
                p.wait(3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass


SERVER = Server()


def apply():
    """Deja el servidor en el estado que dice la configuración. → mensaje corto de lo que hizo (o None)."""
    from nova.notify import phone
    if config.NTFY_LOCAL and phone.configured():
        SERVER.start(config.NTFY_LOCAL_PORT)
        return f"Servidor propio activo en el puerto {SERVER.port}"
    SERVER.stop()
    return None
