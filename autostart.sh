#!/usr/bin/env bash
# Autoarranque con systemd (servicio de usuario).   Uso:  ./autostart.sh install | remove | status | logs | restart
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
UNIT_DIR="$HOME/.config/systemd/user"
UNIT="$UNIT_DIR/asistente.service"
cmd="${1:-}"
case "$cmd" in
  install)
    command -v systemctl >/dev/null || { echo "✘ No encuentro systemctl"; exit 1; }
    [ -x "$DIR/.venv/bin/python" ] || { echo "✘ Primero ejecuta ./install.sh (falta .venv)"; exit 1; }
    [ -f "$DIR/.env" ] || { echo "✘ Falta .env: cp .env.example .env y pega tu GROQ_API_KEY"; exit 1; }
    chmod +x "$DIR/start-session.sh"
    mkdir -p "$UNIT_DIR"
    sed "s|__DIR__|$DIR|g" "$DIR/deploy/asistente.service.in" > "$UNIT"
    systemctl --user daemon-reload
    systemctl --user enable --now asistente.service
    echo "✔ Instalado: se abrirá solo al iniciar sesión (y ya está arrancando)."
    echo "  Ver estado:  ./autostart.sh status      Ver registro:  ./autostart.sh logs"
    echo "  Si ya tenías 'exec-once' en tu config de Hyprland, puedes quitarlo (nunca habrá dos instancias)."
    ;;
  remove)
    systemctl --user disable --now asistente.service 2>/dev/null || true
    rm -f "$UNIT"
    systemctl --user daemon-reload
    echo "✔ Autoarranque eliminado."
    ;;
  status)  systemctl --user status asistente.service --no-pager || true ;;
  logs)    journalctl --user -u asistente.service -f -n 60 ;;
  restart) systemctl --user restart asistente.service && echo "✔ Reiniciado." ;;
  *) echo "Uso: ./autostart.sh install | remove | status | logs | restart"; exit 1 ;;
esac
