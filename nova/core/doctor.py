"""Diagnóstico del sistema:  ./run.sh --doctor   (--no-mic omite la prueba del micrófono, --say prueba también la voz)."""
import importlib
import importlib.metadata as md
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

from nova.core import config

OK, WARN, FAIL, INFO = "ok", "warn", "fail", "info"
ICON = {OK: "✔", WARN: "⚠", FAIL: "✘", INFO: "·"}
ANSI = {OK: "32", WARN: "33", FAIL: "31", INFO: "2"}
PKGS = {  # módulo → (paquete pip, obligatorio)
    "openai": ("openai", True), "faster_whisper": ("faster-whisper", True), "sounddevice": ("sounddevice", True),
    "numpy": ("numpy", True), "dotenv": ("python-dotenv", True), "requests": ("requests", True),
    "trafilatura": ("trafilatura", True), "ddgs": ("ddgs", True), "piper": ("piper-tts", False),
    "PySide6": ("PySide6-Essentials", False),
}
ALT_IMPORT = {"piper": "piper_tts"}
CLI = [  # comando, paquete de Arch, para qué, obligatorio
    ("hyprctl", "hyprland", "ventanas, workspaces y abrir apps", True), ("wpctl", "wireplumber", "volumen", True),
    ("systemd-run", "systemd", "temporizadores y recordatorios", True), ("notify-send", "libnotify", "avisos de temporizadores", True),
    ("playerctl", "playerctl", "controlar la música", False), ("grim", "grim", "capturas de pantalla", False),
    ("slurp", "slurp", "capturas de una región", False), ("wl-copy", "wl-clipboard", "copiar la captura", False),
    ("gio", "glib2", "abrir aplicaciones", False), ("xdg-settings", "xdg-utils", "detectar tu navegador", False),
]


class Doc:
    def __init__(self):
        self.n = {OK: 0, WARN: 0, FAIL: 0, INFO: 0}
        self.tty = sys.stdout.isatty()

    def section(self, title):
        print(f"\n\033[1m{title}\033[0m" if self.tty else f"\n{title}")

    def row(self, status, name, detail="", hint=""):
        self.n[status] += 1
        icon = f"\033[{ANSI[status]}m{ICON[status]}\033[0m" if self.tty else ICON[status]
        print(f"  {icon} {name:<26} {detail}")
        if hint and status in (WARN, FAIL):
            print(f"      → {hint}")


def _run(cmd, timeout=6):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


# ───────────────────────── secciones ─────────────────────────
def entorno(d):
    d.section("Entorno")
    d.row(OK if sys.version_info >= (3, 10) else FAIL, "Python", platform.python_version(), "Usa Python 3.10 o superior (./install.sh crea un entorno con 3.12)")
    inside = sys.prefix != sys.base_prefix
    d.row(OK if inside else WARN, "Entorno virtual", sys.prefix if inside else "no estás dentro de .venv", "Ejecuta con ./run.sh (usa .venv/bin/python)")
    d.row(OK if (config.BASE / ".env").exists() else FAIL, ".env", "encontrado" if (config.BASE / ".env").exists() else "no existe", "cp .env.example .env y pega tu GROQ_API_KEY")
    session = os.environ.get("XDG_SESSION_TYPE", "?")
    d.row(OK if os.environ.get("WAYLAND_DISPLAY") else WARN, "Sesión gráfica", f"{session} · WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY', '—')}",
          "Sin WAYLAND_DISPLAY la ventana usará XWayland o no abrirá; ejecútalo desde tu sesión de Hyprland")
    d.row(OK if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") else WARN, "Hyprland (sesión)", "detectada" if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") else "no detectada",
          "hyprctl no funcionará fuera de la sesión de Hyprland")


def paquetes(d):
    d.section("Paquetes de Python")
    for mod, (pkg, required) in PKGS.items():
        try:
            try:
                importlib.import_module(ALT_IMPORT.get(mod, mod))  # piper-tts 1.3+ se importa como piper_tts (el nombre antiguo `piper` se retirará)
            except ImportError:
                importlib.import_module(mod)
            try:
                ver = md.version(pkg)
            except md.PackageNotFoundError:
                ver = ""
            d.row(OK, pkg, ver)
        except Exception as e:
            d.row(FAIL if required else WARN, pkg, f"no se puede importar ({type(e).__name__})",
                  "Ejecuta ./install.sh" + ("" if required else "  (opcional: sin él hay un respaldo)"))


