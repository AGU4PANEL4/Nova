#!/usr/bin/env python3
"""Asistente. `python main.py` abre la ventana y lo arranca todo (voz, búsqueda, memoria).

  python main.py              ventana + voz (por defecto)
  python main.py --no-gui     solo voz, sin ventana
  python main.py --text       chat en la consola  (+ --speak para que también hable)
  python main.py --debug      muestra tiempos y rondas del LLM
"""
import argparse
import os
import signal
import sys
import threading
from pathlib import Path

os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.services=false;qt.qpa.wayland.textinput=false")  # avisos inofensivos

from nova.core import config
from nova.core.engine import Engine
from nova.core.events import NullUI
from nova.ai.llm import Assistant
from nova.voice.tts import Speaker


def run_gui(assistant, debug, notes=(), setup=False, force_wizard=False):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    from nova.ui.gui import AssistantWindow, QtUI

    from nova.core import services
    services.ensure_desktop_entry()  # evita el aviso del portal y crea la entrada en tu menú de aplicaciones
    QGuiApplication.setDesktopFileName("asistente")  # app_id en Wayland: úsalo en tus reglas de Hyprland
    app = QApplication(sys.argv)
    app.setApplicationName(config.NAME)
    from nova.ui import branding
    app.setWindowIcon(branding.app_icon())
    splash = branding.show_splash(app)  # el logo aparece al instante, mientras se prepara lo demás
    ui = QtUI()
    if splash:
        splash.set_status("Preparando la voz…")
        app.processEvents()
    engine = Engine(assistant, Speaker(), ui, speak=True, debug=debug)
    if splash:
        splash.set_status("Abriendo la ventana…")
        app.processEvents()
    win = AssistantWindow(ui, engine, setup=setup, force_wizard=force_wizard)
    win.setWindowIcon(branding.app_icon())
    win.show()
    if splash:
        splash.set_status("Listo")
        splash.finish()

    signal.signal(signal.SIGUSR1, lambda *_: engine.request_wake())  # wake.sh (atajo de teclado)
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    keep = QTimer()
    keep.timeout.connect(lambda: None)  # deja que Python atienda las señales mientras corre Qt
    keep.start(200)

    from nova.core import services
    if not setup:  # sin clave todavía: solo el asistente de primer uso; la voz arranca al reiniciar con la clave puesta
        threading.Thread(target=engine.voice_loop, daemon=True).start()
        threading.Thread(target=services.ensure_searxng, args=(print,), daemon=True).start()
    code = app.exec()
    engine.close()
    sys.exit(code)


