#!/usr/bin/env bash
# Ejecuta todas las pruebas (sin abrir ventanas). Uso:  scripts/tests.sh            (todas)
#                                                        scripts/tests.sh tests.test_agenda   (una)
cd "$(dirname "$0")/.." || exit 1
export QT_QPA_PLATFORM=offscreen
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3
if [ $# -gt 0 ]; then exec "$PY" -m unittest "$@"; fi
exec "$PY" -m unittest discover -s tests -t . "$@"