def claves(d):
    d.section("Claves y modelos (internet)")
    from nova.ai.llm import build_providers
    ps = build_providers()
    if not ps:
        d.row(FAIL, "Proveedores", "no hay ninguna clave configurada", "Pon GROQ_API_KEY en .env (console.groq.com/keys, gratis)")
        return
    hints = {"AuthenticationError": "La clave no es válida o fue revocada: crea otra y pégala en .env",
             "APIConnectionError": "No hay conexión a internet, o algo la bloquea (firewall, DNS)",
             "PermissionDeniedError": "La clave no tiene permiso para listar modelos", "APITimeoutError": "El servicio tardó demasiado: reintenta"}
    for p in ps:
        try:
            ids = {m.id.replace("models/", "") for m in p.client.with_options(timeout=8).models.list()}
        except Exception as e:
            d.row(FAIL, p.name, type(e).__name__, hints.get(type(e).__name__, str(e)[:100]))
            continue
        if p.model in ids:
            d.row(OK, p.name, f"modelo «{p.model}» disponible")
        else:
            d.row(WARN, p.name, f"el modelo «{p.model}» no existe en tu cuenta", "Al arrancar se elige otro solo; para fijarlo cambia el modelo en .env")
    if len(ps) == 1:
        d.row(INFO, "Respaldo", "solo hay un proveedor", "Añade GEMINI_API_KEY o EXTRA_* en .env: más cupo gratuito y respaldo si uno falla")
    d.row(INFO, "STT", f"{config.STT_BACKEND} · Whisper {config.WHISPER_MODEL}")


def audio(d, mic=True, say=False):
    d.section("Audio")
    try:
        import sounddevice as sd
    except Exception as e:
        d.row(FAIL, "sounddevice", f"no disponible ({e})", "sudo pacman -S portaudio y ./install.sh")
        return
    try:
        devs = sd.query_devices()
        din, dout = sd.default.device
        d.row(OK if din is not None and din >= 0 else FAIL, "Micrófono por defecto", devs[din]["name"] if din is not None and din >= 0 else "ninguno",
              "python scripts/probar_voz.py scan  para encontrar el micrófono correcto")
        d.row(OK if dout is not None and dout >= 0 else WARN, "Salida por defecto", devs[dout]["name"] if dout is not None and dout >= 0 else "ninguna")
        if config.AUDIO_INPUT_DEVICE:
            d.row(INFO, "AUDIO_INPUT_DEVICE", config.AUDIO_INPUT_DEVICE)
    except Exception as e:
        d.row(FAIL, "Dispositivos de audio", str(e)[:100], "Revisa que PipeWire esté corriendo: wpctl status")
        return
    if mic:
        try:
            from nova.voice import stt
            print("      (di algo durante 2 segundos…)", flush=True)
            peak, end = 0.0, time.time() + 2
            with stt.open_stream() as s:
                while time.time() < end:
                    peak = max(peak, stt._rms(s.read(stt.BLOCK)[0][:, 0]))
            if peak == 0.0:
                d.row(FAIL, "Prueba del micrófono", "silencio absoluto (0.0000)", "Micrófono silenciado o dispositivo equivocado: python scripts/probar_voz.py scan")
            elif peak < config.VAD_MIN:
                d.row(WARN, "Prueba del micrófono", f"nivel pico {peak:.4f} (< umbral {config.VAD_MIN})", "¿Hablaste? Si sí, baja VAD_MIN en .env o acércate al micro")
            else:
                d.row(OK, "Prueba del micrófono", f"nivel pico {peak:.4f} (umbral {config.VAD_MIN})")
        except Exception as e:
            d.row(FAIL, "Prueba del micrófono", f"{type(e).__name__}: {str(e)[:80]}", "python scripts/probar_voz.py scan")
    player = next((c for c in ("pw-play", "paplay", "aplay") if shutil.which(c)), None)
    d.row(OK if player else FAIL, "Reproductor", player or "ninguno", "sudo pacman -S pipewire libpulse")
    voice = Path(config.PIPER_MODEL)
    if config.TTS_BACKEND == "piper" and voice.exists():
        try:
            from nova.voice import voices
            voices.piper_api()
            info, t = voices.model_info(voice), voices.tuning(voice)
            d.row(OK, "Voz (Piper)", voice.name)
            d.row(INFO, "  Ajuste de la voz", f"estilo {voices.STYLE_LABEL[t['style']].lower()} · velocidad {voices.SPEED_LABEL[t['speed']].lower()}"
                  + (f" · {info['rate']} Hz" if info.get("rate") else ""), "Si suena forzada: Ajustes → Voz y audio → Estilo «Estable» y Probar")
        except Exception:
            d.row(WARN, "Voz (Piper)", "modelo presente pero Piper no carga", "Se usará espeak-ng (más robótica): ./install.sh")
    else:
        d.row(WARN, "Voz (Piper)", "no hay modelo de voz" if config.TTS_BACKEND == "piper" else f"TTS_BACKEND={config.TTS_BACKEND}", "./install.sh descarga la voz en español")
    d.row(OK if shutil.which("espeak-ng") else INFO, "espeak-ng (respaldo)", "instalado" if shutil.which("espeak-ng") else "no instalado")
    if say and player:
        try:
            from nova.voice.tts import Speaker
            sp = Speaker()
            sp.say("Prueba de voz. Si me escuchas, todo va bien.")
            sp.wait()
            d.row(INFO, "Prueba de voz", "reproducida: ¿la oíste?")
        except Exception as e:
            d.row(FAIL, "Prueba de voz", str(e)[:100])


