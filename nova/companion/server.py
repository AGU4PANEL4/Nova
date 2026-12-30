"""El servidor HTTPS de Nova para el celular. Solo librería estándar.

Capas de seguridad, de fuera a dentro:
  1. Solo atiende a direcciones de tu red local (192.168…, 10…, 172.16–31…) y, si lo dejas activado, de Tailscale (100.64.0.0/10). Un cliente de
     Internet público es rechazado aunque el puerto estuviera abierto en el router.
  2. HTTPS con el certificado propio de Nova; el QR lleva su huella y la app del celular solo habla con ese certificado.
  3. Cada petición lleva la clave de un dispositivo vinculado (256 bits, revocable). Sin ella, solo se ve la página de vinculación.
  4. Límites: intentos de vinculación y de clave por minuto, tamaño de JSON y de archivos, y la API solo expone lo básico (ver api.py).
"""
import ipaddress
import json
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from nova.companion import api, files, store, tlscert
from nova.core import config

WEB = Path(__file__).parent / "web" / "index.html"
MAX_JSON = 64 * 1024
MAX_DRAIN = 8 * 1024 * 1024  # si rechazamos una petición con cuerpo, lo leemos (hasta este tamaño) para que el cliente reciba el error y no un corte de conexión
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")
# Lista explícita (no «is_private» de Python, que también da por «privados» rangos de documentación como 203.0.113.0/24)
LOCAL_NETS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16", "::1/128", "fc00::/7", "fe80::/10")]


