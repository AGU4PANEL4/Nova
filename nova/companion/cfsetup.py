"""Crea el buzón de la nube (nova/companion/worker/index.js) en LA cuenta de Cloudflare de la persona, sin terminal, usando la API de Cloudflare.

La persona solo hace dos cosas en el navegador: tener una cuenta gratuita y crear una «llave» (token de API) con el botón del asistente, que ya
lleva los permisos justos. Con esa llave Nova: crea la base de datos (D1), sube el Worker con su token secreto, activa su dirección .workers.dev
y comprueba que contesta. La llave de Cloudflare solo se usa durante este paso: NO se guarda en ningún sitio (se puede borrar después).

Es idempotente: volver a ejecutarlo actualiza el buzón (código nuevo, token nuevo…) sin perder lo que ya hay.
"""
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.cloudflare.com/client/v4"
WORKER = "nova-cloud"
DB_NAME = "nova-cloud"
COMPAT_DATE = "2025-09-01"
WORKER_FILE = Path(__file__).with_name("worker") / "index.js"
SIGNUP_URL = "https://dash.cloudflare.com/sign-up"
UA = "Nova-Setup/1"
# permisos de la llave: scripts de Workers (subir el buzón y activar su dirección), base de datos D1 y leer la cuenta (para saber cuál es)
TOKEN_PERMS = (("workers_scripts", "edit"), ("d1", "edit"), ("account_settings", "read"))


def token_url():
    """La página de Cloudflare para crear la llave, con los permisos ya marcados y el nombre «Nova»."""
    perms = json.dumps([{"key": k, "type": t} for k, t in TOKEN_PERMS], separators=(",", ":"))
    q = urllib.parse.urlencode({"permissionGroupKeys": perms, "accountId": "*", "zoneId": "all", "name": "Nova"}, quote_via=urllib.parse.quote)
    return "https://dash.cloudflare.com/profile/api-tokens?" + q


class SetupError(Exception):
    """Algo falló: el mensaje es para la persona (en cristiano, con qué hacer)."""

    def __init__(self, message, status=0, code=0):
        super().__init__(message)
        self.status, self.code = status, code


class NeedAccount(SetupError):
    """La llave ve varias cuentas de Cloudflare: hay que elegir en cuál va el buzón. `accounts` = [{id, name}]."""

    def __init__(self, accounts):
        super().__init__("Tu llave ve varias cuentas de Cloudflare: elige en cuál quieres el buzón.")
        self.accounts = accounts


_AUTH_HELP = ("Cloudflare no aceptó la llave. Créala con el botón «① Crear mi llave» (ya lleva los permisos correctos), cópiala entera "
              "y pégala sin espacios.")


def _form(parts):
    """multipart/form-data a mano (la biblioteca estándar no trae un codificador). parts = [(nombre, archivo|None, tipo, bytes)]."""
    boundary = "----nova" + secrets.token_hex(12)
    out = bytearray()
    for name, filename, ctype, data in parts:
        disp = f'form-data; name="{name}"' + (f'; filename="{filename}"' if filename else "")
        out += f"--{boundary}\r\nContent-Disposition: {disp}\r\nContent-Type: {ctype}\r\n\r\n".encode() + data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return f"multipart/form-data; boundary={boundary}", bytes(out)


class CF:
    def __init__(self, token, base=API, timeout=30):
        self.token, self.base, self.timeout = token.strip(), base.rstrip("/"), timeout

    def call(self, method, path, body=None, form=None, query=None):
        """→ el «result» de la respuesta de Cloudflare. SetupError con un mensaje claro si algo sale mal."""
        url = self.base + path + ("?" + urllib.parse.urlencode(query) if query else "")
        headers = {"Authorization": f"Bearer {self.token}", "User-Agent": UA}
        data = None
        if form is not None:
            headers["Content-Type"], data = _form(form)
        elif body is not None:
            headers["Content-Type"], data = "application/json", json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        except (urllib.error.URLError, OSError) as e:
            raise SetupError(f"No pude conectar con Cloudflare ({getattr(e, 'reason', e)}). ¿Tienes internet?") from e
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            payload = {}
        if status < 300 and payload.get("success", True):
            return payload.get("result")
        errs = payload.get("errors") or []
        code = int(errs[0].get("code", 0)) if errs and str(errs[0].get("code", "")).isdigit() else 0
        msg = (errs[0].get("message") if errs else "") or ""
        if status in (401, 403) or code in (9109, 10000, 6003, 6111, 9106):
            raise SetupError(_AUTH_HELP + (f" (Cloudflare dijo: {msg})" if msg else ""), status, code)
        if status == 429:
            raise SetupError("Cloudflare pide esperar un poco. Prueba otra vez en un minuto.", status, code)
        raise SetupError(f"Cloudflare respondió con un error{f': {msg}' if msg else f' {status}'}.", status, code)