def convertidor(d):
    d.section("Convertidor de archivos")
    from nova.system import convert
    cap = convert.capabilities()
    d.row(OK if cap["libreoffice"] else INFO, "LibreOffice", "instalado: Word, Excel y PowerPoint ↔ PDF" if cap["libreoffice"] else "no instalado (opcional: sin él solo se convierten imágenes y PDF)",
          "sudo pacman -S libreoffice-fresh")
    d.row(OK if cap["poppler"] else WARN, "poppler (pdftoppm)", "instalado: PDF → imágenes y texto" if cap["poppler"] else "falta: sin él no se pasa un PDF a imágenes ni a texto", "sudo pacman -S poppler")
    for key, name, why in (("pillow", "Pillow", "imágenes"), ("pypdf", "pypdf", "contraseñas de PDF"), ("msoffcrypto", "msoffcrypto-tool", "contraseñas de Word/Excel/PowerPoint"),
                           ("docx", "python-docx", "PDF → Word"), ("pptx", "python-pptx", "PDF → PowerPoint")):
        d.row(OK if cap[key] else WARN, name, f"instalado ({why})" if cap[key] else f"falta ({why})", "./install.sh")


def control(d):
    d.section("Control del PC")
    for cmd, pkg, why, required in CLI:
        ok = shutil.which(cmd)
        d.row(OK if ok else (FAIL if required else WARN), cmd, "instalado" if ok else f"falta (sirve para {why})", f"sudo pacman -S {pkg}")
    if shutil.which("hyprctl"):
        try:
            rc, out, err = _run(["hyprctl", "version"])
            d.row(OK if rc == 0 else WARN, "Hyprland responde", out.splitlines()[0][:60] if rc == 0 and out else (err or "no responde")[:80],
                  "Ejecuta el diagnóstico desde una terminal dentro de Hyprland")
        except Exception as e:
            d.row(WARN, "Hyprland responde", str(e)[:80])
    if shutil.which("wpctl"):
        rc, out, err = _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
        d.row(OK if rc == 0 else WARN, "Volumen (PipeWire)", out if rc == 0 else (err or "falló")[:80], "systemctl --user status pipewire wireplumber")
    if shutil.which("playerctl"):
        rc, out, _ = _run(["playerctl", "status"])
        d.row(OK, "Reproductor multimedia", out if rc == 0 else "sin reproductor activo (normal si no suena nada)")
    try:
        from nova.ai import tools
        backend = tools._bl_backend()
        d.row(OK if backend else WARN, "Brillo", {"backlight": "pantalla con backlight (brightnessctl)", "ddc": "monitor externo (ddcutil)"}.get(backend, "sin control"),
              "Portátil: sudo pacman -S brightnessctl · Monitor externo: sudo pacman -S ddcutil; sudo modprobe i2c-dev")
    except Exception as e:
        d.row(WARN, "Brillo", str(e)[:80])
    try:
        from nova.system import apps
        b = apps.default_browser()
        d.row(OK if b else WARN, "Navegador predeterminado", b["name"] if b else "no detectado", "xdg-settings set default-web-browser tu-navegador.desktop")
        d.row(INFO, "Aplicaciones detectadas", f"{len(apps.index())} con archivo .desktop")
    except Exception as e:
        d.row(WARN, "Aplicaciones", str(e)[:80])
    d.row(INFO, "Caelestia CLI", "instalado" if shutil.which("caelestia") else "no encontrado (opcional)")
    if shutil.which("systemctl"):
        rc, out, _ = _run(["systemctl", "--user", "is-system-running"])
        d.row(OK if out in ("running", "degraded") else WARN, "systemd de usuario", out or "no disponible", "Los temporizadores necesitan systemd --user")


