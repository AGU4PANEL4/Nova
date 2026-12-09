#!/usr/bin/env bash
# Despierta al asistente (equivale a decir su nombre). Úsalo desde un atajo de Hyprland o desde VS Code.
PIDFILE="${XDG_RUNTIME_DIR:-/tmp}/asistente.pid"
[ -f "$PIDFILE" ] && kill -USR1 "$(cat "$PIDFILE")" || echo "El asistente no está corriendo en modo --voice"
