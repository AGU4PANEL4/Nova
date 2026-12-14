#!/usr/bin/env python3
"""Pruebas del pulido: edición del .env, voces, detector del nombre, ajustes y modo mini (sin red ni micrófono):  python -m tests.test_polish"""
import io
import json
import os
import queue
import re
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

import numpy as np

from nova.core import config
from nova.core import envfile
from nova.ui import uiprefs
from nova.voice import voices
from nova.voice import wake


def tmpdir():
    return Path(tempfile.mkdtemp())


class EnvFile(unittest.TestCase):
    def setUp(self):
        self.p = tmpdir() / ".env"
        self.p.write_text("# comentario\nGROQ_API_KEY=\nBARGE_IN=1\n# CITY=ejemplo\nWAKE_WORDS=nova,noba\n", encoding="utf-8")
        self._env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def test_replace_append_and_preserve(self):
        envfile.set_values({"GROQ_API_KEY": "gsk_abc123", "CITY": "Santiago", "BARGE_IN": "0"}, self.p)
        text = self.p.read_text(encoding="utf-8")
        self.assertIn("# comentario", text)
        self.assertIn("# CITY=ejemplo", text)                      # la línea comentada no se toca
        self.assertIn("GROQ_API_KEY=gsk_abc123", text)
        self.assertIn("BARGE_IN=0", text)
        self.assertIn("WAKE_WORDS=nova,noba", text)
        self.assertEqual(text.count(envfile.HEADER), 1)
        self.assertEqual(envfile.read(self.p)["CITY"], "Santiago")
        envfile.set_values({"CITY": "Medellín"}, self.p)
        self.assertEqual(self.p.read_text(encoding="utf-8").count("CITY=Medellín"), 1)
        self.assertEqual(self.p.read_text(encoding="utf-8").count(envfile.HEADER), 1)

    def test_backup_permissions_environ_and_quoting(self):
        envfile.set_values({"USER_CONTEXT": "vivo en Envigado # centro"}, self.p)
        self.assertTrue(self.p.with_name(".env.bak").exists())
        self.assertEqual(oct(self.p.stat().st_mode & 0o777), "0o600")
        self.assertEqual(os.environ["USER_CONTEXT"], "vivo en Envigado # centro")
        self.assertEqual(envfile.read(self.p)["USER_CONTEXT"], "vivo en Envigado # centro")  # ida y vuelta con comillas

    def test_rejects_bad_input(self):
        for bad in ({"clave mala": "x"}, {"lower": "x"}, {"OK_KEY": "a\nB=1"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                envfile.set_values(bad, self.p)
        self.assertNotIn("B=1", self.p.read_text(encoding="utf-8"))

    def test_creates_file_when_missing(self):
        q = tmpdir() / "nuevo.env"
        envfile.set_values({"GROQ_API_KEY": "k"}, q)
        self.assertEqual(envfile.read(q), {"GROQ_API_KEY": "k"})


class UiPrefs(unittest.TestCase):
    def test_roundtrip(self):
        uiprefs.PATH = tmpdir() / "ui.json"
        self.assertIsNone(uiprefs.get("mini"))
        uiprefs.set(mini=True)
        uiprefs.set(onboarded=True)
        self.assertEqual((uiprefs.get("mini"), uiprefs.get("onboarded"), uiprefs.get("x", 5)), (True, True, 5))


class Voices(unittest.TestCase):
    def setUp(self):
        voices.DIR = tmpdir()
        config.PIPER_MODEL = str(voices.DIR / "no-existe.onnx")
        for n in ("es_ES-davefx-medium", "huérfana"):
            (voices.DIR / f"{n}.onnx").write_bytes(b"x")
        (voices.DIR / "es_ES-davefx-medium.onnx.json").write_text("{}")  # «huérfana» no tiene .json: no cuenta

    def test_installed_and_catalog(self):
        self.assertEqual([i for i, _ in voices.installed()], ["es_ES-davefx-medium"])
        ids = [i for i, _, _ in voices.available_to_download()]
        self.assertNotIn("es_ES-davefx-medium", ids)
        self.assertIn("es_MX-claude-high", ids)

    def test_download_writes_both_files_and_reports_progress(self):
        got, urls = [], []

        class R:
            def __init__(self, data): self.d, self.i = data, 0
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n=-1):
                if self.i: return b""
                self.i = 1
                return self.d

        def fake(req, timeout=0):
            urls.append(req.full_url)
            return R(b"{}" if req.full_url.endswith(".json") else b"MODELO")
        voices.urllib.request.urlopen = fake
        path = voices.download("es_MX-claude-high", got.append)
        self.assertEqual(path.read_bytes(), b"MODELO")
        self.assertTrue((voices.DIR / "es_MX-claude-high.onnx.json").exists())
        self.assertEqual(urls[0], "https://huggingface.co/rhasspy/piper-voices/resolve/main/es/es_MX/claude/high/es_MX-claude-high.onnx.json")
        self.assertEqual(len(got), 2)
        self.assertIn("es_MX-claude-high", [i for i, _ in voices.installed()])

    def test_download_failure_cleans_up(self):
        def boom(req, timeout=0):
            raise OSError("sin red")
        voices.urllib.request.urlopen = boom
        with self.assertRaises(voices.VoiceError):
            voices.download("es_MX-ald-medium")
        self.assertEqual([p.name for p in voices.DIR.glob("es_MX*")], [])
        with self.assertRaises(voices.VoiceError):
            voices.download("voz-inventada")

    def test_use_saves_env_applies_without_restart(self):
        env = tmpdir() / ".env"
        envfile.PATH = env
        sp = type("S", (), {"_voice": "cargada"})()
        eng = type("E", (), {"speaker": sp})()
        voices.use(voices.DIR / "es_ES-davefx-medium.onnx", eng)
        self.assertIsNone(sp._voice)
        self.assertEqual(config.PIPER_MODEL, str(voices.DIR / "es_ES-davefx-medium.onnx"))
        self.assertIn("PIPER_MODEL=", env.read_text())


class FakeRec:
    """KaldiRecognizer falso: devuelve «nova» en el bloque marcado y vacío en los demás."""
    def __init__(self, hit_at=(), final=""):
        self.n, self.hit_at, self.final = 0, set(hit_at), final

    def AcceptWaveform(self, data):
        assert isinstance(data, bytes) and len(data) % 2 == 0           # PCM de 16 bits
        self.n += 1
        return self.n in self.hit_at

    def PartialResult(self):
        return json.dumps({"partial": getattr(self, "partial", "")})

    def Result(self):
        return json.dumps({"text": "Nová"})

    def FinalResult(self):
        return json.dumps({"text": self.final})


class Spotting(unittest.TestCase):
    def test_hit_during_stream_and_at_finish(self):
        sp = wake.Spotter(["nova", "noba"], FakeRec(hit_at={3}))
        blk = np.zeros(512, dtype="float32")
        self.assertEqual([sp.feed(blk) for _ in range(4)], [False, False, True, False])   # «Nová» (con tilde) cuenta
        self.assertGreater(sp.last_wake, 0)
        sp2 = wake.Spotter(["nova"], FakeRec(final="oye nova ayuda"))
        self.assertTrue(sp2.finish())
        sp3 = wake.Spotter(["nova"], FakeRec(final="no sé qué dije"))
        sp3.reset()
        self.assertFalse(sp3.finish())
        self.assertEqual(sp3.hits, 0)

    def test_partial_recognition_fires_once_while_you_are_still_talking(self):
        class Rec(FakeRec):
            def __init__(self): super().__init__(); self.partial = ""; self.finals = 0
            def Result(self): self.finals += 1; return json.dumps({"text": "nova pon música"})
        rec = Rec()
        sp = wake.Spotter(["nova"], rec)
        blk = np.zeros(512, "float32")
        self.assertFalse(sp.feed(blk))                              # todavía no se oye nada
        rec.partial = "nova"
        self.assertTrue(sp.feed(blk))                               # la palabra aparece A MEDIAS: ya se avisa
        self.assertFalse(sp.feed(blk))                              # y no se repite en cada bloque
        rec.partial = "nova pon"
        self.assertFalse(sp.feed(blk))
        rec.hit_at = {rec.n + 1}
        self.assertFalse(sp.feed(blk))                              # el resultado final de la misma frase no vuelve a avisar
        rec.partial = "nova"
        self.assertTrue(sp.feed(blk))                               # frase nueva: vuelve a avisar
        sp.reset()
        rec.partial = ""
        self.assertFalse(sp.feed(blk))

    def test_audio_is_converted_to_pcm16(self):
        seen = []
        rec = FakeRec()
        rec.AcceptWaveform = lambda d: (seen.append(np.frombuffer(d, dtype="<i2")), False)[1]
        wake.Spotter(["nova"], rec).feed(np.array([0.0, 0.5, -0.5, 2.0], dtype="float32"))
        self.assertEqual(list(seen[0]), [0, 16383, -16383, 32767])       # recortado, sin desbordar

    def test_missing_model_is_explained(self):
        config.VOSK_MODEL = str(tmpdir() / "nada")
        sp, why = wake.make()
        self.assertIsNone(sp)
        self.assertTrue("vosk" in why or "modelo" in why)


class ListenerIntegration(unittest.TestCase):
    def listener(self, spotter):
        from nova.voice import stt
        l = object.__new__(stt.Listener)
        l.q, l.stream, l.muted, l.last_barge, l.last_start = queue.Queue(), None, False, False, 0.0
        l.ambient, l.threshold, l.spotter, l.last_wake, l.groq, l.on_wake = 0.005, 0.01, spotter, 0.0, None, None
        return l

    def feed_later(self, l, blocks):
        def go():
            time.sleep(0.05)
            for b in blocks:
                l.q.put(b)
        threading.Thread(target=go, daemon=True).start()

    def test_on_wake_callback_runs_as_soon_as_the_spotter_hears_the_name(self):
        from nova.voice import stt

        class Spot:
            def __init__(self): self.fed, self.last_wake = 0, 0.0
            def reset(self): pass
            def feed(self, b): self.fed += 1; return self.fed == 5      # lo oye en el quinto bloque, antes de que acabe la frase
            def finish(self): pass

        quiet, loud = np.zeros(512, "float32"), np.full(512, 0.2, "float32")
        l = self.listener(Spot())
        woke = []
        l.on_wake = lambda: woke.append(l.spotter.fed)
        self.feed_later(l, [loud] * 20 + [quiet] * (stt.SILENCE_BLOCKS + 3))
        l.record(max_wait=5)
        self.assertEqual(woke, [5])

    def test_spotter_hears_the_phrase_and_stays_quiet_while_assistant_talks(self):
        from nova.voice import stt

        class Spot:
            def __init__(self): self.fed, self.last_wake, self.resets, self.finished = 0, 0.0, 0, 0
            def reset(self): self.resets += 1
            def feed(self, b): self.fed += 1; return False
            def finish(self): self.finished += 1; self.last_wake = time.time()

        quiet, loud = np.zeros(512, "float32"), np.full(512, 0.2, "float32")
        sp = Spot()
        l = self.listener(sp)
        blocks = [quiet] * 3 + [loud] * 20 + [quiet] * (stt.SILENCE_BLOCKS + 3)
        self.feed_later(l, blocks)
        audio = l.record(max_wait=5)
        self.assertIsNotNone(audio)
        self.assertEqual((sp.resets, sp.finished), (1, 1))
        self.assertGreater(sp.fed, 20)
        self.assertGreater(l.last_wake, 0)
        sp2 = Spot()
        # con el asistente hablando (busy) no se alimenta el detector
        l3 = self.listener(sp2)
        self.feed_later(l3, [loud] * 5)
        l3.record(max_wait=0.5, busy_fn=lambda: True)
        self.assertEqual(sp2.fed, 0)


class EngineGating(unittest.TestCase):
    def setUp(self):
        from nova.core import engine as eng

        class UI:
            def __getattr__(self, n): return lambda *a: None

        class Asst:
            history, providers = [], []
            def note_exchange(self, *a): pass

        class L:
            groq = None
            last_barge, last_start, last_wake = False, 100.0, 0.0
            spotter = object()
            def __init__(self): self.transcribed = []
            def transcribe(self, audio, accurate=True):
                self.transcribed.append(accurate)
                return "Mova, qué hora es"

        self.e = eng.Engine(Asst(), None, UI(), speak=False)
        self.e.listener = L()
        self.e.conv_until = 0
        self.started = []
        self.e.start_turn = lambda cmd: self.started.append(cmd)

    def test_ignored_without_name_or_conversation(self):
        self.e._handle_audio(np.zeros(16000, "float32"))
        self.assertEqual((self.e.listener.transcribed, self.started), ([], []))   # ni se transcribe

    def test_audio_that_started_during_the_goodbye_is_discarded_even_as_barge_in(self):
        self.e.listener.last_barge, self.e.listener.last_wake = True, 99.5   # interrupción + el detector «oyó» el nombre
        self.e.deaf_until = 200.0                                            # el audio empezó (t=100) antes de que acabara la despedida
        self.e._handle_audio(np.zeros(16000, "float32"))
        self.assertEqual((self.e.listener.transcribed, self.started), ([], []))
        self.e.deaf_until = 50.0                                             # pasado el margen vuelve a atender
        self.e._handle_audio(np.zeros(16000, "float32"))
        self.assertEqual(self.started, ["Mova, qué hora es"])

    def test_name_heard_by_spotter_even_if_whisper_spells_it_differently(self):
        self.e.listener.last_wake = 99.5
        self.e._handle_audio(np.zeros(16000, "float32"))
        self.assertEqual(self.started, ["Mova, qué hora es"])

    def test_old_hit_does_not_count_and_open_conversation_still_works(self):
        self.e.listener.last_wake = 50.0                      # hace mucho
        self.e._handle_audio(np.zeros(16000, "float32"))
        self.assertEqual(self.started, [])
        self.e.conv_until = 1e12                              # conversación abierta: no hace falta el nombre
        self.e._handle_audio(np.zeros(16000, "float32"))
        self.assertEqual(self.started, ["Mova, qué hora es"])


class QtCase(unittest.TestCase):
    """Pruebas de la ventana sin pantalla (Qt «offscreen»). Todo lo que tocan va a una carpeta temporal."""

    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from nova.features import briefing
        from nova.features import notes
        from nova.ui import settings_ui
        from nova.features import watches
        d = tmpdir()
        self.d = d
        from nova.ui import gui
        self.saved_hypr = (gui.hyprwin.available, gui.hyprwin.enter, gui.hyprwin.leave)
        from nova.notify import phone
        from nova.notify import ntfylocal
        self.saved_phone = (phone.send, {n: getattr(config, n) for n in ("NTFY_TOPIC", "NTFY_SERVER", "NTFY_TOKEN", "PHONE_WATCH",
                                                                         "PHONE_REMINDERS", "PHONE_TIMERS", "NTFY_LOCAL", "NTFY_LOCAL_PORT",
                                                                         "NTFY_LOCAL_HOST")})
        self.saved_local = {n: getattr(ntfylocal, n) for n in ("binary", "lan_ip", "download", "SERVER")}
        ntfylocal.binary = lambda: None                      # por defecto: sin servidor instalado (nada de procesos reales en las pruebas)
        from nova.features import routines
        self.saved_routines = (routines.PATH, routines.EXAMPLE)
        routines.PATH, routines.EXAMPLE = d / "routines.toml", config.BASE / "ejemplos" / "routines.example.toml"
        routines._cache["mtime"] = None
        self.saved = {"envp": envfile.PATH, "ui": uiprefs.PATH, "voices": voices.DIR, "place": briefing.PLACE_PATH, "piper": config.PIPER_MODEL,
                      "notes": (notes.DIR, notes.NOTES, notes.REMS), "watch": watches.PATH, "key": config.GROQ_API_KEY,
                      "env": dict(os.environ), "su": {k: getattr(settings_ui, k) for k in ("check_groq_key", "list_input_devices", "measure_mic")},
                      "bs": briefing.set_city, "vd": voices.download, "vp": voices.preview, "restart": settings_ui.appctl.restart}
        envfile.PATH, uiprefs.PATH, voices.DIR, briefing.PLACE_PATH = d / ".env", d / "ui.json", d / "voices", d / "place.json"
        notes.DIR, notes.NOTES, notes.REMS, watches.PATH = d, d / "n.json", d / "r.json", d / "w.json"
        voices.DIR.mkdir()
        (voices.DIR / "es_ES-davefx-medium.onnx").write_bytes(b"x")
        (voices.DIR / "es_ES-davefx-medium.onnx.json").write_text("{}")
        config.PIPER_MODEL = str(voices.DIR / "es_ES-davefx-medium.onnx")
        self.settings_ui = settings_ui

    def tearDown(self):
        from nova.features import briefing
        from nova.ui import gui
        from nova.features import notes
        from nova.features import watches
        gui.hyprwin.available, gui.hyprwin.enter, gui.hyprwin.leave = self.saved_hypr
        from nova.notify import phone
        phone.send = self.saved_phone[0]
        for n, v in self.saved_phone[1].items():
            setattr(config, n, v)
        from nova.notify import ntfylocal
        for n, v in self.saved_local.items():
            setattr(ntfylocal, n, v)
        from nova.features import routines
        routines.PATH, routines.EXAMPLE = self.saved_routines
        routines._cache["mtime"] = None
        for w in self.app.topLevelWidgets():  # cierra las ventanas de la prueba: sin esto Qt las destruye en desorden al salir
            w.close()
            w.deleteLater()
        self.spin(0.05)
        s = self.saved
        envfile.PATH, uiprefs.PATH, voices.DIR, briefing.PLACE_PATH, config.PIPER_MODEL = s["envp"], s["ui"], s["voices"], s["place"], s["piper"]
        notes.DIR, notes.NOTES, notes.REMS = s["notes"]
        watches.PATH, config.GROQ_API_KEY = s["watch"], s["key"]
        for k, v in s["su"].items():
            setattr(self.settings_ui, k, v)
        briefing.set_city, voices.download, voices.preview, self.settings_ui.appctl.restart = s["bs"], s["vd"], s["vp"], s["restart"]
        os.environ.clear()
        os.environ.update(s["env"])

    def spin(self, secs=0.3, until=None):
        end = time.time() + secs
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)
            if until and until():
                break


