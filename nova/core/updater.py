"""Actualizaciones de Nova desde su repositorio de git: comprobar si hay cambios nuevos y aplicarlos con tu permiso.

Nova funciona como un clon de git (git clone …/Nova.git). Comprobar = `git fetch` + mirar qué hay nuevo; actualizar =
`git merge --ff-only` (solo avanza, nunca pisa nada tuyo: si tienes cambios sin guardar o commits propios, se niega y te lo explica).
Tu .env, voces y modelos están fuera de git, así que no se tocan. Nada se aplica solo: siempre pregunta.

Qué versiones recibes (canal, en Ajustes o UPDATE_CHANNEL):
· «tags»   (por defecto) las VERSIONES: etiquetas v0.1.0-alpha.1, v0.1.0-beta.2, v0.1.0… (la más alta que esté en tu rama). Incluye alpha/beta.
· «stable» igual, pero solo versiones finales (sin -alpha/-beta/-rc).
· «dev»    cada commit de la rama (lo que hacía antes). Si el repositorio aún no tiene ninguna etiqueta de versión, «tags» también sigue los commits.
"""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import sys

from nova.core import config

if str(config.BASE) not in sys.path:
    sys.path.insert(0, str(config.BASE))
import bootguard  # noqa: E402  (en la raíz del proyecto: solo librería estándar, para funcionar aunque lo demás esté roto)

CHANNELS = ("tags", "stable", "dev")
_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$")

# Estados de comprobar()
UP_TO_DATE, AVAILABLE, AHEAD, DIVERGED, ERROR, NOT_GIT = "up_to_date", "available", "ahead", "diverged", "error", "not_git"


@dataclass
class Info:
    state: str
    message: str = ""
    behind: int = 0
    ahead: int = 0
    local: str = ""      # commit actual (corto)
    remote: str = ""     # último commit de la rama remota (corto)
    remote_full: str = ""
    branch: str = ""
    url: str = ""
    commits: list = field(default_factory=list)  # títulos de los commits nuevos (los más recientes primero)
    target: str = ""     # versión (etiqueta) a la que se actualizaría, p. ej. «v0.1.0-beta.1»; vacío si se siguen commits
    channel: str = ""


@dataclass
class Result:
    ok: bool
    message: str
    before: str = ""
    after: str = ""
    deps: str = ""  # "", "instaladas" o el motivo de que no se pudieran instalar


def semver_key(tag):
    """Orden de versiones (SemVer): v0.1.0-alpha.1 < v0.1.0-alpha.2 < v0.1.0-beta.1 < v0.1.0-rc.1 < v0.1.0 < v0.1.1 < v0.2.0. None si no es una versión."""
    m = _TAG.match(tag or "")
    if not m:
        return None
    pre = m.group(4)
    if pre is None:
        pre_key = (1,)  # una versión final es MÁS nueva que cualquiera de sus pre-versiones
    else:  # los números se comparan como números, el texto alfabéticamente, y un número es menor que un texto (regla de SemVer)
        pre_key = (0, tuple((0, int(x), "") if x.isdigit() else (1, 0, x) for x in pre.split(".")))
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), pre_key)


def is_prerelease(tag):
    k = semver_key(tag)
    return bool(k) and k[3] != (1,)


def channel():
    """El canal elegido en Ajustes o, si no, el de UPDATE_CHANNEL (tags por defecto)."""
    from nova.ui import uiprefs
    c = uiprefs.get("update_channel") or config.UPDATE_CHANNEL
    return c if c in CHANNELS else "tags"


def version(root=None):
    """La versión instalada para mostrar: «v0.1.0-alpha.1», «v0.1.0-alpha.1-5-gabc1234» (5 cambios después de esa versión) o el commit corto si aún no hay etiquetas."""
    root = Path(root or config.BASE)
    if not is_git_checkout(root):
        return ""
    return _git(root, "describe", "--tags", "--always", "--match", "v[0-9]*")[1]  # (solo versiones de Nova: las etiquetas app-vX.Y.Z son de la app móvil)