def acquire_instance():
    """Una sola instancia: si ya hay otra corriendo, la despierta y esta se cierra. Devuelve False en ese caso."""
    from nova.core.engine import PIDFILE
    try:
        pid = int(PIDFILE.read_text())
        if pid != os.getpid() and "main.py" in Path(f"/proc/{pid}/cmdline").read_text().replace("\0", " "):
            os.kill(pid, signal.SIGUSR1)
            return False
    except (OSError, ValueError):
        pass
    try:
        PIDFILE.write_text(str(os.getpid()))
    except OSError:
        pass
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--text", action="store_true", help="chat en la consola")
    ap.add_argument("--speak", action="store_true", help="en modo texto, también hablar")
    ap.add_argument("--no-gui", action="store_true", help="voz sin ventana")
    ap.add_argument("--voice", action="store_true", help="(compatibilidad) igual que el modo por defecto")
    ap.add_argument("--debug", action="store_true", help="muestra tiempos y rondas del LLM")
    ap.add_argument("--setup", action="store_true", help="abre el asistente de configuración (claves, micrófono, voz…) aunque ya tengas claves")
    ap.add_argument("--icon", action="store_true", help="repara el ícono de Nova en la barra de tareas y en el buscador de aplicaciones (Super)")
    ap.add_argument("--absolute", action="store_true", help="con --icon: usa la ruta del archivo en vez del nombre del ícono (si tu lanzador no lo encuentra)")
    ap.add_argument("--doctor", action="store_true", help="diagnóstico: revisa claves, audio, herramientas y servicios")
    ap.add_argument("--report", action="store_true", help="guarda en tu carpeta personal un reporte (sistema, Hyprland, música, voz, diagnóstico y últimos eventos) para compartir")
    ap.add_argument("--latency", action="store_true", help="cuánto tarda Nova en cada etapa de un turno (oír, pensar, hablar) según tus últimas conversaciones")
    ap.add_argument("--export", nargs="?", const="", metavar="RUTA", help="guarda una copia de seguridad de tus notas, recordatorios, memoria, rutinas y ajustes en un .zip")
    ap.add_argument("--with-keys", action="store_true", help="con --export: incluye también las claves del .env (guarda el zip como una contraseña)")
    ap.add_argument("--import", dest="import_zip", metavar="ZIP", help="restaura una copia hecha con --export (antes guarda lo actual aparte)")
    ap.add_argument("--no-mic", action="store_true", help="con --doctor: omite la prueba del micrófono")
    ap.add_argument("--say", action="store_true", help="con --doctor: prueba también la voz")
    ap.add_argument("--phone", action="store_true", help="con --doctor: manda un aviso de prueba al celular")
    ap.add_argument("--see", action="store_true", help="con --doctor: prueba también la visión (captura y pregunta de verdad)")
    args = ap.parse_args()
    config.DEBUG = args.debug
    if args.icon:
        from nova.ui import branding
        print("\n".join(branding.repair(absolute=args.absolute)))
        sys.exit(0)
    if args.latency:
        from nova.core import latency
        sys.exit(latency.run())
    if args.export is not None:
        from nova.core import backup
        sys.exit(backup.run_export(([args.export] if args.export else []) + (["--with-keys"] if args.with_keys else [])))
    if args.import_zip:
        from nova.core import backup
        sys.exit(backup.run_import(args.import_zip))
    if args.report:
        from nova.core import report
        sys.exit(report.run())
    if args.doctor:
        from nova.core import doctor
        sys.exit(doctor.run(mic=not args.no_mic, say=args.say, see=args.see, phone=args.phone))
    from nova.core import eventlog
    eventlog.install()  # guarda lo que sale por consola en ~/.local/share/asistente/nova.log (para --report)

    setup = not (config.GROQ_API_KEY or config.GEMINI_API_KEY)
    if setup:
        try:
            import PySide6  # noqa: F401
            can_gui = config.GUI and not args.no_gui and not args.text
        except ImportError:
            can_gui = False
        if not can_gui:
            sys.exit("Faltan las claves de API y no puedo abrir la ventana de configuración (¿falta PySide6? ejecuta ./install.sh). "
                     "Alternativa: copia .env.example a .env y pega tu GROQ_API_KEY.")
    if not args.text:
        signal.signal(signal.SIGUSR1, signal.SIG_IGN)  # hasta que la ventana esté lista, un aviso de otra instancia no debe matarnos
        if not acquire_instance():
            sys.exit("Ya hay un asistente corriendo: lo desperté.")
    assistant = Assistant()
    print("Proveedores:", ", ".join(f"{p.name} ({p.model})" for p in assistant.providers))
    notes = [] if setup else assistant.validate()
    for n in notes:
        print("⚠️ ", n)
    if setup:
        print("Sin clave todavía: abro el asistente de primer uso.")
    else:
        print("Modelos:", ", ".join(f"{p.name}={p.model}" for p in assistant.providers if not p.dead))
    if assistant.history:
        print(f"Memoria: retomo la conversación anterior ({len(assistant.history)} mensajes).")

    try:
        if args.text:
            Engine(assistant, Speaker() if args.speak else None, NullUI(), speak=args.speak, debug=args.debug).text_loop()
            return
        if config.GUI and not args.no_gui:
            try:
                import PySide6  # noqa: F401
            except ImportError:
                print("PySide6 no está instalado (ejecuta ./install.sh): sigo sin ventana.")
            else:
                run_gui(assistant, args.debug, notes, setup=setup, force_wizard=args.setup)
                return
        engine = Engine(assistant, Speaker(), NullUI(), speak=True, debug=args.debug)
        signal.signal(signal.SIGUSR1, lambda *_: engine.request_wake())
        from nova.core import services
        threading.Thread(target=services.ensure_searxng, daemon=True).start()
        engine.voice_loop()
    except KeyboardInterrupt:
        print("\nHasta luego.")


if __name__ == "__main__":
    main()