class Sections(QtCase):
    def test_key_validated_before_saving_and_failure_is_explained(self):
        su = self.settings_ui
        sec = su.KeySection()
        asked, restarts, results = [], [], []
        sec.needs_restart.connect(lambda: restarts.append(1))
        self.assertFalse(sec.dirty())
        sec.apply(results.append)
        self.assertIn("Pega una clave", sec.status.text())
        self.assertEqual(results, [False])
        su.check_groq_key = lambda k: (asked.append(k), 14)[1]
        sec.groq.setText("gsk_buena1234567890abcdef")
        self.assertTrue(sec.dirty())
        sec.apply(results.append)
        self.spin(until=lambda: len(results) == 2)
        self.assertEqual((asked, results[-1]), (["gsk_buena1234567890abcdef"], True))
        self.assertEqual(envfile.read()["GROQ_API_KEY"], "gsk_buena1234567890abcdef")
        self.assertIn("14 modelos", sec.status.text())
        self.assertEqual(sec.groq.text(), "")                      # no deja la clave a la vista
        self.assertFalse(sec.dirty())
        self.assertEqual(restarts, [1])

        class AuthenticationError(Exception):
            pass
        su.check_groq_key = lambda k: (_ for _ in ()).throw(AuthenticationError("401"))
        sec.groq.setText("gsk_mala1234567890abcdef")
        sec.apply(results.append)
        self.spin(until=lambda: len(results) == 3)
        self.assertEqual(results[-1], False)
        self.assertIn("no es válida", sec.status.text())
        self.assertEqual(envfile.read()["GROQ_API_KEY"], "gsk_buena1234567890abcdef")   # la mala no pisa a la buena
        sec.revert()
        self.assertFalse(sec.dirty())

    def test_buttons_open_the_pages_to_get_each_key(self):
        su = self.settings_ui
        opened = []
        su.open_url = opened.append
        sec = su.KeySection()
        sec.groq_link.click()
        sec.gemini_link.click()
        self.assertEqual(opened, ["https://console.groq.com/keys", "https://aistudio.google.com/app/apikey"])

    def test_mic_choice_is_pending_until_applied(self):
        su = self.settings_ui
        su.list_input_devices = lambda: [("Predeterminado del sistema", ""), ("USB Mic", "USB Mic")]
        su.measure_mic = lambda dev: 0.004 if dev == "" else 0.31
        sec = su.MicSection()
        changed = []
        sec.changed.connect(lambda: changed.append(1))
        self.assertEqual((sec.combo.count(), sec.dirty()), (2, False))
        sec.test()
        self.spin(until=lambda: "⚠" in sec.status.text())
        self.assertIn("No se oye nada", sec.status.text())
        sec.combo.setCurrentIndex(1)
        sec.combo.activated.emit(1)
        self.assertTrue(sec.dirty())
        self.assertEqual(changed, [1])
        self.assertNotIn("AUDIO_INPUT_DEVICE", envfile.read())          # todavía no se guardó
        sec.test()                                                      # prueba el micrófono elegido aunque no esté guardado
        self.spin(until=lambda: "✔" in sec.status.text())
        self.assertIn("Se oye bien", sec.status.text())
        sec.apply(lambda ok: None)
        self.assertEqual(envfile.read()["AUDIO_INPUT_DEVICE"], "USB Mic")
        self.assertFalse(sec.dirty())
        sec.combo.setCurrentIndex(0)
        self.assertTrue(sec.dirty())
        sec.revert()
        self.assertEqual(sec.value(), "USB Mic")

    def test_mic_listing_failure_does_not_break(self):
        su = self.settings_ui
        su.list_input_devices = lambda: (_ for _ in ()).throw(OSError("PortAudio"))
        sec = su.MicSection()
        self.assertFalse(sec.btn.isEnabled())
        self.assertIn("OSError", sec.status.text())

    def test_voice_use_installed_and_download_new(self):
        su = self.settings_ui
        sp = type("S", (), {"_voice": "cargada"})()
        sec = su.VoiceSection(type("E", (), {"speaker": sp})())
        kinds = [sec.combo.itemData(i)[0] for i in range(sec.combo.count())]
        self.assertEqual(kinds[0], "have")
        self.assertIn("get", kinds)
        self.assertIn("en uso", sec.combo.itemText(0))
        self.assertFalse(sec.dirty())

        def fake_download(vid, progress=lambda s: None):
            p = voices.DIR / f"{vid}.onnx"
            p.write_bytes(b"x")
            p.with_name(p.name + ".json").write_text("{}")
            return p
        voices.download = fake_download
        sec.combo.setCurrentIndex(next(i for i in range(sec.combo.count()) if sec.combo.itemData(i)[1] == "es_MX-claude-high"))
        self.assertTrue(sec.dirty())
        done = []
        sec.apply(done.append)
        self.spin(until=lambda: done)
        self.assertEqual(done, [True])
        self.assertIn("es_MX-claude-high", config.PIPER_MODEL)
        self.assertIsNone(sp._voice)                                   # se aplica sin reiniciar
        self.assertIn("es_MX-claude-high", envfile.read()["PIPER_MODEL"])
        self.assertFalse(sec.dirty())

    def test_voice_download_failure_message(self):
        voices.download = lambda vid, progress=None: (_ for _ in ()).throw(voices.VoiceError("no pude descargar x: OSError"))
        sec = self.settings_ui.VoiceSection()
        sec.combo.setCurrentIndex(next(i for i in range(sec.combo.count()) if sec.combo.itemData(i)[0] == "get"))
        done = []
        sec.apply(done.append)
        self.spin(until=lambda: done)
        self.assertEqual(done, [False])
        self.assertIn("no pude descargar", sec.status.text())
        self.assertEqual(config.PIPER_MODEL, str(voices.DIR / "es_ES-davefx-medium.onnx"))   # la voz anterior sigue
        sec.revert()
        self.assertFalse(sec.dirty())

    def test_city_wake_and_options_are_pending_until_applied(self):
        from nova.features import briefing
        su = self.settings_ui
        briefing.set_city = lambda c: {"name": "Envigado, Antioquia, Colombia", "lat": 6.17, "lon": -75.58}
        city = su.CitySection()
        self.assertFalse(city.dirty())
        city.input.setText("Envigado")
        self.assertTrue(city.dirty())
        done = []
        city.apply(done.append)
        self.spin(until=lambda: done)
        self.assertIn("Antioquia", city.status.text())
        self.assertFalse(city.dirty())

        wake_sec = su.WakeSection()
        got = []
        wake_sec.needs_restart.connect(lambda: got.append(1))
        wake_sec.words.setText("Nova, Noa")
        wake_sec.engine.setCurrentIndex(1)
        self.assertTrue(wake_sec.dirty())
        self.assertNotIn("WAKE_ENGINE", envfile.read())
        wake_sec.apply(lambda ok: None)
        self.assertEqual((envfile.read()["WAKE_ENGINE"], envfile.read()["WAKE_WORDS"], got), ("vosk", "nova, noa", [1]))
        self.assertFalse(wake_sec.dirty())

        opts = su.OptionsSection()
        ui_signals = []
        opts.ui_changed.connect(lambda: ui_signals.append(1))
        opts.boxes["BARGE_IN"].setChecked(False)
        opts.boxes["mini_enabled"].setChecked(False)
        self.assertTrue(opts.dirty())
        self.assertNotIn("BARGE_IN", envfile.read())
        opts.apply(lambda ok: None)
        self.assertEqual(envfile.read()["BARGE_IN"], "0")
        self.assertFalse(uiprefs.get("mini_enabled"))
        self.assertEqual(ui_signals, [1])
        opts.boxes["WATCH"].setChecked(False)
        opts.revert()
        self.assertTrue(opts.boxes["WATCH"].isChecked())

    def test_startup_routine_and_music_ducking_options(self):
        su = self.settings_ui
        opts = su.OptionsSection()
        names = [opts.startup.itemText(i) for i in range(opts.startup.count())]
        self.assertEqual(names[0], "Ninguna")
        self.assertIn("Mañana", names)                                 # las rutinas de routines.toml aparecen en la lista
        self.assertFalse(opts.dirty())
        restarts = []
        opts.needs_restart.connect(lambda: restarts.append(1))
        opts.startup.setCurrentIndex(opts.startup.findData("manana"))
        opts.startup.activated.emit(opts.startup.currentIndex())
        self.assertTrue(opts.dirty())
        self.assertNotIn("STARTUP_ROUTINE", envfile.read())             # pendiente hasta guardar
        opts.apply(lambda ok: None)
        self.assertEqual(envfile.read()["STARTUP_ROUTINE"], "manana")
        self.assertEqual(restarts, [])                                  # solo se lee al arrancar: no pide reiniciar
        self.assertFalse(opts.dirty())
        opts.startup.setCurrentIndex(0)
        self.assertTrue(opts.dirty())
        opts.revert()
        self.assertEqual(opts.startup.currentData(), "manana")
        opts.boxes["DUCK_MUSIC"].setChecked(False)
        opts.apply(lambda ok: None)
        self.assertEqual((envfile.read()["DUCK_MUSIC"], restarts), ("0", [1]))   # esa sí necesita reiniciar

    def test_phone_section_generate_test_save_and_validate(self):
        from nova.notify import phone
        from PySide6.QtWidgets import QApplication
        su = self.settings_ui
        sec = su.PhoneSection()
        restarts, sent = [], []
        sec.needs_restart.connect(lambda: restarts.append(1))
        phone.send = lambda *a, **k: sent.append((a, k))
        self.assertFalse(sec.dirty())
        sec.gen.click()
        topic = sec.topic.text()
        self.assertTrue(phone.valid_topic(topic) and sec.dirty())
        sec.test_btn.click()                                              # prueba con lo que hay en pantalla, aunque aún no esté guardado
        self.spin(until=lambda: "Enviado" in sec.status.text())
        self.assertEqual((sent[0][1]["topic"], sent[0][1]["server"]), (topic, "https://ntfy.sh"))
        self.assertEqual(config.NTFY_TOPIC, self.saved_phone[1]["NTFY_TOPIC"])   # todavía sin guardar
        self.assertIn("Enviado", sec.status.text())
        sec.copy.click()
        self.assertEqual(QApplication.clipboard().text(), topic)
        sec.toggles = sec.boxes
        sec.boxes["PHONE_TIMERS"].setChecked(True)
        sec.boxes["PHONE_WATCH"].setChecked(False)
        sec.token.setText("tk_secreto")
        res = []
        sec.apply(res.append)
        self.assertEqual(res, [True])
        env = envfile.read()
        self.assertEqual((env["NTFY_TOPIC"], env["PHONE_TIMERS"], env["PHONE_WATCH"], env["NTFY_TOKEN"]), (topic, "1", "0", "tk_secreto"))
        self.assertEqual((config.NTFY_TOPIC, config.PHONE_TIMERS, config.PHONE_WATCH), (topic, True, False))   # se aplica ya
        self.assertEqual(restarts, [])                                    # sin reiniciar
        self.assertEqual(sec.token.text(), "")
        self.assertFalse(sec.dirty())

        sec.topic.setText("corto")
        sec.apply(res.append)
        self.assertEqual(res[-1], False)
        self.assertIn("no es válido", sec.status.text())
        self.assertEqual(envfile.read()["NTFY_TOPIC"], topic)             # el malo no pisa al bueno
        sec.revert()
        self.assertEqual((sec.topic.text(), sec.dirty()), (topic, False))
        sec.server.setText("http://ntfy.sh")
        sec.apply(res.append)
        self.assertEqual(res[-1], False)
        self.assertIn("https://", sec.status.text())
        sec.revert()
        sec.topic.setText("")                                             # vaciar el tema desactiva los avisos
        sec.apply(res.append)
        self.assertEqual((res[-1], config.NTFY_TOPIC, phone.configured()), (True, "", False))

    def fake_server(self):
        from nova.notify import ntfylocal

        class Srv:
            url, port = "http://127.0.0.1:2586", 2586
            def __init__(self): self.started, self.stopped, self.fail = [], 0, None
            def start(self, port=None, wait=8.0):
                if self.fail:
                    raise self.fail
                self.started.append(port)
                return True
            def stop(self): self.stopped += 1
        ntfylocal.SERVER = Srv()
        return ntfylocal.SERVER

    def test_phone_modes_switch_the_visible_fields_and_the_install_button(self):
        from nova.notify import ntfylocal
        sec = self.settings_ui.PhoneSection()
        sec.show()
        self.spin(0.05)
        self.assertEqual(sec.mode.currentData(), "cloud")
        self.assertTrue(sec.server.isVisible() and not sec.host.isVisible() and not sec.install_btn.isVisible())
        sec.mode.setCurrentIndex(1)
        sec.mode.activated.emit(1)
        self.assertTrue(sec.host.isVisible() and not sec.server.isVisible())
        self.assertTrue(sec.install_btn.isVisible())                       # no hay servidor instalado: se ofrece instalarlo
        self.assertTrue(sec.dirty())
        ntfylocal.binary = lambda: "/opt/ntfy"
        sec._sync_mode()
        self.assertFalse(sec.install_btn.isVisible())                      # ya instalado: el botón desaparece
        sec.revert()
        self.assertFalse(sec.dirty())
        self.assertTrue(sec.server.isVisible() and not sec.host.isVisible())

    def test_qr_links_for_each_mode(self):
        from nova.notify import ntfylocal
        sec = self.settings_ui.PhoneSection()
        with self.assertRaises(ValueError):
            sec.link()                                                     # sin tema todavía
        sec.topic.setText("nova-AbCdEfGhIjKlMnOp")
        self.assertEqual(sec.link()[0], "ntfy://ntfy.sh/nova-AbCdEfGhIjKlMnOp?display=Nova")
        sec.server.setText("https://ntfy.miservidor.com")
        self.assertEqual(sec.link()[0], "ntfy://ntfy.miservidor.com/nova-AbCdEfGhIjKlMnOp?display=Nova")
        sec.server.setText("http://192.168.1.5:8080")
        self.assertEqual(sec.link()[0], "ntfy://192.168.1.5:8080/nova-AbCdEfGhIjKlMnOp?display=Nova&secure=false")
        sec.mode.setCurrentIndex(1)
        ntfylocal.lan_ip = lambda: "192.168.1.20"
        config.NTFY_LOCAL_PORT = 2586
        link, manual = sec.link()
        self.assertEqual(link, "ntfy://192.168.1.20:2586/nova-AbCdEfGhIjKlMnOp?secure=false&display=Nova")
        self.assertIn("http://192.168.1.20:2586", manual)
        sec.host.setText("100.64.0.7")                                      # VPN (Tailscale): manda la dirección que escribiste
        self.assertTrue(sec.link()[0].startswith("ntfy://100.64.0.7:2586/"))
        sec.host.clear()
        ntfylocal.lan_ip = lambda: None
        with self.assertRaises(ValueError) as cm:
            sec.link()
        self.assertIn("dirección", str(cm.exception))

    def test_show_and_hide_qr_and_it_really_paints(self):
        from nova.notify import ntfylocal
        ntfylocal.lan_ip = lambda: "192.168.1.20"
        sec = self.settings_ui.PhoneSection()
        sec.show()
        self.spin(0.05)
        sec.toggle_qr()
        self.assertFalse(sec.qr.isVisible())
        self.assertIn("genera un tema", sec.status.text().lower())         # sin tema: explica qué falta
        sec.gen.click()
        sec.toggle_qr()
        self.assertTrue(sec.qr.isVisible() and sec.qr_text.isVisible())
        self.assertIn("Usar otro servidor", sec.qr_text.text())            # y deja la vía manual por si el QR falla
        self.assertIn(sec.topic.text(), sec.qr_text.text())
        img = sec.qr.grab().toImage()
        n = len(sec.qr.matrix)
        cell = (sec.qr.width() - 24) // n
        off = (sec.qr.width() - cell * n) // 2
        self.assertEqual(img.pixelColor(2, 2).name(), "#ffffff")           # margen blanco
        self.assertEqual(img.pixelColor(off + cell // 2, off + cell // 2).name(), "#000000")   # esquina del cuadrado de posición, negra
        sec.toggle_qr()
        self.assertFalse(sec.qr.isVisible())

    def test_local_mode_starts_the_server_before_saving_and_does_not_save_on_failure(self):
        from nova.notify import ntfylocal
        srv = self.fake_server()
        sec = self.settings_ui.PhoneSection()
        sec.mode.setCurrentIndex(1)
        res = []
        sec.apply(res.append)                                                # sin tema
        self.assertEqual(res, [False])
        self.assertIn("genera primero un tema", sec.status.text())
        sec.gen.click()
        topic = sec.topic.text()
        srv.fail = ntfylocal.LocalError("falta el servidor ntfy: pulsa «Instalar servidor»")
        sec.apply(res.append)
        self.spin(until=lambda: len(res) == 2)
        self.assertEqual(res[-1], False)
        self.assertIn("Instalar servidor", sec.status.text())
        self.assertNotIn("NTFY_LOCAL", envfile.read())                        # si no arranca, no queda guardado a medias
        self.assertFalse(config.NTFY_LOCAL)
        srv.fail = None
        sec.host.setText("100.64.0.7")
        sec.apply(res.append)
        self.spin(until=lambda: len(res) == 3)
        self.assertEqual((res[-1], srv.started), (True, [config.NTFY_LOCAL_PORT]))
        env = envfile.read()
        self.assertEqual((env["NTFY_LOCAL"], env["NTFY_LOCAL_HOST"], env["NTFY_TOPIC"]), ("1", "100.64.0.7", topic))
        self.assertEqual((config.NTFY_LOCAL, config.NTFY_LOCAL_HOST), (True, "100.64.0.7"))     # aplicado ya, sin reiniciar
        self.assertFalse(sec.dirty())
        sec.mode.setCurrentIndex(0)                                          # volver al modo público detiene el servidor propio
        sec.apply(res.append)
        self.assertEqual((res[-1], srv.stopped, config.NTFY_LOCAL), (True, 1, False))
        sec.host.setText("no es válido!!")
        sec.mode.setCurrentIndex(1)
        sec.apply(res.append)
        self.assertEqual(res[-1], False)
        self.assertIn("dirección", sec.status.text())

    def test_the_rendered_qr_is_actually_readable_by_an_independent_decoder(self):
        try:
            import cv2
            import numpy as np
            from PySide6.QtGui import QImage
        except ImportError:
            self.skipTest("sin OpenCV para decodificar el QR")
        from nova.notify import ntfylocal
        from nova.ui.settings_ui import QRWidget
        for link in (ntfylocal.deep_link("192.168.1.20", 2586, "nova-AbCdEfGhIjKlMnOpQrSt"), ntfylocal.deep_link("100.64.0.7", 2586, "nova-Zz9_-Yy8XxWw"),
                     ntfylocal.cloud_link("nova-AbCdEfGhIjKlMnOpQrSt")):
            w = QRWidget()
            w.set_link(link)
            w.show()
            self.spin(0.05)
            img = w.grab().toImage().convertToFormat(QImage.Format_RGB888)
            arr = np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())[:, : img.width() * 3].reshape(img.height(), img.width(), 3)
            text, _, _ = cv2.QRCodeDetector().detectAndDecode(cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY))
            self.assertEqual(text, link)

    def test_install_server_button_shows_progress_and_result(self):
        from nova.notify import ntfylocal
        sec = self.settings_ui.PhoneSection()
        sec.show()
        sec.mode.setCurrentIndex(1)
        sec.mode.activated.emit(1)
        seen = []

        def fake_download(progress=lambda s: None, dest=None):
            for step in ("Buscando la última versión…", "Descargando…", "Verificado. Instalando…"):
                progress(step)
                seen.append(step)
            ntfylocal.binary = lambda: "/opt/ntfy"
            return "/opt/ntfy"
        ntfylocal.download = fake_download
        sec.install_btn.click()
        self.spin(until=lambda: "✔" in sec.status.text())
        self.assertEqual(len(seen), 3)
        self.assertIn("instalado y verificado", sec.status.text())
        self.assertFalse(sec.install_btn.isVisible())                         # ya no hace falta
        ntfylocal.binary = lambda: None
        ntfylocal.download = lambda progress=None, dest=None: (_ for _ in ()).throw(ntfylocal.LocalError("la suma de verificación NO coincide: descarga descartada"))
        sec._sync_mode()
        sec.install_btn.click()
        self.spin(until=lambda: "✘" in sec.status.text())
        self.assertIn("NO coincide", sec.status.text())
        self.assertTrue(sec.install_btn.isEnabled() and sec.install_btn.isVisible())      # se puede reintentar

    def test_test_button_in_local_mode_starts_the_server_and_sends_to_it(self):
        from nova.notify import phone
        srv = self.fake_server()
        sent = []
        phone.send = lambda *a, **k: sent.append(k)
        sec = self.settings_ui.PhoneSection()
        sec.topic.setText("nova-AbCdEfGhIjKlMnOp")
        sec.mode.setCurrentIndex(1)
        sec.test_btn.click()
        self.spin(until=lambda: "✔" in sec.status.text())
        self.assertEqual(srv.started, [config.NTFY_LOCAL_PORT])
        self.assertEqual((sent[0]["server"], sent[0]["token"], sent[0]["topic"]), (srv.url, "", "nova-AbCdEfGhIjKlMnOp"))

    def test_phone_test_failure_is_explained(self):
        from nova.notify import phone
        sec = self.settings_ui.PhoneSection()
        phone.send = lambda *a, **k: (_ for _ in ()).throw(phone.PhoneError("falta o no vale el token (401)"))
        sec.topic.setText("nova-abcdefghijkl")
        sec.test_btn.click()
        self.spin(until=lambda: "✘" in sec.status.text())
        self.assertIn("token", sec.status.text())
        self.assertTrue(sec.test_btn.isEnabled())

    def test_apply_sections_runs_in_order_and_stops_at_first_failure(self):
        su = self.settings_ui
        order = []

        class S:
            def __init__(self, name, ok, dirty=True): self.name, self.ok, self._d = name, ok, dirty
            def dirty(self): return self._d
            def apply(self, cb): order.append(self.name); cb(self.ok)
        res = []
        su.apply_sections([S("a", True), S("sin cambios", True, False), S("b", False), S("c", True)], res.append)
        self.assertEqual((order, res), (["a", "b"], [False]))