def servicios(d):
    d.section("Servicios y datos")
    try:
        import requests
        r = requests.get(config.SEARXNG_URL, timeout=2)
        d.row(OK, "SearXNG (buscador local)", f"responde en {config.SEARXNG_URL}")
    except Exception:
        runner = next((c for c in ("docker", "podman") if shutil.which(c)), None)
        if runner == "docker":
            try:
                rc, _, err = _run(["docker", "info"], 8)
                note = "docker listo: se levantará al arrancar" if rc == 0 else "docker sin permisos o apagado (grupo docker / systemctl start docker)"
            except Exception:
                note = "docker no responde"
        else:
            note = f"{runner} disponible" if runner else "sin docker ni podman"
        d.row(INFO, "SearXNG", f"no está activo · {note} · se busca con DuckDuckGo")
    s = lambda *c: _run(["systemctl", "--user", *c])[1] if shutil.which("systemctl") else ""
    en = s("is-enabled", "asistente.service")
    en = "no instalado (./autostart.sh install)" if en in ("", "not-found") else "activado" if en == "enabled" else en
    d.row(INFO, "Autoarranque", f"{en} · {'corriendo' if s('is-active', 'asistente.service') == 'active' else 'parado'}")
    d.row(OK if (Path.home() / ".local/share/applications/asistente.desktop").exists() else INFO, "Entrada de aplicación", "asistente.desktop")
    try:
        from nova.core.engine import PIDFILE
        pid = int(PIDFILE.read_text())
        alive = Path(f"/proc/{pid}").exists()
        d.row(INFO, "Instancia en marcha", f"PID {pid}" if alive else "ninguna (archivo viejo)")
    except Exception:
        d.row(INFO, "Instancia en marcha", "ninguna")
    try:
        from nova.ai.memory import MEMORY
        from nova.ai import tools
        facts, timers = MEMORY.facts(), tools._load()
        now = time.time()
        d.row(OK, "Memoria", f"{len(facts)} recuerdos · {MEMORY.facts_path.parent}")
        d.row(OK, "Temporizadores", f"{sum(1 for t in timers if t['fire_at'] > now)} pendientes · {sum(1 for t in timers if t['fire_at'] <= now)} perdidos")
    except Exception as e:
        d.row(WARN, "Datos", str(e)[:80], f"revisa permisos de {Path.home() / '.local/share/asistente'}")


