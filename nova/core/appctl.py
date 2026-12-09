"""Reinicio de la aplicación desde la ventana (para aplicar claves, voz o detector nuevos)."""
import os
import sys


def restart(engine=None):
    """Se reemplaza a sí misma con una copia nueva del mismo comando. Mantiene el mismo PID, así que el candado de «una sola
    instancia» (main.acquire_instance) sigue siendo nuestro y no despierta a una copia fantasma."""
    try:
        if engine is not None:
            engine.close()
    except Exception:
        pass
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable] + sys.argv)
