#!/usr/bin/env python3
"""Palabra de activación: que funcione cuando Whisper escribe el nombre distinto y que no se active sola:  python -m tests.test_wakeword"""
import json
import time
import unittest
from types import SimpleNamespace

import numpy as np

from nova.core import config
from nova.core import engine as eng
from nova.voice import stt, wake, wakeword

W = ["nova", "noba"]


class Posicion(unittest.TestCase):
    def test_al_empezar_con_o_sin_muletillas(self):
        for t, resto in (("Nova, qué hora es", "qué hora es"), ("oye Nova enciende la luz", "enciende la luz"),
                         ("hola buenos días nova abre youtube", "abre youtube"), ("Nobá, pon música", "pon música"), ("Nova", "")):
            ok, rest, how = wakeword.find(t, W)
            self.assertTrue(ok, t)
            self.assertEqual((rest, how), (resto, "inicio"), t)

    def test_al_terminar(self):
        ok, rest, how = wakeword.find("enciende la luz, Nova.", W)
        self.assertEqual((ok, rest, how), (True, "enciende la luz", "final"))

    def test_a_mitad_de_frase_no_se_activa(self):
        for t in ("dile a Nova que venga ahora", "la nova es una marca de coches", "ayer hablamos de nova con mi hermano y se rió"):
            self.assertFalse(wakeword.find(t, W)[0], t)
        self.assertEqual(wakeword.find("dile a Nova que venga", W, "anywhere")[:2], (True, "que venga"))  # como antes, si se pide

    def test_whisper_lo_escribe_distinto(self):
        for t in ("Noa, qué hora es", "Nuova, hora", "Noah qué hora es", "Nueva, pon música"):
            ok, rest, how = wakeword.find(t, W)
            self.assertTrue(ok, t)
            self.assertEqual(how, "inicio~", t)
            self.assertTrue(rest, t)
        self.assertFalse(wakeword.find("Noa, qué hora es", W, fuzzy=False)[0])      # se puede apagar

    def test_palabras_corrientes_parecidas_no_activan(self):
        for t in ("mi novia dice que sí", "Nueva York es enorme", "nueva versión disponible", "pon la nueva canción", "novio, ven", "No, ahora no", "nada de eso",
                  "Noa"):                                                          # solo, sin orden detrás, tampoco: podría ser ruido
            self.assertFalse(wakeword.find(t, W)[0], t)

    def test_un_nombre_propio_tambien_funciona(self):
        self.assertEqual(wakeword.find("Oye Lucía, apaga la luz", ["lucia"])[:2], (True, "apaga la luz"))
        self.assertFalse(wakeword.find("le dije a Lucía que sí", ["lucia"])[0])


class EcoDeLaInstruccion(unittest.TestCase):
    def test_whisper_lee_su_propia_instruccion(self):
        for t in ("Conversación con Nova, un asistente del computador.", "un asistente del computador. Vocabulario: temporizador, recordatorio",
                  "Vocabulario: temporizador, recordatorio, té, café"):
            self.assertTrue(wakeword.is_prompt_echo(t, stt.PROMPT), t)
        for t in ("Nova", "Nova, pon un temporizador de cinco minutos", "ponme un café", "qué hora es"):
            self.assertFalse(wakeword.is_prompt_echo(t, stt.PROMPT), t)

    def test_el_listener_descarta_silencio_transcrito(self):
        seg = lambda text, nsp, lp, cr=1.0: SimpleNamespace(text=text, no_speech_prob=nsp, avg_logprob=lp, compression_ratio=cr)

        class Model:
            def transcribe(self, *a, **k):
                return [seg("Nova", 0.9, -1.4), seg("¿qué hora es?", 0.05, -0.2), seg("ja ja ja ja", 0.1, -0.3, 3.1)], None

        l = stt.Listener.__new__(stt.Listener)
        l.model = Model()
        self.assertEqual(l._local(np.zeros(16000, "float32")), "¿qué hora es?")
        l.groq = None
        l._local = lambda audio: "Conversación con Nova, un asistente del computador."
        self.assertEqual(l.transcribe(np.zeros(16000, "float32")), "")