def rutinas(d):
    d.section("Rutinas")
    from nova.features import routines
    items, problems = routines.load()
    where = routines.PATH
    if routines.tomllib is None:
        d.row(FAIL, "Lector TOML", "falta", "Usa Python 3.11+ o: pip install tomli")
        return
    if not where.exists():
        d.row(INFO, "routines.toml", f"no existe · se crea al abrir la ventana ({where})")
        return
    d.row(OK if items else WARN, "routines.toml", f"{len(items)} rutinas · {where}", "Copia ejemplos/routines.example.toml a esa ruta")
    for r in items:
        d.row(INFO, f"  {r.name}", f"{len(r.steps)} pasos · frases: {', '.join(r.phrases[:3])}")
    for p in problems:
        d.row(WARN, "Rutina", p[:90], f"Corrige el archivo {where.name}")
    from nova.ai import intents
    for r in items:
        for ph in r.phrases:
            n = len(ph.split())
            if intents.is_music_control(ph) or intents.is_farewell(ph):
                d.row(WARN, f"Frase «{ph}» de {r.name}", "es también una orden de Nova (música o despedida)",
                      "Si dices solo eso, gana tu rutina; dentro de una frase más larga («pausa la canción») gana la orden de Nova. Mejor una frase propia («modo descanso»)")
            elif n == 1 and len(ph) < 9:
                d.row(INFO, f"Frase «{ph}» de {r.name}", "es de una sola palabra: puede saltar sin querer", "Mejor dos palabras («modo estudio»)")


def vigilancias(d):
    d.section("Vigilancias (avísame cuando…)")
    from nova.features import watches
    if not config.WATCH:
        d.row(INFO, "Vigilancias", "desactivadas (WATCH=0)")
        return
    act = watches.active()
    d.row(OK, "Vigilancias activas", f"{len(act)} de {watches.MAX_ACTIVE} · {watches.PATH}")
    used = watches.budget_used()
    d.row(OK if used < config.WATCH_JUDGE_PER_DAY else WARN, "Consultas al modelo hoy", f"{used} de {config.WATCH_JUDGE_PER_DAY}",
          "Se agotó el tope diario; sube WATCH_JUDGE_PER_DAY en .env o espera a mañana")
    if not shutil.which("notify-send"):
        d.row(WARN, "notify-send", "falta: los avisos saldrán solo en la ventana y por voz", "sudo pacman -S libnotify")


def pantalla(d, see=False):
    d.section("Pantalla (entender lo que ves)")
    from nova.system import vision
    for cmd, pkg, why in (("grim", "grim", "capturar"), ("slurp", "slurp", "elegir una región"), ("hyprctl", "hyprland", "ventanas y monitores")):
        d.row(OK if shutil.which(cmd) else FAIL, cmd, why if shutil.which(cmd) else "falta", f"sudo pacman -S {pkg}")
    try:
        import PIL  # noqa: F401
        d.row(OK, "Pillow", "reducir y tapar la ventana de Nova")
    except ImportError:
        d.row(FAIL, "Pillow", "falta", "./install.sh  (o: pip install pillow)")
    if shutil.which("tesseract"):
        d.row(OK, "tesseract (OCR local)", f"idiomas: {vision.ocr_langs()}")
        if "spa" not in vision.ocr_langs():
            d.row(WARN, "OCR en español", "falta el idioma", "sudo pacman -S tesseract-data-spa")
    else:
        d.row(WARN, "tesseract (OCR local)", "falta: sin él no hay lectura offline ni respaldo",
              "sudo pacman -S tesseract tesseract-data-spa tesseract-data-eng")
    ps = vision.providers()
    if ps:
        d.row(OK, "Modelos con visión", ", ".join(f"{p.name} ({p.model})" for p in ps))
        if config.VISION_CLOUD:
            d.row(INFO, "Privacidad", "las capturas de «visual» se envían a esos servicios (VISION_CLOUD=0 lo impide); se tapa la ventana de Nova")
    else:
        d.row(WARN if not config.VISION_CLOUD else INFO, "Modelos con visión",
              "ninguno: solo OCR local" if not config.VISION_CLOUD else "ninguno configurado (hace falta GROQ_API_KEY)",
              "Pon GROQ_API_KEY, o VISION_OLLAMA_MODEL para uno local")
    d.row(INFO, "Ventanas que no se miran", ", ".join(config.VISION_BLOCK) or "ninguna")
    try:  # captura real, solo local: ni se guarda ni se envía a ningún sitio
        img, _ = vision.capture("screen")
        d.row(OK, "Captura de prueba", f"{img.width}x{img.height} px (no se guarda)")
    except vision.Blocked as e:
        d.row(WARN, "Captura de prueba", f"hay una ventana sensible a la vista ({e.cls})", "Ciérrala o minimízala y repite")
    except Exception as e:
        d.row(FAIL, "Captura de prueba", f"{type(e).__name__}: {e}"[:110], "Pega esta línea y la consola de ./run.sh para revisarlo")
    if see:
        for step, cmd in (("hyprctl", ["hyprctl", "monitors", "-j"]), ("grim", ["grim", "-g", "0,0 200x100", "-"])):
            try:
                out = vision._run(cmd, 10)
                d.row(OK, f"Prueba de {step}", f"{len(out)} bytes")
            except Exception as e:
                d.row(FAIL, f"Prueba de {step}", str(e)[:100], "Ejecútalo desde una terminal dentro de Hyprland (necesita su sesión)")
        for p in vision.providers():
            vision._discover(p)
            if p.account_models:
                d.row(INFO, f"Modelos de tu cuenta ({p.name})", ", ".join(p.account_models)[:200])
                d.row(INFO, "Candidatos con visión", ", ".join(p.candidates) or "ninguno reconocido: pon VISION_MODEL en .env con uno que acepte imágenes")
        res = vision.see("Describe brevemente qué hay en la pantalla.", "screen", "visual")
        d.row(OK if res.ok else FAIL, "Prueba real", f"{res.via}: {res.text[:90]}" if res.ok else res.text[:110], "Revisa los avisos de arriba")