def worker_source():
    return WORKER_FILE.read_text(encoding="utf-8")


def _probe(url, timeout=10):
    """¿Contesta ya el buzón en su dirección? (un subdominio nuevo puede tardar un minuto en tener su certificado)"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200 and b"nova-cloud" in r.read()
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _auth_ok(url, nova_token, timeout=10):
    """El buzón acepta el token (200 = hay agenda, 404 = vacío: ambos valen; 401/503 = el token no llegó bien)."""
    try:
        req = urllib.request.Request(url.rstrip("/") + "/v1/snapshot", headers={"Authorization": f"Bearer {nova_token}", "User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except urllib.error.HTTPError as e:
        return e.code == 404
    except (urllib.error.URLError, OSError):
        return False


def _slug_subdomain():
    return "nova-" + secrets.token_hex(3)


def provision(cf_token, nova_token, progress=None, account_id=None, base=None, worker_js=None, probe=None, auth_ok=None,
              wait=90, sleep=time.sleep):
    """Despliega (o actualiza) el buzón. → {"url", "account", "ready"}. `ready` = ya contesta; si no, Cloudflare aún lo está activando.
    Lanza NeedAccount si la llave ve varias cuentas y no se dijo cuál, y SetupError con el motivo si algo falla."""
    say = progress or (lambda _msg: None)
    probe, auth_ok = probe or _probe, auth_ok or _auth_ok
    if len(nova_token or "") < 32:
        raise SetupError("Falta el token del buzón (se crea con «--cloud init»).")
    cf = CF(cf_token or "", base or API)
    if not (cf_token or "").strip():
        raise SetupError("Pega primero la llave de Cloudflare.")

    say("Comprobando la llave de Cloudflare…")
    accounts = cf.call("GET", "/accounts") or []
    if account_id:
        acc = next((a for a in accounts if a.get("id") == account_id), None) or {"id": account_id, "name": account_id}
    elif len(accounts) == 1:
        acc = accounts[0]
    elif not accounts:
        raise SetupError("La llave no ve ninguna cuenta de Cloudflare. Créala con el botón «① Crear mi llave» y elige tu cuenta al crearla.")
    else:
        raise NeedAccount([{"id": a.get("id"), "name": a.get("name") or a.get("id")} for a in accounts])
    aid = acc["id"]

    say("Preparando la base de datos…")
    dbs = cf.call("GET", f"/accounts/{aid}/d1/database", query={"name": DB_NAME}) or []
    db = next((d for d in dbs if d.get("name") == DB_NAME), None) or cf.call("POST", f"/accounts/{aid}/d1/database", {"name": DB_NAME})
    db_id = db.get("uuid") or db.get("id")
    if not db_id:
        raise SetupError("Cloudflare no devolvió el identificador de la base de datos.")

    say("Eligiendo la dirección de tu buzón…")
    try:
        sub = (cf.call("GET", f"/accounts/{aid}/workers/subdomain") or {}).get("subdomain")
    except SetupError as e:
        if e.status != 404:
            raise
        sub = None
    for _ in range(6):
        if sub:
            break
        name = _slug_subdomain()
        try:
            sub = (cf.call("PUT", f"/accounts/{aid}/workers/subdomain", {"subdomain": name}) or {}).get("subdomain") or name
        except SetupError as e:  # nombre ocupado: se prueba otro
            if e.status in (401, 403):
                raise
    if not sub:
        raise SetupError("No pude crear la dirección .workers.dev de tu cuenta. Entra en dash.cloudflare.com → Workers y créala ahí una vez; luego repite.")

    say("Subiendo el buzón a Cloudflare…")
    meta = {"main_module": "index.js", "compatibility_date": COMPAT_DATE,
            "bindings": [{"type": "d1", "name": "DB", "id": db_id}, {"type": "secret_text", "name": "NOVA_TOKEN", "text": nova_token}]}
    cf.call("PUT", f"/accounts/{aid}/workers/scripts/{WORKER}", form=[
        ("metadata", None, "application/json", json.dumps(meta).encode()),
        ("index.js", "index.js", "application/javascript+module", (worker_js or worker_source()).encode("utf-8"))])
    cf.call("POST", f"/accounts/{aid}/workers/scripts/{WORKER}/subdomain", {"enabled": True, "previews_enabled": False})

    url = f"https://{WORKER}.{sub}.workers.dev"
    say("Esperando a que el buzón conteste (a veces tarda un minuto)…")
    deadline, ready = time.time() + wait, False
    while True:
        if probe(url):
            ready = True
            break
        if time.time() >= deadline:
            break
        sleep(3)
    if ready and not auth_ok(url, nova_token):
        raise SetupError("El buzón está en línea pero no reconoce el token. Repite el proceso con «Cambiar el token y la clave».")
    return {"url": url, "account": acc.get("name") or aid, "ready": ready}