class FakeRec:
    def __init__(self, final, conf=None):
        self.final, self.conf = final, conf

    def AcceptWaveform(self, data):
        return False

    def PartialResult(self):
        return json.dumps({"partial": self.final})

    def Result(self):
        return self.FinalResult()

    def FinalResult(self):
        words = [{"word": w, "conf": self.conf} for w in self.final.split()] if self.conf is not None else []
        d = {"text": self.final}
        if words:
            d["result"] = words
        return json.dumps(d)


class Confianza(unittest.TestCase):
    def test_el_detector_anota_su_seguridad(self):
        for conf, esperado in ((0.95, 0.95), (0.4, 0.4), (None, 1.0)):
            sp = wake.Spotter(["nova"], FakeRec("nova", conf))
            sp.reset()
            self.assertEqual(sp.last_conf, 0.0)                      # frase nueva: sin confirmar
            self.assertTrue(sp.finish())
            self.assertEqual(sp.last_conf, esperado)
        sp = wake.Spotter(["nova"], FakeRec("hola amigo", 0.9))
        sp.reset()
        sp.finish()
        self.assertEqual(sp.last_conf, 0.0)                            # no era el nombre


class Motor(unittest.TestCase):
    def setUp(self):
        class UI:
            def __getattr__(self, n): return lambda *a: None

        class Asst:
            history, providers = [], []
            def note_exchange(self, *a): pass

        class L:
            groq, last_barge, last_start, last_wake, last_wake_conf, spotter = None, False, 100.0, 0.0, 1.0, object()
            text = "Mova, qué hora es"
            def transcribe(self, audio, accurate=True): return self.text

        self.e = eng.Engine(Asst(), None, UI(), speak=False)
        self.e.listener, self.e.conv_until, self.started = L(), 0, []
        self.e.start_turn = lambda cmd: self.started.append(cmd)
        self.audio = np.zeros(16000, "float32")

    def test_el_detector_dudoso_sin_el_nombre_escrito_se_ignora(self):
        self.e.listener.last_wake, self.e.listener.last_wake_conf = 99.5, 0.3
        self.e._handle_audio(self.audio)
        self.assertEqual(self.started, [])
        self.e.listener.last_wake_conf = 0.9                              # seguro: sí es una orden aunque Whisper lo escribiera raro
        self.e._handle_audio(self.audio)
        self.assertEqual(self.started, ["Mova, qué hora es"])

    def test_dudoso_pero_whisper_si_oyo_el_nombre(self):
        self.e.listener.last_wake, self.e.listener.last_wake_conf = 99.5, 0.3
        self.e.listener.text = "Nova, qué hora es"
        self.e._handle_audio(self.audio)
        self.assertEqual(self.started, ["qué hora es"])

    def test_noa_ahora_se_entiende_sin_detector(self):
        self.e.listener.spotter = None
        self.e.listener.text = "Noa, qué hora es"
        self.e._handle_audio(self.audio)
        self.assertEqual(self.started, ["qué hora es"])

    def test_frase_ajena_con_el_nombre_a_mitad_se_ignora(self):
        self.e.listener.spotter = None
        self.e.listener.text = "ayer le dije a Nova que apagara todo"
        self.e._handle_audio(self.audio)
        self.assertEqual(self.started, [])
        self.e.conv_until = 1e12                                           # en conversación sí: no hace falta el nombre
        self.e._handle_audio(self.audio)
        self.assertEqual(self.started, ["ayer le dije a Nova que apagara todo"])

    def test_un_nova_suelto_en_un_clip_largo_es_ruido(self):
        self.e.listener.spotter = None
        self.e.listener.text = "Nova."
        self.e._handle_audio(np.zeros(16000 * 8, "float32"))              # 8 s de audio «transcritos» como el nombre
        self.assertEqual(self.started, [])
        said = []
        self.e._say_dime = lambda: said.append(1)
        self.e._handle_audio(np.zeros(16000, "float32"))                  # 1 s: un «Nova» de verdad
        self.assertEqual(said, [1])