def diario(d):
    d.section("Funciones diarias (clima, notas, dictado, música)")
    from nova.features import briefing
    from nova.system import music
    place = briefing.get_place()
    if place:
        try:
            briefing.forecast(place)
            d.row(OK, "Clima (Open-Meteo)", f"{place['name']} · gratis y sin clave")
        except Exception as e:
            d.row(WARN, "Clima (Open-Meteo)", f"{place['name']}: sin respuesta ({type(e).__name__})", "Revisa tu conexión")
    else:
        d.row(WARN, "Ciudad para el clima", "sin configurar", "Di «mi ciudad es …» o pon CITY= en .env")
    d.row(OK if shutil.which("wtype") else WARN, "wtype (dictado)", "teclear en la ventana activa" if shutil.which("wtype") else "falta: sin él no hay dictado",
          "sudo pacman -S wtype")
    miss = music.missing()
    d.row(OK if not miss else WARN, "Música (mpv + yt-dlp)", "listos" if not miss else "falta " + " y ".join(miss), "sudo pacman -S mpv yt-dlp")
    if shutil.which("yt-dlp"):
        d.row(INFO, "yt-dlp", "YouTube cambia a menudo: si la música falla, actualízalo (sudo pacman -Syu yt-dlp)")
    from nova.system import clip
    d.row(OK if clip.available() else WARN, "wl-clipboard (portapapeles)", "listo" if clip.available() else "falta: sin él no hay portapapeles",
          "sudo pacman -S wl-clipboard")
    d.row(INFO, "Bajar la música al hablar", f"{'activado' if config.DUCK_MUSIC else 'desactivado'} · nivel {config.DUCK_LEVEL:g} · vuelve {config.DUCK_RELEASE:g} s después de hablar · "
          f"{'playerctl listo (Spotify y otros)' if shutil.which('playerctl') else 'sin playerctl: solo la música de Nova'}")
    if config.STARTUP_ROUTINE:
        from nova.features import routines
        ok = routines.get(config.STARTUP_ROUTINE) is not None
        d.row(OK if ok else WARN, "Rutina al iniciar", config.STARTUP_ROUTINE + ("" if ok else " (no existe en routines.toml)"),
              "Elige otra en ⚙ Ajustes → Ventana y opciones")
    from nova.features import notes
    d.row(OK, "Notas y recordatorios", f"{len(notes.items())} pendientes · {len(notes.active_reminders())} recordatorios · {notes.DIR}")


