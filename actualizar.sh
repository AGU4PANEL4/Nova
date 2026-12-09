#!/usr/bin/env bash
# Actualiza Nova desde un zip o carpeta nueva conservando .env, voces, modelos y entorno.
#   ./actualizar.sh                         (usa el asistente*.zip más reciente de Descargas)
#   ./actualizar.sh ~/Descargas/asistente.zip
#   ./actualizar.sh ~/Descargas/asistente.zip --dry-run     (solo muestra qué cambiaría)
cd "$(dirname "$0")" || exit 1
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3
exec "$PY" scripts/actualizar.py "$@"   # exec: bash no sigue leyendo este archivo mientras se reemplaza
