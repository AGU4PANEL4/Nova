<div align="center">

<img src="assets/logo.svg" alt="Logo de Nova" width="120">

# Nova

**Asistente de voz con IA para Linux (Hyprland) · 100 % gratis**

Habla con tu PC, interrúmpela cuando quieras, pídele que busque en la web, recuerde cosas, vigile páginas, entienda tu pantalla y controle el equipo.

![Linux](https://img.shields.io/badge/Linux-Arch%20y%20derivadas-89b4fa?style=flat-square&logo=archlinux&logoColor=white)
![Hyprland](https://img.shields.io/badge/Hyprland-Wayland-cba6f7?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.12-a6e3a1?style=flat-square&logo=python&logoColor=white)
![Gratis](https://img.shields.io/badge/APIs-gratis-f9e2af?style=flat-square)
![Licencia](https://img.shields.io/badge/licencia-MIT-f5c2e7?style=flat-square)
![Versión](https://img.shields.io/github/v/tag/AGU4PANEL4/Nova?include_prereleases&sort=semver&style=flat-square&label=versi%C3%B3n&color=94e2d5)

<img src="docs/img/inicio.png" alt="Pantalla de inicio de Nova" width="280">

> 🧪 **Estado: alpha.** Ya se usa a diario, pero todavía cambia mucho y puede fallar. Lo que trae cada versión está en el [CHANGELOG](CHANGELOG.md).

</div>

---

## ✨ Qué hace

| | |
|---|---|
| 🎙️ **Conversación por voz** | La interrumpes cuando quieras. Se despierta diciendo «Nova» o con un atajo de teclado. |
| 🌐 **Búsqueda web** | Contrasta varias fuentes y te da una respuesta con consenso. |
| 🧠 **Memoria** | Recuerda lo que le cuentas entre sesiones. Notas y listas. |
| 🔔 **Recordatorios** | Página propia (grupo «Tiempo»): cada aviso con su fecha y hora («mañana 9:30 llamar al banco»), únicos o que se repiten. Suenan aunque Nova esté cerrada. |
| ⚡ **Rutinas (modos)** | Listas de pasos que se ejecutan **sin gastar tokens**: «modo concentración», «buenos días»… |
| 👁️ **Entiende tu pantalla** | Eliges un área con el ratón y te la explica, la traduce, copia su texto o redacta una respuesta. |
| 🔔 **Vigilancias y avisos** | «Avísame cuando…» y avisos a tu celular (ntfy) cuando algo termina. |
| 🎵 **Música** | Controla el reproductor que uses; la música baja sola cuando te habla. |
| 🖥️ **Control del PC** | Ventanas de Hyprland, volumen, brillo, apps, portapapeles, capturas, dictado… |
| 📁 **Convertir archivos** | Word, Excel, PowerPoint, PDF e imágenes de un formato a otro, y quitar la contraseña de un archivo **si tú das la correcta**. Arrastra un archivo sobre Nova y te enseña a qué formatos puede pasar. Todo en tu equipo: nada se sube a internet. |
| 🪟 **Ventana propia** | Personaje animado, modo mini con subtítulos, panel de control **personalizable**, ajustes y asistente de primer uso. |
| 🔄 **Se actualiza desde aquí** | Te avisa cuando hay una versión nueva y **tú decides** si instalarla. |

| Pieza | Tecnología | Costo |
|---|---|---|
| Cerebro | Groq (gpt-oss-120b) → gpt-oss-20b → Gemini (opcional) | Gratis |
| Oído | faster-whisper local (+ Vosk ligero para el nombre) | Gratis |
| Voz | Piper local (respaldo espeak-ng) | Gratis |
| Búsqueda | SearXNG local + DuckDuckGo | Gratis |
| Ventana | PySide6 (Qt) | Gratis |

> Todo el procesamiento de voz es local. Solo el texto de tus peticiones llega a Groq/Gemini (con tus propias claves gratuitas).

---

## 📦 Requisitos

- **Arch Linux o una distribución basada en Arch** (Garuda, CachyOS, EndeavourOS…) con **Wayland**. Nova se desarrolla y se prueba en **Garuda y CachyOS**, ambas con Hyprland; en otras derivadas de Arch debería funcionar igual, y en cualquier otra distribución puede fallar (el instalador usa `pacman`).
- Está pensada para **Hyprland**; la ventana funciona en otros escritorios, pero algunas funciones (modo mini, control de ventanas) son de Hyprland.
- Un micrófono.
- *(Opcional)* **LibreOffice** para convertir documentos (Word, Excel, PowerPoint ↔ PDF): `sudo pacman -S libreoffice-fresh`. Las imágenes y los PDF se convierten sin él (usan `poppler`, que instala `./install.sh`).
- Una **clave gratuita de Groq** (sin tarjeta): <https://console.groq.com/keys>. La de Gemini es opcional (respaldo): <https://aistudio.google.com/apikey>.
- Espacio en disco y conexión la primera vez: el instalador descarga el entorno Python, la voz y el modelo del nombre.

---

## 🚀 Instalación paso a paso

> **Importante:** clona Nova en una **carpeta nueva**, que no esté dentro de otra copia de Nova. Aquí usamos `~/Apps/Nova`.

**1. Instala `git`** (si no lo tienes):

```bash
sudo pacman -S --needed git
```

**2. Clona el repositorio:**

```bash
mkdir -p ~/Apps && cd ~/Apps
git clone https://github.com/AGU4PANEL4/Nova.git
cd Nova
```

**3. Ejecuta el instalador** (pedirá tu contraseña de `sudo` para instalar paquetes del sistema):

```bash
./install.sh
```

Esto instala los paquetes (`portaudio`, `playerctl`, `grim`, `tesseract`, `mpv`…), crea el entorno Python con `uv`, descarga la voz en español y el modelo del nombre, y deja a **Nova con su ícono en el menú de aplicaciones**. Puede tardar unos minutos.

**4. Ábrela:**

```bash
./run.sh
```

La primera vez aparece un **asistente de primer uso**: pegas tu clave de Groq (se comprueba sola), eliges micrófono, voz, ciudad y reproductor de música. No hace falta editar ningún archivo.

**5. (Opcional) Un atajo de teclado para despertarla** — añade esto a tu configuración de Hyprland y recarga:

```ini
bind = SUPER, A, exec, $HOME/Apps/Nova/wake.sh
```

**6. (Opcional) Que arranque al iniciar sesión:**

```bash
./autostart.sh install
```

### ¿Ya tenías otra copia de Nova en tu equipo?

1. **Cierra la copia vieja.** Nova solo permite una instancia: si la vieja sigue abierta, la nueva la despierta en vez de arrancar.
2. Clona e instala la nueva en otra carpeta (pasos de arriba). `./install.sh` hace que el menú de aplicaciones abra **esta** copia.
3. Para no volver a pegar tus claves ni descargar las voces, copia estos tres elementos de la carpeta vieja a la nueva (`~/Apps/Nova`):
   ```bash
   cp /ruta/vieja/.env ~/Apps/Nova/ && cp -r /ruta/vieja/voices /ruta/vieja/models ~/Apps/Nova/
   ```
4. Tu memoria, notas, rutinas y preferencias **no viven en la carpeta** sino en `~/.config/asistente` y `~/.local/share/asistente`: la copia nueva las usa tal cual y no pierdes nada.

---

## 🔄 Actualizaciones

Nova se mantiene al día desde este repositorio, **pero nunca instala nada sin que lo confirmes**:

- Poco después de abrirla y luego cada 6 horas (configurable) comprueba si hay una **versión** nueva (por ejemplo `v0.1.0-alpha.2`). Si la hay, muestra un aviso con lo que trae y dos botones: **Actualizar** o **Ahora no**.
- En **⚙ Ajustes → Actualizaciones** puedes **buscar actualizaciones** cuando quieras, ver qué versión tienes, apagar el aviso automático y elegir **qué recibir**:
  **Versiones** (por defecto; incluye alpha y beta), **solo versiones estables** (sin alpha ni beta) o **cada cambio** (desarrollo: lo último de la rama, aunque esté a medio hacer).
- Actualizar solo *avanza* (`git merge --ff-only`): no pisa nada tuyo. Si editaste archivos de Nova a mano, te lo dice en vez de sobrescribirlos. Tu `.env`, voces y modelos nunca se tocan.
- También puedes hacerlo a mano: `cd ~/Apps/Nova && git pull`.

---

## 🗣️ Primeros pasos

Di **«Nova»** (o usa tu atajo) y prueba:

- «¿Qué tiempo hace?» · «Pon un temporizador de 10 minutos»
- «Busca cuál es la mejor GPU calidad-precio» · «Investiga … y avísame al celular cuando termines»
- «Explica lo que seleccioné» · «Traduce esta zona» · «Respóndele que sí, pero el jueves»
- «Abre mi reproductor» · «Siguiente canción» · «Sube el volumen»
- «Modo concentración» · «Avísame cuando baje de precio …»

También puedes **escribir** en la ventana. La guía completa de lo que puede hacer está en **[docs/GUIA.md](docs/GUIA.md)**.

---

## 🛠️ Si algo no funciona

| Síntoma | Qué hacer |
|---|---|
| Quiero comprobar que todo está bien | `./run.sh --doctor` (no muestra tus claves) |
| Quiero saber dónde se va el tiempo de una respuesta | `./run.sh --latency` (medianas por etapa; solo tiempos, nada de lo que dijiste) |
| Quiero manejar Nova y pasar archivos desde el celular (misma Wi-Fi) | Ajustes → Celular, o `./run.sh --companion` para probar; ver [docs/CELULAR.md](docs/CELULAR.md) |
| Quiero guardar mis notas, recordatorios y ajustes | `./run.sh --export` (o Ajustes → Ventana y opciones → Copia de seguridad); se restaura con `./run.sh --import copia.zip` |
| Algo falla y quiero reportarlo | `./run.sh --report` guarda un archivo con todo lo necesario (sistema, Hyprland, música, voz y últimos eventos; claves tapadas) |
| Repetir la configuración inicial | `./run.sh --setup` |
| El ícono no sale en la barra o el buscador | `./run.sh --icon` y reinicia tu barra (te da el comando exacto) |
| Falla al abrir | `./run.sh --debug` para ver más detalle |
| No avisa de actualizaciones | ⚙ Ajustes → Actualizaciones → *Buscar actualizaciones* |

Más soluciones en la [guía](docs/GUIA.md). ¿Sigue fallando? Abre un [Issue](../../issues/new/choose) con lo relevante de `./run.sh --report` (revísalo antes: puede incluir frases que dijiste).

---

## 🤝 Probar y colaborar

¿Vas a ayudar a probar? Lee **[CONTRIBUTING.md](CONTRIBUTING.md)**. Resumen: instala, usa Nova, y cuando algo falle reporta con `./run.sh --report`. Las pruebas automáticas se ejecutan con `scripts/tests.sh`.

## 📄 Licencia

[MIT](LICENSE) © 2026 AGU4PANEL4
