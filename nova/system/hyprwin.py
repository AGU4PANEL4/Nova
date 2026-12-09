"""La ventana de Nova bajo Hyprland, para el modo mini.

En Wayland una aplicación no decide el tamaño de su ventana: lo decide el compositor. Si la ventana está en mosaico, encoger el
contenido deja el resto del hueco transparente (y Hyprland le aplica blur). Por eso aquí es el propio Hyprland quien la hace
flotante, la dimensiona y la coloca (por `hyprctl`), se COMPRUEBA que el tamaño se aplicó, y al salir se deja como estaba.

Todo lo que pasa se anota en la consola y en ~/.local/share/asistente/mini-debug.log (para poder ver qué dijo Hyprland), y se tolera
que el formato del JSON de Hyprland cambie entre versiones. También sirve de herramienta de diagnóstico:
    python -m nova.system.hyprwin info      # qué ventanas ve y cuál cree que es Nova
    python -m nova.system.hyprwin enter     # prueba el modo mini sobre la ventana de Nova abierta (se identifica por su título)
    python -m nova.system.hyprwin leave"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from nova.core import config

CLASS = "asistente"
REV = 4  # súbelo cuando cambie CÓMO se decide si el modo mini funciona: reactiva el botón que Nova quitó sola tras fallos anteriores
TOLERANCE = 16  # px de diferencia aceptables entre el tamaño pedido y el real
LOG = Path.home() / ".local/share/asistente/mini-debug.log"
_state = {"last": None}
LUA_FROM = (0, 55)   # desde Hyprland 0.55 `hyprctl dispatch` espera una expresión Lua (hl.dsp.…), ya no «nombre argumentos»
_mode = {"lua": None}  # None = aún no se sabe; True = Lua; False = sintaxis clásica
_VERSION_RE = re.compile(r"hyprland\s+v?(\d+)\.(\d+)", re.I)
_LUA_ERR = re.compile(r"error|warning|expected|attempt to|invalid|unknown|nil value", re.I)


def revive_button(prefs, fail_limit):
    """Si Nova quitó sola el botón del modo mini tras `fail_limit` fallos (no lo apagaste tú) y esta versión arregla cosas, lo devuelve
    una vez. → True si lo reactivó. `prefs` es el módulo uiprefs."""
    revived = False
    if prefs.get("mini_rev") != REV:
        if not prefs.get("mini_enabled", True) and int(prefs.get("mini_fails", 0) or 0) >= fail_limit:
            prefs.set(mini_enabled=True, mini_fails=0)
            revived = True
        prefs.set(mini_rev=REV)
    return revived


def _log(msg):
    line = f"[modo mini] {msg}"
    print(line, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 200_000:
            LOG.write_text("", encoding="utf-8")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def _run(cmd, timeout=3):
    r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or b"").decode(errors="replace").strip() or f"código {r.returncode}")
    return r.stdout.decode(errors="replace")


def available():
    """¿Hay un Hyprland al que pedirle cosas? Basta con la variable de sesión, o con que `hyprctl` responda."""
    if not shutil.which("hyprctl"):
        return False
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return True
    try:
        _run(["hyprctl", "version"])
        return True
    except Exception:
        return False


def _json(what):
    out = _run(["hyprctl", what, "-j"])
    try:
        return json.loads(out or "[]")
    except ValueError:
        raise RuntimeError(f"hyprctl {what} -j no devolvió JSON: {out[:80]!r}")


def _pair(v):
    return [int(v[0]), int(v[1])] if isinstance(v, (list, tuple)) and len(v) >= 2 else None


def _size(c):
    return _pair(c.get("size")) if c else None


def _match(clients):
    """Cuál de esos clientes es nuestra ventana. Por PID primero (es siempre nuestro proceso, sea cual sea el nombre con que el
    escritorio la anuncie), luego por clase y por último por título."""
    pid = os.getpid()
    clients = [c for c in clients if not str(c.get("title", "")).endswith(" — iniciando")]  # la pantalla de inicio comparte proceso y clase
    for test in (lambda c: c.get("pid") == pid,
                 lambda c: CLASS in (str(c.get("class", "")).lower(), str(c.get("initialClass", "")).lower()),
                 lambda c: str(c.get("title", "")) == config.NAME):
        for c in clients:
            if test(c):
                return c
    return None


def describe_clients():
    """Para diagnóstico: una línea por ventana que ve Hyprland, marcando la que creemos nuestra."""
    try:
        clients = _json("clients")
    except Exception as e:
        return [f"(no pude leer las ventanas: {type(e).__name__}: {e})"]
    mine = _match(clients)
    return [f"{'→ ' if c is mine else '  '}clase={c.get('class')!r} título={str(c.get('title'))[:30]!r} pid={c.get('pid')} "
            f"flotante={c.get('floating')} tamaño={c.get('size')}" for c in clients]


def find_client(wait=0.0):
    """El cliente de Hyprland que es nuestra ventana, o None. Con `wait` espera a que aparezca (al arrancar aún no existe)."""
    end = time.time() + wait
    while True:
        try:
            c = _match(_json("clients"))
            if c is not None:
                return c
        except Exception as e:
            _state["last"] = f"{type(e).__name__}: {e}"
        if time.time() >= end:
            return None
        time.sleep(0.25)


def _lua_supported():
    """¿Este Hyprland habla Lua en `dispatch` (0.55+)? True / False, o None si no se pudo saber la versión."""
    if _mode["lua"] is None:
        try:
            m = _VERSION_RE.search(_run(["hyprctl", "version"]))
            if m:
                _mode["lua"] = (int(m.group(1)), int(m.group(2))) >= LUA_FROM
        except Exception:
            pass
    return _mode["lua"]


def _q(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _dsp(path, **kw):
    """Una expresión Lua de Hyprland: _dsp('window.resize', x=380, y=330, window='address:0x1') →
    hl.dsp.window.resize({ x = 380, y = 330, window = "address:0x1" })"""
    parts = []
    for k, v in kw.items():
        if v is None:
            continue
        parts.append(f"{k} = " + (str(v).lower() if isinstance(v, bool) else _q(v) if isinstance(v, str) else str(v)))
    return f"hl.dsp.{path}(" + ("{ " + ", ".join(parts) + " }" if parts else "") + ")"


def _send(style, name, arg, lua):
    """Un solo intento de `hyprctl dispatch`, en la sintaxis indicada. Devuelve lo que contestó Hyprland o lanza RuntimeError."""
    cmd = ["hyprctl", "dispatch", lua] if style == "lua" else ["hyprctl", "dispatch", name, arg]
    shown = lua if style == "lua" else f"{name} {arg}"
    out = _run(cmd).strip()
    _log(f"hyprctl dispatch {shown}  →  {out or '(sin respuesta)'}")
    # clásico: Hyprland contesta «ok»; cualquier otra cosa es un error aunque el código de salida sea 0.
    # Lua: lo que conteste en un acierto no está tan fijado, así que solo se tratan como error los mensajes que lo parecen
    # (el tamaño, que es lo que importa, se comprueba aparte).
    if out and ((style == "lua" and _LUA_ERR.search(out)) or (style == "legacy" and out.lower() != "ok")):
        raise RuntimeError(f"Hyprland respondió «{out[:100]}» a {shown[:70]}")
    return out


def _dispatch(name, arg, lua=None):
    """Un `hyprctl dispatch` en la sintaxis que entienda tu Hyprland: Lua desde 0.55 (`lua`), clásica antes (`name arg`).
    Si no se sabe la versión, prueba Lua y, si falla, la clásica; se recuerda la que funcionó."""
    mode = _lua_supported()
    exprs = [lua] if isinstance(lua, str) else list(lua or [])  # `lua` puede ser una expresión o varias alternativas (por si el nombre cambia entre versiones)
    order = [("legacy", None)] if mode is False or not exprs else [("lua", x) for x in exprs] + [("legacy", None)]
    errors = []
    for style, expr in order:
        try:
            out = _send(style, name, arg, expr)
            _mode["lua"] = style == "lua"
            return out
        except RuntimeError as e:
            errors.append(f"{'Lua' if style == 'lua' else 'clásica'}: {e}")
    raise RuntimeError(errors[0] if len(errors) == 1 else " | ".join(errors))


def _float(sel, on):
    return _dispatch("setfloating" if on else "settiled", sel, _dsp("window.float", action="set" if on else "unset", window=sel))


def _resize(sel, w, h):
    return _dispatch("resizewindowpixel", f"exact {w} {h},{sel}", _dsp("window.resize", x=w, y=h, window=sel))


def _fullscreen_state(c):
    """0 = normal, 1 = maximizada, 2 = pantalla completa (campo `fullscreen` del JSON de Hyprland; tolera que falte o sea otra cosa)."""
    try:
        return max(0, min(2, int(c.get("fullscreen") or 0)))
    except (TypeError, ValueError):
        return 0


def _set_fullscreen(sel, mode):
    """Quita (mode=0) o pone (1 maximizada, 2 completa) el estado de pantalla completa. Hyprland no deja cambiar el tamaño ni la posición
    de una ventana en pantalla completa («Window is fullscreen»), así que hay que quitarlo antes."""
    if mode == 0:
        try:
            return _dispatch("fullscreenstate", f"0 0,{sel}", _dsp("window.fullscreen_state", internal=0, client=0, action="set", window=sel))
        except RuntimeError as e:
            _log(f"fullscreen_state no valió ({e}); pruebo con fullscreen unset")
            return _dispatch("fullscreen", f"0 unset,{sel}", _dsp("window.fullscreen", mode="fullscreen", action="unset", window=sel))
    return _dispatch("fullscreen", f"{0 if mode == 2 else 1} set,{sel}",   # clásico: 0 = pantalla completa, 1 = maximizada
                     _dsp("window.fullscreen", mode="maximized" if mode == 1 else "fullscreen", action="set", window=sel))


def _move(sel, x, y):
    return _dispatch("movewindowpixel", f"exact {x} {y},{sel}", _dsp("window.move", x=x, y=y, window=sel))


_DIRS = {"l": "left", "r": "right", "u": "up", "d": "down"}


def _to_lua(name, args):
    """Los dispatchers clásicos que usa Nova (tools.py, apps.py) traducidos a Lua; None si no hay traducción conocida."""
    a = [str(x) for x in args]
    ws = lambda v: str(v)  # la API Lua pide el workspace como texto: "3", "name:chat", "special:magic"
    if name == "exec" and a:
        return f"hl.dsp.exec_cmd({_q(' '.join(a))})"
    if name == "workspace" and a:  # según la referencia de la API Lua, cambiar de workspace es focus({ workspace = … }); por si en tu versión se llama distinto, se prueba también workspace.change
        return (_dsp("focus", workspace=ws(a[0])), _dsp("workspace.change", workspace=ws(a[0])))
    if name == "movetoworkspace" and a:
        return _dsp("window.move", workspace=ws(a[0]))
    if name == "killactive":
        return _dsp("window.close")
    if name == "fullscreen":
        return _dsp("window.fullscreen", mode="maximized" if a and a[0] == "1" else "fullscreen")
    if name == "togglefloating":
        return _dsp("window.float", action="toggle")
    if name == "movefocus" and a and a[0] in _DIRS:
        return _dsp("focus", direction=_DIRS[a[0]])
    if name == "focuswindow" and a:
        return _dsp("focus", window=a[0])
    if name == "exit":
        return _dsp("exit")
    return None


def dispatch(name, *args):
    """Para el resto de Nova: `dispatch("workspace", 3)` funciona igual en Hyprland 0.54 (clásico) que en 0.55+ (Lua)."""
    return _dispatch(name, " ".join(str(x) for x in args), _to_lua(name, args))


def _monitor_rect(c):
    """(x, y, ancho lógico, alto lógico) del monitor de la ventana, o None si el JSON no trae lo necesario."""
    mons = _json("monitors")
    if not mons:
        return None
    m = next((m for m in mons if m.get("id") == c.get("monitor")), None) or next((m for m in mons if m.get("focused")), mons[0])
    if "width" not in m or "height" not in m:
        return None
    s = m.get("scale") or 1
    return m.get("x", 0), m.get("y", 0), round(m["width"] / s), round(m["height"] / s)


def _wait_size(w, h, timeout=2.5):
    """Hyprland ANIMA los cambios de tamaño: se mira varias veces hasta que llegue al pedido, no una sola vez a medias."""
    end, last = time.time() + timeout, None
    while True:
        c = find_client(0)
        size = _size(c)
        if size is None:
            return "unknown", None
        last = size
        if abs(size[0] - w) <= TOLERANCE and abs(size[1] - h) <= TOLERANCE:
            return "ok", size
        if time.time() >= end:
            return "mismatch", last
        time.sleep(0.2)


MIN_SLACK = (1.5, 1.6)  # cuánto más grande que lo pedido (ancho, alto) se acepta como «el mínimo de la ventana»


def _acceptable_minimum(got, w, h):
    """¿La ventana mide algo MÁS grande que lo pedido (no más pequeña, no un disparate)? Entonces es su tamaño mínimo y vale."""
    return got[0] >= w - TOLERANCE and got[1] >= h - TOLERANCE and got[0] <= w * MIN_SLACK[0] and got[1] <= h * MIN_SLACK[1]


def selftest():
    """Comprobaciones SIN efectos para el diagnóstico: [(nivel, nombre, detalle, qué hacer)], nivel «ok» | «warn» | «info»."""
    rows = []
    if not shutil.which("hyprctl"):
        return [("info", "Hyprland", "hyprctl no está instalado: el modo mini ajusta el tamaño con Qt", "")]
    if not available():
        return [("warn", "Hyprland", "hyprctl está pero no responde (¿sesión sin Hyprland?)", "Abre Nova desde dentro de tu sesión de Hyprland")]
    try:
        ver = _run(["hyprctl", "version"]).strip().splitlines()[0][:80]
        lua = _lua_supported()
        rows.append(("ok", "Versión", ver + {True: " · dispatch en Lua", False: " · dispatch clásico", None: " · sintaxis desconocida"}[lua], ""))
        if lua is None:
            rows.append(("warn", "Sintaxis de dispatch", "no pude saber la versión: se probarán las dos formas", "Ejecuta ./run.sh --report y compártelo si el modo mini falla"))
    except Exception as e:
        rows.append(("warn", "hyprctl version", f"{type(e).__name__}: {e}"[:90], ""))
    try:
        clients = _json("clients")
        mine = _match(clients)
        rows.append(("ok", "Ventanas", f"{len(clients)} visibles", ""))
        rows.append(("ok", "Ventana de Nova", "encontrada (" + ("flotante" if mine.get("floating") else "en mosaico") + f", {_size(mine)})", "") if mine else
                    ("info", "Ventana de Nova", "no aparece ahora (normal si Nova no está abierta mientras ejecutas esto)", ""))
    except Exception as e:
        rows.append(("warn", "hyprctl clients", f"{type(e).__name__}: {e}"[:90], "Sin esto el modo mini no puede encontrar la ventana"))
    try:
        mons = _json("monitors")
        rows.append(("ok" if mons else "warn", "Monitores", f"{len(mons)} (para colocar el mini arriba a la derecha)" if mons else "ninguno", ""))
    except Exception as e:
        rows.append(("warn", "hyprctl monitors", f"{type(e).__name__}: {e}"[:90], "El mini se encogerá pero no se colocará en la esquina"))
    return rows


def enter(w, h, margin=(24, 64), wait_client=3.0):
    """Hace flotante la ventana, la pone en w×h arriba a la derecha y comprueba que Hyprland lo aplicó.
    → {'ok': True, 'state': …} o {'ok': False, 'reason': 'no_client' | 'not_applied' | 'error', 'detail': …}. Si falla, deja todo como estaba."""
    _log(f"pedido: {w}×{h} (pid {os.getpid()})")
    state = None
    try:
        c = find_client(wait_client)
        if c is None:
            seen = describe_clients()
            _log("no encontré la ventana de Nova entre las de Hyprland:\n    " + "\n    ".join(seen) + f"\n    (último error: {_state['last']})")
            return {"ok": False, "reason": "no_client", "seen": seen}
        _log(f"mi ventana: clase={c.get('class')!r} título={c.get('title')!r} flotante={c.get('floating')} tamaño={c.get('size')} "
             f"posición={c.get('at')} claves={sorted(c)}")
        state = {"address": c.get("address"), "floating": bool(c.get("floating")), "size": _size(c) or [w, h], "at": _pair(c.get("at")) or [0, 0],
                 "fullscreen": _fullscreen_state(c)}
        sel = f"address:{state['address']}" if state["address"] else f"pid:{os.getpid()}"
        if state["fullscreen"]:
            _log(f"la ventana está en {'pantalla completa' if state['fullscreen'] == 2 else 'maximizada'}: se lo quito para poder encogerla")
            _set_fullscreen(sel, 0)
            time.sleep(0.3)  # Hyprland anima el cambio; sin esperar, el resize llega aún con la ventana en pantalla completa
        if not state["floating"]:
            _float(sel, True)
            time.sleep(0.2)  # Hyprland tarda un instante en volverla flotante; si el resize llega antes, se aplica a la ventana en mosaico y se pierde

        def place():
            _resize(sel, w, h)
            try:
                rect = _monitor_rect(c)
                if rect:
                    mx, my, mw, _ = rect
                    _move(sel, mx + mw - w - margin[0], my + margin[1])
                else:
                    _log("el JSON de monitores no trae el tamaño: no la muevo (queda donde esté)")
            except Exception as e:  # colocarla es un lujo: si falla, se queda donde esté
                _log(f"no pude colocarla en la esquina ({type(e).__name__}: {e}); queda donde esté")
            return _wait_size(w, h)

        verdict, got = place()
        if verdict == "mismatch":  # fallo intermitente: se repite la orden una vez antes de rendirse
            _log(f"la ventana mide {got} y pedí {w}×{h}: repito la orden una vez")
            time.sleep(0.3)
            verdict, got = place()
    except Exception as e:
        _log(f"error: {type(e).__name__}: {e}")
        if state:
            leave(state)
        return {"ok": False, "reason": "error", "detail": f"{type(e).__name__}: {e}"}
    if verdict == "mismatch" and got and _acceptable_minimum(got, w, h):
        # la ventana no baja de ese tamaño porque tiene un mínimo algo mayor (por su contenido): mejor un mini un poco más alto que ninguno
        _log(f"acepto {got[0]}×{got[1]} en vez de {w}×{h}: es el mínimo que respeta la ventana")
        return {"ok": True, "state": state, "adjusted": got}
    if verdict == "mismatch":
        _log(f"Hyprland no aplicó el tamaño: pedí {w}×{h} y la ventana mide {got} (¿la ventana tiene un tamaño mínimo mayor?)")
        leave(state)
        return {"ok": False, "reason": "not_applied", "got": got, "wanted": [w, h]}
    if verdict == "unknown":
        _log("no puedo leer el tamaño de la ventana para comprobarlo; doy por buena la orden")
    else:
        _log(f"listo: la ventana mide {got}")
    return {"ok": True, "state": state}


def leave(state):
    """Devuelve la ventana a como estaba antes del modo mini (en mosaico o flotante con su tamaño y sitio). → True si pudo."""
    sel = f"address:{state['address']}" if state.get("address") else f"pid:{os.getpid()}"
    try:
        if state["floating"]:
            _resize(sel, state["size"][0], state["size"][1])
            _move(sel, state["at"][0], state["at"][1])
        else:
            _float(sel, False)
        if state.get("fullscreen"):  # estaba en pantalla completa/maximizada: se vuelve a poner
            _set_fullscreen(sel, state["fullscreen"])
        return True
    except Exception as e:
        _log(f"no pude devolver la ventana a como estaba: {type(e).__name__}: {e}")
        return False


def diagnostic(lines=40):
    """Texto para pegar en el chat cuando el modo mini falla: versión de Hyprland, ventanas que ve y el final del registro."""
    out = [f"Hyprland disponible: {available()}"]
    try:
        out.append("Versión: " + _run(["hyprctl", "version"]).strip().splitlines()[0])
    except Exception as e:
        out.append(f"Versión: (no pude leerla: {type(e).__name__}: {e})")
    lua = _lua_supported()
    out.append("Sintaxis de dispatch: " + {True: "Lua (0.55+)", False: "clásica", None: "desconocida"}[lua])
    out.append("Ventanas:")
    out += ["  " + ln for ln in describe_clients()]
    try:
        tail = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
    except OSError:
        tail = ["(aún no hay registro del modo mini)"]
    out += ["", f"Registro ({LOG.name}, últimas {len(tail)} líneas):"] + tail
    return "\n".join(out)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "info"
    print("Hyprland disponible:", available())
    lua = _lua_supported()
    print("Sintaxis de dispatch:", {True: "Lua (Hyprland 0.55+)", False: "clásica (anterior a 0.55)", None: "no se pudo saber la versión"}[lua])
    for ln in describe_clients():
        print(ln)
    if cmd == "enter":
        res = enter(380, 330)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        _state["saved"] = res.get("state")
    elif cmd == "leave":
        c = find_client()
        if c:
            print("tiled" if leave({"address": c.get("address"), "floating": False, "size": [0, 0], "at": [0, 0]}) else "falló")
    print(f"\nRegistro completo en {LOG}")
