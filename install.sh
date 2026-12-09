#!/usr/bin/env bash
# Instalador para Arch y derivadas (Garuda, CachyOS…). Uso: ./install.sh
set -euo pipefail
cd "$(dirname "$0")"

banner() {  # el logo de Nova en la terminal (con colores solo si es una terminal)
  local b="" m="" d="" n=""
  if [ -t 1 ]; then b=$'\e[38;5;111m'; m=$'\e[38;5;183m'; d=$'\e[2m'; n=$'\e[0m'; fi
  printf '%s\n' "" \
    "         ${b}◯${n}" \
    "         ${b}│${n}" \
    "     ${b}╭───────╮${n}" \
    "  ${m}◦${n}──${b}│ ●   ● │${n}──${m}◦${n}" \
    "     ${b}│   ‿   │${n}" \
    "     ${b}╰───────╯${n}" \
    "      ${b}N O V A${n}   ${d}asistente de voz${n}" ""
}
banner

echo "==> Paquetes del sistema"
sudo pacman -S --needed --noconfirm portaudio libnotify brightnessctl playerctl grim slurp \
    wl-clipboard espeak-ng libpulse pipewire uv ddcutil noto-fonts-emoji \
    tesseract tesseract-data-spa tesseract-data-eng \
    wtype mpv yt-dlp

echo "==> Entorno Python 3.12 (evita problemas de ruedas con Python muy nuevo)"
uv venv --python 3.12 .venv
grep -v '^piper-tts' requirements.txt > /tmp/asistente-req.txt
uv pip install --python .venv/bin/python -r /tmp/asistente-req.txt
uv pip install --python .venv/bin/python piper-tts || echo "!! piper-tts no se instaló: se usará espeak-ng (voz más robótica)"

echo "==> Voz en español (Piper)"
mkdir -p voices
V=https://huggingface.co/rhasspy/piper-voices/resolve/main/es/es_ES/davefx/medium
[ -f voices/es_ES-davefx-medium.onnx ] || curl -L -o voices/es_ES-davefx-medium.onnx "$V/es_ES-davefx-medium.onnx"
[ -f voices/es_ES-davefx-medium.onnx.json ] || curl -L -o voices/es_ES-davefx-medium.onnx.json "$V/es_ES-davefx-medium.onnx.json"

echo "==> Detector del nombre «Nova» (Vosk, opcional y muy ligero)"
VM=models/vosk-model-small-es-0.42
if [ ! -d "$VM" ]; then
  mkdir -p models
  if curl -fL -o /tmp/vosk-es.zip https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip && unzip -q -o /tmp/vosk-es.zip -d models; then
    rm -f /tmp/vosk-es.zip
  else
    echo "!! No pude bajar el modelo de Vosk: sigue funcionando con Whisper (puedes reintentar ./install.sh)"
  fi
fi

echo "==> Ícono de Nova y entrada en el menú de aplicaciones"
.venv/bin/python -c "from nova.core import services; services.ensure_desktop_entry(repoint=True)" \
  && echo "   ✔ Ya aparece «Nova» con su ícono en tu menú de aplicaciones (abre ESTA carpeta)" \
  || echo "!! No pude instalar el ícono (no es grave: se reintenta al abrir Nova)"

[ -f .env ] || cp .env.example .env
chmod +x run.sh install.sh autostart.sh start-session.sh
banner
echo "Listo. La primera vez que abras Nova aparece una pantalla de configuración: pegas tus claves gratis de Groq y Gemini (se comprueban solas al pegarlas)"
echo "y eliges micrófono, voz y ciudad. No hace falta editar ningún archivo."
echo
echo "  Abrir Nova (y la configuración):         ./run.sh"
echo "  Repetir la configuración cuando quieras: ./run.sh --setup"
echo "  Revisar que todo funciona:               ./run.sh --doctor"
echo "  Que arranque solo al iniciar sesión:     ./autostart.sh install"
[ -d .git ] && echo "  Se actualiza desde GitHub:               Nova te avisa y tú decides (⚙ Ajustes → Actualizaciones)"
if [ -t 0 ] && { [ -n "$WAYLAND_DISPLAY" ] || [ -n "$DISPLAY" ]; }; then
  echo
  read -r -p "¿Abrir la pantalla de configuración ahora? [S/n] " ans
  case "$ans" in n|N|no|NO) ;; *) exec ./run.sh ;; esac
fi
