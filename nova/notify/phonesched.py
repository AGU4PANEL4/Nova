"""Avisos al celular PROGRAMADOS en el servidor de ntfy: llegan a su hora aunque el PC esté apagado, suspendido o Nova cerrada.

Hasta ahora el aviso al celular lo mandaba el propio PC en el momento de sonar; si estaba apagado, no había aviso. Ahora, al crear un
temporizador o recordatorio, Nova le deja a ntfy el mensaje ya programado (cabecera `delay`) y es el servidor quien lo entrega.

  · Límites de ntfy: de 10 s a 3 días de antelación (aquí 20 s a 2,9 días). Más lejos se programa cuando falten ≤ 2,9 días, mientras Nova o el PC
    estén encendidos en algún momento de esa ventana. Los recordatorios que se repiten se programan las próximas veces que caigan dentro de ella.
  · Cancelar / posponer / mover / deshacer cancelan el aviso programado (DELETE). Un servidor propio muy antiguo puede no permitirlo.
  · Para no recibirlo DOS veces, cuando suena en el PC ya no se manda otro aviso al celular si ese estaba programado.
  · No sirve con el modo directo (NTFY_LOCAL): el servidor sería este mismo PC. Se apaga con PHONE_SCHEDULE=0.
  · El texto del aviso espera en el servidor de ntfy hasta su hora.
Nada de aquí lanza: si algo falla, el aviso sigue saliendo desde el PC como antes.
"""
import json
import threading
import time
from datetime import datetime
from pathlib import Path

from nova.core import atomic, config
from nova.notify import phone

STATE = Path.home() / ".local/share/asistente/phone_sched.json"
MIN_AHEAD = 20  # ntfy admite desde 10 s; con 20 hay margen para el reloj y la red
MAX_AHEAD = 2.9 * 86400  # ntfy.sh admite hasta 3 días
TITLES = {"reminder": ("⏰ Recordatorio", "alarm_clock"), "timer": ("⏱ Temporizador", "hourglass_flowing_sand")}
_lock = threading.RLock()


def why_not(kind="reminder"):
    """Por qué NO se programa (texto para Ajustes), o '' si sí."""
    if not config.PHONE_SCHEDULE:
        return "está apagado (PHONE_SCHEDULE=0)"
    if not phone.configured():
        return "el celular no está conectado"
    if config.NTFY_LOCAL:
        return "usas el servidor directo en este PC (si el PC está apagado, ese servidor también)"
    flag = phone.KINDS.get(kind)
    if flag and not getattr(config, flag, False):
        return "ese tipo de aviso no está activado para el celular"
    return ""


def enabled(kind="reminder"):
    return not why_not(kind)


def in_window(at, now=None):
    d = at - (now or time.time())
    return MIN_AHEAD <= d <= MAX_AHEAD


def schedule(kind, text, at, priority=4):
    """Deja programado el aviso para `at` (timestamp). → id del mensaje en el servidor, o None (no se pudo o no procede). Nunca lanza."""
    try:
        if not enabled(kind) or not in_window(at) or not phone.allow_scheduling():
            return None
        title, tag = TITLES.get(kind, TITLES["reminder"])
        for attempt in (1, 2):
            try:
                out = phone.send(title, text, priority, [tag], delay=at)
                mid = str(out.get("id") or "")
                return mid or None
            except phone.PhoneError as e:
                if attempt == 2 or "conexión" not in str(e):
                    print(f"[celular] no pude programar el aviso: {e}", flush=True)
                    return None
                time.sleep(phone.RETRY_DELAY)
    except Exception as e:  # noqa: BLE001
        print(f"[celular] programar: {type(e).__name__}: {e}", flush=True)
    return None