if __name__ == "__main__":
    unittest.main()


class Calibrar(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from nova.voice import wakecal
        self.wakecal, self.old = wakecal, wakecal.PATH
        wakecal.PATH = Path(tempfile.mkdtemp()) / "alias.json"
        wakecal._cache = (None, [])

    def tearDown(self):
        self.wakecal.PATH = self.old
        self.wakecal._cache = (None, [])

    def test_aprende_como_lo_escribe_whisper(self):
        new, skipped = self.wakecal.learn(["Noa.", "Nova", "Noa", "Nuova.", "Gracias."], ["nova", "noba"])
        self.assertEqual(sorted(new), ["noa", "nuova"])
        self.assertEqual(skipped, ["gracias"])                                 # nunca una palabra corriente

    def test_no_aprende_basura_ni_frases(self):
        new, _ = self.wakecal.learn(["Subtítulos por la comunidad", "hola", "No", "la novia", "Gracias"], ["nova"])
        self.assertEqual(new, [])
        new, _ = self.wakecal.learn(["vaca", "vaca", "vaca", "mesa", "vaca"], ["nova"])  # una palabra rara que sale casi siempre sí se acepta…
        self.assertEqual(new, ["vaca"])                                          # …porque es lo que Whisper escribe de TU voz

    def test_se_guarda_y_el_motor_las_acepta(self):
        msg = self.wakecal.summarize(["Noa.", "Noa", "Nova", "Noa", "Nueva"], ["nova", "noba"])
        self.assertIn("Aprendí", msg)
        self.assertEqual(sorted(self.wakecal.load()), ["noa", "nueva"])
        self.assertEqual(eng.strip_wake("enciende la luz, Noa."), (True, "enciende la luz"))   # al final solo vale el nombre EXACTO: ahora «noa» lo es
        self.assertEqual(eng.strip_wake("Nueva York es grande"), (True, "York es grande"))     # (es lo que tú dices que es tu nombre)
        self.wakecal.summarize(["Nova", "Nova", "Nova", "Nova", "Nova"], ["nova"])             # si Whisper ya acierta, se olvidan
        self.assertEqual(self.wakecal.load(), [])

    def test_el_motor_calibra_con_las_proximas_frases(self):
        said = []

        class UI:
            def __getattr__(self, n): return lambda *a: None

        class Asst:
            history, providers = [], []
            def note_exchange(self, *a): pass

        class L:
            groq, last_barge, last_start, last_wake, last_wake_conf, spotter = None, False, 100.0, 0.0, 1.0, None
            takes = iter(["Noa.", "Noa", "Nova.", "Noa", "Nuova"])
            def transcribe(self, audio, accurate=True): return next(self.takes)

        e = eng.Engine(Asst(), None, UI(), speak=False)
        e.listener, e.conv_until, started = L(), 0, []
        e.start_turn = lambda cmd: started.append(cmd)
        e.start_wake_calibration(5, lambda text, done: said.append((text, done)))
        for _ in range(5):
            e._handle_audio(np.zeros(16000, "float32"))
        self.assertEqual(started, [])                                            # ninguna toma se tomó como orden
        self.assertFalse(said[-2][1])
        self.assertTrue(said[-1][1])
        self.assertIn("Aprendí", said[-1][0])
        self.assertIsNone(e._cal)
        self.assertIn("noa", self.wakecal.load())

    def test_frases_ignoradas_quedan_en_memoria(self):
        e = Motor("test_noa_ahora_se_entiende_sin_detector")
        e.setUp()
        e.e.listener.spotter = None
        e.e.listener.text = "ayer le dije a Nova que apagara todo"
        e.e._handle_audio(e.audio)
        self.assertEqual(len(e.e.wake_log), 1)
        self.assertIn("ignorado", e.e.wake_log[0][1])
