"""Voces de Piper: las instaladas en voices/, un catálogo corto para descargar (gratis, de rhasspy/piper-voices) y una prueba de voz."""
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
import wave
from pathlib import Path

from nova.core import config
from nova.ui import uiprefs

DIR = config.BASE / "voices"
BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
# (id, ruta dentro del repositorio, descripción). Si alguna ya no existe, la descarga falla con un aviso: copia a voices/ el .onnx y su .onnx.json.
CATALOG = (
    ("es_ES-davefx-medium", "es/es_ES/davefx/medium", "España · Dave (calidad media)"),
    ("es_ES-sharvard-medium", "es/es_ES/sharvard/medium", "España · Sharvard (calidad media, hombre y mujer)"),
    ("es_MX-claude-high", "es/es_MX/claude/high", "México · Claude (alta calidad)"),
    ("es_MX-ald-medium", "es/es_MX/ald/medium", "México · Ald (calidad media)"),
    ("es_AR-daniela-high", "es/es_AR/daniela/high", "Argentina · Daniela (alta calidad)"),
    ("es_ES-carlfm-x_low", "es/es_ES/carlfm/x_low", "España · Carl (muy ligera: la calidad más baja)"),
)

# ───────── ajuste de cada voz
# Cada voz suena distinto con los mismos parámetros: la que viene de fábrica (Dave) está bien con los de serie, y otras suenan «forzadas» (entrecortadas,
# con el ritmo nervioso). `noise_scale` (variación del tono/timbre) y `noise_w_scale` (variación de la duración de cada sonido) más bajos las vuelven más
# estables; más altos, más expresivas. La velocidad es `length_scale` (más alto = más lento). Los factores se aplican sobre lo que trae CADA voz (su .onnx.json),
# no sobre un número fijo, porque cada voz viene con los suyos. Se guarda POR VOZ, y «Probar» usa lo que hayas elegido.
STYLES = {"estable": (0.75, 0.75), "natural": (1.0, 1.0), "expresiva": (1.2, 1.15)}   # factores de (noise_scale, noise_w_scale)
SPEEDS = {"lenta": 1.15, "normal": 1.0, "rapida": 0.88}                                 # factor de length_scale
FALLBACK = {"noise_scale": 0.667, "noise_w": 0.8, "length_scale": 1.0}                 # si el .json de la voz no los dice (los de serie de Piper)
STYLE_LABEL = {"estable": "Estable", "natural": "Natural", "expresiva": "Expresiva"}
SPEED_LABEL = {"lenta": "Lenta", "normal": "Normal", "rapida": "Rápida"}
DEFAULT_STYLE = {"es_ES-davefx-medium": "natural"}  # la de fábrica ya suena bien así; las demás empiezan «estable» y se cambia con un toque


def piper_api():
    """(PiperVoice, SynthesisConfig o None). El paquete se renombró `piper` → `piper_tts`; se acepta cualquiera de los dos."""
    try:
        from piper_tts import PiperVoice
        try:
            from piper_tts import SynthesisConfig
        except ImportError:
            SynthesisConfig = None
        return PiperVoice, SynthesisConfig
    except ImportError:
        from piper import PiperVoice
        try:
            from piper import SynthesisConfig
        except ImportError:
            SynthesisConfig = None
        return PiperVoice, SynthesisConfig


def _stem(model_path):
    return Path(str(model_path)).stem


