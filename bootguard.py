"""Red de seguridad de las actualizaciones. Solo usa la librería estándar a propósito: tiene que funcionar aunque la versión nueva esté rota.

Cómo funciona:
  1. Al actualizar, Nova anota desde qué commit venía (`record_update`).
  2. Cada arranque que NO llega a abrirse del todo cuenta un intento (`start`); al abrirse bien se borra la marca (`confirm`).
  3. Si una versión recién instalada falla dos veces seguidas antes de abrirse, el tercer arranque vuelve solo a la versión anterior
     y deja una nota para avisarte (y no volver a ofrecerte ese mismo commit).
  4. En Ajustes → Actualizaciones, «Volver a la versión anterior» hace lo mismo a mano.

El estado vive en ~/.local/share/asistente/update_state.json.
"""
import json
import os
import subprocess
import time
from pathlib import Path

STATE = Path.home() / ".local/share/asistente/update_state.json"
MAX_FAILED_STARTS = 2  # arranques seguidos sin abrirse tras actualizar, antes de volver atrás solos
HISTORY = 10


def _load():
    try:
        d = json.loads(STATE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d):
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, STATE)
    except OSError:
        pass  # la red de seguridad nunca debe impedir arrancar


def _git(root, *args, timeout=60):
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or r.stderr).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def record_update(from_full, from_label, to_full, to_label):
    """Anota una actualización hecha (y activa la vigilancia del arranque)."""
    d = _load()
    hist = [h for h in d.get("history", []) if isinstance(h, dict)]
    hist.append({"from": from_full, "from_label": from_label, "to": to_full, "to_label": to_label, "at": time.time()})
    d["history"] = hist[-HISTORY:]
    d["pending"] = {"from": from_full, "from_label": from_label, "to": to_full, "to_label": to_label, "starts": 0}
    _save(d)


def last_update():
    """La última actualización hecha, o None."""
    h = _load().get("history") or []
    return h[-1] if h and isinstance(h[-1], dict) else None


def can_rollback(root):
    """(posible, motivo, entrada). Se puede volver si la versión anterior sigue siendo un ancestro del commit actual y no hay cambios tuyos sin guardar."""
    last = last_update()
    if not last or not last.get("from"):
        return False, "no hay una actualización anterior a la que volver", None
    code, head = _git(root, "rev-parse", "HEAD")
    if code != 0:
        return False, "esta copia no es un clon de git", None
    if head == last["from"]:
        return False, "ya estás en la versión anterior", last
    if _git(root, "merge-base", "--is-ancestor", last["from"], "HEAD")[0] != 0:
        return False, "tu copia cambió desde esa actualización (tienes commits propios): vuelve a mano con git", last
    code, dirty = _git(root, "status", "--porcelain", "--untracked-files=no")
    if code == 0 and dirty:
        return False, "hay cambios tuyos sin guardar (git stash o git commit) y no quiero borrarlos", last
    return True, "", last


def rollback(root, reason="manual"):
    """Vuelve a la versión anterior (git reset --hard al commit de antes). → (ok, mensaje)."""
    ok, why, last = can_rollback(root)
    if not ok:
        return False, why
    code, out = _git(root, "reset", "--hard", "--quiet", last["from"])
    if code != 0:
        return False, f"git no pudo volver atrás: {out[-120:]}"
    d = _load()
    d.pop("pending", None)
    d["blocked"] = last.get("to", "")  # que no se vuelva a ofrecer justo ese commit
    d["rolled_back"] = {"from_label": last.get("to_label", ""), "to_label": last.get("from_label", ""), "reason": reason, "at": time.time()}
    _save(d)
    return True, f"Volví a {last.get('from_label') or last['from'][:7]}."


def blocked():
    """El commit al que se volvió atrás (para no ofrecerlo de nuevo), o ''."""
    return _load().get("blocked", "")


def take_rollback_notice():
    """Si hubo una vuelta atrás desde la última vez que se miró, devuelve el aviso (una sola vez)."""
    d = _load()
    note = d.pop("rolled_back", None)
    if note:
        _save(d)
    return note


def start(root):
    """Al arrancar: cuenta el intento y, si la versión nueva ya falló demasiadas veces, vuelve atrás. → mensaje o ''."""
    d = _load()
    pend = d.get("pending")
    if not pend:
        return ""
    if int(pend.get("starts", 0)) >= MAX_FAILED_STARTS:
        ok, msg = rollback(root, reason="la versión nueva no llegó a abrirse")
        return (f"⏪ {pend.get('to_label', 'La versión nueva')} no llegó a abrirse {MAX_FAILED_STARTS} veces seguidas. {msg}"
                if ok else f"⚠ {pend.get('to_label', 'La versión nueva')} no llega a abrirse y no pude volver atrás sola: {msg}")
    pend["starts"] = int(pend.get("starts", 0)) + 1
    d["pending"] = pend
    _save(d)
    return ""


def confirm():
    """Nova llegó a abrirse: la versión nueva funciona."""
    d = _load()
    if d.pop("pending", None) is not None:
        _save(d)
