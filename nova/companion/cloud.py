"""Nube opcional: un buzón CIFRADO que cada persona despliega gratis en su propia cuenta (ver nova-cloud/), para que el celular vea
la agenda desde cualquier red y con el PC apagado.

  · El PC cifra la agenda (AES-256-GCM) ANTES de subirla. El buzón solo guarda un bloque ilegible; la clave nunca sale de tu PC y de tus celulares.
  · El token (para entrar al buzón) y la clave se generan aquí y se guardan en companion/cloud.json (solo tu usuario puede leerlo).
  · El celular recibe url + token + clave por la conexión local YA vinculada (HTTPS con huella fijada): no hay que escanear nada más.

Además el celular puede dejar ÓRDENES en el buzón (crear o quitar un recordatorio) cuando no alcanza a Nova: cifradas con la misma clave,
el PC las recoge cuando está encendido, las aplica con las mismas reglas de siempre y las borra del buzón.

Lo más fácil: el asistente de «Ajustes → Avisos al celular → Nube» (o  ./run.sh --cloud setup ) crea el buzón SOLO en tu cuenta gratuita de
Cloudflare (ver cfsetup.py): nada de terminal, Node ni copiar claves.

Comandos:  ./run.sh --cloud setup | init | connect URL | test | status | rotate | off
"""
import base64
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime
import urllib.error
import urllib.request
from urllib.parse import urlparse

from nova.companion import store
from nova.core import atomic

AAD = b"nova-cloud-v1"  # va ligado al cifrado: un bloque de otra cosa no se puede hacer pasar por la agenda
CMD_AAD = b"nova-cloud-cmd-v1"  # y una orden no puede colarse como agenda (ni al revés)
MAX_PER_PASS = 50  # órdenes que se aplican de una vez
APPLIED_MAX = 200  # cuántos resultados se recuerdan (evita aplicar dos veces la misma orden)
DAYS = 30  # la misma ventana que pide la app
MAX_BLOB = 1_400_000  # el buzón admite ~1,5 MB; la agenda real pesa unos pocos KB
UA = "Nova-Cloud/1"  # Cloudflare suele bloquear el «Python-urllib» por defecto


# ───────────────────────── configuración ─────────────────────────
def _path():
    return store.DIR / "cloud.json"


def load():
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def save(cfg):
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    atomic.write_json(path, cfg)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def configured(cfg=None):
    cfg = load() if cfg is None else cfg
    return bool(cfg and cfg.get("url") and cfg.get("token") and cfg.get("key"))


def _new_secrets():
    return {"token": secrets.token_urlsafe(32), "key": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")}


def init(force=False):
    """Crea el token y la clave si aún no existen (o los cambia con force). → la configuración."""
    cfg = load() or {}
    if force or not (cfg.get("token") and cfg.get("key")):
        cfg.update(_new_secrets())
        save(cfg)
    return cfg


def clean_url(url):
    """La dirección del buzón sin barras de más. Debe ser HTTPS (salvo localhost, para probar)."""
    u = urlparse(str(url or "").strip())
    local = u.hostname in ("localhost", "127.0.0.1")
    if u.scheme not in ("https", "http") or not u.hostname or (u.scheme == "http" and not local):
        raise ValueError("la dirección del buzón tiene que empezar por https://")
    if u.username or u.password:
        raise ValueError("la dirección no debe llevar usuario ni contraseña")
    return f"{u.scheme}://{u.netloc}".rstrip("/")


# ───────────────────────── cifrado ─────────────────────────
def _aes(key_b64):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    key = base64.urlsafe_b64decode(key_b64)
    if len(key) != 32:
        raise ValueError("la clave de la nube no tiene 32 bytes")
    return AESGCM(key)


def encrypt(key_b64, obj, aad=AAD):
    """JSON → base64(nonce[12] + texto cifrado + etiqueta[16]). Un nonce nuevo y aleatorio en cada subida."""
    nonce = os.urandom(12)
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(nonce + _aes(key_b64).encrypt(nonce, data, aad)).decode("ascii")


def decrypt(key_b64, blob, aad=AAD):
    raw = base64.b64decode(blob)
    if len(raw) < 12 + 16:
        raise ValueError("bloque demasiado corto")
    return json.loads(_aes(key_b64).decrypt(raw[:12], raw[12:], aad).decode("utf-8"))


# ───────────────────────── el buzón ─────────────────────────
class CloudError(Exception):
    pass


def _call(cfg, method, query="", body=None, timeout=15, path="/v1/snapshot"):
    req = urllib.request.Request(
        cfg["url"].rstrip("/") + path + query, method=method,
        data=None if body is None else json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {cfg['token']}", "Content-Type": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8")).get("error", "")
        except (ValueError, OSError):
            detail = ""
        return e.code, {"error": detail}
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise CloudError(f"no pude llegar al buzón: {getattr(e, 'reason', e)}") from e