def _best_tag(root, upstream, stable_only=False):
    """(la versión más alta que esté en tu rama, ¿hay alguna versión en el repositorio?)."""
    code, out = _git(root, "tag", "--list", "v*", "--merged", upstream)
    tags = [(semver_key(t), t) for t in (out.splitlines() if code == 0 else []) if semver_key(t)]
    if stable_only:
        tags_ok = [x for x in tags if x[0][3] == (1,)]
    else:
        tags_ok = tags
    return (max(tags_ok)[1] if tags_ok else None), bool(tags)


def _env():
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "LC_ALL": "C", "GIT_ASKPASS": "echo", "SSH_ASKPASS": "echo"})
    env["GIT_SSH_COMMAND"] = env.get("GIT_SSH_COMMAND", "ssh") + " -o BatchMode=yes -o ConnectTimeout=10"
    return env


def _git(root, *args, timeout=30):
    """(código, salida) de `git -C root …`; nunca lanza ni se queda esperando contraseñas."""
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout, env=_env())
        return r.returncode, (r.stdout if r.returncode == 0 else (r.stderr or r.stdout)).strip()
    except subprocess.TimeoutExpired:
        return 124, "tardó demasiado"
    except OSError as e:
        return 127, str(e)


def is_git_checkout(root=None):
    root = Path(root or config.BASE)
    return bool(shutil.which("git")) and (root / ".git").exists() and _git(root, "rev-parse", "--is-inside-work-tree")[0] == 0


def _upstream(root):
    """(remoto, rama_remota_completa) que sigue la rama actual; si no tiene, origin/<rama>."""
    code, branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if code != 0 or branch == "HEAD":
        return None, None, branch
    code, up = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if code == 0 and "/" in up:
        return up.split("/", 1)[0], up, branch
    return "origin", f"origin/{branch}", branch


def current(root=None):
    """Commit y rama actuales, para mostrarlos en Ajustes: («a1b2c3d», «main») o («», «»)."""
    root = Path(root or config.BASE)
    if not is_git_checkout(root):
        return "", ""
    return _git(root, "rev-parse", "--short", "HEAD")[1], _git(root, "rev-parse", "--abbrev-ref", "HEAD")[1]


def check(root=None, timeout=30):
    """Consulta el repositorio (git fetch) y dice si hay commits nuevos. No cambia ningún archivo."""
    root = Path(root or config.BASE)
    if not shutil.which("git"):
        return Info(NOT_GIT, "No tienes git instalado (sudo pacman -S git), así que no puedo buscar actualizaciones.")
    if not is_git_checkout(root):
        return Info(NOT_GIT, "Esta copia de Nova no es un clon de git, así que no puede actualizarse sola. Instálala con «git clone» (mira el README).")
    remote, upstream, branch = _upstream(root)
    if not remote:
        return Info(ERROR, "Estás en un estado «detached HEAD»: cambia a una rama (git switch main) para poder actualizar.", branch=branch)
    url = _git(root, "remote", "get-url", remote)[1]
    code, out = _git(root, "fetch", "--quiet", "--tags", remote, timeout=timeout)
    if code != 0:
        low = out.lower()
        hint = (" (¿el repositorio es privado o te falta iniciar sesión en GitHub?)" if any(w in low for w in ("authentication", "could not read", "denied", "403", "404", "not found"))
                else " (¿sin internet?)" if any(w in low for w in ("resolve", "unable to access", "network", "tardó", "timed out", "connect")) else "")
        return Info(ERROR, f"No pude consultar el repositorio{hint}.", branch=branch, url=url)
    code, counts = _git(root, "rev-list", "--left-right", "--count", f"HEAD...{upstream}")
    if code != 0:
        return Info(ERROR, f"No encuentro la rama «{upstream}» en el repositorio.", branch=branch, url=url)
    ahead, behind = (int(x) for x in counts.split())
    chan = channel()
    if chan != "dev":
        tag, any_versions = _best_tag(root, upstream, stable_only=(chan == "stable"))
        if tag:
            return _check_tag(root, tag, chan, branch, url, remote)
        if any_versions:  # solo hay pre-versiones y pediste estables
            local = _git(root, "rev-parse", "--short", "HEAD")[1]
            return Info(UP_TO_DATE, "Todavía no hay una versión estable: solo alpha/beta. Cambia el canal en Ajustes si quieres recibirlas.", local=local, branch=branch, url=url, channel=chan)
        # sin ninguna etiqueta de versión en el repositorio: se siguen los commits, como en el canal «dev»
    local = _git(root, "rev-parse", "--short", "HEAD")[1]
    remote_full = _git(root, "rev-parse", upstream)[1]
    info = Info(UP_TO_DATE, behind=behind, ahead=ahead, local=local, remote=remote_full[:7], remote_full=remote_full, branch=branch, url=url)
    if behind and ahead:
        info.state, info.message = DIVERGED, f"Tienes {ahead} commit(s) propios y el repositorio tiene {behind} nuevos: no se puede avanzar sin mezclarlos (git pull --rebase)."
    elif behind:
        info.state = AVAILABLE
        info.commits = _git(root, "log", "--format=%s", "-n", "8", f"HEAD..{upstream}")[1].splitlines()
        info.message = f"Hay {behind} cambio{'s' if behind != 1 else ''} nuevo{'s' if behind != 1 else ''}."
    elif ahead:
        info.state, info.message = AHEAD, f"Estás {ahead} commit(s) por delante del repositorio (sin publicar): no hay nada que actualizar."
    else:
        info.message = "Nova está al día."
    return info


