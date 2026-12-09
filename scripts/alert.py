#!/usr/bin/env python3
"""Lo ejecuta systemd cuando vence un temporizador: notificación + aviso al celular + aviso hablado.  Uso: scripts/alert.py <unidad> <mensaje>"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # la raíz del proyecto, para poder importar `nova`

from nova.notify import phone
from nova.ai import tools


def main(args):
    args = list(args)
    unit = args.pop(0) if args and args[0].startswith("asistente-") else None
    msg = " ".join(args) or "Tiempo cumplido"
    if unit:
        tools.mark_fired(unit)  # sonó: ya no cuenta como perdido
    subprocess.run(["notify-send", "-u", "critical", "-a", "Asistente", "⏰ Recordatorio", msg])
    phone.notify("timer", "⏱ Temporizador", msg, priority=4, tags=["hourglass_flowing_sand"], wait=True)  # si está activado en Ajustes

    from nova.voice.tts import Speaker  # se carga después para que la notificación salga al instante

    s = Speaker()
    s.say(f"Recordatorio: {msg}")
    s.wait()


if __name__ == "__main__":
    main(sys.argv[1:])
