import os
import shutil
from pathlib import Path

from dotenv import load_dotenv

BASE = Path(__file__).resolve().parents[2]  # la raíz del proyecto (aquí viven .env, voices/, models/, bin/, scripts/…)
load_dotenv(BASE / ".env")


def env(key, default=""):
    return os.environ.get(key, default).strip()


NAME = env("ASSISTANT_NAME", "Nova")
WAKE_WORDS = [w.strip().lower() for w in env("WAKE_WORDS", "nova,noba").split(",") if w.strip()]
CONVERSATION_WINDOW = int(env("CONVERSATION_WINDOW", "25"))
WAKE_POSITION = env("WAKE_POSITION", "edges").lower()  # edges: el nombre cuenta al EMPEZAR o al TERMINAR la frase (menos falsos avisos) | anywhere: en cualquier parte
if WAKE_POSITION not in ("edges", "anywhere"):
    WAKE_POSITION = "edges"
WAKE_FUZZY = env("WAKE_FUZZY", "1") == "1"  # al empezar la frase vale también algo muy parecido («Noa, qué hora es»), porque Whisper escribe el nombre distinto
WAKE_FUZZY_MIN = float(env("WAKE_FUZZY_MIN", "0.8"))  # parecido mínimo (0-1) para ese «casi el nombre»; más alto = más estricto
WAKE_MIN_CONF = float(env("WAKE_MIN_CONF", "0.75"))  # Vosk: seguridad mínima (0-1) para aceptar el nombre cuando Whisper no lo escribió
STT_NO_SPEECH_MAX = float(env("STT_NO_SPEECH_MAX", "0.6"))  # Whisper: por encima de esta probabilidad de «aquí no hay voz» (y poca confianza) el texto se descarta