def explain(code, payload):
    msg = (payload or {}).get("error") or ""
    if code == 401:
        return "el buzón rechazó el token: ¿pegaste el mismo que dio «--cloud init» al desplegarlo?"
    if code == 503:
        return "el buzón está desplegado pero le falta el token (variable NOVA_TOKEN)"
    return f"el buzón respondió {code}" + (f": {msg}" if msg else "")


def upload(cfg, snap=None):
    """Cifra la agenda de ahora y la sube. → (rev, bytes). Lanza CloudError si algo falla."""
    from nova.companion import api
    snap = snap or api.build_snapshot(DAYS)
    blob = encrypt(cfg["key"], snap)
    if len(blob) > MAX_BLOB:  # una libreta enorme no debe impedir que lleguen los avisos: sin notas, pero con todo lo demás
        snap = {**snap, "notes": {"items": [], "lists": [], "truncated": True}}
        blob = encrypt(cfg["key"], snap)
    code, payload = _call(cfg, "PUT", body={"rev": snap["rev"], "blob": blob})
    if code != 200:
        raise CloudError(explain(code, payload))
    return snap["rev"], len(blob)


def fetch(cfg):
    """Baja y descifra lo que hay en el buzón: (agenda, updated_at). Sirve para comprobar de punta a punta."""
    code, payload = _call(cfg, "GET")
    if code != 200:
        raise CloudError(explain(code, payload))
    return decrypt(cfg["key"], payload["blob"]), payload.get("updated_at")


# ───────────────────────── órdenes del celular ─────────────────────────
def list_commands(cfg):
    code, payload = _call(cfg, "GET", path="/v1/commands")
    if code == 404:
        raise CloudError("el buzón aún no admite órdenes del celular: actualízalo con «npx wrangler deploy» en la carpeta nova-cloud")
    if code != 200:
        raise CloudError(explain(code, payload))
    return [c for c in payload.get("commands", []) if isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("blob"), str)]


def ack(cfg, ids):
    for i in range(0, len(ids), 100):
        code, payload = _call(cfg, "POST", body={"ids": ids[i:i + 100]}, path="/v1/commands/ack")
        if code != 200:
            raise CloudError(explain(code, payload))


def _applied_path():
    return store.DIR / "cloud_applied.json"


def _load_applied():
    try:
        data = json.loads(_applied_path().read_text(encoding="utf-8"))
        return [a for a in data.get("items", []) if isinstance(a, dict) and isinstance(a.get("id"), str)]
    except (OSError, ValueError, AttributeError):
        return []


def _save_applied(items):
    path = _applied_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_json(path, {"items": items[-APPLIED_MAX:]})


def applied_log(limit=50):
    """Lo que pasó con las últimas órdenes del celular: la app lo lee en la agenda para saber que ya no están «pendientes»."""
    return [{"id": a["id"], "ok": bool(a.get("ok")), "err": str(a.get("err") or "")[:120]} for a in _load_applied()[-limit:]]


