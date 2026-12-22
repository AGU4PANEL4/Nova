"""Calibrar el nombre con TU voz: Nova te oye decirlo varias veces, mira cómo lo escribe Whisper en tu caso («Noa», «Nuova», «Nobá»…) y guarda esas
variantes como suyas. Así no depende de que acierten las reglas genéricas de wakeword.py.

Las variantes se guardan en ~/.local/share/asistente/wake_aliases.json y cuentan como el nombre exacto (al empezar o terminar la frase).
Para no aprender basura (Whisper a veces escribe «gracias» o «subtítulos» con ruido) solo se aceptan palabras que SE PAREZCAN al nombre o que salgan
en la mayoría de las tomas, y nunca una palabra corriente.
"""
import json
import os
import re
import time
from pathlib import Path

from nova.voice import wakeword

PATH = Path.home() / ".local/share/asistente/wake_aliases.json"
TAKES = 5
MAX_ALIASES = 6
# palabras que Whisper escribe con ruido o que son demasiado corrientes para ser «el nombre»
COMMON = wakeword.NOT_THE_NAME | wakeword.FILLERS | {"gracias", "si", "no", "adios", "hola", "vale", "bueno", "ok", "okay", "subtitulos", "amara", "musica", "yo", "tu",
                                                   "el", "la", "los", "las", "que", "como", "por", "para", "con", "una", "uno", "dime", "ya", "eso", "esto", "nada"}
_cache = (None, [])


def load():
    """Variantes aprendidas (normalizadas). Se relee solo si el archivo cambió."""
    global _cache
    try:
        m = PATH.stat().st_mtime
    except OSError:
        return []
    if _cache[0] == m:
        return list(_cache[1])
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        aliases = [wakeword.norm(a) for a in data.get("aliases", []) if isinstance(a, str) and a.strip()]
    except (OSError, ValueError, AttributeError):
        aliases = []
    _cache = (m, aliases)
    return list(aliases)


def save(aliases, taken=0):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps({"aliases": list(aliases)[:MAX_ALIASES], "takes": taken, "at": int(time.time())}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, PATH)


def clear():
    try:
        PATH.unlink()
    except OSError:
        pass


def _word(text):
    """La palabra que Whisper escribió: la primera, sin signos ni acentos («¡Nova!» → «nova»). '' si no fue una sola palabra corta."""
    toks = re.findall(r"[a-zñü]+", wakeword.norm(text))
    return toks[0] if len(toks) == 1 and 2 <= len(toks[0]) <= 12 else ""


def learn(transcripts, words, existing=()):
    """De lo que Whisper escribió en cada toma saca las variantes del nombre que merece la pena aprender. → (nuevas, ignoradas)."""
    names = [wakeword.norm(w) for w in words]
    counts = {}
    for t in transcripts:
        w = _word(t)
        if w:
            counts[w] = counts.get(w, 0) + 1
    new, skipped = [], []
    need = max(2, (len(transcripts) + 1) // 2)
    for w, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        if w in names or w in existing:
            continue
        similar = any(wakeword.similar(w, name, 0.6) for name in names)
        if w in COMMON or not (similar or n >= need):
            skipped.append(w)
        else:
            new.append(w)
    return new, skipped


def summarize(transcripts, words):
    """Aprende, guarda y devuelve un texto para mostrar. Con una calibración nueva se reemplazan las variantes anteriores."""
    new, skipped = learn(transcripts, words)
    heard = [t.strip() for t in transcripts if t.strip()]
    if new:
        save(new, len(transcripts))
        return (f"✔ Oí: {', '.join('«' + h + '»' for h in heard)}. Aprendí {', '.join('«' + n + '»' for n in new)}: "
                f"ya las acepto como tu nombre al empezar o terminar la frase.")
    clear()
    if any(wakeword.norm(w) in {_word(t) for t in transcripts} for w in words):
        return f"✔ Oí: {', '.join('«' + h + '»' for h in heard)}. Whisper ya escribe tu nombre bien: no hace falta aprender nada."
    return (f"ℹ Oí: {', '.join('«' + h + '»' for h in heard) or 'nada claro'}, pero no se parece al nombre"
            + (f" (descarté {', '.join('«' + s + '»' for s in skipped)})" if skipped else "") + ". Prueba más cerca del micrófono o con otro nombre en la lista.")


def run():
    """./run.sh --wake-calibrate: lo mismo, sin ventana (usa el micrófono directamente)."""
    from nova.core import config
    from nova.voice.stt import Listener
    listener = Listener()
    print(f"Voy a oírte decir «{config.WAKE_WORDS[0]}» {TAKES} veces, una por una (sola, sin más palabras).")
    texts = []
    for i in range(TAKES):
        print(f"  {i + 1}/{TAKES}: di «{config.WAKE_WORDS[0]}»…", flush=True)
        audio = listener.record(max_wait=15)
        text = listener.transcribe(audio, accurate=True) if audio is not None else ""
        print(f"     oí: «{text}»")
        texts.append(text)
    print(summarize(texts, config.WAKE_WORDS))
    return 0