def ajustes(d):
    d.section("Ajustes y detector del nombre")
    import stat

    from nova.core import envfile
    from nova.voice import wake
    try:
        mode = stat.S_IMODE(envfile.PATH.stat().st_mode)
        d.row(OK if not mode & 0o077 else WARN, ".env (tus claves)", "privado" if not mode & 0o077 else f"lo pueden leer otros usuarios ({oct(mode)})",
              f"chmod 600 {envfile.PATH}")
    except OSError:
        d.row(INFO, ".env", "no existe todavía: el asistente de primer uso lo crea")
    ok, why = wake.available()
    d.row(INFO, "Detector del nombre", f"{config.WAKE_ENGINE} · palabras: {', '.join(config.WAKE_WORDS)}")
    if not ok:
        d.row(WARN if config.WAKE_ENGINE == "vosk" else INFO, "Vosk (detector ligero)", why, "./install.sh  (descarga el modelo, ~40 MB)")
    else:
        d.row(OK, "Vosk (detector ligero)", f"modelo en {wake.model_path()}")
        res, msg = wake.selftest()
        if res is True:
            d.row(OK, "Prueba del detector", f"reconoce «{config.WAKE_WORDS[0]}» (con la voz de Piper)")
        elif res is False:
            d.row(WARN, "Prueba del detector", "no reconoció la voz sintética (puede ser normal)", "Pruébalo con tu voz: ⚙ Ajustes → Probar detector")
        else:
            d.row(INFO, "Prueba del detector", f"no se pudo hacer: {msg[:80]}")


def ventana(d):
    d.section("Ventana de Nova en Hyprland (modo mini)")
    from nova.system import hyprwin
    if not hyprwin.available():
        d.row(INFO, "Hyprland", "no detectado (el modo mini ajusta el tamaño con Qt)")
        return
    try:
        d.row(INFO, "hyprctl version", hyprwin._run(["hyprctl", "version"]).strip().splitlines()[0][:80])
    except Exception as e:
        d.row(WARN, "hyprctl version", f"{type(e).__name__}: {e}"[:90])
    lines = hyprwin.describe_clients()
    d.row(INFO, "Ventanas que ve Hyprland", f"{len(lines)}")
    for ln in lines[:12]:
        d.row(INFO, "", ln.strip())
    for level, name, detail, hint in hyprwin.selftest():
        d.row({"ok": OK, "warn": WARN, "info": INFO}[level], f"Autoprueba: {name}", detail, hint)
    d.row(INFO, "Registro del modo mini", str(hyprwin.LOG) + " (cada intento deja aquí lo que dijo Hyprland)")
    d.row(INFO, "Prueba manual", "con Nova abierta: python -m nova.system.hyprwin enter  (y  python -m nova.system.hyprwin leave)")
    d.row(INFO, "Cómo se identifica Nova", "por PID del proceso; si no, clase «asistente»; si no, título «" + config.NAME + "»")


def icono(d):
    d.section("Ícono de Nova (barra de tareas y buscador de aplicaciones)")
    from nova.ui import branding
    st = branding.status()
    d.row(OK if st["have"] and not st["missing"] else WARN, "Archivos del ícono",
          f"{len(st['have'])} en {branding.theme_dir()}" if st["have"] else "no están instalados", "./run.sh --icon")
    d.row(OK if st["icon_line"] else WARN, "asistente.desktop (lo que ve el buscador)", st["icon_line"] or ("sin línea Icon=" if st["desktop"] else "no existe"), "./run.sh --icon")
    d.row(INFO, "Caché de íconos de GTK", "hay una (si el ícono no sale: ./run.sh --icon la actualiza)" if st["cache"] else "no hay (bien)")
    d.row(INFO, "Nombre de la ventana", "«asistente»: la barra y el buscador buscan el ícono con ese nombre")
    for h in branding.shell_restart_hints():
        d.row(INFO, "Tu barra/buscador en marcha", "guarda los íconos al arrancar: si el de Nova no sale, reiníciala:", h)


