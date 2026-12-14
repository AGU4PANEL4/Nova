"""Micrófono continuo + detección de voz (energía) con interrupción (barge-in) + transcripción (local o Groq)."""
import collections
import io
import queue
import time
import wave

import numpy as np

from nova.core import config
from nova.voice import wakeword

SR = 16000
BLOCK = 512
SILENCE_BLOCKS = int(config.SILENCE_SECS * SR / BLOCK)  # silencio que cierra la frase
BARGE_BLOCKS = 6  # ~0.19 s de voz sostenida para interrumpir
JUNK = ("amara.org", "subtítulos", "suscríbete", "gracias por ver")
PROMPT = (f"Conversación con {config.NAME}, un asistente del computador. Vocabulario: temporizador, recordatorio, "
          "té, café, volumen, brillo, ventanas, captura de pantalla, espacio de trabajo."
          + (f" Nombres frecuentes: {config.STT_HINTS}." if config.STT_HINTS else ""))


def _input_device():
    d = config.AUDIO_INPUT_DEVICE
    return int(d) if d.isdigit() else (d or None)


def open_stream():
    """Stream bloqueante (para scripts/probar_voz.py)."""
    import sounddevice as sd
    return sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=BLOCK, device=_input_device())


def _rms(x):
    return float(np.sqrt(np.mean(x ** 2)))