GROQ_API_KEY = env("GROQ_API_KEY")
GROQ_MODEL = env("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_MODEL_2 = env("GROQ_MODEL_2", "openai/gpt-oss-20b")
GEMINI_API_KEY = env("GEMINI_API_KEY")
GEMINI_MODEL = env("GEMINI_MODEL", "gemini-2.5-flash")

PROVIDER_PRIMARY = env("PROVIDER_PRIMARY", "").lower()    # API que se usa primero: groq | gemini | extra (vacío = automático: Groq, Gemini, extra)
PROVIDER_FALLBACK = env("PROVIDER_FALLBACK", "").lower()  # API de respaldo si la principal falla o se queda sin cupo (vacío = las demás, en orden)

STT_HINTS = env("STT_HINTS", "")  # nombres que Whisper suele oír mal: juegos, series, lugares…
WHISPER_MODEL = env("WHISPER_MODEL", "base")
WHISPER_DEVICE = env("WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE = env("WHISPER_COMPUTE", "int8")
STT_BACKEND = env("STT_BACKEND", "local")  # local | groq
GROQ_STT_MODEL = env("GROQ_STT_MODEL", "whisper-large-v3-turbo")
TTS_BACKEND = env("TTS_BACKEND", "piper")
PIPER_MODEL = env("PIPER_MODEL", str(BASE / "voices" / "es_ES-davefx-medium.onnx"))
AUDIO_INPUT_DEVICE = env("AUDIO_INPUT_DEVICE", "")  # índice o parte del nombre; vacío = por defecto
GUI = env("GUI", "1") == "1"
AUTO_SEARXNG = env("AUTO_SEARXNG", "1")  # 1 = al arrancar, levanta SearXNG con docker/podman si está disponible
BARGE_IN = env("BARGE_IN", "1") == "1"  # poder interrumpir al asistente mientras habla
BARGE_MIN = float(env("BARGE_MIN", "0.04"))  # nivel mínimo de tu voz para interrumpir
BARGE_FACTOR = float(env("BARGE_FACTOR", "1.8"))  # cuánto más fuerte que el eco de los parlantes
SESSION_HOURS = float(env("SESSION_HOURS", "12"))  # recuerda la conversación si reabres antes de estas horas
IDLE_GAGS = env("IDLE_GAGS", "1") == "1"  # trucos aleatorios cuando no haces nada
GAG_MIN = float(env("GAG_MIN", "4"))  # segundos mínimos entre trucos
GAG_MAX = float(env("GAG_MAX", "9"))
SLEEP_AFTER = float(env("SLEEP_AFTER", "40"))  # segundos de espera hasta que se duerma
QUOTA_WAIT = float(env("QUOTA_WAIT", "30"))  # segundos máximos que espera por cupo gratuito antes de rendirse
EXTRA_NAME = env("EXTRA_NAME", "extra")  # proveedor adicional compatible con OpenAI (Mistral, OpenRouter, Cerebras…)
EXTRA_BASE_URL = env("EXTRA_BASE_URL")
EXTRA_API_KEY = env("EXTRA_API_KEY")
EXTRA_MODEL = env("EXTRA_MODEL")
BG_FPS = int(env("BG_FPS", "20"))  # fotogramas/s del fondo animado (0 = fondo estático)
DIRECT_REPLIES = env("DIRECT_REPLIES", "1") == "1"  # acciones simples: se dice el resultado sin 2ª llamada al LLM
DDC_DISPLAY = env("DDC_DISPLAY", "")  # nº de monitor para ddcutil (ver `ddcutil detect`); vacío = el primero
BRIGHTNESS_DEVICE = env("BRIGHTNESS_DEVICE", "")  # ver `brightnessctl -l`
USER_CONTEXT = env("USER_CONTEXT", "")  # datos tuyos para el asistente
DEBUG = False
SILENCE_SECS = float(env("SILENCE_SECS", "0.7"))  # silencio que cierra tu frase
VAD_MIN = float(env("VAD_MIN", "0.01"))

DICTATE_IDLE = int(env("DICTATE_IDLE", "120"))  # segundos de silencio tras los que termina el modo dictado
NTFY_TOPIC = env("NTFY_TOPIC", "")  # avisos al celular con ntfy.sh (ver phone.py); vacío = desactivados
NTFY_SERVER = env("NTFY_SERVER", "https://ntfy.sh")
NTFY_TOKEN = env("NTFY_TOKEN", "")
NTFY_LOCAL = env("NTFY_LOCAL", "0") == "1"            # avisos DIRECTOS: Nova lanza su propio servidor ntfy en tu PC (ver ntfylocal.py)
NTFY_LOCAL_PORT = int(env("NTFY_LOCAL_PORT", "2586"))
NTFY_LOCAL_HOST = env("NTFY_LOCAL_HOST", "")          # dirección que usará el celular (IP de VPN/dominio); vacío = la de tu red local
PHONE_WATCH = env("PHONE_WATCH", "1") == "1"          # mandar al celular las vigilancias cumplidas
PHONE_REMINDERS = env("PHONE_REMINDERS", "1") == "1"  # ...los recordatorios
PHONE_TIMERS = env("PHONE_TIMERS", "0") == "1"        # ...y los temporizadores
PHONE_SCHEDULE = env("PHONE_SCHEDULE", "1") == "1"  # programar los avisos en el servidor ntfy: llegan al celular aunque el PC esté apagado (hasta 3 días antes)
PHONE_LONG = env("PHONE_LONG", "1") == "1"            # ...y las tareas largas de Nova cuando terminan (investigaciones, etc.)
LONG_TASK_SECS = int(env("LONG_TASK_SECS", "45"))     # a partir de cuántos segundos una respuesta cuenta como «tarea larga»
CURRENCY_WORD = env("CURRENCY_WORD", "pesos")  # cómo se dice «$100» en voz alta: «100 pesos» (o «dólares», «soles», «bolívares»…)
FOLLOWUP_MODE = env("FOLLOWUP_MODE", "voice" if env("FOLLOWUP", "1") == "1" else "off").lower()  # al terminar lo que pediste: «voice» (lo dice y pregunta «¿algo más?»), «sound» (un ding corto) u «off»
if FOLLOWUP_MODE not in ("voice", "sound", "off"):
    FOLLOWUP_MODE = "voice"
FOLLOWUP = FOLLOWUP_MODE != "off"  # compatibilidad
SNOOZE_MINUTES = max(1, int(env("SNOOZE_MINUTES", "10")))  # lo que dura «Posponer» en la notificación de un recordatorio
COMPANION = env("COMPANION", "0") == "1"  # conexión con el celular por la misma Wi-Fi (HTTPS + QR): apagada hasta que la actives en Ajustes
COMPANION_PORT = int(env("COMPANION_PORT", "8731"))
COMPANION_CLIPBOARD = env("COMPANION_CLIPBOARD", "1") == "1"  # el celular puede enviar texto al portapapeles del PC y pedir el actual
_ON_RECEIVE = env("COMPANION_ON_RECEIVE", "aviso").strip().lower()
COMPANION_ON_RECEIVE = _ON_RECEIVE if _ON_RECEIVE in ("aviso", "abrir", "carpeta", "nada") else "aviso"  # qué hacer cuando el celular te manda un archivo
COMPANION_MAX_MB = max(1, int(env("COMPANION_MAX_MB", "200")))  # tamaño máximo de un archivo que sube el celular
COMPANION_PAIR_MINUTES = max(1, int(env("COMPANION_PAIR_MINUTES", "3")))  # lo que vale un código de vinculación (QR)
COMPANION_TAILSCALE = env("COMPANION_TAILSCALE", "1") == "1"  # aceptar también las direcciones de Tailscale (100.64.0.0/10) para usarlo fuera de casa
COMPANION_INBOX = env("COMPANION_INBOX", "")  # dónde caen los archivos que manda el celular (vacío = Descargas/Nova-del-celular)
COMPANION_OUTBOX = env("COMPANION_OUTBOX", "")  # lo que el celular puede bajar del PC (vacío = Descargas/Nova-para-el-celular)
CLIP_HISTORY = env("CLIP_HISTORY", "1") == "1"  # recordar (solo en memoria) lo que copias, para «pega lo anterior» o «¿qué copié sobre…?»
TRACE_LOCAL = env("TRACE_LOCAL", "1") == "1"  # mostrar «⚡ orden local · …» cuando Nova resuelve algo sin el modelo, para saber por qué hizo eso
DUCK_MUSIC = env("DUCK_MUSIC", "1") == "1"  # bajar la música mientras Nova te escucha y habla
DUCK_LEVEL = float(env("DUCK_LEVEL", "0.25"))  # a qué fracción del volumen actual se baja
DUCK_HOLD = float(env("DUCK_HOLD", "8"))       # segundos que espera la música baja a que digas la orden tras oír el nombre (si no llega, vuelve)
DUCK_RELEASE = float(env("DUCK_RELEASE", "0.5"))  # segundos que tarda en volver la música cuando Nova ya terminó de hablar
STARTUP_ROUTINE = env("STARTUP_ROUTINE", "")  # id de una rutina que se ejecuta al abrir Nova (una vez al día)
WAKE_ENGINE = env("WAKE_ENGINE", "whisper")  # whisper (actual) | vosk (detector ligero del nombre; ver wake.py)
VOSK_MODEL = env("VOSK_MODEL", str(BASE / "models" / "vosk-model-small-es-0.42"))
CITY = env("CITY", "")  # tu ciudad para el clima (o dile «mi ciudad es …»)
ICS_URL = env("ICS_URL", "")                         # agenda: enlace(s) .ics de tu calendario (separados por coma) o ruta de un archivo
ICS_ALERT_MIN = env("ICS_ALERT_MIN", "10")           # minutos de aviso antes de cada evento (0 = sin aviso)
FOCUS_DND_ON = env("FOCUS_DND_ON", "")     # modo concentración: comando propio para silenciar las notificaciones (si no usas mako, dunst ni swaync)
FOCUS_DND_OFF = env("FOCUS_DND_OFF", "")   # y el que las vuelve a activar
FOCUS_MUSIC = env("FOCUS_MUSIC", "")       # música de fondo con «con música» (vacío = lofi hip hop)
SYSMON = env("SYSMON", "1") == "1"  # vigilancias del equipo (descarga, batería, programa, internet…): locales, sin modelo
WATCH = env("WATCH", "1") == "1"  # vigilancias «avísame cuando…» en segundo plano
WATCH_JUDGE_PER_DAY = int(env("WATCH_JUDGE_PER_DAY", "60"))  # tope de consultas al modelo por día para vigilar (gasto de cupo)

# Entender la pantalla: OCR local (tesseract) + modelo con visión gratuito (Groq/Gemini con tu clave, u Ollama en tu PC)
VISION_CLOUD = env("VISION_CLOUD", "1") == "1"  # 0 = la captura nunca sale de tu PC (solo OCR local u Ollama)
UPDATE_CHANNEL = env("UPDATE_CHANNEL", "tags")  # qué versiones recibir: «tags» (etiquetas vX.Y.Z, incluye alpha/beta), «stable» (solo finales) o «dev» (cada commit)
UPDATE_CHECK_HOURS = float(env("UPDATE_CHECK_HOURS", "6"))  # cada cuántas horas busca actualizaciones solo (0 = nunca solo; siempre puedes buscar a mano)
SPLASH = env("SPLASH", "1")  # pantalla de inicio con el logo; 0 = sin ella
VISION_KEEP = int(env("VISION_KEEP", "300"))  # segundos que se recuerda la última captura (solo en memoria) para preguntas de seguimiento; 0 = no recordar nada
VISION_BACKEND = env("VISION_BACKEND", "auto")  # auto | groq | gemini | ollama
VISION_MODEL = env("VISION_MODEL", "")  # modelo de Groq con visión; vacío = elige el primero disponible de tu cuenta
VISION_OLLAMA_MODEL = env("VISION_OLLAMA_MODEL", "")  # ej: qwen2.5vl:7b o moondream; vacío = sin Ollama
VISION_OLLAMA_URL = env("VISION_OLLAMA_URL", "http://localhost:11434/v1")
VISION_BLOCK = [x.strip().lower() for x in env(
    "VISION_BLOCK", "keepassxc,keepass,bitwarden,1password,proton-pass,enpass,seahorse,kwalletmanager").split(",") if x.strip()]
OCR_LANGS = env("OCR_LANGS", "")  # vacío = spa+eng si están instalados

SEARXNG_URL = env("SEARXNG_URL", "http://localhost:8888")

# Lista blanca de aplicaciones: nombre -> comandos candidatos (se usa el primero instalado)
APPS = {
    "firefox": ("firefox",),
    "chromium": ("chromium",),
    "brave": ("brave",),
    "terminal": ("foot", "kitty", "alacritty", "konsole", "wezterm"),
    "archivos": ("thunar", "nautilus", "dolphin", "nemo", "pcmanfm"),
    "editor": ("code", "codium", "vscodium", "kate", "gedit"),
    "spotify": ("spotify",),
    "discord": ("discord", "vesktop"),
    "telegram": ("telegram-desktop",),
    "calculadora": ("kcalc", "gnome-calculator", "qalculate-gtk"),
    "steam": ("steam",),
}
for pair in env("APPS_EXTRA").split(","):
    if "=" in pair:
        k, v = pair.split("=", 1)
        APPS[k.strip().lower()] = (v.strip(),)


def first_available(cmds):
    for c in cmds:
        if shutil.which(c.split()[0]):
            return c
    return None


_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
          "septiembre", "octubre", "noviembre", "diciembre"]


def fecha_es(d=None):
    from datetime import datetime
    d = d or datetime.now()
    return f"{_DIAS[d.weekday()]} {d.day} de {_MESES[d.month - 1]} de {d.year}, {d:%H:%M}"