def _check_tag(root, tag, chan, branch, url, remote):
    """Compara tu copia con una versión (etiqueta): ¿está al día, hay una nueva, o tienes algo propio?"""
    target = _git(root, "rev-parse", f"{tag}^{{commit}}")[1]
    local_full = _git(root, "rev-parse", "HEAD")[1]
    local = local_full[:7]
    info = Info(UP_TO_DATE, local=local, remote=target[:7], remote_full=target, branch=branch, url=url, target=tag, channel=chan)
    if local_full == target:
        info.message = f"Nova está al día ({tag})."
    elif _git(root, "merge-base", "--is-ancestor", "HEAD", target)[0] == 0:
        info.state = AVAILABLE
        info.behind = int(_git(root, "rev-list", "--count", f"HEAD..{target}")[1] or 0)
        info.commits = _git(root, "log", "--format=%s", "-n", "8", f"HEAD..{target}")[1].splitlines()
        now = version(root)
        info.message = f"Hay una versión nueva: {tag}" + (f" (tienes {now})." if now else ".")
    elif _git(root, "merge-base", "--is-ancestor", target, "HEAD")[0] == 0:
        info.state = AHEAD
        info.ahead = int(_git(root, "rev-list", "--count", f"{target}..HEAD")[1] or 0)
        info.message = f"Tu copia ya incluye {tag} y tiene {info.ahead} cambio(s) más: no hay nada que actualizar."
    else:
        info.state = DIVERGED
        info.message = f"Tu copia y {tag} tienen historias distintas (tienes commits propios): no se puede avanzar sin mezclarlos (git pull --rebase)."
    return info


def _req_hash(root):
    f = Path(root) / "requirements.txt"
    return hashlib.sha256(f.read_bytes()).hexdigest() if f.exists() else ""


def install_deps(root=None):
    """Instala las dependencias con uv en el .venv (igual que install.sh; piper-tts se instala aparte). → (ok, mensaje)."""
    root = Path(root or config.BASE)
    py = root / ".venv/bin/python"
    if not (shutil.which("uv") and py.exists()):
        return False, f"instálalas a mano: uv pip install --python {py} -r requirements.txt"
    req = [ln for ln in (root / "requirements.txt").read_text().splitlines() if not ln.startswith("piper-tts")]
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write("\n".join(req) + "\n")
    try:
        r = subprocess.run(["uv", "pip", "install", "--python", str(py), "-r", f.name], capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}"
    finally:
        os.unlink(f.name)
    return r.returncode == 0, (r.stderr or r.stdout).strip()[-200:]