class SettingsLeaveFlow(QtCase):
    def page(self):
        su = self.settings_ui
        su.list_input_devices = lambda: [("Predeterminado del sistema", ""), ("USB Mic", "USB Mic")]
        page = su.SettingsPage()
        page.show()
        self.spin(0.1)
        return page

    def dirty_page(self):
        page = self.page()
        page.options.boxes["WATCH"].setChecked(False)
        self.spin(0.05)
        return page

    def test_no_prompt_without_changes(self):
        page, went = self.page(), []
        page.request_leave(lambda: went.append("ir"))
        self.assertEqual(went, ["ir"])
        self.assertFalse(page.leave_bar.isVisible())

    def test_prompt_then_save_goes_and_writes(self):
        page, went = self.dirty_page(), []
        self.assertTrue(page.save_btn.isVisible())                    # aparece el botón Guardar
        page.request_leave(lambda: went.append("ir"))
        self.assertEqual(went, [])                                    # no se va sin preguntar
        self.assertTrue(page.leave_bar.isVisible())
        page.leave_bar.save.click()
        self.spin(until=lambda: went)
        self.assertEqual(went, ["ir"])
        self.assertEqual(envfile.read()["WATCH"], "0")
        self.assertFalse(page.leave_bar.isVisible() or page.save_btn.isVisible())

    def test_prompt_then_discard_goes_without_writing(self):
        page, went = self.dirty_page(), []
        page.request_leave(lambda: went.append("ir"))
        page.leave_bar.discard.click()
        self.assertEqual(went, ["ir"])
        self.assertNotIn("WATCH", envfile.read())
        self.assertTrue(page.options.boxes["WATCH"].isChecked())      # el interruptor volvió a como estaba
        self.assertFalse(page.dirty())

    def test_prompt_then_keep_editing_stays(self):
        page, went, stayed = self.dirty_page(), [], []
        page.request_leave(lambda: went.append("ir"), stay=lambda: stayed.append(1))
        page.leave_bar.stay.click()
        self.assertEqual((went, stayed), ([], [1]))
        self.assertTrue(page.dirty() and not page.leave_bar.isVisible())

    def test_failed_save_does_not_leave(self):
        page, went, stayed = self.page(), [], []
        page.sections[0].groq.setText("gsk_mala1234567890abcdef")                     # una clave que no se puede validar
        self.settings_ui.check_groq_key = lambda k: (_ for _ in ()).throw(OSError("sin red"))
        page.request_leave(lambda: went.append("ir"), stay=lambda: stayed.append(1))
        page.leave_bar.save.click()
        self.spin(until=lambda: stayed)
        self.assertEqual((went, stayed), ([], [1]))
        self.assertIn("✘", page.sections[0].status.text())

    def test_listo_button_also_asks(self):
        page, closed = self.dirty_page(), []
        page.closed.connect(lambda: closed.append(1))
        page.findChildren(self.settings_ui.ChipButton)[-1]                  # existe
        next(b for b in page.findChildren(self.settings_ui.ChipButton) if b.label == "Listo").click()
        self.assertEqual(closed, [])
        page.leave_bar.discard.click()
        self.assertEqual(closed, [1])


