"""Detector de la palabra de activación («Nova») con Vosk: reconoce SOLO esas palabras, en tu equipo, con muy poca CPU.
No existe un modelo ya entrenado para «Nova», por eso se usa el reconocedor con vocabulario cerrado en vez de uno prefabricado.
Con WAKE_ENGINE=vosk, el motor solo transcribe con Whisper las frases en las que este detector oyó el nombre."""
import json
import time
import unicodedata

import numpy as np

from nova.core import config

SR = 16000


def _norm(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn").strip()


class Spotter:
    """Envuelve un reconocedor (KaldiRecognizer o uno falso en las pruebas) y anota cuándo oyó una palabra de activación."""

    def __init__(self, words, recognizer):
        self.words = {_norm(w) for w in words if _norm(w)}
        self.rec = recognizer
        self.last_wake, self.hits = 0.0, 0
        self.last_conf = 1.0  # seguridad (0-1) del último reconocimiento FINAL del nombre en esta frase; 0 si solo hubo un parcial dudoso
        self._partial_hit = False

    def _check(self, raw):
        try:
            d = json.loads(raw)
            text = d.get("text", "")
        except ValueError:
            return False
        if any(_norm(t) in self.words for t in text.split()):
            hits = [w for w in (d.get("result") or []) if isinstance(w, dict) and _norm(str(w.get("word", ""))) in self.words]
            conf = max((float(w.get("conf", 1.0)) for w in hits), default=1.0)  # sin palabras con «conf» (reconocedor falso): se da por segura
            self.last_conf = max(self.last_conf, conf)
            self.last_wake, self.hits = time.time(), self.hits + 1
            return True
        return False

    def feed(self, block):
        """Un bloque de audio float32 a 16 kHz. True una vez por frase, en cuanto se reconoce la palabra de activación:
        se mira también el reconocimiento PARCIAL, así reacciona mientras aún estás diciendo «Nova, …» y no al terminar."""
        data = (np.clip(block, -1, 1) * 32767).astype("<i2").tobytes()
        if self.rec.AcceptWaveform(data):
            final = self._check(self.rec.Result())
            hit, self._partial_hit = final and not self._partial_hit, False
            return hit
        if not self._partial_hit:
            try:
                partial = json.loads(self.rec.PartialResult()).get("partial", "")
            except ValueError:
                return False
            if any(_norm(t) in self.words for t in partial.split()):
                self._partial_hit = True
                self.last_wake, self.hits = time.time(), self.hits + 1
                return True
        return False

    def finish(self):
        """Cierra la frase en curso y la revisa (el reconocedor queda listo para la siguiente)."""
        return self._check(self.rec.FinalResult())

    def reset(self):
        self.rec.FinalResult()
        self._partial_hit = False
        self.last_conf = 0.0  # frase nueva: hasta que el reconocimiento final confirme el nombre, no hay seguridad


_model = None


def model_path():
    from pathlib import Path
    return Path(config.VOSK_MODEL)


def available():
    """(ok, motivo). Comprueba el paquete y el modelo sin cargarlos."""
    try:
        import vosk  # noqa: F401
    except ImportError:
        return False, "falta el paquete vosk (pip install vosk, o ./install.sh)"
    if not (model_path() / "am").exists() and not (model_path() / "conf").exists():
        return False, f"falta el modelo en {model_path()} (./install.sh lo descarga)"
    return True, ""


def make(words=None):
    """Spotter real, o None (con el motivo en el segundo valor) si no se puede."""
    global _model
    ok, why = available()
    if not ok:
        return None, why
    try:
        import vosk
        vosk.SetLogLevel(-1)
        if _model is None:
            _model = vosk.Model(str(model_path()))
        words = [w for w in (words or config.WAKE_WORDS)]
        rec = vosk.KaldiRecognizer(_model, SR, json.dumps(words + ["[unk]"], ensure_ascii=False))
        if hasattr(rec, "SetWords"):
            rec.SetWords(True)  # para saber con qué seguridad oyó el nombre
        return Spotter(words, rec), ""
    except Exception as e:
        return None, f"no pude cargar el detector: {type(e).__name__}: {e}"


def selftest():
    """Sintetiza el nombre con la voz de Piper y comprueba que el detector lo reconoce. → (True|False|None, mensaje).
    None = no se pudo probar (sin Piper o sin detector). Es una prueba de que el modelo y el vocabulario funcionan, no de TU voz:
    para eso está «Probar detector» en Ajustes."""
    import io
    import wave
    from pathlib import Path
    sp, why = make()
    if sp is None:
        return None, why
    try:
        from nova.voice import voices
        PiperVoice = voices.piper_api()[0]
        if not Path(config.PIPER_MODEL).exists():
            return None, "no hay voz de Piper para la prueba"
        voice = PiperVoice.load(config.PIPER_MODEL)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            (voice.synthesize_wav if hasattr(voice, "synthesize_wav") else voice.synthesize)(config.WAKE_WORDS[0], wf)
        buf.seek(0)
        with wave.open(buf) as wf:
            sr, raw = wf.getframerate(), wf.readframes(wf.getnframes())
        x = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768
        if sr != SR:  # remuestreo lineal: basta para una prueba
            x = np.interp(np.linspace(0, len(x) - 1, int(len(x) * SR / sr)), np.arange(len(x)), x).astype("float32")
        x = np.concatenate([np.zeros(SR // 2, "float32"), x, np.zeros(SR, "float32")])
        for i in range(0, len(x) - 511, 512):
            sp.feed(x[i:i + 512])
        sp.finish()
        return sp.hits > 0, ""
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def listen_test(seconds=6.0, device=None, on_level=None, words=None):
    """Prueba en vivo con TU voz: escucha unos segundos y dice si oyó el nombre. → (oído, motivo)."""
    import queue

    import sounddevice as sd
    sp, why = make(words)
    if sp is None:
        return False, why
    q = queue.Queue()
    with sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=512, device=device,
                        callback=lambda indata, *_: q.put(indata[:, 0].copy())):
        end = time.time() + seconds
        while time.time() < end:
            try:
                blk = q.get(timeout=0.2)
            except queue.Empty:
                continue
            if on_level:
                on_level(float(np.sqrt(np.mean(blk ** 2))))
            if sp.feed(blk):
                return True, ""
    return sp.finish(), ""