def apply(root=None, timeout=60):
    """Avanza al último commit (solo fast-forward). Se niega si hay cambios sin guardar en archivos de Nova, commits propios o ramas distintas."""
    root = Path(root or config.BASE)
    info = check(root, timeout=timeout)
    if info.state == NOT_GIT or info.state == ERROR:
        return Result(False, info.message)
    if info.state == UP_TO_DATE:
        return Result(True, "Ya tienes la última versión.", info.local, info.local)
    if info.state == AHEAD:
        return Result(False, info.message)
    if info.state == DIVERGED:
        return Result(False, info.message)
    code, dirty = _git(root, "status", "--porcelain", "--untracked-files=no")
    if code == 0 and dirty:
        files = ", ".join(ln.split(None, 1)[-1] for ln in dirty.splitlines()[:4])  # «_M ruta»: _git recorta el espacio inicial
        return Result(False, f"Hay cambios tuyos sin guardar en {files}{'…' if len(dirty.splitlines()) > 4 else ''}. Guárdalos con git commit (o git stash) y vuelve a intentarlo.")
    before_hash = _req_hash(root)
    before_version = version(root) or info.local
    before_full = _git(root, "rev-parse", "HEAD")[1]
    code, out = _git(root, "merge", "--ff-only", "--quiet", f"{info.remote_full}", timeout=timeout)
    if code != 0:
        return Result(False, f"No pude aplicar la actualización: {out[-160:]}", info.local)
    after = _git(root, "rev-parse", "--short", "HEAD")[1]
    shown_before, shown_after = before_version, version(root) or after
    bootguard.record_update(before_full, shown_before, _git(root, "rev-parse", "HEAD")[1], shown_after)  # para poder volver atrás
    deps = ""
    if _req_hash(root) != before_hash:
        ok, msg = install_deps(root)
        deps = "instaladas" if ok else msg
    return Result(True, f"Actualizada ({shown_before} → {shown_after}).", info.local, after, deps)


def can_rollback(root=None):
    """(posible, motivo, entrada) de volver a la versión anterior a la última actualización."""
    return bootguard.can_rollback(Path(root or config.BASE))


def rollback(root=None):
    """Vuelve a la versión de antes de la última actualización (y reinstala las dependencias si cambiaron). → Result."""
    root = Path(root or config.BASE)
    ok, why, last = bootguard.can_rollback(root)
    if not ok:
        return Result(False, f"No puedo volver atrás: {why}.")
    before_hash = _req_hash(root)
    before = _git(root, "rev-parse", "--short", "HEAD")[1]
    ok, msg = bootguard.rollback(root)
    if not ok:
        return Result(False, msg)
    after = _git(root, "rev-parse", "--short", "HEAD")[1]
    deps = ""
    if _req_hash(root) != before_hash:
        good, text = install_deps(root)
        deps = "instaladas" if good else text
    return Result(True, msg, before, after, deps)


# ───────────── cuándo comprobar solas y qué se omitió ─────────────
def auto_enabled():
    from nova.ui import uiprefs
    return bool(uiprefs.get("update_auto", True)) and config.UPDATE_CHECK_HOURS > 0


def skipped(info):
    """¿Dijiste «ahora no» a ESTE commit (o volviste atrás desde él)? Un commit más nuevo vuelve a avisar."""
    from nova.ui import uiprefs
    return bool(info.remote_full) and (uiprefs.get("update_skipped") == info.remote_full or bootguard.blocked() == info.remote_full)


def skip(info):
    from nova.ui import uiprefs
    uiprefs.set(update_skipped=info.remote_full)


def mark_checked():
    from nova.ui import uiprefs
    uiprefs.set(update_checked=time.time())


def due():
    """¿Ya toca comprobar? (al abrir si pasó más de UPDATE_CHECK_HOURS desde la última vez)."""
    from nova.ui import uiprefs
    return time.time() - float(uiprefs.get("update_checked", 0) or 0) >= config.UPDATE_CHECK_HOURS * 3600