class MiniButtonRevival(unittest.TestCase):
    """Nova quita sola el botón del modo mini tras 3 fallos; al llegar una versión que los arregla, vuelve (una vez)."""

    def setUp(self):
        from nova.system import hyprwin
        self.h, self.old = hyprwin, uiprefs.PATH
        uiprefs.PATH = tmpdir() / "ui.json"

    def tearDown(self):
        uiprefs.PATH = self.old

    def test_button_removed_by_failures_comes_back_once(self):
        uiprefs.set(mini_enabled=False, mini_fails=3)
        self.assertTrue(self.h.revive_button(uiprefs, 3))
        self.assertEqual((uiprefs.get("mini_enabled"), uiprefs.get("mini_fails")), (True, 0))
        uiprefs.set(mini_enabled=False, mini_fails=3)                  # si vuelve a fallar tras esta versión, se queda quitado
        self.assertFalse(self.h.revive_button(uiprefs, 3))
        self.assertFalse(uiprefs.get("mini_enabled"))

    def test_button_the_user_turned_off_stays_off(self):
        uiprefs.set(mini_enabled=False)                                 # sin fallos acumulados: lo apagó él en Ajustes
        self.assertFalse(self.h.revive_button(uiprefs, 3))
        self.assertFalse(uiprefs.get("mini_enabled"))

    def test_fresh_install_is_untouched(self):
        self.assertFalse(self.h.revive_button(uiprefs, 3))
        self.assertEqual(uiprefs.get("mini_rev"), self.h.REV)


class NoWheelCombos(unittest.TestCase):
    """La rueda del ratón desplazaba la página de Ajustes y, de paso, cambiaba el selector que había debajo."""

    def test_settings_selectors_ignore_the_wheel(self):
        from nova.ui import settings_ui
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        box = settings_ui.QComboBox()
        for t in ("a", "b", "c"):
            box.addItem(t)
        ev = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        box.wheelEvent(ev)
        self.assertEqual(box.currentIndex(), 0)
        self.assertFalse(ev.isAccepted())            # sin aceptar: lo recibe la página y se desplaza
        self.assertEqual(box.focusPolicy(), Qt.StrongFocus)


