"""Control de ventanas de Hyprland por voz: «pon la ventana a la izquierda», «esquina superior derecha», «centra esto», «fija la ventana»,
«mándala al otro monitor», «al scratchpad», «ve al espacio 3».

Usa la misma capa que el modo mini (hyprwin.py): comandos Lua en Hyprland 0.55+ y sintaxis clásica en anteriores. Colocar una ventana en una mitad
o esquina la hace flotante con ese tamaño y posición (respetando barras como la de Caelestia); «en mosaico» la devuelve al mosaico.
Si la ventana está en pantalla completa se le quita antes, porque Hyprland no deja cambiarle el tamaño así.
"""
import time

from nova.system import hyprwin

GAP = 8
POSITIONS = ("left", "right", "top", "bottom", "top_left", "top_right", "bottom_left", "bottom_right", "center", "maximize", "tile")
LABELS = {"left": "a la izquierda", "right": "a la derecha", "top": "arriba", "bottom": "abajo", "top_left": "arriba a la izquierda",
          "top_right": "arriba a la derecha", "bottom_left": "abajo a la izquierda", "bottom_right": "abajo a la derecha",
          "center": "al centro", "maximize": "maximizada", "tile": "en mosaico"}
MISC = ("pin", "unpin", "float", "move_left", "move_right", "move_up", "move_down", "next_monitor", "prev_monitor", "scratchpad_send",
        "scratchpad_toggle", "next_window", "prev_window")


class WinError(Exception):
    """Mensaje listo para decirle al usuario."""


def _active():
    try:
        c = hyprwin._json("activewindow")
    except Exception as e:
        raise WinError(f"No pude hablar con Hyprland: {e}")
    if not isinstance(c, dict) or not c.get("address"):
        raise WinError("No hay ninguna ventana activa.")
    return c


def _usable(c):
    """(x, y, ancho, alto) del monitor de la ventana descontando las barras (campo `reserved`: izquierda, arriba, derecha, abajo)."""
    mons = hyprwin._json("monitors")
    m = next((m for m in mons if m.get("id") == c.get("monitor")), None) or next((m for m in mons if m.get("focused")), mons[0] if mons else None)
    if not m or "width" not in m:
        raise WinError("No sé el tamaño de tu pantalla.")
    s = m.get("scale") or 1
    left, top, right, bottom = (list(m.get("reserved") or [0, 0, 0, 0]) + [0, 0, 0, 0])[:4]
    return (m.get("x", 0) + left, m.get("y", 0) + top, round(m["width"] / s) - left - right, round(m["height"] / s) - top - bottom)


def geometry(position, usable, gap=GAP):
    """(x, y, ancho, alto) de la ventana en esa posición dentro del área útil."""
    ux, uy, uw, uh = usable
    hw, hh = (uw - 3 * gap) // 2, (uh - 3 * gap) // 2
    fw, fh = uw - 2 * gap, uh - 2 * gap
    left, right = ux + gap, ux + 2 * gap + hw
    top, bottom = uy + gap, uy + 2 * gap + hh
    table = {"left": (left, uy + gap, hw, fh), "right": (right, uy + gap, hw, fh),
             "top": (ux + gap, top, fw, hh), "bottom": (ux + gap, bottom, fw, hh),
             "top_left": (left, top, hw, hh), "top_right": (right, top, hw, hh),
             "bottom_left": (left, bottom, hw, hh), "bottom_right": (right, bottom, hw, hh)}
    if position == "center":
        w, h = round(uw * 0.6), round(uh * 0.7)
        return ux + (uw - w) // 2, uy + (uh - h) // 2, w, h
    return table[position]


def _try(fn, *a):
    try:
        return fn(*a)
    except RuntimeError as e:
        raise WinError(f"Hyprland no lo aceptó: {str(e)[:140]}")


def place(position):
    """Coloca la ventana activa. → texto para decirle al usuario."""
    if position not in POSITIONS:
        raise WinError("Esa posición no la conozco: izquierda, derecha, arriba, abajo, esquinas, centro, maximizar o mosaico.")
    c = _active()
    sel = f"address:{c['address']}"
    fs = hyprwin._fullscreen_state(c)
    if position == "tile":
        if fs:
            _try(hyprwin._set_fullscreen, sel, 0)
        _try(hyprwin._float, sel, False)
        return "Ventana en mosaico."
    if position == "maximize":
        _try(hyprwin._set_fullscreen, sel, 1)
        return "Ventana maximizada."
    if fs:
        _try(hyprwin._set_fullscreen, sel, 0)
        time.sleep(0.3)  # Hyprland anima el cambio; sin esperar, el resize llega aún en pantalla completa
    if not c.get("floating"):
        _try(hyprwin._float, sel, True)
    x, y, w, h = geometry(position, _usable(c))
    _try(hyprwin._resize, sel, w, h)
    _try(hyprwin._move, sel, x, y)
    return f"Ventana {LABELS[position]}."


def misc(action):
    """Otras acciones sobre la ventana activa. → texto para el usuario."""
    if action not in MISC:
        raise WinError("Esa acción de ventana no la conozco.")
    c = _active()
    sel = f"address:{c['address']}"
    d, dsp = hyprwin._dispatch, hyprwin._dsp
    if action in ("pin", "unpin"):
        _try(d, "pin", sel, dsp("window.pin", action="set" if action == "pin" else "unset", window=sel))
        return "Ventana fijada: se verá en todos los espacios." if action == "pin" else "Ventana desfijada."
    if action == "float":
        _try(hyprwin._float, sel, True)
        return "Ventana flotante."
    if action.startswith("move_"):
        direction = action[5:]
        _try(d, "movewindow", f"{direction[0]}", dsp("window.move", direction=direction, window=sel))
        return {"left": "Ventana movida a la izquierda.", "right": "Ventana movida a la derecha.",
                "up": "Ventana movida arriba.", "down": "Ventana movida abajo."}[direction]
    if action in ("next_monitor", "prev_monitor"):
        way = "+" if action == "next_monitor" else "-"
        _try(d, "movewindow", f"mon:{way}1", dsp("window.move", monitor=way, window=sel))
        return "Ventana enviada al otro monitor."
    if action == "scratchpad_send":
        _try(d, "movetoworkspacesilent", "special", dsp("window.move", workspace="special", window=sel))
        return "Ventana enviada al scratchpad."
    if action == "scratchpad_toggle":
        _try(d, "togglespecialworkspace", "", dsp("workspace.toggle_special"))
        return "Listo."
    way = action == "next_window"
    _try(d, "cyclenext", "" if way else "prev", dsp("window.cycle_next", next=way))
    return "Siguiente ventana." if way else "Ventana anterior."


def workspace(number, move_window=False):
    n = str(number).strip()
    if not n.lstrip("-").isdigit() and not n.startswith(("name:", "special")):
        raise WinError("No entendí a qué espacio.")
    if move_window:
        _active()
    _try(hyprwin.dispatch, "movetoworkspace" if move_window else "workspace", n)
    return f"Ventana al espacio {n}." if move_window else f"Espacio {n}."