def cancel(message_id):
    """Cancela un aviso programado. → True si se canceló (o ya no estaba)."""
    if not message_id:
        return True
    try:
        phone.cancel_message(message_id)
        return True
    except phone.PhoneError as e:
        print(f"[celular] no pude cancelar el aviso programado: {e} (puede llegar igualmente)", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[celular] cancelar: {type(e).__name__}: {e}", flush=True)
    return False


def cancel_async(message_id):
    if message_id:
        threading.Thread(target=cancel, args=(message_id,), daemon=True, name="phone-cancel").start()


def schedule_async(kind, text, at, on_id):
    """Programa en segundo plano (la red no debe frenar la orden); `on_id(id)` se llama si se programó."""
    if not (enabled(kind) and in_window(at)):
        return

    def go():
        mid = schedule(kind, text, at)
        if mid:
            on_id(mid)
    threading.Thread(target=go, daemon=True, name="phone-schedule").start()


# ───────────────────── recordatorios de la agenda (notes): únicos y que se repiten ─────────────────────
def _load():
    try:
        items = json.loads(STATE.read_text(encoding="utf-8"))["items"]
        return [i for i in items if isinstance(i, dict) and i.get("id")]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _save(items):
    atomic.write_json(STATE, {"items": items})


def _minute(ts):
    return int(ts) // 60


def occurrences(rem, now, horizon):
    """Las veces que tocará este recordatorio entre `now` y `horizon` (timestamps)."""
    from nova.features import notes
    out, t = [], datetime.fromtimestamp(max(rem.get("next_fire", 0), 0))
    if t.timestamp() <= now:  # ya tocaba (se perdió mientras Nova estaba cerrada): lo que importa es lo siguiente
        t = notes.next_fire(rem, datetime.fromtimestamp(now))
    for _ in range(60):
        if t is None or t.timestamp() > horizon:
            break
        if t.timestamp() >= now + MIN_AHEAD:
            out.append(t.timestamp())
        t = notes.next_fire(rem, t)
    return out


def sync(now=None):
    """Deja el servidor al día con los recordatorios: programa lo que falta y cancela lo que ya no toca (borrado, cambiado de hora o de texto).
    → (programados, cancelados) o None si no procede."""
    if not enabled("reminder"):
        return None
    from nova.features import notes
    now = now or time.time()
    horizon = now + MAX_AHEAD
    with _lock, atomic.locked(STATE):  # (el servicio del celular y Nova pueden sincronizar a la vez: así no se programa nada dos veces)
        want = {}
        for rem in notes.active_reminders():
            for at in occurrences(rem, now, horizon):
                want[(rem["id"], _minute(at))] = {"rid": rem["id"], "at": at, "text": rem["text"]}
        keep, stale = [], []
        for it in _load():
            key = (it.get("rid"), _minute(it.get("at", 0)))
            if it.get("at", 0) < now - 120:
                continue  # ya pasó: se olvida (sin cancelar nada)
            if key in want and want[key]["text"] == it.get("text"):
                keep.append(it)
                del want[key]
            else:
                stale.append(it)
        made = []
        for key, w in sorted(want.items(), key=lambda kv: kv[1]["at"]):
            mid = schedule("reminder", w["text"], w["at"])
            if mid:
                made.append({**w, "id": mid})
        cancelled = [it for it in stale if cancel(it["id"])]
        failed = [it for it in stale if it not in cancelled]  # no se pudo cancelar: se recuerda para intentarlo otra vez
        _save(keep + made + failed)
    return len(made), len(cancelled)


def consume(rid, at):
    """Nova (o el PC) avisa AHORA de este recordatorio: ¿ya estaba programado en el servidor? Si sí, no se manda otro aviso al celular (llegaría doble)."""
    with _lock, atomic.locked(STATE):
        items, found = _load(), False
        rest = []
        for it in items:
            if it.get("rid") == rid and abs(it.get("at", 0) - at) <= 90 and not found:
                found = True
            else:
                rest.append(it)
        if found:
            _save(rest)
        return found


def selftest():
    """./run.sh --phone-test: comprueba CON TU servidor que el aviso programado funciona (llega a su hora) y que cancelarlo funciona (no llega)."""
    why = why_not("reminder")
    if why:
        print(f"✘ No se puede programar: {why}.")
        return 1
    now = time.time()
    keep = schedule("reminder", "Prueba 1: este SÍ debe llegar en 30 segundos (no antes)", now + 30)
    drop = schedule("reminder", "Prueba 2: este NO debe llegar nunca (se cancela)", now + 60)
    if not keep or not drop:
        print("✘ El servidor no aceptó el aviso programado (mira el mensaje de arriba).")
        return 1
    print(f"✔ Dos avisos programados en {phone.default_server()}.")
    print("✔ Cancelé el 2.º." if cancel(drop) else "✘ No pude cancelar el 2.º: si llega igualmente, tu servidor no admite cancelar avisos programados (ntfy.sh sí).")
    print("Ahora mira el celular:")
    print("  · el aviso «Prueba 1» debe llegar a los ~30 segundos (si llegó YA, el servidor ignora la hora: no sirve con el PC apagado)")
    print("  · el aviso «Prueba 2» no debe llegar.")
    return 0


class Syncer(threading.Thread):
    """Mantiene el servidor al día: al arrancar, cuando cambia algo (con un respiro de unos segundos) y cada 10 minutos (para ir reponiendo los días que entran en la ventana)."""
    EVERY = 600
    DEBOUNCE = 3.0
    FIRST = 12.0

    def __init__(self):
        super().__init__(daemon=True, name="phone-sync")
        self._kick, self._stop_ev = threading.Event(), threading.Event()

    def kick(self):
        self._kick.set()

    def stop(self):
        self._stop_ev.set()
        self._kick.set()

    def run(self):
        if self._stop_ev.wait(self.FIRST):
            return
        while not self._stop_ev.is_set():
            try:
                sync()
            except Exception as e:  # noqa: BLE001
                print(f"[celular] sincronizar: {type(e).__name__}: {e}", flush=True)
            self._kick.wait(self.EVERY)
            if self._stop_ev.is_set():
                return
            if self._kick.is_set():
                self._stop_ev.wait(self.DEBOUNCE)  # agrupa varios cambios seguidos
                self._kick.clear()