class ProviderOrder(unittest.TestCase):
    """Elegir qué API es la principal y cuál el respaldo."""

    class P:
        def __init__(self, name):
            self.name = name

    def names(self, primary="", fallback=""):
        from nova.ai import llm
        ps = [self.P(n) for n in ("groq", "groq-2", "gemini", "mistral")]
        return [p.name for p in llm.order_providers(ps, primary, fallback)]

    def test_default_order_is_unchanged(self):
        self.assertEqual(self.names(), ["groq", "groq-2", "gemini", "mistral"])

    def test_primary_goes_first_then_fallback_then_the_rest(self):
        self.assertEqual(self.names("gemini"), ["gemini", "groq", "groq-2", "mistral"])
        self.assertEqual(self.names("extra", "gemini"), ["mistral", "gemini", "groq", "groq-2"])

    def test_both_groq_models_stay_together(self):
        self.assertEqual(self.names("gemini", "groq"), ["gemini", "groq", "groq-2", "mistral"])

    def test_unknown_or_missing_choice_is_ignored(self):
        self.assertEqual(self.names("xyz", "nada"), ["groq", "groq-2", "gemini", "mistral"])


class HyprlandWindow(unittest.TestCase):
    """hyprwin con un «hyprctl» falso: guarda el estado de una ventana y obedece (o no) a los comandos."""

    def setUp(self):
        from nova.system import hyprwin
        self.h = hyprwin
        self._saved = (hyprwin._run, hyprwin.time.sleep, hyprwin._wait_size, hyprwin.LOG, hyprwin.available)
        hyprwin.time.sleep = lambda s: None
        orig = hyprwin._wait_size
        hyprwin._wait_size = lambda w, h, timeout=0.05: orig(w, h, timeout)       # que las pruebas no esperen los 2,5 s reales
        hyprwin.LOG = tmpdir() / "mini-debug.log"
        self.win = {"address": "0xabc", "class": "asistente", "floating": False, "size": [900, 700], "at": [10, 20], "monitor": 0}
        self.mons = [{"id": 0, "x": 0, "y": 0, "width": 3840, "height": 2160, "scale": 2.0, "focused": True}]
        self.calls, self.obey, self.replies, self.size_script = [], True, {}, []
        self.sels, self.lua_hyprland = [], None
        self.version = "Hyprland 0.57.2 built from branch v0.57.2"      # 0.55+ solo entiende Lua; antes, solo la sintaxis clásica
        hyprwin._mode["lua"] = None

        def fake(cmd, timeout=3):
            self.calls.append(cmd[1:])
            if cmd[1] == "clients":
                if self.size_script:                                      # la ventana «se anima»: devuelve tamaños intermedios
                    self.win["size"] = self.size_script.pop(0) if len(self.size_script) > 1 else self.size_script[0]
                return json.dumps([self.win])
            if cmd[1] == "monitors":
                return json.dumps(self.mons)
            if cmd[1] == "version":
                return self.version
            if cmd[1] == "dispatch":
                v = re.search(r"Hyprland\s+v?(\d+)\.(\d+)", self.version)
                lua_hyprland = self.lua_hyprland if self.lua_hyprland is not None else bool(v and int(v.group(2)) >= 55)
                if len(cmd) == 3 and lua_hyprland and cmd[2].startswith("hl.dsp.") and not cmd[2].startswith("hl.dsp.window.float(") \
                        and not cmd[2].startswith(("hl.dsp.window.resize(", "hl.dsp.window.move(", "hl.dsp.window.fullscreen")):
                    return "ok"                                           # otras órdenes Lua (workspace, focus…): aceptadas
                if len(cmd) == 3:                                         # Lua: hyprctl dispatch 'hl.dsp.window.resize({ … })'
                    m = re.fullmatch(r"hl\.dsp\.window\.(float|resize|move|fullscreen_state|fullscreen)\(\{ (.*) \}\)", cmd[2])
                    if not lua_hyprland or not m:
                        return "Invalid dispatcher"
                    kind, body = m.groups()
                    kv = dict(re.findall(r'(\w+) = ("[^"]*"|-?\d+)', body))
                    kv = {k: v.strip('"') for k, v in kv.items()}
                    name = {"float": "setfloating" if kv.get("action") == "set" else "settiled",
                            "resize": "resizewindowpixel", "move": "movewindowpixel", "fullscreen_state": "fullscreenstate",
                            "fullscreen": "fullscreen_set" if kv.get("action") == "set" else "fullscreen_unset"}[kind]
                    fs_to = 0 if name in ("fullscreenstate", "fullscreen_unset") else 1 if kv.get("mode") == "maximized" else 2
                    xy = [int(kv["x"]), int(kv["y"])] if "x" in kv else None
                    sel = kv["window"]
                else:                                                     # clásica: hyprctl dispatch resizewindowpixel 'exact 380 330,address:0xabc'
                    if lua_hyprland:                                      # lo que le pasó al usuario: «')' expected near 'address'»
                        raise RuntimeError(f"error: 3 [string \"return hl.dispatch({cmd[2]} {cmd[3]})\"]:1: ')' expected near 'address'")
                    name, arg = cmd[2], cmd[3]
                    fs_to = 0 if name == "fullscreenstate" or "unset" in arg else (2 if arg.split()[0] == "0" else 1)
                    if name == "fullscreen":
                        name = "fullscreen_unset" if "unset" in arg else "fullscreen_set"
                    sel = arg.split(",")[-1]
                    xy = [int(v) for v in arg.split(",")[0].split()[1:]] if name in ("resizewindowpixel", "movewindowpixel") else None
                self.sels.append(sel)
                if name in self.replies:
                    return self.replies[name]
                if name in ("resizewindowpixel", "movewindowpixel") and self.win.get("fullscreen"):
                    return "warning: =[C]:-1: Window is fullscreen"        # lo que contesta Hyprland 0.55+ y NO aplica el cambio
                if self.obey:
                    if name in ("fullscreenstate", "fullscreen_unset", "fullscreen_set"):
                        self.win["fullscreen"] = fs_to
                    elif name == "setfloating":
                        self.win["floating"] = True
                    elif name == "settiled":
                        self.win["floating"] = False
                    elif name == "resizewindowpixel":
                        self.win["size"] = xy
                    elif name == "movewindowpixel":
                        self.win["at"] = xy
                return "ok"
            return ""
        hyprwin._run = fake

    def tearDown(self):
        self.h._run, self.h.time.sleep, self.h._wait_size, self.h.LOG, self.h.available = self._saved

    def test_enter_makes_it_floating_sizes_and_places_top_right(self):
        r = self.h.enter(380, 330)
        self.assertTrue(r["ok"])
        self.assertEqual(r["state"], {"address": "0xabc", "floating": False, "size": [900, 700], "at": [10, 20], "fullscreen": 0})
        self.assertEqual((self.win["floating"], self.win["size"]), (True, [380, 330]))
        self.assertEqual(self.win["at"], [1920 - 380 - 24, 64])      # monitor 3840 px a escala 2 = 1920 lógicos
        steps = [c[1] for c in self.calls if c[0] == "dispatch"]
        self.assertEqual([x.split("(")[0] for x in steps], ["hl.dsp.window.float", "hl.dsp.window.resize", "hl.dsp.window.move"])
        self.assertTrue(all(x.startswith("hl.dsp.") for x in steps))                              # Lua, no «setfloating address:…»
        self.assertEqual(set(self.sels), {"address:0xabc"})                                       # por dirección, no por clase

    def test_leave_restores_tiled_or_floating_geometry(self):
        r = self.h.enter(380, 330)
        self.assertTrue(self.h.leave(r["state"]))
        self.assertFalse(self.win["floating"])
        self.win.update(floating=True, size=[500, 400], at=[100, 100])
        r = self.h.enter(380, 330)
        self.assertTrue(self.h.leave(r["state"]))
        self.assertEqual((self.win["floating"], self.win["size"], self.win["at"]), (True, [500, 400], [100, 100]))

    def test_resize_animation_is_waited_for_not_judged_halfway(self):
        """Hyprland anima el cambio de tamaño: leer una sola vez a medias daba falsos fallos."""
        self.obey = False
        self.size_script = [[900, 700], [640, 520], [450, 380], [380, 330]]
        r = self.h.enter(380, 330)
        self.assertTrue(r["ok"])

    def test_not_applied_is_detected_and_reverted(self):
        self.obey = False
        r = self.h.enter(380, 330)
        self.assertEqual((r["ok"], r["reason"], r["got"]), (False, "not_applied", [900, 700]))

    def test_hyprland_refusing_a_command_is_reported_not_swallowed(self):
        """Hyprland contesta «ok» si acepta el dispatch; otra cosa (aunque el código de salida sea 0) es un error."""
        self.replies["setfloating"] = "Invalid dispatcher"      # (en Lua el fallo trae «error»/«expected…»; aquí cualquier rechazo)
        self.replies["setfloating"] = "error: Invalid dispatcher"
        r = self.h.enter(380, 330)
        self.assertEqual((r["ok"], r["reason"]), (False, "error"))
        self.assertIn("Invalid dispatcher", r["detail"])
        log = self.h.LOG.read_text(encoding="utf-8")
        self.assertIn("Invalid dispatcher", log)                       # y queda escrito donde se puede leer

    def test_every_step_is_logged_to_the_console_and_a_file(self):
        import contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.h.enter(380, 330)
        for text in (out.getvalue(), self.h.LOG.read_text(encoding="utf-8")):
            self.assertIn("pedido: 380×330", text)
            self.assertIn("hyprctl dispatch hl.dsp.window.resize({ x = 380, y = 330, window = \"address:0xabc\" })", text)
            self.assertIn("listo: la ventana mide", text)

    def test_hyprland_055_lua_syntax_is_what_gets_sent(self):
        """Hyprland 0.55+ evalúa `hyprctl dispatch` como Lua: «setfloating address:…» daba «')' expected near 'address'»."""
        r = self.h.enter(380, 330)
        self.assertTrue(r["ok"])
        self.assertIn('hl.dsp.window.float({ action = "set", window = "address:0xabc" })', [c[1] for c in self.calls if c[0] == "dispatch"])
        self.assertTrue(self.h.leave(r["state"]))                      # y salir también (antes: «no pude devolver la ventana»)
        self.assertFalse(self.win["floating"])
        self.assertIn('hl.dsp.window.float({ action = "unset", window = "address:0xabc" })', [c[1] for c in self.calls if c[0] == "dispatch"])

    def test_older_hyprland_still_gets_the_classic_syntax(self):
        self.version = "Hyprland 0.54.3 built from branch v0.54.3"
        r = self.h.enter(380, 330)
        self.assertTrue(r["ok"])
        steps = [c[1] for c in self.calls if c[0] == "dispatch"]
        self.assertEqual(steps, ["setfloating", "resizewindowpixel", "movewindowpixel"])
        self.assertTrue(self.h.leave(r["state"]))
        self.assertFalse(self.win["floating"])

    def test_unreadable_version_tries_lua_then_falls_back_to_classic(self):
        self.version = "dev build"                                      # sin «Hyprland X.Y»: no se puede saber cuál habla
        self.lua_hyprland = True
        self.assertTrue(self.h.enter(380, 330)["ok"])
        self.assertTrue(self.h._mode["lua"])                            # funcionó Lua: se recuerda
        self.win.update(floating=False, size=[900, 700])
        self.h._mode["lua"], self.lua_hyprland, self.calls[:] = None, False, []
        self.assertTrue(self.h.enter(380, 330)["ok"])                   # un Hyprland viejo: Lua falla, la clásica funciona
        self.assertFalse(self.h._mode["lua"])
        steps = [c[1] for c in self.calls if c[0] == "dispatch"]
        self.assertTrue(steps[0].startswith("hl.dsp.") and "setfloating" in steps)

    def test_other_tools_use_the_same_compat_layer(self):
        """tools.hypr() / apps.launch() también llamaban a «hyprctl dispatch workspace 3», que 0.55+ rechaza."""
        self.h.dispatch("workspace", 3)
        self.h.dispatch("killactive")
        self.h.dispatch("movefocus", "l")
        sent = [c[1] for c in self.calls if c[0] == "dispatch" and len(c) == 2]
        self.assertEqual(sent, ['hl.dsp.focus({ workspace = "3" })', "hl.dsp.window.close()", 'hl.dsp.focus({ direction = "left" })'])

    def test_fullscreen_window_is_unfullscreened_first_and_restored_after(self):
        """Caso real (log del usuario): «Window is fullscreen» en resize y move; Hyprland no deja encogerla hasta quitarlo."""
        self.win["fullscreen"] = 2
        r = self.h.enter(380, 330)
        self.assertTrue(r["ok"], r)
        self.assertEqual((self.win["floating"], self.win["size"], self.win["fullscreen"]), (True, [380, 330], 0))
        self.assertEqual(r["state"]["fullscreen"], 2)
        self.assertTrue(self.h.leave(r["state"]))
        self.assertEqual((self.win["floating"], self.win["fullscreen"]), (False, 2))      # como estaba: en pantalla completa

    def test_maximized_window_is_restored_as_maximized(self):
        self.win["fullscreen"] = 1
        r = self.h.enter(380, 330)
        self.assertTrue(r["ok"])
        self.assertTrue(self.h.leave(r["state"]))
        self.assertEqual(self.win["fullscreen"], 1)

    def test_fullscreen_that_will_not_go_away_is_reported_with_hyprlands_words(self):
        self.win["fullscreen"] = 2
        self.replies["fullscreenstate"] = "ok"                           # dice ok pero no la quita
        self.replies["fullscreen_unset"] = "ok"
        r = self.h.enter(380, 330)
        self.assertEqual((r["ok"], r["reason"]), (False, "error"))
        self.assertIn("fullscreen", r["detail"])

    def test_older_hyprland_fullscreen_uses_classic_syntax(self):
        self.version = "Hyprland 0.54.3 built from branch v0.54.3"
        self.win["fullscreen"] = 2
        r = self.h.enter(380, 330)
        self.assertTrue(r["ok"], r)
        self.assertTrue(self.h.leave(r["state"]))
        self.assertEqual(self.win["fullscreen"], 2)

    def test_tolerates_json_without_the_usual_fields(self):
        self.win = {"address": "0xabc", "class": "asistente", "pid": os.getpid()}      # sin size, at ni floating
        self.mons = [{"id": 0, "focused": True}]                                         # sin width/height
        r = self.h.enter(380, 330)
        self.assertTrue(r["ok"])                                                          # no puede comprobar, pero no se cae
        self.assertEqual(r["state"]["floating"], False)
        self.assertIn("no la muevo", self.h.LOG.read_text(encoding="utf-8"))

    def test_no_client_lists_what_hyprland_does_see(self):
        self.win["class"], self.win["title"] = "kitty", "terminal"
        r = self.h.enter(380, 330, wait_client=0)
        self.assertEqual(r["reason"], "no_client")
        self.assertIn("kitty", r["seen"][0])
        self.assertIn("kitty", self.h.LOG.read_text(encoding="utf-8"))

    def test_hyprctl_failures_are_errors_with_a_reason(self):
        self.h._run = lambda cmd, timeout=3: (_ for _ in ()).throw(RuntimeError("hyprctl roto"))
        self.assertEqual(self.h.enter(380, 330, wait_client=0)["reason"], "no_client")   # sin hyprctl no hay cliente que ver

    def test_available_by_env_or_by_hyprctl_answering(self):
        which = self.h.shutil.which
        try:
            self.h.shutil.which = lambda p: None
            self.assertFalse(self.h.available())
            self.h.shutil.which = lambda p: "/usr/bin/hyprctl"
            old = os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
            self.assertTrue(self.h.available())                      # sin variable pero hyprctl contesta: vale
            self.h._run = lambda cmd, timeout=3: (_ for _ in ()).throw(RuntimeError("sin instancia"))
            self.assertFalse(self.h.available())
            os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "abc"
            self.assertTrue(self.h.available())
            if old is None:
                os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE")
            else:
                os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = old
        finally:
            self.h.shutil.which = which

    def test_initial_class_also_matches(self):
        self.win.update(**{"class": "", "initialClass": "Asistente"})
        self.assertIsNotNone(self.h.find_client())

    def test_window_is_found_by_pid_even_when_the_class_is_something_else(self):
        """Caso real: el escritorio anuncia la ventana con otra clase (p. ej. «python3») y buscar «asistente» no la encontraba."""
        self.win.update(**{"class": "python3", "initialClass": "python3", "title": "otra cosa", "pid": os.getpid()})
        self.assertEqual(self.h.find_client()["address"], "0xabc")
        r = self.h.enter(380, 330)
        self.assertTrue(r["ok"])

    def test_other_windows_are_not_mistaken_for_ours_and_listing_marks_ours(self):
        other = {"address": "0xdef", "class": "firefox", "title": "Nova - buscador", "pid": os.getpid() + 1, "floating": False,
                 "size": [800, 600], "at": [0, 0], "monitor": 0}
        self.win.update(**{"class": "python3", "title": "Nova", "pid": os.getpid()})
        clients = [other, self.win]
        self.h._run = lambda cmd, timeout=3: json.dumps(clients if cmd[1] == "clients" else self.mons)
        self.assertEqual(self.h.find_client()["address"], "0xabc")               # el PID manda: no la de Firefox con «Nova» en el título
        marked = [ln for ln in self.h.describe_clients() if ln.startswith("→")]
        self.assertEqual(len(marked), 1)
        self.assertIn("python3", marked[0])
        self.win.update(pid=1)                                                    # sin PID ni clase: queda el título exacto
        self.assertEqual(self.h.find_client()["address"], "0xabc")
        self.win.update(title="Otra")
        self.assertIsNone(self.h.find_client())

    def test_vision_masks_our_window_by_pid_too(self):
        from nova.system import vision
        self.assertTrue(vision._is_own({"pid": os.getpid(), "class": "lo-que-sea"}))
        self.assertTrue(vision._is_own({"pid": 1, "class": "asistente"}))
        self.assertFalse(vision._is_own({"pid": os.getpid() + 1, "class": "kitty"}))