# ───────────────────────── red ─────────────────────────
def lan_ip():
    """La dirección de este PC en tu red local ('' si no hay red)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # no envía nada: solo pregunta por qué interfaz saldría
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def allowed(ip, tailscale=None):
    """¿Esta dirección es de la red local (o de Tailscale)? Todo lo demás se rechaza."""
    tailscale = config.COMPANION_TAILSCALE if tailscale is None else tailscale
    try:
        a = ipaddress.ip_address(str(ip).split("%")[0])
    except ValueError:
        return False
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    if any(a.version == n.version and a in n for n in LOCAL_NETS):
        return True
    return bool(tailscale and a.version == 4 and a in TAILSCALE_NET)


def is_running(port=None):
    """¿Hay un servidor de Nova escuchando en este PC (en Nova o como servicio)? Se le pregunta directamente; no verifica el certificado, solo mira si responde."""
    import http.client
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    try:
        c = http.client.HTTPSConnection("127.0.0.1", port or config.COMPANION_PORT, context=ctx, timeout=2)
        c.request("GET", "/api/hello")
        ok = c.getresponse().status == 200
        c.close()
        return ok
    except (OSError, http.client.HTTPException):
        return False


def link(code, host=None, port=None, fingerprint=None):
    """Lo que lleva el QR: abre la página de vinculación en el navegador del celular, y la app lee el código y la huella del mismo enlace."""
    fp = fingerprint if fingerprint is not None else tlscert.fingerprint()
    host = host or lan_ip() or "127.0.0.1"
    return f"https://{host}:{port or config.COMPANION_PORT}/#pair={code}&fp={fp}&n={quote(config.NAME)}"


def pairing(minutes=None):
    """Crea un código de un solo uso y devuelve todo para mostrarlo: {link, code, expires, host, port, fingerprint}."""
    tlscert.ensure([lan_ip()] if lan_ip() else [])
    code, expires = store.new_pairing(minutes)
    host = lan_ip() or "127.0.0.1"
    return {"link": link(code, host), "code": code, "expires": expires, "host": host, "port": config.COMPANION_PORT, "fingerprint": tlscert.fingerprint()}


# ───────────────────────── servidor ─────────────────────────
class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass  # un cliente que se corta o no habla TLS no es un error de Nova


def _make_handler(owner):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "Nova"
        sys_version = ""
        timeout = 30
        wbufsize = 64 * 1024  # cabeceras y cuerpo salen juntos (un solo envío): sin esperas de 40 ms entre ellos

        def setup(self):
            self.request.settimeout(15)
            try:
                self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            self.request = owner.ctx.wrap_socket(self.request, server_side=True)  # el handshake TLS ocurre aquí, en el hilo de la conexión (no bloquea al servidor)
            super().setup()

        def log_message(self, *a):
            pass

        # ---- respuestas ----
        def _drain(self):
            left, self._left = getattr(self, "_left", 0), 0
            if left > MAX_DRAIN:
                self.close_connection = True
                return
            while left > 0:
                chunk = self.rfile.read(min(65536, left))
                if not chunk:
                    self.close_connection = True
                    return
                left -= len(chunk)

        def _headers(self, code, ctype, length, extra=None):
            self._drain()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def _json(self, code, obj, close=False):
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            if close:
                self.close_connection = True
            self._headers(code, "application/json; charset=utf-8", len(raw), {"Connection": "close"} if close else None)
            self.wfile.write(raw)

        def _html(self):
            import secrets
            nonce = secrets.token_urlsafe(12)
            raw = WEB.read_text(encoding="utf-8").replace("__NONCE__", nonce).encode("utf-8")
            csp = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; img-src 'self' data:; "
                   "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self._headers(200, "text/html; charset=utf-8", len(raw), {"Content-Security-Policy": csp})
            self.wfile.write(raw)

        # ---- entrada ----
        def _ip(self):
            return self.client_address[0]

        def _body_json(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or n > MAX_JSON:
                raise ValueError("petición demasiado grande")
            if not n:
                return {}
            self._left = 0
            try:
                data = json.loads(self.rfile.read(n).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise ValueError("JSON no válido")
            return data if isinstance(data, dict) else {}

        def _auth(self):
            h = self.headers.get("Authorization", "")
            token = h[7:].strip() if h[:7].lower() == "bearer " else ""
            dev = store.find_device(token) if token else None
            if dev:
                store.touch(dev, self._ip())
            return dev

        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

        def do_DELETE(self):
            self._route("DELETE")

        def _set_left(self):
            try:
                self._left = max(0, int(self.headers.get("Content-Length") or 0))
            except ValueError:
                self._left = 0

        def _no_method(self):
            self._set_left()
            self._json(405, {"error": "método no permitido"}, close=True)

        do_PUT = do_PATCH = do_OPTIONS = do_HEAD = _no_method  # (sin esto, http.server contesta con una página HTML de error)

        def _route(self, method):
            self._set_left()
            try:
                self._dispatch(method)
            except (ssl.SSLError, ConnectionError, socket.timeout, TimeoutError):
                self.close_connection = True
            except ValueError as e:
                self._json(400, {"error": str(e)}, close=True)
            except Exception as e:  # noqa: BLE001
                print(f"[celular] {type(e).__name__}: {e}", flush=True)
                try:
                    self._json(500, {"error": "falló en el PC"}, close=True)
                except OSError:
                    pass

        def _dispatch(self, method):
            ip, limits = self._ip(), owner.limits
            if not allowed(ip):
                return self._json(403, {"error": "esta red no está permitida"}, close=True)
            u = urlparse(self.path)
            path, query = unquote(u.path), parse_qs(u.query)
            if method == "GET" and path in ("/", "/index.html"):
                return self._html()
            if method == "GET" and path == "/api/hello":
                return self._json(200, {"app": "nova", "name": config.NAME, "fingerprint": tlscert.fingerprint()})
            if method == "POST" and path == "/api/pair":
                return self._pair(ip, limits)
            if not path.startswith("/api/"):
                return self._json(404, {"error": "no existe"}, close=True)
            dev = self._auth()
            if not dev:
                if not limits.allow(("authfail", ip), 20, 60):
                    return self._json(429, {"error": "demasiados intentos"}, close=True)
                return self._json(401, {"error": "no vinculado: escanea el QR de Nova otra vez"}, close=True)
            if not limits.allow(("dev", dev["id"]), 300, 60):
                return self._json(429, {"error": "demasiadas peticiones, espera un momento"}, close=True)
            parts = [p for p in path[5:].strip("/").split("/") if p]
            if parts[:1] == ["files"] and method == "POST":
                return self._upload(dev, query)
            if parts[:1] == ["files"] and method == "GET" and len(parts) == 2:
                return self._download(dev, parts[1])
            if parts[:1] == ["search"] and not limits.allow(("search", dev["id"]), 8, 60):
                return self._json(429, {"error": "demasiadas búsquedas seguidas"})
            body = self._body_json() if method in ("POST", "DELETE") else {}
            code, payload = api.handle(dev, method, parts, query, body)
            self._json(code, payload)

        def _pair(self, ip, limits):
            if not limits.allow(("pair", ip), 6, 60):
                return self._json(429, {"error": "demasiados intentos: espera un minuto"}, close=True)
            body = self._body_json()
            if not store.consume_code(str(body.get("code", ""))):
                return self._json(403, {"error": "código no válido o caducado: genera otro QR en Nova"}, close=True)
            try:
                did, token = store.add_device(body.get("name"), ip)
            except ValueError as e:
                return self._json(409, {"error": str(e)})
            name = store._clean_name(body.get("name"))
            store.log(name, "se vinculó")
            owner.event(f"📱 «{name}» vinculado a Nova")
            self._json(200, {"token": token, "device_id": did, "name": config.NAME, "fingerprint": tlscert.fingerprint()})

        def _upload(self, dev, query):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            name = (query.get("name") or [self.headers.get("X-Filename", "")])[0]
            try:
                path = files.receive(self.rfile.read, length, unquote(name), config.COMPANION_MAX_MB * 1024 * 1024)
            except files.TooBig as e:
                return self._json(413, {"error": str(e)}, close=True)
            except ValueError as e:
                return self._json(400, {"error": str(e)}, close=True)
            except OSError as e:
                self._left = 0
                return self._json(500, {"error": f"no pude guardarlo: {e}"}, close=True)
            self._left = 0
            store.log(dev["name"], f"te envió «{path.name}»")
            owner.event(f"📎 {dev['name']} te envió «{path.name}»", path)
            self._json(201, {"name": path.name, "size": path.stat().st_size})
            files.announce(path, device=dev["name"])  # (después de contestar: el celular no espera al aviso del escritorio)

        def _download(self, dev, name):
            p = files.resolve(name)
            if not p:
                return self._json(404, {"error": "ya no existe"})
            size = p.stat().st_size
            self._headers(200, "application/octet-stream", size,
                          {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(p.name)}"})
            with open(p, "rb") as f:
                while True:
                    chunk = f.read(files.CHUNK)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            store.log(dev["name"], f"bajó «{p.name}»")

    return Handler


class Companion:
    """El servidor en marcha. `on_event(texto, ruta=None)` se llama con lo que pasa (vinculaciones, archivos recibidos) para avisarte."""

    def __init__(self, on_event=None, port=None, host="0.0.0.0"):
        self.on_event, self.port, self.host = on_event, (config.COMPANION_PORT if port is None else port), host
        self.limits = store.RateLimiter()
        self.httpd = self.thread = self.ctx = None
        self.fingerprint = ""

    def event(self, text, path=None):
        if self.on_event:
            try:
                self.on_event(text, path)
            except Exception:  # noqa: BLE001
                pass

    @property
    def running(self):
        return self.httpd is not None

    def start(self):
        """Arranca. → (ok, mensaje)."""
        if self.running:
            return True, "ya estaba en marcha"
        try:
            ip = lan_ip()
            cert, key, self.fingerprint = tlscert.ensure([ip] if ip else [])
            self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            self.ctx.load_cert_chain(cert, key)
            self.httpd = _Server((self.host, self.port), _make_handler(self))
        except OSError as e:
            self.httpd = None
            return False, f"no pude abrir el puerto {self.port}: {e}"
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=lambda: self.httpd.serve_forever(poll_interval=0.05), daemon=True, name="companion")
        self.thread.start()
        return True, f"escuchando en https://{ip or '127.0.0.1'}:{self.port}"

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    def info(self):
        ip = lan_ip()
        return {"running": self.running, "ip": ip, "port": self.port, "url": f"https://{ip or '127.0.0.1'}:{self.port}", "fingerprint": self.fingerprint,
                "devices": len(store.devices())}
