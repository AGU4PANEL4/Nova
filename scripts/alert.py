#!/usr/bin/env python3
"""Lo ejecuta systemd cuando vence un temporizador: notificación + aviso al celular + aviso hablado.  Uso: scripts/alert.py <unidad> <mensaje>"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # la raíz del proyecto, para poder importar `nova`

from nova.notify import phone
from nova.ai import tools
from nova.features import reminders


def main(args):
    args = list(args)
    unit = args.pop(0) if args and args[0].startswith("asistente-") else None
    msg = " ".join(args) or "Tiempo cumplido"
    kind = tools.timer_kind(unit) if unit else "timer"
    scheduled = tools.timer_phone(unit) if unit else ""  # ¿ya lo programó ntfy en su servidor? entonces el celular lo recibe de allí (sin doble aviso)
    if unit:
        tools.mark_fired(unit)  # sonó: ya no cuenta como perdido
    title = "⏰ Recordatorio" if kind == "reminder" else "⏱ Temporizador"
    if kind == "reminder":
        reminders.remember_fired(msg)  # «pospón eso diez minutos» sabrá de cuál hablas
    proc = reminders.notify_with_snooze(title, msg)  # con botón «Posponer»; si el escritorio no admite botones, sale la notificación normal
    if scheduled:
        pass  # el servidor de ntfy lo entrega solo (así llega aunque este PC se apague a medias)
    elif kind == "reminder":
        phone.notify("reminder", "⏰ Recordatorio", msg, priority=4, tags=["alarm_clock"], wait=True)  # si está activado en Ajustes
    else:
        phone.notify("timer", "⏱ Temporizador", msg, priority=4, tags=["hourglass_flowing_sand"], wait=True)

    from nova.voice.tts import Speaker  # se carga después para que la notificación salga al instante

    s = Speaker()
    s.say(f"Recordatorio: {msg}")
    s.wait()
    if proc is not None:  # sigue la notificación abierta: si pulsas «Posponer» (hasta 2 min), se vuelve a programar
        new = reminders.snooze_if_clicked(proc, msg, kind)
        if new:
            from datetime import datetime
            subprocess.run(["notify-send", "-a", "Asistente", "⏰ Pospuesto", f"{msg}\nSuena a las {datetime.fromtimestamp(new):%H:%M}"])


if __name__ == "__main__":
    main(sys.argv[1:])