class WindowFlows(QtCase):
    def window(self, setup=False, force_wizard=False):
        from nova.ui.gui import AssistantWindow, QtUI

        class E:
            assistant = speaker = None
            def __getattr__(self, n): return lambda *a, **k: None
        self.ui = QtUI()
        w = AssistantWindow(self.ui, E(), setup=setup, force_wizard=force_wizard)
        w.resize(410, 800)
        w.show()
        self.spin(0.5)
        return w

    def test_wizard_opens_in_setup_mode_and_walks_all_steps(self):
        w = self.window(setup=True)
        self.assertIsNotNone(w._wizard)
        self.assertFalse(w.tabs.isVisible())
        wz = w._wizard
        titles = []
        for i in range(len(wz.STEPS)):
            wz.go(i)
            titles.append(wz.title.text())
        self.assertEqual(len(set(titles)), 7)                          # el paso «¿Cuál usa primero?» se salta: aún no hay dos claves
        self.assertEqual(wz.next.label, "Empezar")                    # sin cambios que reiniciar
        wz._need_restart()
        wz.go(wz.DONE)
        self.assertEqual(wz.next.label, "Reiniciar y empezar")
        restarted = []
        self.settings_ui.appctl.restart = lambda engine=None: restarted.append(1)
        wz.advance()
        self.spin(0.4, until=lambda: restarted)
        self.assertEqual(restarted, [1])
        self.assertTrue(uiprefs.get("onboarded"))
        self.assertIsNone(w._wizard)
        self.assertTrue(w.tabs.isVisible())

    def test_wizard_next_saves_the_step_and_skip_does_not(self):
        w = self.window(setup=True)
        wz = w._wizard
        self.settings_ui.check_groq_key = lambda k: 9
        key_sec = wz.step_sections[0][0]
        key_sec.groq.setText("gsk_nueva9999_larga12345")
        wz.advance()                                                   # Siguiente: valida, guarda y avanza
        self.spin(until=lambda: wz.stack.currentIndex() == wz.MIC)     # solo hay una clave: el paso de «orden de APIs» se salta
        self.assertEqual((wz.stack.currentIndex(), envfile.read()["GROQ_API_KEY"]), (wz.MIC, "gsk_nueva9999_larga12345"))
        voice_sec = wz.step_sections[wz.VOICE][0]
        voice_sec.combo.setCurrentIndex(voice_sec.combo.count() - 1)   # una voz por descargar
        wz.go(wz.VOICE)
        wz.skip.click()                                                # Omitir: no guarda lo de ese paso
        self.assertEqual(wz.stack.currentIndex(), wz.CITY)
        self.assertNotIn("es_MX", envfile.read().get("PIPER_MODEL", ""))

    def test_wizard_blocks_advance_if_a_step_fails(self):
        w = self.window(setup=True)
        wz = w._wizard
        self.settings_ui.check_groq_key = lambda k: (_ for _ in ()).throw(OSError("sin red"))
        wz.step_sections[0][0].groq.setText("gsk_x1234567890abcdef")
        wz.advance()
        self.spin(0.4)
        self.assertEqual(wz.stack.currentIndex(), 0)
        self.assertTrue(wz.next.isEnabled())

    def test_wizard_not_forced_for_existing_users_and_can_be_repeated(self):
        config.GROQ_API_KEY = "gsk_x"
        w = self.window()
        self.assertIsNone(w._wizard)
        w.settings.wizard_requested.emit()
        self.spin(0.2)
        self.assertIsNotNone(w._wizard)
        wz = w._wizard
        for _ in range(7):                                              # siete pasos visibles: con una sola clave no sale el de «orden de APIs»
            wz.advance()
        self.spin(0.3)
        self.assertIsNone(w._wizard)

    def test_setup_flag_opens_the_wizard_even_with_keys(self):
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True)
        self.assertIsNone(self.window()._wizard)
        w = self.window(force_wizard=True)                              # ./run.sh --setup
        self.assertIsNotNone(w._wizard)
        self.assertEqual(w._wizard.stack.currentIndex(), 0)

    def test_tabs_work_inside_settings_with_prompt_only_when_needed(self):
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True)
        w = self.window()
        w.open_settings()
        self.assertEqual(w.stack.currentIndex(), w.PAGE_SETTINGS)
        self.assertTrue(w.tabs.isEnabled())                              # ya no hace falta pulsar «Listo» para cambiar de pestaña
        w.tabs.select(1)                                                 # sin cambios: cambia directamente
        self.assertEqual((w.stack.currentIndex(), w.tabs.cur), (1, 1))
        w.open_settings()
        w.settings.options.boxes["WATCH"].setChecked(False)
        w.tabs.select(2)                                                 # con cambios: pregunta y no cambia todavía
        self.assertEqual(w.stack.currentIndex(), w.PAGE_SETTINGS)
        self.assertTrue(w.settings.leave_bar.isVisible())
        self.assertEqual(w.tabs.cur, 2)
        w.settings.leave_bar.stay.click()                                # seguir editando: la pestaña marcada vuelve a la anterior
        self.assertEqual((w.stack.currentIndex(), w.tabs.cur), (w.PAGE_SETTINGS, 1))
        w.tabs.select(3)
        w.settings.leave_bar.save.click()                                # guardar y cambiar
        self.spin(until=lambda: w.stack.currentIndex() == 3)
        self.assertEqual((w.stack.currentIndex(), w.tabs.cur), (3, 3))
        self.assertEqual(envfile.read()["WATCH"], "0")
        w.open_settings()
        w.settings.options.boxes["WATCH"].setChecked(True)
        w.tabs.select(0)
        w.settings.leave_bar.discard.click()                             # descartar y cambiar
        self.assertEqual((w.stack.currentIndex(), w.tabs.cur), (0, 0))
        self.assertEqual(envfile.read()["WATCH"], "0")

    def test_clicking_the_current_tab_also_leaves_settings(self):
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True)
        w = self.window()
        w.open_settings()
        w.tabs.reselected.emit(0)                                        # clic en «Chat» estando ya marcada
        self.assertEqual(w.stack.currentIndex(), 0)

    def test_settings_open_close_and_restart_banner(self):
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True)
        w = self.window()
        w.open_settings()
        self.assertFalse(w.settings.banner.isVisible())
        w.settings.options.boxes["WATCH"].setChecked(False)
        w.settings.save_btn.click()
        self.spin(0.2)
        self.assertTrue(w.settings.banner.isVisible())
        w.close_settings()
        self.assertEqual(w.stack.currentIndex(), 0)

    def test_mini_button_follows_the_option(self):
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True)
        w = self.window()
        self.assertTrue(w.btn_mini.isVisible())
        w.open_settings()
        w.settings.options.boxes["mini_enabled"].setChecked(False)
        w.settings.save_btn.click()
        self.spin(0.2)
        self.assertFalse(w.btn_mini.isVisible())

    def test_mini_mode_outside_hyprland_resizes_with_qt(self):
        from nova.ui import gui
        gui.hyprwin.available = lambda: False
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True)
        w = self.window()
        full = (w.width(), w.height())
        w.set_mini(True)
        self.spin(0.3)
        self.assertEqual((w.width(), w.height()), w.MINI_SIZE)
        self.assertTrue(w.sub.isVisible())
        self.assertFalse(w.tabs.isVisible() or w.stack.isVisible() or w.inputbox.isVisible())
        self.assertTrue(uiprefs.get("mini"))
        self.ui.user("¿Qué hora es?")
        self.ui.token("Son las ")
        self.ui.token("diez <b>y media</b>.")
        self.spin(0.4)
        self.assertEqual(w.sub.user, "¿Qué hora es?")
        self.assertIn("diez", w.sub.html)
        self.assertNotIn("<b>y media</b>", w.sub.html)                   # el texto se escapa: no se interpreta como HTML
        self.assertGreater(w.sub.alpha, 0.5)
        self.assertIsNone(w.sub.graphicsEffect())                        # sin efectos gráficos (rompen el dibujo con ventanas translúcidas)
        self.ui.reply_done()
        self.spin(0.1)
        self.assertTrue(w.sub.timer.isActive())                          # se desvanecerá sola
        w.set_mini(False)
        self.spin(0.3)
        self.assertAlmostEqual(w.width(), full[0], delta=2)
        self.assertEqual(w.height(), full[1])
        self.assertTrue(w.tabs.isVisible() and w.stack.isVisible())
        self.assertFalse(w.sub.isVisible())
        self.assertFalse(uiprefs.get("mini"))

    def test_mini_in_hyprland_success_then_leave(self):
        from nova.ui import gui
        calls = []
        state = {"address": "0x1", "floating": False, "size": [900, 700], "at": [0, 0]}
        gui.hyprwin.available = lambda: True
        gui.hyprwin.enter = lambda w, h, **k: (calls.append(("enter", w, h)), {"ok": True, "state": state})[1]
        gui.hyprwin.leave = lambda st: (calls.append(("leave", st["address"])), True)[1]
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True)
        w = self.window()
        w.set_mini(True)
        self.spin(until=lambda: not w._mini_busy)
        self.assertEqual((w.mini, calls, uiprefs.get("mini")), (True, [("enter", 380, 330)], True))
        self.assertTrue(w.sub.isVisible() and not w.tabs.isVisible())
        w.set_mini(False)
        self.spin(until=lambda: not w._mini_busy)
        self.assertEqual((w.mini, calls[-1], uiprefs.get("mini")), (False, ("leave", "0x1"), False))
        self.assertTrue(w.tabs.isVisible() and w.stack.isVisible())

    def test_mini_that_hyprland_does_not_apply_never_removes_the_button(self):
        from nova.ui import gui
        gui.hyprwin.available = lambda: True
        gui.hyprwin.enter = lambda w, h, **k: {"ok": False, "reason": "not_applied", "got": [900, 700], "wanted": [w, h]}
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True)
        w = self.window()
        toasts = []
        w.show_toast = toasts.append
        for attempt in (1, 2, 3, 4):
            w.set_mini(True)
            self.spin(0.8, until=lambda: not w._mini_busy and not w.mini)
            self.assertFalse(w.mini)                                     # la interfaz vuelve a como estaba cada vez
            self.assertTrue(w.tabs.isVisible() and w.stack.isVisible() and not w.sub.isVisible())
            self.assertTrue(w.btn_mini.isVisible())                      # el botón nunca se quita solo
            self.assertIn("diagnóstico", toasts[-1])                     # y el aviso dice cómo reunir datos del fallo
        self.assertNotEqual(uiprefs.get("mini_enabled"), False)
        self.assertEqual(uiprefs.get("mini_fails"), 4)

    def test_a_success_resets_the_failure_count(self):
        from nova.ui import gui
        gui.hyprwin.available = lambda: True
        results = [{"ok": False, "reason": "not_applied"}, {"ok": True, "state": {"address": "0x1", "floating": False, "size": [1, 1], "at": [0, 0]}}]
        gui.hyprwin.enter = lambda w, h, **k: results.pop(0)
        gui.hyprwin.leave = lambda st: True
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True)
        w = self.window()
        w.show_toast = lambda m: None
        w.set_mini(True)
        self.spin(0.8, until=lambda: not w._mini_busy and not w.mini)
        self.assertEqual(uiprefs.get("mini_fails"), 1)
        w.set_mini(True)
        self.spin(0.8, until=lambda: not w._mini_busy and w.mini)
        self.assertEqual((w.mini, uiprefs.get("mini_fails")), (True, 0))

    def test_errors_and_missing_window_say_what_happened(self):
        from nova.ui import gui
        gui.hyprwin.available = lambda: True
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True)
        w = self.window()
        toasts = []
        w.show_toast = toasts.append
        gui.hyprwin.enter = lambda w_, h, **k: {"ok": False, "reason": "error", "detail": "RuntimeError: Hyprland respondió «Invalid dispatcher» a setfloating"}
        w.set_mini(True)
        self.spin(0.8, until=lambda: toasts)
        self.assertIn("Invalid dispatcher", toasts[-1])                  # el motivo real, no un genérico «no encuentro la ventana»
        self.assertNotIn("no encuentro", toasts[-1].lower())
        self.spin(0.3, until=lambda: not w._mini_busy)
        gui.hyprwin.enter = lambda w_, h, **k: (_ for _ in ()).throw(KeyError("size"))     # un fallo inesperado tampoco se traga
        w.set_mini(True)
        self.spin(0.8, until=lambda: len(toasts) == 2)
        self.assertIn("KeyError", toasts[-1])
        self.assertNotEqual(uiprefs.get("mini_enabled"), False)

    def test_mini_without_window_found_cancels_but_stays_available(self):
        from nova.ui import gui
        gui.hyprwin.available = lambda: True
        gui.hyprwin.enter = lambda w, h, **k: {"ok": False, "reason": "no_client"}
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True)
        w = self.window()
        w.set_mini(True)
        self.spin(until=lambda: not w._mini_busy)
        self.assertFalse(w.mini)
        self.assertNotEqual(uiprefs.get("mini_enabled"), False)          # no encontrar la ventana no es razón para quitar la función
        self.assertTrue(w.btn_mini.isVisible())

    def test_mini_remembered_between_runs_outside_hyprland(self):
        from nova.ui import gui
        gui.hyprwin.available = lambda: False
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True, mini=True)
        w = self.window()
        self.spin(0.3)
        self.assertTrue(w.mini)

    def test_mini_status_pill_is_bigger_and_says_what_to_do(self):
        from nova.ui import gui
        gui.hyprwin.available = lambda: False
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True)
        w = self.window()
        self.ui.state("idle")
        self.spin(0.1)
        normal_h = w.pill.height()
        self.assertEqual(w.pill.text, "En espera")
        w.set_mini(True)
        self.spin(0.3)
        self.assertEqual(w.pill.text, f"Di «{config.WAKE_WORDS[0]}»")            # en mini dice qué hacer, no solo qué pasa
        self.assertGreater(w.pill.height(), normal_h)
        self.ui.state("hearing")
        self.spin(0.1)
        self.assertEqual(w.pill.text, "Escuchando…")
        w.set_mini(False)
        self.spin(0.3)
        self.assertEqual((w.pill.text, w.pill.height()), ("Escuchando…", normal_h))

    # ───────────── actualizaciones ─────────────
    def _updates_setup(self, state="available"):
        from nova.core import updater
        saved = (updater.check, updater.apply)
        self.addCleanup(lambda: (setattr(updater, "check", saved[0]), setattr(updater, "apply", saved[1])))
        uiprefs.set(onboarded=True)                                                    # sin el asistente de primer uso abierto
        self.calls = {"check": 0, "apply": 0}
        self.info = updater.Info(state, message="Hay 2 cambios nuevos.", behind=2, local="aaa1111", remote="bbb2222", remote_full="b" * 40, branch="main",
                                 commits=["arreglo el modo mini", "añado el logo"])

        def check(*a, **k):
            self.calls["check"] += 1
            return self.info

        def apply(*a, **k):
            self.calls["apply"] += 1
            return updater.Result(True, "Actualizada (aaa1111 → bbb2222).", "aaa1111", "bbb2222")
        updater.check, updater.apply = check, apply
        return updater

    def test_update_banner_offers_applies_and_offers_a_restart(self):
        updater = self._updates_setup()
        gui_restart = []
        import nova.core.appctl as appctl
        self.settings_ui.appctl.restart = lambda engine=None: gui_restart.append(1)
        w = self.window()
        w.show_update(self.info)
        self.assertTrue(w.update_box.isVisible())
        self.assertIn("2 cambios nuevos", w.update_lbl.text())
        self.assertIn("arreglo el modo mini", w.update_lbl.text())
        self.assertEqual((w.update_yes.label, w.update_no.label), ("Actualizar", "Ahora no"))
        w.update_yes.click()
        self.spin(2, until=lambda: w.update_state == "restart")
        self.assertEqual(self.calls["apply"], 1)                                       # solo se actualiza al pulsar el botón
        self.assertEqual(w.update_state, "restart")
        self.assertIn("Reinicia Nova", w.update_lbl.text())
        self.assertEqual(w.update_yes.label, "Reiniciar ahora")
        w.update_yes.click()
        self.assertEqual(gui_restart, [1])

    def test_not_now_silences_that_commit_but_a_newer_one_asks_again(self):
        updater = self._updates_setup()
        w = self.window()
        w.show_update(self.info)
        w.update_no.click()
        self.assertFalse(w.update_box.isVisible())
        self.assertEqual(self.calls["apply"], 0)
        w.auto_update_check()
        self.spin(1, until=lambda: not w.update_busy)
        self.assertFalse(w.update_box.isVisible())                                     # el mismo commit: no insiste
        uiprefs.set(update_checked=0)
        self.info.remote_full = "c" * 40
        w.auto_update_check()
        self.spin(1, until=lambda: w.update_box.isVisible())
        self.assertTrue(w.update_box.isVisible())                                      # uno más nuevo: vuelve a avisar

    def test_auto_check_respects_the_setting_the_schedule_and_the_wizard(self):
        self._updates_setup()
        w = self.window()
        uiprefs.set(update_auto=False)
        w.auto_update_check()
        self.spin(0.3)
        self.assertEqual(self.calls["check"], 0)                                       # apagado en Ajustes
        uiprefs.set(update_auto=True, update_checked=time.time())
        w.auto_update_check()
        self.spin(0.3)
        self.assertEqual(self.calls["check"], 0)                                       # todavía no toca
        uiprefs.set(update_checked=0)
        w.auto_update_check()
        self.spin(1, until=lambda: w.update_box.isVisible())
        self.assertEqual(self.calls["check"], 1)
        self.assertTrue(w.update_box.isVisible())
        w2 = self.window(setup=True)
        uiprefs.set(update_checked=0)
        n = self.calls["check"]
        w2.auto_update_check()
        self.spin(0.3)
        self.assertEqual(self.calls["check"], n)                                       # durante el asistente de primer uso no molesta

    def test_up_to_date_or_error_never_shows_the_banner(self):
        for state in ("up_to_date", "error", "not_git", "ahead"):
            updater = self._updates_setup(state)
            w = self.window()
            uiprefs.set(update_checked=0)
            w.auto_update_check()
            self.spin(0.4, until=lambda: w.update_box.isVisible())
            self.assertFalse(w.update_box.isVisible(), state)

    def test_a_failed_update_shows_the_reason_and_only_offers_to_close(self):
        updater = self._updates_setup()
        updater.apply = lambda *a, **k: updater.Result(False, "Hay cambios tuyos sin guardar en main.py.")
        w = self.window()
        w.show_update(self.info)
        w.update_yes.click()
        self.spin(2, until=lambda: w.update_state == "error")
        self.assertIn("cambios tuyos sin guardar", w.update_lbl.text())
        self.assertEqual((w.update_state, w.update_yes.isVisible(), w.update_no.label), ("error", False, "Cerrar"))
        w.update_no.click()
        self.assertFalse(w.update_box.isVisible())

    def test_mini_mode_hides_the_banner_and_gives_it_back_afterwards(self):
        from nova.ui import gui
        gui.hyprwin.available = lambda: False
        self._updates_setup()
        w = self.window()
        w.set_mini(True)
        self.spin(0.4)
        toasts = []
        w.show_toast = toasts.append
        w.show_update(self.info)
        self.assertFalse(w.update_box.isVisible())
        self.assertIn("actualización", toasts[-1])                                     # en mini solo un aviso breve
        w.set_mini(False)
        self.spin(0.4)
        self.assertTrue(w.update_box.isVisible())

    def test_settings_section_searches_updates_and_shows_what_is_new(self):
        updater = self._updates_setup()
        w = self.window()
        sec = w.settings.updates
        sec.search()
        self.spin(1.5, until=lambda: sec.go.isVisible() or "Hay" in sec.status.text())
        self.assertIn("2 cambios nuevos", sec.status.text())
        self.assertIn("añado el logo", sec.news.text())
        self.assertFalse(sec.go.isHidden() is True)
        self.assertTrue(w.update_box.isVisible() or w.update_pending)                  # y la ventana principal también lo ofrece
        self.info = updater.Info("up_to_date", message="Nova está al día.")
        sec.search()
        self.spin(1.5, until=lambda: "al día" in sec.status.text())
        self.assertIn("al día", sec.status.text())
        self.assertTrue(sec.go.isHidden())
        self.info = updater.Info("not_git", message="Esta copia de Nova no es un clon de git.")
        sec.search()
        self.spin(1.5, until=lambda: "clon" in sec.status.text())
        self.assertIn("clon de git", sec.status.text())

    def test_settings_section_applies_and_asks_for_a_restart(self):
        self._updates_setup()
        w = self.window()
        sec = w.settings.updates
        asked = []
        sec.needs_restart.connect(lambda: asked.append(1))
        sec.search()
        self.spin(1.5, until=lambda: not sec.go.isHidden())
        sec.go.click()
        self.spin(2, until=lambda: asked)
        self.assertEqual(self.calls["apply"], 1)
        self.assertEqual(asked, [1])
        self.assertIn("Reinicia Nova", sec.status.text())

    def test_settings_toggle_turns_the_automatic_notice_off_and_back_on(self):
        w = self.window()
        sec = w.settings.updates
        self.assertTrue(sec.auto.isChecked())
        sec.auto.setChecked(False)
        self.assertEqual(uiprefs.get("update_auto"), False)
        sec.auto.setChecked(True)
        self.assertEqual(uiprefs.get("update_auto"), True)

    def test_mini_not_restored_if_the_option_was_turned_off(self):
        from nova.ui import gui
        gui.hyprwin.available = lambda: False
        config.GROQ_API_KEY = "gsk_x"
        uiprefs.set(onboarded=True, mini=True, mini_enabled=False)
        w = self.window()
        self.spin(0.3)
        self.assertFalse(w.mini)

    def test_subtitle_tail_is_trimmed_for_long_replies(self):
        from nova.ui.gui import SubtitleBar
        s = SubtitleBar()
        s.on_user("pregunta")
        s.on_token("palabra " * 100)
        self.assertIn("…", s.html)
        self.assertLess(len(s.html), 700)