def celular(d, test=False):
    d.section("Avisos al celular (ntfy)")
    from nova.notify import phone
    if not phone.configured():
        d.row(INFO, "Avisos al celular", "sin configurar (⚙ Ajustes → Celular)")
        return
    t = config.NTFY_TOPIC
    from nova.notify import ntfylocal
    if config.NTFY_LOCAL:
        exe = ntfylocal.binary()
        host = ntfylocal.phone_host()
        d.row(OK, "Modo", f"DIRECTO desde tu PC (sin servidor externo) · tema {t[:8]}… ({len(t)} caracteres)")
        d.row(OK if exe else WARN, "Servidor ntfy propio", str(exe) if exe else "no instalado", "⚙ Ajustes → Celular → Instalar servidor")
        up = ntfylocal.SERVER.healthy()
        d.row(OK if up else INFO, "Servidor funcionando", "sí" if up else "ahora no (arranca con Nova)")
        d.row(OK if host else WARN, "Dirección para el celular", f"http://{host}:{config.NTFY_LOCAL_PORT}" if host else "no pude averiguarla",
              "Ponla en NTFY_LOCAL_HOST")
        d.row(INFO, "Firewall", f"si el celular no conecta, abre el puerto {config.NTFY_LOCAL_PORT}/tcp (p. ej. sudo ufw allow {config.NTFY_LOCAL_PORT}/tcp)")
        if test and host:
            print("\nEscanea este QR con la cámara del celular (Android con la app ntfy):\n")
            print(ntfylocal.qr_ascii(ntfylocal.deep_link(host, config.NTFY_LOCAL_PORT, t)))
            print()
    else:
        d.row(OK, "Tema", f"{t[:8]}… ({len(t)} caracteres) en {config.NTFY_SERVER}")
    d.row(INFO, "Qué se manda", ", ".join(n for n, on in (("vigilancias", config.PHONE_WATCH), ("recordatorios", config.PHONE_REMINDERS),
                                                           ("temporizadores", config.PHONE_TIMERS)) if on) or "nada (todo desactivado)")
    if len(t) < 16:
        d.row(WARN, "Tema corto", "es fácil de adivinar: quien lo sepa lee tus avisos", "En ⚙ Ajustes → Celular pulsa «Generar»")
    if test:
        try:
            if config.NTFY_LOCAL:
                ntfylocal.SERVER.start(config.NTFY_LOCAL_PORT)  # el doctor es otro proceso: levanta el servidor un momento si hace falta
            phone.send("Nova", "Prueba desde --doctor 👋", tags=["wave"])
            d.row(OK, "Prueba real", "enviada: mira tu celular")
        except (phone.PhoneError, ntfylocal.LocalError) as e:
            d.row(FAIL, "Prueba real", str(e)[:100], "Revisa el tema, el servidor y tu conexión")
    else:
        d.row(INFO, "Prueba real", "usa ./run.sh --doctor --phone para mandar un aviso de prueba")


def run(mic=True, say=False, see=False, phone=False):
    d = Doc()
    print(f"🩺 Diagnóstico de {config.NAME}")
    for fn, kw in ((entorno, {}), (paquetes, {}), (claves, {}), (audio, {"mic": mic, "say": say}), (control, {}), (convertidor, {}), (rutinas, {}), (vigilancias, {}), (pantalla, {"see": see}), (diario, {}), (ajustes, {}), (ventana, {}), (icono, {}), (celular, {"test": phone}), (servicios, {})):
        try:
            fn(d, **kw)
        except Exception as e:
            d.row(FAIL, fn.__name__, f"error inesperado: {type(e).__name__}: {e}")
    print(f"\nResumen: {d.n[OK]} bien · {d.n[WARN]} avisos · {d.n[FAIL]} fallos")
    if d.n[FAIL]:
        print("Arregla primero los ✘ (cada uno trae el comando o la pista debajo) y vuelve a ejecutar --doctor.")
    elif d.n[WARN]:
        print("Todo lo imprescindible funciona; los ⚠ son opcionales o mejoras.")
    else:
        print("Todo en orden ✨")
    return 1 if d.n[FAIL] else 0