def model_info(model_path):
    """Datos de la propia voz (su .onnx.json): frecuencia, hablantes y parámetros de serie."""
    try:
        d = json.loads(Path(str(model_path) + ".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    inf = d.get("inference") or {}
    return {"rate": (d.get("audio") or {}).get("sample_rate"), "speakers": int(d.get("num_speakers") or 1), "noise_scale": inf.get("noise_scale"),
            "length_scale": inf.get("length_scale"), "noise_w": inf.get("noise_w"), "quality": (d.get("audio") or {}).get("quality")}


def tuning(model_path):
    """{style, speed, speaker} de esa voz: lo elegido o los valores de serie."""
    stem = _stem(model_path)
    saved = (uiprefs.get("voice_tuning") or {}).get(stem) or {}
    style, speed = saved.get("style"), saved.get("speed")
    speaker = saved.get("speaker")
    return {"style": style if style in STYLES else DEFAULT_STYLE.get(stem, "estable"),
            "speed": speed if speed in SPEEDS else "normal",
            "speaker": speaker if isinstance(speaker, int) and speaker >= 0 else 0}


def set_tuning(model_path, **values):
    allowed = {"style": STYLES, "speed": SPEEDS}
    cur = dict(uiprefs.get("voice_tuning") or {})
    mine = dict(cur.get(_stem(model_path)) or {})
    for k, v in values.items():
        if k in allowed and v in allowed[k]:
            mine[k] = v
        elif k == "speaker" and isinstance(v, int) and v >= 0:
            mine[k] = v
    cur[_stem(model_path)] = mine
    uiprefs.set(voice_tuning=cur)


def synth_config(model_path):
    """La SynthesisConfig de esa voz según su ajuste (None si Piper no la admite: versión antigua)."""
    _, Cfg = piper_api()
    if Cfg is None:
        return None
    t, info = tuning(model_path), model_info(model_path)

    def scaled(key, factor):
        return None if factor == 1.0 else round(float(info.get(key) or FALLBACK[key]) * factor, 3)  # None = deja el valor de la propia voz
    fn, fw = STYLES[t["style"]]
    speakers = info.get("speakers", 1)
    return Cfg(speaker_id=min(t["speaker"], speakers - 1) if speakers > 1 else None, length_scale=scaled("length_scale", SPEEDS[t["speed"]]),
               noise_scale=scaled("noise_scale", fn), noise_w_scale=scaled("noise_w", fw))


def speaker_label(voice_id, n):
    """Nombres de los hablantes de una voz con varios (Sharvard: 0 = hombre, 1 = mujer)."""
    if voice_id == "es_ES-sharvard-medium":
        return ["Hombre", "Mujer"][:n]
    return [f"Voz {i + 1}" for i in range(n)]


class VoiceError(RuntimeError):
    pass


def installed():
    """[(id, ruta)] de las voces con modelo y configuración presentes."""
    out = []
    for p in sorted(DIR.glob("*.onnx")):
        if p.with_name(p.name + ".json").exists():
            out.append((p.stem, p))
    cur = Path(config.PIPER_MODEL)
    if cur.exists() and cur.with_name(cur.name + ".json").exists() and all(cur != p for _, p in out):
        out.append((cur.stem, cur))
    return out


def label(voice_id):
    return next((d for i, _, d in CATALOG if i == voice_id), voice_id)


def available_to_download():
    have = {i for i, _ in installed()}
    return [(i, path, d) for i, path, d in CATALOG if i not in have]


def download(voice_id, progress=lambda s: None):
    """Baja el modelo y su configuración a voices/. → ruta del .onnx. Lanza VoiceError si falla."""
    entry = next((c for c in CATALOG if c[0] == voice_id), None)
    if not entry:
        raise VoiceError(f"no conozco la voz «{voice_id}»")
    DIR.mkdir(parents=True, exist_ok=True)
    for ext in (".onnx.json", ".onnx"):  # primero el pequeño: si falla, falla pronto
        dest = DIR / (voice_id + ext)
        if dest.exists():
            continue
        url = f"{BASE_URL}/{entry[1]}/{voice_id}{ext}"
        tmp = dest.with_name(dest.name + ".part")
        try:
            progress(f"Descargando {voice_id}{ext}…")
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "asistente-nova"}), timeout=30) as r, \
                    open(tmp, "wb") as f:
                shutil.copyfileobj(r, f)
            os.replace(tmp, dest)
        except Exception as e:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise VoiceError(f"no pude descargar {voice_id}: {type(e).__name__}") from e
    return DIR / (voice_id + ".onnx")


PREVIEW_TEXT = "Hola, soy tu asistente. Hoy tienes tres cosas pendientes, y hace buen tiempo. ¿Quieres que te las cuente con calma?"


def synthesize_to(voice, text, wf, model_path):
    """Sintetiza `text` en el WAV abierto `wf` con el ajuste de esa voz (y sin él en versiones antiguas de Piper)."""
    if hasattr(voice, "synthesize_wav"):
        voice.synthesize_wav(text, wf, syn_config=synth_config(model_path))
    else:
        voice.synthesize(text, wf)


def preview(model_path, text=PREVIEW_TEXT):
    """Sintetiza y reproduce una frase con ese modelo y su ajuste (sin tocar la voz que usa el asistente)."""
    PiperVoice, _ = piper_api()
    voice = PiperVoice.load(str(model_path))
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        with wave.open(path, "wb") as wf:
            synthesize_to(voice, text, wf, model_path)
        player = next(([c] if c != "aplay" else [c, "-q"] for c in ("pw-play", "paplay", "aplay") if shutil.which(c)), None)
        if not player:
            raise VoiceError("no encontré pw-play, paplay ni aplay")
        subprocess.run(player + [path], check=True, capture_output=True, timeout=60)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def use(model_path, engine=None):
    """Deja esa voz como la del asistente: se guarda en .env y se aplica ya, sin reiniciar."""
    from nova.core import envfile
    envfile.set_values({"PIPER_MODEL": str(model_path)})
    config.PIPER_MODEL = str(model_path)
    sp = getattr(engine, "speaker", None)
    if sp is not None:
        sp._voice = None  # se vuelve a cargar con el modelo nuevo en la próxima frase
