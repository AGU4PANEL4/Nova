#!/usr/bin/env bash
# Lanzador para el servicio de systemd: espera a que Hyprland esté listo y arranca el asistente.
# (Al iniciar sesión, el servicio de usuario puede arrancar antes que el escritorio y no ver WAYLAND_DISPLAY.)
cd "$(dirname "$0")" || exit 1
RUNDIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export XDG_RUNTIME_DIR="$RUNDIR"
for _ in $(seq 1 90); do                      # hasta ~3 minutos
  if [ -z "${WAYLAND_DISPLAY:-}" ]; then
    for s in "$RUNDIR"/wayland-*; do
      [ -S "$s" ] && export WAYLAND_DISPLAY="$(basename "$s")" && break
    done
  fi
  if [ -z "${HYPRLAND_INSTANCE_SIGNATURE:-}" ] && [ -d "$RUNDIR/hypr" ]; then
    sig="$(ls -1t "$RUNDIR/hypr" 2>/dev/null | head -n1)"
    [ -n "$sig" ] && export HYPRLAND_INSTANCE_SIGNATURE="$sig"
  fi
  [ -n "${WAYLAND_DISPLAY:-}" ] && [ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ] && break
  sleep 2
done
exec .venv/bin/python main.py "$@"
