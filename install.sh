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
# Solo se instala lo que FALTA (pacman -T): lo que ya tienes no se toca. Así, si tus repositorios van por detrás de lo que tienes instalado
# (pasa con espejos desincronizados), pacman no intenta bajar de versión pipewire u otros paquetes y romper el sonido.
PAQUETES="portaudio libnotify brightnessctl playerctl grim slurp wl-clipboard espeak-ng libpulse pipewire uv ddcutil noto-fonts-emoji
    tesseract tesseract-data-spa tesseract-data-eng wtype mpv yt-dlp poppler"
FALTAN=$(pacman -T $PAQUETES || true)
if [ -n "$FALTAN" ]; then
  echo "   Falta instalar: $(echo $FALTAN)"
  if ! sudo pacman -S --needed --noconfirm $FALTAN; then
    echo
    echo "!! pacman no pudo instalar esos paquetes. Casi siempre es que los repositorios (espejos) de tu sistema van por detrás o desincronizados."
    echo "   Lo habitual es arreglarlo refrescando los espejos y actualizando el sistema."
    if [ ! -t 0 ]; then
      echo "   Hazlo tú:  sudo pacman -Syu   (en CachyOS antes:  sudo cachyos-rate-mirrors)   y vuelve a ejecutar ./install.sh"
      exit 1
    fi
    read -r -p "¿Lo hago ahora? Actualiza los espejos y TODO el sistema (como un sudo pacman -Syu) y reintenta [S/n] " ok
    case "$ok" in n|N|no|NO) echo "   Vale. Cuando quieras: sudo pacman -Syu y ./install.sh"; exit 1 ;; esac
    if command -v cachyos-rate-mirrors >/dev/null 2>&1; then
      sudo cachyos-rate-mirrors || echo "   (no se pudieron reordenar los espejos; sigo con los que hay)"
    fi
    sudo pacman -Syyu --noconfirm || { echo "!! No pude actualizar el sistema. Mira el error de arriba y vuelve a ejecutar ./install.sh"; exit 1; }
    FALTAN=$(pacman -T $PAQUETES || true)
    if [ -n "$FALTAN" ]; then
      sudo pacman -S --needed --noconfirm $FALTAN || { echo "!! Sigue sin poder instalarse: $(echo $FALTAN). Copia el error y abre un Issue."; exit 1; }
    fi
  fi
else
  echo "   ✔ Todos los paquetes del sistema ya están instalados"
fi

echo "==> Convertidor de archivos (opcional): LibreOffice para Word/Excel/PowerPoint ↔ PDF"
if command -v soffice >/dev/null 2>&1; then
  echo "   ✔ LibreOffice ya está instalado"
elif [ -t 0 ]; then
  read -r -p "¿Instalar LibreOffice (~700 MB) para convertir documentos? Las imágenes y los PDF funcionan sin él. [s/N] " lo
  case "$lo" in s|S|si|SI|sí) sudo pacman -S --needed --noconfirm libreoffice-fresh ;; *) echo "   (omitido: instálalo cuando quieras con sudo pacman -S libreoffice-fresh)" ;; esac
fi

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