def _op_add(cmd):
    from nova.companion import api
    from nova.features import reminders
    text = cmd.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 300:
        raise ValueError("falta qué recordar")
    repeat = cmd.get("repeat") or "once"
    if repeat not in ("once", "daily", "weekdays"):
        raise ValueError("repetición no admitida")
    body = {"text": text.strip(), "repeat": repeat}
    if repeat == "once":
        at = cmd.get("at")
        if not isinstance(at, (int, float)) or isinstance(at, bool):
            raise ValueError("falta la hora")
        if at < time.time() - 30:
            raise ValueError("esa hora ya pasó")  # (el celular ya sonó por su cuenta: no hace falta crearlo)
        dt = datetime.fromtimestamp(at)
        body.update(date=dt.strftime("%Y-%m-%d"), time=dt.strftime("%H:%M"))
    else:
        hhmm = cmd.get("time")
        if not isinstance(hhmm, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", hhmm):
            raise ValueError("hora no válida")
        body["time"] = hhmm
    before = {i["id"] for i in reminders.pending()}
    made = api.make_reminder(body)
    new = [i["id"] for i in reminders.pending() if i["id"] not in before]
    store.log("celular (nube)", f"recordatorio «{made['text']}»")
    return (new[0] if new else ""), ""


def _op_delete(rid):
    from nova.companion import api
    from nova.features import reminders
    item = api._find_pending(rid) if rid else None
    if not item:
        return rid, "ya no existía"
    reminders.cancel(item)
    store.log("celular (nube)", f"canceló «{item['text']}»")
    return rid, ""


def _execute(cmd, known):
    op = cmd.get("op")
    if op == "reminder_add":
        return _op_add(cmd)
    if op == "reminder_delete":
        rid = cmd.get("rid")
        return _op_delete(rid if isinstance(rid, str) else "")
    if op == "reminder_delete_cmd":  # «quita el que creé con esa orden»: sirve aunque el celular aún no conozca su id definitivo
        prev = known.get(str(cmd.get("cmd") or ""))
        rid = prev.get("rid") if prev and prev.get("ok") else ""
        return _op_delete(rid) if rid else ("", "")
    raise ValueError("orden desconocida")


def _run_one(cfg, cid, blob, known):
    """→ el resultado de aplicar la orden, o None si no es una orden nuestra (no se abre con la clave, o está mal formada)."""
    try:
        cmd = decrypt(cfg["key"], blob, aad=CMD_AAD)
    except Exception:  # noqa: BLE001 - basura o de otra clave
        return None
    if not isinstance(cmd, dict) or cmd.get("v") != 1 or cmd.get("id") != cid:
        return None
    try:
        rid, note = _execute(cmd, known)
        return {"id": cid, "ok": True, "rid": rid, "err": note, "at": time.time()}
    except ValueError as e:
        return {"id": cid, "ok": False, "rid": "", "err": str(e), "at": time.time()}
    except Exception as e:  # noqa: BLE001 - una orden rara no debe parar las demás
        return {"id": cid, "ok": False, "rid": "", "err": f"error interno ({type(e).__name__})", "at": time.time()}


def process_commands(cfg):
    """Recoge las órdenes del celular, las aplica y las borra del buzón. → cuántas aplicó (las repetidas y la basura se descartan sin más)."""
    cmds = list_commands(cfg)[:MAX_PER_PASS]
    if not cmds:
        return 0
    applied = _load_applied()
    known = {a["id"]: a for a in applied}
    done, n = [], 0
    for c in cmds:
        cid = c["id"]
        done.append(cid)
        if cid in known:
            continue
        res = _run_one(cfg, cid, c["blob"], known)
        if res is None:
            continue
        applied.append(res)
        known[cid] = res
        n += 1
    _save_applied(applied)  # primero se guarda y luego se borra del buzón: si algo se cae entre medias, nada se aplica dos veces
    ack(cfg, done)
    return n


# ───────────────────────── hilo de fondo ─────────────────────────
class CloudSyncer(threading.Thread):
    """Mantiene el buzón al día: al arrancar, cuando cambia algo y cada pocos minutos. Si la agenda no cambió, no sube nada
    (salvo un «sigo vivo» cada pocas horas, para que el celular sepa de cuándo es la copia)."""
    EVERY = 120
    DEBOUNCE = 3.0
    FIRST = 15.0
    HEARTBEAT = 6 * 3600

    def __init__(self, uploader=None, commander=None):
        super().__init__(daemon=True, name="cloud-sync")
        self._kick, self._stop_ev = threading.Event(), threading.Event()
        self._upload = uploader or upload
        self._commands = commander or process_commands
        self.last_rev, self.last_at, self.error = "", 0.0, ""

    def kick(self):
        self._kick.set()

    def stop(self):
        self._stop_ev.set()
        self._kick.set()

    def once(self, now=None):
        """Una pasada: primero las órdenes del celular, después la agenda. → True si subió la agenda."""
        from nova.companion import api
        cfg = load()
        if not configured(cfg):
            return False
        now = time.time() if now is None else now
        err = ""
        try:
            self._commands(cfg)
        except CloudError as e:
            err = str(e)
        snap = api.build_snapshot(DAYS)  # (ya incluye lo que acaban de aplicar las órdenes)
        uploaded = False
        if snap["rev"] != self.last_rev or now - self.last_at >= self.HEARTBEAT:
            try:
                self._upload(cfg, snap)
                uploaded = True
                self.last_rev, self.last_at = snap["rev"], now
            except CloudError as e:
                err = err or str(e)
        if err != self.error:  # un fallo seguido (sin internet) se cuenta una sola vez, no cada 2 minutos
            print(f"[nube] {err}" if err else "[nube] de nuevo al día", flush=True)
        self.error = err
        return uploaded

    def run(self):
        if self._stop_ev.wait(self.FIRST):
            return
        while not self._stop_ev.is_set():
            try:
                self.once()
            except Exception as e:  # noqa: BLE001 - un fallo raro no debe parar la sincronización
                print(f"[nube] {type(e).__name__}: {e}", flush=True)
            self._kick.wait(self.EVERY)
            if self._stop_ev.is_set():
                return
            if self._kick.is_set():
                self._stop_ev.wait(self.DEBOUNCE)  # agrupa varios cambios seguidos
                self._kick.clear()


def chain(*callbacks):
    """Un solo aviso que despierta a varios (notes.ON_CHANGE solo admite uno)."""
    def call():
        for cb in callbacks:
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass
    return call


# ───────────────────────── asistente (sin terminal) ─────────────────────────
def setup_with_cloudflare(cf_token, progress=None, account_id=None, new_keys=False, **kw):
    """Todo en uno: crea (o actualiza) el buzón en la cuenta de Cloudflare de la persona, lo conecta a Nova y sube la primera copia.
    `new_keys`: también cambia el token y la clave (por si se perdió un celular). La llave de Cloudflare no se guarda.
    → {"url", "account", "ready", "uploaded"}. Lanza cfsetup.SetupError / NeedAccount."""
    from nova.companion import cfsetup
    say = progress or (lambda _m: None)
    cfg = init(force=new_keys)
    res = cfsetup.provision(cf_token, cfg["token"], say, account_id=account_id, **kw)
    cfg["url"] = res["url"]
    save(cfg)  # a partir de aquí Nova ya sube la agenda sola, aunque la primera subida falle
    uploaded = False
    if res["ready"]:
        say("Subiendo tu agenda cifrada…")
        try:
            upload(cfg)
            uploaded = True
        except CloudError as e:
            say(f"El buzón se creó, pero la primera subida falló ({e}). Nova lo reintentará sola.")
    return {**res, "uploaded": uploaded}


def remote_status():
    """Lo que hay en el buzón ahora mismo, sin errores a la vista: {configured, url, reachable, updated_at, commands_ok, error}."""
    cfg = load()
    out = {"configured": configured(cfg), "url": (cfg or {}).get("url", ""), "reachable": False, "updated_at": None, "commands_ok": False, "error": ""}
    if not out["configured"]:
        return out
    try:
        code, payload = _call(cfg, "GET", "?since=-")
    except CloudError as e:
        out["error"] = str(e)
        return out
    if code in (200, 404):
        out["reachable"], out["updated_at"] = True, payload.get("updated_at")
    else:
        out["error"] = explain(code, payload)
    try:
        list_commands(cfg)
        out["commands_ok"] = True
    except CloudError:
        pass
    return out


# ───────────────────────── terminal ─────────────────────────
def _stamp(ts):
    return time.strftime("%d/%m %H:%M", time.localtime(ts)) if ts else "—"


def run_cli(args):
    action = (args[0] if args else "status").lower()
    rest = args[1:]
    if action in ("setup", "update"):
        return _cli_setup()
    if action == "init":
        return _cli_init(force=False)
    if action == "rotate":
        return _cli_init(force=True)
    if action == "connect":
        return _cli_connect(rest[0] if rest else "")
    if action == "test":
        return _cli_test()
    if action == "status":
        return _cli_status()
    if action == "off":
        return _cli_off()
    print("Uso:  ./run.sh --cloud setup | init | connect URL | test | status | rotate | off")
    return 1


def _cli_setup():
    """El asistente en la terminal: abre el navegador para crear la llave, la pide (oculta) y lo hace todo."""
    import getpass
    import webbrowser
    from nova.companion import cfsetup
    print("Nube de Nova: te creo el buzón en TU cuenta gratuita de Cloudflare (no hace falta instalar nada).\n")
    print(f"  1. Si aún no tienes cuenta: {cfsetup.SIGNUP_URL}")
    print("  2. Crea la llave con este enlace (ya lleva los permisos; abajo del todo pulsa «Continue to summary» y «Create Token»):")
    print(f"     {cfsetup.token_url()}")
    try:
        webbrowser.open(cfsetup.token_url())
    except Exception:  # noqa: BLE001
        pass
    key = getpass.getpass("\n  3. Pega aquí la llave (no se ve al escribir) y pulsa Enter: ").strip()
    account = None
    while True:
        try:
            res = setup_with_cloudflare(key, progress=lambda m: print(f"  · {m}", flush=True), account_id=account)
            break
        except cfsetup.NeedAccount as e:
            for i, a in enumerate(e.accounts, 1):
                print(f"   {i}) {a['name']}")
            pick = input("  ¿En cuál cuenta? (número): ").strip()
            if not pick.isdigit() or not 1 <= int(pick) <= len(e.accounts):
                print("✘ Opción no válida.")
                return 1
            account = e.accounts[int(pick) - 1]["id"]
        except cfsetup.SetupError as e:
            print(f"✘ {e}")
            return 1
    print(f"\n✔ Listo: {res['url']}")
    if not res["ready"]:
        print("  Cloudflare aún está activando la dirección (a veces tarda un par de minutos); Nova subirá la agenda sola cuando conteste.")
    print("  Abre la app del celular una vez en tu Wi-Fi y recibirá la nube sola. Ya puedes borrar la llave de Cloudflare si quieres.")
    return 0


def _cli_init(force):
    had = bool((load() or {}).get("token"))
    cfg = init(force=force)
    if force and had:
        print("✔ Token y clave NUEVOS. Lo anterior ya no vale: cambia NOVA_TOKEN en tu Worker (Cloudflare → Workers → tu Worker → Settings → Variables)")
        print("  y los celulares recibirán la clave nueva la próxima vez que estén en tu Wi-Fi.")
    elif had:
        print("Ya estaba creado (es el mismo de antes):")
    else:
        print("✔ Creado.")
    print(f"\n  Token del buzón (NOVA_TOKEN):  {cfg['token']}")
    print("\n  1. Despliega el buzón (README de nova-cloud/): pega ese token cuando te lo pida.")
    print("  2. Copia la dirección que te da Cloudflare (algo como https://nova-cloud.TU-USUARIO.workers.dev) y ejecuta:")
    print("       ./run.sh --cloud connect https://nova-cloud.TU-USUARIO.workers.dev")
    return 0


def _cli_connect(url):
    cfg = load() or {}
    if not (cfg.get("token") and cfg.get("key")):
        print("✘ Primero:  ./run.sh --cloud init")
        return 1
    try:
        cfg["url"] = clean_url(url)
    except ValueError as e:
        print(f"✘ {e}")
        return 1
    try:
        code, payload = _call(cfg, "GET")
    except CloudError as e:
        print(f"✘ {e}")
        return 1
    if code not in (200, 404):  # 404 = buzón vacío: es lo normal la primera vez
        print(f"✘ {explain(code, payload)}")
        return 1
    save(cfg)
    print(f"✔ Conectado a {cfg['url']}")
    try:
        rev, size = upload(cfg)
        print(f"✔ Primera copia subida ({size // 1024 + 1} KB cifrados). Los celulares vinculados recibirán la configuración la próxima vez que estén en tu Wi-Fi.")
    except CloudError as e:
        print(f"⚠ Guardado, pero la primera subida falló: {e}")
    print("  Nova (o el servicio --companion-service) la mantendrá al día sola.")
    return 0


def _cli_test():
    cfg = load()
    if not configured(cfg):
        print("✘ La nube no está configurada (./run.sh --cloud init y después connect).")
        return 1
    try:
        rev, _ = upload(cfg)
        data, at = fetch(cfg)
    except (CloudError, ValueError) as e:
        print(f"✘ {e}")
        return 1
    ok = data.get("rev") == rev
    print(f"{'✔' if ok else '✘'} Subir, bajar y descifrar: {'bien' if ok else 'no coincide'}  ·  {len(data.get('reminders', []))} recordatorios, {len(data.get('timers', []))} temporizadores")
    try:
        list_commands(cfg)
        print("✔ Órdenes del celular (crear y quitar recordatorios sin Wi-Fi): disponibles")
    except CloudError as e:
        print(f"⚠ {e}")
    return 0 if ok else 1


def _cli_status():
    cfg = load()
    if not configured(cfg):
        print("Nube: apagada." + ("" if (cfg or {}).get("token") else "  Para activarla:  ./run.sh --cloud init"))
        return 0
    print(f"Nube: {cfg['url']}")
    try:
        code, payload = _call(cfg, "GET", f"?since={'-'}")
    except CloudError as e:
        print(f"  ✘ {e}")
        return 1
    if code == 200:
        print(f"  Última copia en el buzón: {_stamp(payload.get('updated_at'))}")
    elif code == 404:
        print("  El buzón está vacío todavía (se llena en unos minutos si Nova está abierto).")
    else:
        print(f"  ✘ {explain(code, payload)}")
        return 1
    return 0


def turn_off():
    """Borra el token y la clave de este PC (los celulares se olvidan de la nube al verte en tu Wi-Fi). → True si había algo que borrar."""
    path = _path()
    if path.exists():
        path.unlink()
        return True
    return False


def _cli_off():
    if turn_off():
        print("✔ Nube apagada: borré el token y la clave de este PC. Los celulares se olvidarán de ella la próxima vez que estén en tu Wi-Fi.")
        print("  (Si quieres, borra también el Worker en Cloudflare.)")
    else:
        print("La nube ya estaba apagada.")
    return 0
