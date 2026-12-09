#!/usr/bin/env python3
"""Pruebas de voz por capas, para ajustar paso a paso.

  python scripts/probar_voz.py devices   → lista micrófonos/altavoces
  python scripts/probar_voz.py scan      → prueba CADA micrófono y dice cuál recibe señal (habla mientras corre)
  python scripts/probar_voz.py mic       → medidor de nivel en vivo (ajusta VAD_MIN)
  python scripts/probar_voz.py stt       → graba una frase y muestra transcripción y tiempos
  python scripts/probar_voz.py tts       → habla 3 frases y mide cuánto tarda en sonar
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # la raíz del proyecto, para poder importar `nova`

from nova.core import config


def devices():
    import sounddevice as sd
    print(sd.query_devices())
    print("\nPor defecto (entrada, salida):", sd.default.device)


def scan():
    import numpy as np
    import sounddevice as sd
    print("Habla en voz normal (o da golpecitos suaves en la mesa) durante todo el escaneo…\n")
    best, last = None, None
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] < 1:
            continue
        for rate in (16000, int(d["default_samplerate"])):
            try:
                with sd.InputStream(device=i, samplerate=rate, channels=1, dtype="float32", blocksize=512) as s:
                    peak = 0.0
                    for _ in range(int(rate / 512)):
                        x = s.read(512)[0][:, 0]
                        peak = max(peak, float(np.sqrt(np.mean(x ** 2))))
                print(f"[{i}] {d['name'][:45]:45} {rate:>5} Hz  nivel máx {peak:.4f}")
                if rate == 16000 and (best is None or peak > best[1]):
                    best = (i, peak, d["name"])
                break
            except Exception as e:
                last = e
        else:
            print(f"[{i}] {d['name'][:45]:45} no abre ({str(last)[:45]})")
    if best and best[1] > 0:
        print(f"\n→ Mejor opción: [{best[0]}] {best[2]}\n  Pon en .env:  AUDIO_INPUT_DEVICE={best[0]}")
    else:
        print("\nNingún dispositivo entregó señal. Revisa que el micrófono no esté silenciado ni a volumen 0 (wpctl status).")


def mic():
    from nova.voice.stt import BLOCK, SR, _rms, open_stream
    scale = 0.15
    with open_stream() as s:
        print("Calibrando 1 s en silencio…")
        vals = [_rms(s.read(BLOCK)[0][:, 0]) for _ in range(int(SR / BLOCK))]
        ambient = sum(vals) / len(vals)
        thr = max(ambient * 3, config.VAD_MIN)
        print(f"Ruido ambiente: {ambient:.4f} | umbral usado: {thr:.4f} (VAD_MIN={config.VAD_MIN})")
        print("Habla y calla alternando. La barra debe pasar la marca | solo cuando hablas. Ctrl+C para salir.\n")
        mark = min(59, int(thr / scale * 60))
        try:
            while True:
                lvl = _rms(s.read(BLOCK)[0][:, 0])
                n = min(60, int(lvl / scale * 60))
                bar = ["█" if i < n else " " for i in range(60)]
                if bar[mark] == " ":
                    bar[mark] = "|"
                print(f"\r{lvl:.4f} {''.join(bar)} {'🗣 voz' if lvl > thr else '      '}", end="", flush=True)
        except KeyboardInterrupt:
            print()


def stt():
    from nova.voice.stt import Listener
    ls = Listener()
    ls.start()
    ls.calibrate()
    print(f"Umbral: {ls.threshold:.4f}. Habla una frase (se corta sola tras ~0.8 s de silencio)…")
    audio = ls.record(max_wait=15)
    if audio is None:
        print("No detecté voz. Baja VAD_MIN en .env o revisa `devices`.")
        return
    dur = len(audio) / 16000
    t = time.time()
    txt = ls.transcribe(audio, accurate=False)
    print(f"Local ({config.WHISPER_MODEL}): {txt!r}  → {time.time() - t:.2f}s para {dur:.1f}s de audio")
    if ls.groq:
        t = time.time()
        txt = ls.transcribe(audio, accurate=True)
        print(f"Groq ({config.GROQ_STT_MODEL}): {txt!r}  → {time.time() - t:.2f}s")
    else:
        print("(Para probar Groq: STT_BACKEND=groq en .env)")


def tts():
    from nova.voice.tts import Speaker
    sp = Speaker()
    t = time.time()
    backend = sp.backend
    sp.warmup()
    print(f"Backend de voz: {backend} (carga + calentamiento: {time.time() - t:.2f}s)")
    for phrase in ["Hola, soy tu asistente.", "El temporizador de diez minutos ya está listo.",
                   "Hoy hay veinte grados y el cielo está despejado, así que sal a caminar un rato."]:
        sp.reset_marks()
        t = time.time()
        sp.say(phrase)
        sp.wait()
        print(f"  «{phrase[:40]}…» → empezó a sonar en {sp.t_first_play - t:.2f}s")


if __name__ == "__main__":
    fn = {"devices": devices, "scan": scan, "mic": mic, "stt": stt, "tts": tts}.get(sys.argv[1] if len(sys.argv) > 1 else "")
    if not fn:
        sys.exit(__doc__)
    fn()
