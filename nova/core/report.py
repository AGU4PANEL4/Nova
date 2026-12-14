"""`./run.sh --report`: un solo archivo con todo lo que hace falta para entender qué le pasa a Nova en TU equipo (sistema, Hyprland, música, voz,
rutinas, el diagnóstico completo y los últimos eventos), con las claves tapadas. Se guarda en tu carpeta personal y se copia al portapapeles.
"""
import contextlib
import io
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from nova.core import config, eventlog

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_SECRET_NAME = re.compile(r"(?i)KEY|TOKEN|SECRET|PASSWORD|PASSWD|TOPIC|COOKIE")


def _run(cmd, timeout=6):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "").strip() if r.returncode == 0 else f"(falló: {(r.stderr or r.stdout or '').strip()[:120]})"
    except (OSError, subprocess.SubprocessError) as e:
        return f"({type(e).__name__}: {e})"


def _section(title, fn):
    """Una sección del reporte; si falla, lo dice y sigue con las demás."""
    try:
        body = fn()
        body = "\n".join(body) if isinstance(body, (list, tuple)) else str(body)
    except Exception as e:
        body = f"(no pude obtener esta parte: {type(e).__name__}: {e})"
    return f"\n## {title}\n{body.strip() or '(vacío)'}\n"


def sistema():
    os_rel = {}
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            k, _, v = line.partition("=")
            os_rel[k] = v.strip('"')
    except OSError:
        pass
    ver = "sin git (no es una copia clonada)"
    try:
        from nova.core import updater
        commit, branch = updater.current()
        if commit:
            ver = f"{updater.version()} · commit {commit} · rama {branch} · canal de actualizaciones: {updater.channel()}"
    except Exception:
        pass
    return [f"Nova: versión {ver}", f"Sistema: {os_rel.get('PRETTY_NAME', platform.platform())} · kernel {platform.release()}",
            f"Python: {platform.python_version()} · sesión: {os.environ.get('XDG_SESSION_TYPE', '?')} · escritorio: {os.environ.get('XDG_CURRENT_DESKTOP', '?')}",
            f"Fecha: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}"]


def hyprland():
    from nova.system import hyprwin
    if not shutil.which("hyprctl"):
        return "hyprctl no está instalado (¿no usas Hyprland?)"
    out = [(_run(["hyprctl", "version"]).splitlines() or ["?"])[0]]
    lua = hyprwin._lua_supported()
    out.append("sintaxis de dispatch: " + ("Lua (0.55+)" if lua else "clásica" if lua is False else "no se pudo saber"))
    out.append("ventanas (→ la de Nova):")
    out += ["  " + l for l in hyprwin.describe_clients()]
    log = Path(hyprwin.LOG)
    if log.exists():
        out.append("modo mini, últimas líneas del registro:")
        out += ["  " + l[:230] for l in log.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]]
    return out


def musica():
    from nova.system import music, playback, players
    out = []
    c = players.chosen()
    out.append(f"reproductor elegido: {c['label']} (mpris: {c.get('mpris') or '—'}, comando: {c.get('cmd') or '—'})" if c else "reproductor elegido: ninguno (automático)")
    out.append(f"música interna de Nova (mpv): {'sonando/abierta' if music.is_running() else 'no está abierta'}")
    if shutil.which("playerctl"):
        names = _run(["playerctl", "-l"]).splitlines()
        out.append("playerctl -l: " + (", ".join(names) if names else "ningún reproductor abierto"))
        for n in names:
            if n.startswith("("):
                break
            st = _run(["playerctl", "-p", n, "status"])
            meta = _run(["playerctl", "-p", n, "metadata", "--format", "{{artist}} - {{title}}"])
            out.append(f"  {n}: {st} · {meta}")
        try:
            out.append(f"a quién le tocan las órdenes (pausa, siguiente…): {playback.route()}")
        except Exception as e:
            out.append(f"(route falló: {e})")
    else:
        out.append("playerctl no está instalado: no se pueden controlar reproductores externos")
    return out


def voz():
    from nova.voice import voices
    m = Path(config.PIPER_MODEL)
    if not m.exists():
        return f"sin modelo de Piper ({m.name}); se usa espeak-ng"
    info, t = voices.model_info(m), voices.tuning(m)
    return [f"voz: {m.stem} · {info.get('rate', '?')} Hz · calidad {info.get('quality', '?')} · hablantes {info.get('speakers', 1)}",
            f"ajuste: estilo {t['style']} · velocidad {t['speed']}" + (f" · hablante {t['speaker']}" if info.get("speakers", 1) > 1 else ""),
            f"valores de la propia voz: noise_scale={info.get('noise_scale')} noise_w={info.get('noise_w')} length_scale={info.get('length_scale')}"]


def rutinas():
    from nova.features import routines
    items, problems = routines.load()
    out = [f"{len(items)} rutinas ({routines.PATH})"]
    out += [f"  {r.name}: {len(r.steps)} pasos · frases: {', '.join(r.phrases)}" for r in items]
    out += [f"  problema: {p[:140]}" for p in problems]
    return out


def configuracion():
    out = []
    for k in sorted(dir(config)):
        if not k.isupper() or k.startswith("_"):
            continue
        v = getattr(config, k)
        if not isinstance(v, (str, int, float, bool, list, tuple, Path)):
            continue
        if _SECRET_NAME.search(k):
            out.append(f"{k} → {'definida (oculta)' if v else 'vacía'}")
            continue
        out.append(f"{k} = {repr(v) if not isinstance(v, Path) else str(v)}")
    return out


def diagnostico(mic=False):
    from nova.core import doctor
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        doctor.run(mic=mic, say=False, see=False, phone=False)
    return _ANSI.sub("", buf.getvalue())


def latencia():
    from nova.core import latency
    return latency.summary()


def eventos():
    lines = eventlog.tail(100)
    return lines or ["(aún no hay registro: se crea al usar Nova con ./run.sh; este reporte no incluye lo que pasó antes de activarlo)"]


def build(mic=False):
    head = (f"REPORTE DE NOVA · {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
            "Las claves y tokens van tapados. Las últimas líneas del registro pueden incluir frases que dijiste: revísalo antes de compartirlo.\n")
    parts = [head]
    for title, fn in (("Sistema", sistema), ("Hyprland y modo mini", hyprland), ("Música", musica), ("Voz", voz), ("Latencia de los turnos", latencia), ("Rutinas", rutinas),
                      ("Configuración (sin secretos)", configuracion), ("Diagnóstico (--doctor)", lambda: diagnostico(mic)),
                      ("Últimos eventos (consola de Nova)", eventos)):
        parts.append(_section(title, fn))
    text = "".join(parts).replace(str(Path.home()), "~")
    return eventlog.redact(text)


def run(mic=False, out_dir=None):
    text = build(mic)
    d = Path(out_dir) if out_dir else Path.home()
    path = d / f"nova-reporte-{time.strftime('%Y%m%d-%H%M%S')}.txt"
    path.write_text(text, encoding="utf-8")
    copied = False
    if shutil.which("wl-copy"):
        try:
            subprocess.run(["wl-copy"], input=text, text=True, timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            copied = True
        except (OSError, subprocess.SubprocessError):
            pass
    print(f"📄 Reporte guardado en {path} ({len(text.splitlines())} líneas)" + (" y copiado al portapapeles." if copied else "."))
    print("   Revísalo antes de compartirlo: no lleva claves, pero sí las últimas cosas que dijiste.")
    return 0
