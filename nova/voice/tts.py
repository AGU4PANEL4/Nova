"""Texto a voz (Piper, respaldo espeak-ng). Pipeline síntesis || reproducción, con stop() inmediato para interrupciones."""
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np

from nova.core import config
from nova.voice import speakable


def clean_for_speech(text):
    text = re.sub(r"https?://\S+", "", text)
    text = speakable.speakable(text, config.CURRENCY_WORD)  # fechas, horas, unidades y dinero en palabras: suena igual de natural con cualquier voz
    text = re.sub(r"[`*_#>~|]", "", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]", "", text)
    return re.sub(r"\s+", " ", text).strip()


class SentenceBuffer:
    """Convierte el texto en streaming en frases completas para hablarlas apenas estén listas."""
    SPLIT = re.compile(r"(?<=[.!?…])\s+|\n+")

    def __init__(self):
        self.buf = ""
        self.first = True

    def feed(self, text):
        self.buf += text
        parts = self.SPLIT.split(self.buf)
        self.buf = parts.pop()
        out = [p for p in parts if p.strip()]
        if self.first and not out:
            # la primera frase se suelta en la primera coma si ya es larga: la voz arranca antes
            m = re.search(r"[,;:]\s", self.buf)
            if m and m.end() >= 30:
                out, self.buf = [self.buf[:m.end()].strip()], self.buf[m.end():]
        if out:
            self.first = False
        return out

    def flush(self):
        rest, self.buf = self.buf.strip(), ""
        return [rest] if rest else []


def _envelope(path):
    """Energía de la voz sintetizada cada 20 ms (0..1) para animar la interfaz, y duración en segundos."""
    try:
        with wave.open(path) as w:
            sr, n, ch, raw = w.getframerate(), w.getnframes(), w.getnchannels(), None
            raw = w.readframes(n)
        x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
        if ch > 1:
            x = x.reshape(-1, ch).mean(axis=1)
        step = max(1, int(sr * 0.02))
        m = len(x) // step
        if m == 0:
            return [], n / sr
        env = np.sqrt((x[:m * step].reshape(m, step) ** 2).mean(axis=1))
        return list(np.clip(env / 0.12, 0, 1)), n / sr
    except Exception:
        return [], 10.0


class Speaker:
    def __init__(self, on_level=None, on_state=None):
        self.tq, self.aq = queue.Queue(), queue.Queue()
        self._voice = None
        self._gen = 0
        self.proc = None
        self.t_first_play = None
        self.on_level, self.on_state = on_level, on_state
        self.player = next(([c] if c != "aplay" else [c, "-q"] for c in ("pw-play", "paplay", "aplay") if shutil.which(c)), None)
        if not self.player:
            print("[tts] no encontré pw-play/paplay/aplay: no habrá audio", file=sys.stderr)
        threading.Thread(target=self._synth_loop, daemon=True).start()
        threading.Thread(target=self._play_loop, daemon=True).start()

    # ---------- API ----------
    def say(self, text):
        text = clean_for_speech(text)
        if text and re.search(r"\w", text):
            self.tq.put((self._gen, text))

    def wait(self):
        self.tq.join()
        self.aq.join()

    @property
    def busy(self):
        return self.tq.unfinished_tasks > 0 or self.aq.unfinished_tasks > 0

    def stop(self):
        """Corta ya lo que suena y descarta lo pendiente (interrupción del usuario)."""
        self._gen += 1
        for q in (self.tq, self.aq):
            while True:
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    break
                if q is self.aq:
                    self._rm(item[1])
                q.task_done()
        p = self.proc
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass

    @property
    def backend(self):
        return "piper" if self._load_voice() else "espeak-ng"

    def reset_marks(self):
        self.t_first_play = None

    def warmup(self):
        """Carga la voz y sintetiza algo corto para que la primera frase real no tenga retraso."""
        try:
            self._rm(self._synth("Listo."))
        except Exception as e:
            print(f"[tts] warmup falló: {e}", file=sys.stderr)

    # ---------- internos ----------
    @staticmethod
    def _rm(path):
        try:
            os.remove(path)
        except OSError:
            pass

    def _load_voice(self):
        if self._voice is None:
            self._voice = False
            if config.TTS_BACKEND == "piper" and Path(config.PIPER_MODEL).exists():
                try:
                    from nova.voice import voices
                    self._voice = voices.piper_api()[0].load(config.PIPER_MODEL)
                except Exception as e:
                    print(f"[tts] Piper no disponible ({e}); uso espeak-ng", file=sys.stderr)
        return self._voice

    def _synth(self, text):
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        voice = self._load_voice()
        if voice:
            with wave.open(path, "wb") as wf:
                from nova.voice import voices
                voices.synthesize_to(voice, text, wf, config.PIPER_MODEL)
        else:
            subprocess.run(["espeak-ng", "-v", "es", "-s", "165", "-w", path, text], check=True, capture_output=True, timeout=30)
        return path

    def _synth_loop(self):
        while True:
            gen, text = self.tq.get()
            try:
                if gen == self._gen:
                    path = self._synth(text)
                    if gen == self._gen:
                        self.aq.put((gen, path))
                    else:
                        self._rm(path)
            except Exception as e:
                print(f"[tts] {e}", file=sys.stderr)
            finally:
                self.tq.task_done()

    def _play_loop(self):
        while True:
            gen, path = self.aq.get()
            try:
                if gen != self._gen or not self.player:
                    continue
                if self.t_first_play is None:
                    self.t_first_play = time.time()
                if self.on_state:
                    self.on_state("speaking")
                env, dur = _envelope(path)
                try:
                    proc = self.proc = subprocess.Popen([*self.player, path], stdout=subprocess.DEVNULL,
                                                        stderr=subprocess.PIPE, text=True)
                    t0 = time.time()
                    while proc.poll() is None:
                        el = time.time() - t0
                        if gen != self._gen:
                            proc.terminate()
                            break
                        if el > dur + 6:
                            proc.kill()
                            print(f"[tts] {self.player[0]} se colgó (>{dur + 6:.0f}s). Revisa tu salida de audio con "
                                  "`wpctl status`", file=sys.stderr)
                            break
                        if self.on_level and env:
                            self.on_level(float(env[min(len(env) - 1, int(el / 0.02))]))
                        time.sleep(0.02)
                    err = proc.communicate()[1]
                    if proc.returncode not in (0, -15, None) and gen == self._gen:
                        print(f"[tts] {self.player[0]} falló: {(err or '').strip()[:200]}", file=sys.stderr)
                except Exception as e:
                    print(f"[tts] error al reproducir: {e}", file=sys.stderr)
                finally:
                    if self.on_level:
                        self.on_level(0.0)
            finally:
                self._rm(path)
                self.aq.task_done()