class RedesignLayout(QtCase):
    """El rediseño: navegación abajo, cabeceras iguales en cada página, estados vacíos con icono y subtítulos en tarjeta."""
    window = WindowFlows.window

    def test_navigation_bar_sits_below_the_content_and_the_input(self):
        uiprefs.set(onboarded=True)                                                   # sin esto se abre el asistente de primer uso, que oculta la barra
        w = self.window()
        self.assertGreater(w.tabs.mapTo(w, w.tabs.rect().topLeft()).y(), w.stack.mapTo(w, w.stack.rect().bottomLeft()).y())
        self.assertGreater(w.tabs.y(), w.inputbox.y())
        self.assertGreaterEqual(w.tabs.width() // len(w.TABS), 54)                    # cada destino (son siete) tiene sitio para el icono y su nombre
        self.assertLess(w.orb.height() + 0, w.ORB_BIG + 1)

    def test_every_page_has_the_same_kind_of_header(self):
        from nova.ui.ui_kit import PageHeader
        w = self.window()
        titles = {}
        for name, page in (("timers", w.timers), ("control", w.control), ("watch", w.watch), ("notes", w.notes), ("memory", w.memory), ("settings", w.settings)):
            heads = page.findChildren(PageHeader)
            self.assertEqual(len(heads), 1, name)
            titles[name] = heads[0].title.text()
        self.assertEqual(titles, {"timers": "Timers", "control": "Control", "watch": "Vigía", "notes": "Notas", "memory": "Memoria", "settings": "Ajustes"})

    def test_empty_pages_show_an_empty_state_with_the_hint(self):
        from nova.ui.ui_kit import EmptyState
        w = self.window()
        for page, words in ((w.watch, "No vigilo nada"), (w.notes, "Aquí aparecerán tus notas"), (w.memory, "Aún no sé nada de ti")):
            page.refresh()
            self.app.processEvents()
            empties = page.findChildren(EmptyState)
            self.assertEqual(len(empties), 1, words)
            self.assertIn(words, empties[0].title.text())

    def test_settings_header_follows_the_chosen_topic(self):
        w = self.window()
        s = w.settings
        s.open_category("voz")
        self.assertEqual((s.head.title.text(), s.head.tile.icon_name, s.head.subtitle.isVisible()), ("Voz y audio", "mic", False))
        s.go_home()
        self.assertEqual((s.head.title.text(), s.head.tile.icon_name), ("Ajustes", "gear"))
        self.assertTrue(s.head.subtitle.text())

    def test_wizard_shows_progress_and_a_tile_per_step(self):
        w = self.window(setup=True)
        wz = w._wizard
        wz.go(wz.MIC)
        vis = wz._vis()
        self.assertEqual((wz.progress.cur, wz.progress.total), (vis.index(wz.MIC), len(vis)))
        self.assertEqual(wz.step_tile.icon_name, "mic")

    def test_mini_subtitles_are_a_card_that_fades_and_an_idle_hint_shows_when_empty(self):
        from nova.ui.gui import SubtitleBar
        s = SubtitleBar()
        s.resize(340, 120)
        s.on_user("hola")
        s.on_token("Hola, ¿en qué te ayudo?")
        pm = s.grab()                                                                # se pinta sin errores con subtítulos
        self.assertFalse(pm.isNull())
        s2 = SubtitleBar()
        s2.resize(340, 120)
        self.assertFalse(s2.grab().isNull())                                         # y también vacía (la pista)
        self.assertIsNone(s.graphicsEffect())

    def test_the_mini_window_still_fits_330_px_with_a_long_reply_on_screen(self):
        """Antes, el alto mínimo de los subtítulos crecía con el texto: Hyprland no podía encoger la ventana a 330 px (380×330 pedido, 380×372 real)."""
        uiprefs.set(onboarded=True)
        from nova.ui import gui
        gui.hyprwin.available = lambda: True                                           # solo cuenta el mínimo que publica Qt
        w = self.window()
        w._mini_layout(True)
        w.mini = True
        self.ui.sig_user.emit("Pon música tranquila")
        self.ui.sig_token.emit("Respuesta muy larga para comprobar el mínimo. " * 30)
        self.spin(0.3)
        w.layout().invalidate()
        w.layout().activate()
        self.assertLessEqual(w.minimumSizeHint().height(), w.MINI_SIZE[1])
        self.assertLessEqual(w.minimumSizeHint().width(), w.MINI_SIZE[0])

    def test_the_mini_request_is_never_below_what_qt_needs(self):
        from PySide6.QtCore import QSize
        uiprefs.set(onboarded=True)
        w = self.window()
        w._mini_layout(True)                                                               # como hace set_mini antes de pedirle el tamaño a Hyprland
        w.mini = True
        w.layout().invalidate()
        w.layout().activate()
        self.assertEqual(w._mini_request(), w.MINI_SIZE)                                   # normalmente cabe: se pide lo de siempre
        with mock.patch.object(type(w), "minimumSizeHint", lambda s: QSize(400, 380)):
            self.assertEqual(w._mini_request(), (400, 380))                                # si el contenido pide más, se pide eso


if __name__ == "__main__":
    unittest.main(verbosity=1)
