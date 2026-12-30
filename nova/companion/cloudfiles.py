"""Copia cifrada en la nube de lo que se envía al celular, para bajarlo con el PC apagado. Se borra sola a los 7 días."""
import base64
import json
import os
import secrets
import threading
import urllib.error
import urllib.request
from pathlib import Path

from nova.companion import cloud

CHUNK = 700_000
MAX_BYTES = 25 * 1024 * 1024


def _seal(key, data, aad):
    nonce = os.urandom(12)
    return base64.b64encode(nonce + cloud._aes(key).encrypt(nonce, data, aad.encode())).decode("ascii")


def _send(cfg, method, path, body):
    req = urllib.request.Request(cfg["url"].rstrip("/") + path, data=body.encode(), method=method,
                                 headers={"Authorization": f"Bearer {cfg['token']}", "User-Agent": cloud.UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        r.read()


def upload(path, cfg=None, send=_send):
    """Sube un archivo (cada trozo cifrado y atado a su posición). → True si quedó en la nube."""
    cfg = cfg or cloud.load()
    path = Path(path)
    if not cloud.configured(cfg):
        return False
    try:
        size = path.stat().st_size
        if size > MAX_BYTES:
            print(f"[nube] «{path.name}» pasa de 25 MB: solo se puede bajar por Wi-Fi", flush=True)
            return False
        fid = secrets.token_urlsafe(18)
        parts = max(1, -(-size // CHUNK))
        with path.open("rb") as f:
            for n in range(parts):
                send(cfg, "PUT", f"/v1/files/{fid}/{n}", _seal(cfg["key"], f.read(CHUNK), f"nova-file:{fid}:{n}:{parts}"))
        meta = json.dumps({"name": path.name, "size": size}, ensure_ascii=False).encode("utf-8")
        send(cfg, "POST", f"/v1/files/{fid}", json.dumps({"parts": parts, "meta": _seal(cfg["key"], meta, f"nova-filemeta:{fid}")}))
        return True
    except urllib.error.HTTPError as e:
        why = "actualiza tu buzón con ./run.sh --cloud setup" if e.code == 404 else f"el buzón respondió {e.code}"
        print(f"[nube] no subí «{path.name}»: {why}", flush=True)
    except Exception as e:  # noqa: BLE001 - la nube es un extra: nunca debe romper el envío normal
        print(f"[nube] no subí «{path.name}»: {type(e).__name__}", flush=True)
    return False


def upload_later(path):
    """En otro hilo (no demora la interfaz). No es «daemon»: la orden de terminal espera a que termine."""
    if cloud.configured():
        threading.Thread(target=upload, args=(path,), name="cloud-file").start()
