#!/usr/bin/env bash
# Hace los commits y la etiqueta de una versión de Nova para que el actualizador la detecte.
# Úsalo DENTRO de tu clon de Nova (donde está .git), con el código nuevo ya copiado encima:
#   ./publicar.sh            → crea los 4 commits y la etiqueta v0.1.0-alpha.2 (no sube nada)
#   ./publicar.sh --push     → además los sube a GitHub (rama y etiqueta)
#   ./publicar.sh 0.1.0-alpha.3 --push   → otra versión
set -euo pipefail

VERSION="0.1.0-alpha.2"; PUSH=0
for a in "$@"; do case "$a" in --push) PUSH=1 ;; *) VERSION="${a#v}" ;; esac; done
TAG="v$VERSION"

git rev-parse --is-inside-work-tree >/dev/null 2>&1 || { echo "✘ Esto no es un clon de git. Ejecútalo dentro de tu carpeta de Nova (la que tiene .git)."; exit 1; }
BRANCH=$(git rev-parse --abbrev-ref HEAD)
[ "$BRANCH" != "HEAD" ] || { echo "✘ Estás en un HEAD suelto: haz «git switch main» antes."; exit 1; }
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then echo "✘ La etiqueta $TAG ya existe. Usa otra versión: ./publicar.sh 0.1.0-alpha.3"; exit 1; fi
grep -q "^## \[$VERSION\]" CHANGELOG.md || { echo "✘ CHANGELOG.md no tiene la sección «## [$VERSION]»."; exit 1; }
git config user.name >/dev/null || { echo "✘ Falta tu nombre: git config user.name \"Tu nombre\""; exit 1; }

add() { for p in "$@"; do [ -e "$p" ] && git add -A -- "$p"; done; return 0; }
commit() {  # commit "título" "cuerpo"
  if git diff --cached --quiet; then echo "· (sin cambios para: $1)"; else git commit -q -m "$1" -m "$2" && echo "✔ $1"; fi
}

# 1) instalador
add install.sh requirements.txt tests/test_setup.py
commit "Instalador: instala solo los paquetes del sistema que faltan" \
"- install.sh ya no intenta bajar de versión pipewire (ni rompe el sonido) si tus repositorios van por detrás de lo que tienes.
- Instala poppler y ofrece LibreOffice (opcional).
- Dependencias nuevas de Python: pypdf, cryptography, msoffcrypto-tool."

# 2) convertidor de archivos (lo que es solo suyo; lo compartido con la ventana va en el commit 3)
add nova/system/convert.py nova/system/pdfbuild.py nova/system/pdfvision.py nova/ui/convert_dialog.py nova/ui/convert_style.py nova/ui/dropzone.py tests/test_convert.py
commit "Convertidor de archivos: Word, Excel, PowerPoint, PDF e imágenes" \
"- Atajo Control → Convertir y herramienta de voz («convierte el informe a PDF»).
- Quitar la contraseña de PDF, Word, Excel y PowerPoint solo con la contraseña correcta.
- Arrastrar un archivo sobre Nova enseña los formatos a los que se puede convertir.
- Conversión de PDF mucho más fiel (tablas, columnas, texto girado); Nova construye el Word/PowerPoint sin el importador de PDF de LibreOffice.
- El resultado nunca pisa archivos existentes. --doctor comprueba LibreOffice y poppler."

# 3) todo lo demás: palabra de activación, recordatorios, avisos, copia de seguridad, latencia (y la parte de la ventana del convertidor)
git add -A -- . ':!CHANGELOG.md'
commit "Palabra de activación fiable, recordatorios que no inventan, avisos al terminar, copia de seguridad y latencia" \
"- La palabra de activación cuenta al empezar o terminar la frase, entiende «Noa», «Nuova», «Nueva,…» y descarta el ruido que Whisper «lee» como el nombre.
- Los recordatorios preguntan lo que falta (tarjeta en pantalla) en vez de inventar la hora; se pueden posponer y mover por voz y con el botón de la notificación.
- Al terminar una acción Nova lo dice («¿algo más?»), hace un ding o calla; un «no, gracias» cierra la conversación.
- Copia de seguridad en un archivo (--export / --import y en Ajustes) y medición de latencia (--latency).
- Barra de 4 grupos y selectores más grandes; recordatorios con su propia página y a la hora de pared."

# 4) la versión
add CHANGELOG.md
commit "Versión $VERSION" "Ver CHANGELOG.md."
git add -A && commit "Ajustes finales de la versión $VERSION" "Archivos que quedaron sin commitear."

git tag -a "$TAG" -m "Nova $VERSION"
echo "✔ Etiqueta $TAG creada en $(git rev-parse --short HEAD)"

if [ "$PUSH" = 1 ]; then
  git push origin "$BRANCH"
  git push origin "$TAG"
  echo "✔ Subido. Quien tenga el canal «Versiones» verá $TAG en Ajustes → Actualizaciones."
else
  echo "Falta subirlo:  git push origin $BRANCH && git push origin $TAG"
fi
