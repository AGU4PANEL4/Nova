"""«Deshaz eso»: cada acción reversible que hace Nova (temporizador, recordatorio, nota, volumen, brillo, música) deja anotado cómo se deshace.

`run_tool` llama a `snapshot()` ANTES de la herramienta (para saber cómo estaba todo) y a `record()` DESPUÉS, solo si salió bien.
Solo se puede deshacer lo reciente (UNDO_MINUTES, 15 por defecto) y de más nuevo a más antiguo. Lo que no se puede revertir de verdad (cerrar una
ventana, apagar algo) no se anota: Nova dice «no tengo nada reciente que deshacer» en vez de fingir.
"""
import re
import threading
import time
from collections import deque

MAX_AGE = 15 * 60
_lock = threading.Lock()
_stack = deque(maxlen=12)  # (cuándo, texto, función)


def push(label, fn):
    with _lock:
        _stack.append((time.time(), label, fn))


def clear():
    with _lock:
        _stack.clear()


def pending():
    """Lo que se podría deshacer ahora, de lo más nuevo a lo más viejo (solo textos)."""
    now = time.time()
    with _lock:
        return [label for t, label, _ in reversed(_stack) if now - t <= MAX_AGE]


def undo():
    """Deshace la acción más reciente. → (ok, texto para decir)."""
    now = time.time()
    with _lock:
        item = _stack.pop() if _stack else None
        if item and now - item[0] > MAX_AGE:
            _stack.clear()  # lo de debajo es aún más viejo
            item = None
    if not item:
        return False, "No tengo nada reciente que deshacer."
    _, label, fn = item
    try:
        fn()
    except Exception as e:  # noqa: BLE001 - se le cuenta al usuario
        return False, f"No pude deshacer {label}: {type(e).__name__}."
    return True, f"Hecho, deshice {label}."


# ───────────────────────── cómo se deshace cada herramienta ─────────────────────────
def _units():
    from nova.ai import tools
    return {t["unit"] for t in tools._load()}


def _note_ids():
    from nova.features import notes
    return {i["id"] for i in notes._read(notes.NOTES)["items"]}


def _rem_ids():
    from nova.features import notes
    return {r["id"] for r in notes.active_reminders()}


def _volume():
    from nova.ai import tools
    out = tools.sh(["wpctl", "get-volume", tools.SINK])
    return int(round(float(out.split()[1]) * 100)), "MUTED" in out


def _brightness():
    from nova.ai import tools
    m = re.search(r"(\d+)", tools.brightness("get"))
    return int(m.group(1)) if m else None


def snapshot(name, args):
    """Cómo estaba todo antes de la herramienta (solo para las que se pueden deshacer). Nunca lanza."""
    try:
        if name in ("set_timer", "set_reminder_at"):
            return _units()
        if name == "reminder" and (args.get("action") or "add") == "add":
            return _rem_ids()
        if name == "notes" and args.get("action") in ("add", "remove"):
            return _note_ids()
        if name == "volume" and args.get("action") != "get":
            return _volume()
        if name == "brightness" and args.get("action") in ("set", "up", "down"):
            return _brightness()
    except Exception:  # noqa: BLE001
        pass
    return None


def record(name, args, out, snap):
    """Anota cómo deshacer lo que acaba de hacer la herramienta. Nunca lanza."""
    try:
        if str(out).startswith("Error") or str(out).startswith("No "):
            return
        if name in ("set_timer", "set_reminder_at") and snap is not None:
            new = _units() - snap
            if new:
                from nova.ai import tools
                what = "el recordatorio" if name == "set_reminder_at" else "el temporizador"
                push(f"{what} «{str(args.get('message', ''))[:50]}»", lambda units=tuple(new): [tools.timer_cancel_unit(u) for u in units])
        elif name == "reminder" and snap is not None:
            new = _rem_ids() - snap
            if new:
                from nova.features import notes
                push(f"el recordatorio «{str(args.get('text', ''))[:50]}»", lambda ids=tuple(new): [notes.cancel_id(i) for i in ids])
        elif name == "notes":
            from nova.features import notes
            if args.get("action") == "add" and snap is not None:
                new = _note_ids() - snap
                if new:
                    push(f"la nota «{str(args.get('text', ''))[:50]}»", lambda ids=tuple(new): [notes.remove_id(i) for i in ids])
            elif args.get("action") == "remove" and snap is not None:
                m = re.search(r"Borrado: (.+)\.$", str(out))
                lista = args.get("lista")
                if m:
                    texts = [t.strip() for t in m.group(1).split(", ")]
                    push(f"el borrado de «{texts[0][:50]}»" + (" y otras" if len(texts) > 1 else ""),
                         lambda texts=tuple(texts): [notes.add_note(t, lista) for t in texts])
        elif name == "volume" and snap is not None:
            from nova.ai import tools
            level, muted = snap

            def back(level=level, muted=muted):
                tools.sh(["wpctl", "set-volume", "-l", "1.0", tools.SINK, f"{level / 100:.2f}"])
                tools.sh(["wpctl", "set-mute", tools.SINK, "1" if muted else "0"])
            push(f"el cambio de volumen (estaba al {level} por ciento)", back)
        elif name == "brightness" and snap is not None:
            from nova.ai import tools
            push(f"el cambio de brillo (estaba al {snap} por ciento)", lambda value=snap: tools.brightness("set", value))
        elif name == "music":
            from nova.ai import tools
            inverse = {"pause": "resume", "resume": "pause", "next": "previous", "previous": "next", "play": "stop"}.get(args.get("action"))
            if inverse:
                label = {"pause": "la pausa", "resume": "la reanudación", "next": "el salto a la siguiente canción", "previous": "el salto a la anterior",
                         "play": "la música que puse"}[args["action"]]
                push(label, lambda inverse=inverse: tools.music_tool(inverse))
    except Exception:  # noqa: BLE001 - anotar nunca debe romper la acción
        pass