class Listener:
    def __init__(self):
        from faster_whisper import WhisperModel
        print(f"Cargando Whisper local '{config.WHISPER_MODEL}'…")
        self.model = WhisperModel(config.WHISPER_MODEL, device=config.WHISPER_DEVICE,
                                  compute_type=config.WHISPER_COMPUTE)
        self.groq = None
        if config.STT_BACKEND == "groq" and config.GROQ_API_KEY:
            from openai import OpenAI
            self.groq = OpenAI(api_key=config.GROQ_API_KEY, base_url="https://api.groq.com/openai/v1",
                               timeout=15, max_retries=0)
        self.q = queue.Queue()
        self.stream = None
        self.muted = False
        self.last_barge = False
        self.last_start = 0.0
        self.ambient = 0.005
        self.threshold = config.VAD_MIN
        self.spotter = None   # detector del nombre (wake.Spotter); None = se busca el nombre con Whisper
        self.last_wake = 0.0  # cuándo oyó el detector la palabra de activación por última vez
        self.last_wake_conf = 1.0  # con qué seguridad (0-1) la oyó en la última frase: si dudó, Whisper tiene que confirmarla escrita
        self.on_wake = None   # se llama en cuanto el detector oye el nombre (el motor baja la música)

    # ---------- audio continuo ----------
    def start(self):
        import sounddevice as sd
        self.stream = sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=BLOCK,
                                     device=_input_device(), callback=lambda indata, *_: self.q.put(indata[:, 0].copy()))
        self.stream.start()

    def stop(self):
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()

    def flush(self):
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                return

    def _next(self, timeout=0.1):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def calibrate(self, secs=1.0):
        self.flush()
        vals, end = [], time.time() + secs
        while time.time() < end:
            blk = self._next()
            if blk is not None:
                vals.append(_rms(blk))
        if vals and max(vals) == 0.0:
            print("⚠️  El micrófono entrega silencio absoluto (nivel 0.0000). Ejecuta `python scripts/probar_voz.py scan` "
                  "para encontrar el dispositivo correcto y ponlo en AUDIO_INPUT_DEVICE (.env).")
        self.ambient = float(np.mean(vals)) if vals else 0.005
        self.threshold = max(self.ambient * 3.0, config.VAD_MIN)

    # ---------- grabación de una frase ----------
    def record(self, max_wait=None, stop_event=None, busy_fn=None, on_start=None, level_cb=None,
               tick_cb=None, max_len=20.0):
        """Espera una frase y devuelve su audio (float32, 16 kHz).
        busy_fn(): True mientras el asistente habla/piensa → se exige voz más fuerte (barge-in).
        on_start(barge): se llama en cuanto se detecta voz. None si no hubo voz, venció max_wait o se activó stop_event."""
        pre = collections.deque(maxlen=12)
        recent = collections.deque(maxlen=56)  # niveles recientes mientras el asistente habla (≈ eco)
        frames, speaking, loud, silent, barge, prev_busy = [], False, 0, 0, False, False
        t0, t_start = time.time(), 0.0
        self.flush()
        if self.spotter:
            self.spotter.reset()
        while True:
            if stop_event is not None and stop_event.is_set():
                return None
            if not speaking and max_wait is not None and time.time() - t0 > max_wait:
                return None
            blk = self._next(0.1)
            if tick_cb:
                tick_cb()
            if blk is None:
                continue
            level = _rms(blk)
            if level_cb:
                level_cb(level)
            if self.muted:
                pre.clear(), recent.clear()
                frames, speaking, loud = [], False, 0
                continue
            busy = bool(busy_fn and busy_fn())
            if self.spotter and not busy:  # mientras el asistente habla no se escucha: podría oír su propio «di Nova»
                if self.spotter.feed(blk) and self.on_wake:
                    self.on_wake()
            if busy != prev_busy:
                loud, prev_busy = 0, busy
            if not speaking:
                pre.append(blk)
                if busy:
                    if not config.BARGE_IN:
                        continue
                    hist = list(recent)
                    recent.append(level)
                    if len(hist) < 20:  # ~0.6 s para medir cuánto eco hay
                        continue
                    echo = max(hist[:-6])  # sin contar los últimos bloques (el inicio de tu voz)
                    thr = max(config.BARGE_MIN, echo * config.BARGE_FACTOR)
                    loud = loud + 1 if level > thr else max(0, loud - 1)
                    if loud >= BARGE_BLOCKS:
                        speaking, barge, silent, t_start = True, True, 0, time.time()
                        frames = list(pre)[-9:]  # solo el arranque de tu voz, no el eco anterior
                        if on_start:
                            on_start(True)
                else:
                    recent.clear()
                    if level > self.threshold:
                        loud += 1
                        if loud >= 2:
                            speaking, barge, silent, t_start = True, False, 0, time.time()
                            frames = list(pre)
                            if on_start:
                                on_start(False)
                    else:
                        loud = 0
                        self.ambient = 0.98 * self.ambient + 0.02 * level
                        self.threshold = max(self.ambient * 3.0, config.VAD_MIN)
            else:
                frames.append(blk)
                silent = silent + 1 if level < self.threshold else 0
                if silent >= SILENCE_BLOCKS or time.time() - t_start > max_len:
                    break
        self.last_barge, self.last_start = barge, t_start
        if self.spotter:
            self.spotter.finish()
            self.last_wake = self.spotter.last_wake
            self.last_wake_conf = getattr(self.spotter, "last_conf", 1.0)
        audio = np.concatenate(frames)
        return audio if len(audio) > SR * 0.4 else None

    # ---------- transcripción ----------
    def _local(self, audio):
        segments, _ = self.model.transcribe(
            audio, language="es", beam_size=1, vad_filter=True,
            condition_on_previous_text=False, initial_prompt=PROMPT)
        keep = []
        for s in segments:  # los mismos criterios que usa Whisper para saber que un trozo es «silencio transcrito»
            silent = getattr(s, "no_speech_prob", 0.0) > config.STT_NO_SPEECH_MAX and getattr(s, "avg_logprob", 0.0) < -1.0
            if silent or getattr(s, "compression_ratio", 1.0) > 2.4:
                continue
            keep.append(s.text.strip())
        return " ".join(keep).strip()

    def _groq(self, audio):
        pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(pcm.tobytes())
        r = self.groq.audio.transcriptions.create(
            file=("audio.wav", buf.getvalue()), model=config.GROQ_STT_MODEL,
            language="es", response_format="text", prompt=PROMPT, temperature=0)
        return (r if isinstance(r, str) else r.text).strip()

    def transcribe(self, audio, accurate=True):
        """accurate=True usa Groq si está configurado (con respaldo local); False usa siempre el modelo local."""
        text = None
        if accurate and self.groq:
            try:
                text = self._groq(audio)
            except Exception as e:
                print(f"[stt] Groq falló ({type(e).__name__}); uso Whisper local")
        if text is None:
            text = self._local(audio)
        if len(text) < 80 and any(j in text.lower() for j in JUNK):
            return ""
        if wakeword.is_prompt_echo(text, PROMPT):  # con ruido, Whisper «oye» la instrucción que le damos (que lleva el nombre): no la dijiste tú
            return ""
        return text
