"""«⚡ orden local · …»: cada orden resuelta sin el modelo dice por qué se eligió (en el chat y en el log)."""
import io
import os
import threading
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.ai import intents


class Labels(unittest.TestCase):
    def test_every_builtin_order_carries_its_reason(self):
        from nova.system import playback
        cases = {"buenos días": "resumen del día", "qué tiempo hace hoy": "clima", "anota comprar leche": "notas", "pon música de Shakira": "música: poner",
                 "qué hay en el portapapeles": "portapapeles", "mándame esto al celular": None, "mi ciudad es Lima": "cambiar de ciudad"}
        with mock.patch.object(playback, "active", return_value=True):
            for text, want in cases.items():
                job = intents.resolve(text)
                if want is None:
                    continue
                self.assertIsNotNone(job, text)
                self.assertEqual(getattr(job, "why", None), want, text)
            for text, action in (("pausa", "pause"), ("siguiente canción", "next"), ("reanuda", "resume")):
                self.assertEqual(intents.resolve(text).why, f"música: {action}")

    def test_all_return_sites_are_labelled(self):
        with open(intents.__file__, encoding="utf-8") as f:
            src = f.read()
        body = src[src.index("def resolve("):src.index("def _say(")]
        returns = [l.strip() for l in body.splitlines() if l.strip().startswith("return ") and l.strip() != "return None"]
        self.assertTrue(returns)
        self.assertEqual([r for r in returns if not r.startswith("return _hit(")], [])


class EngineTrace(unittest.TestCase):
    def setUp(self):
        from nova.core import engine as eng
        self.eng = eng
        self.notices = []

        class UI:
            def __getattr__(s, n): return lambda *a, **k: None
        ui = UI()
        ui.notice = lambda t: self.notices.append(t)

        class Asst:
            history, providers = [], []

        class Speaker:
            def say(self, t): pass
            def wait(self): pass
            def stop(self): pass
            def reset_marks(self): pass

        self.e = eng.Engine(Asst(), Speaker(), ui, speak=True)
        self.e._start_local_thread = None
        p = mock.patch.object(eng.Engine, "_local_main")
        p.start()
        self.addCleanup(p.stop)
        self.routine = types.SimpleNamespace(name="Descanso", phrases=["modo descanso"])
        p = mock.patch.object(eng.routines, "match", side_effect=lambda t: self.routine if "descanso" in t.lower() else None)
        p.start()
        self.addCleanup(p.stop)

    def start(self, text):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.e.start_turn(text)
        return buf.getvalue()

    def test_a_routine_says_it_and_whether_it_was_the_exact_phrase(self):
        out = self.start("modo descanso")
        self.assertEqual(self.notices, ["⚡ orden local · rutina «Descanso» · dijiste justo su frase"])
        self.assertIn("⚡ orden local", out)
        self.assertIn("«modo descanso»", out)

    def test_a_music_command_says_so(self):
        from nova.system import playback
        with mock.patch.object(playback, "active", return_value=True):
            self.start("siguiente canción")
        self.assertEqual(self.notices, ["⚡ orden local · música: next"])

    def test_goodbye_and_the_routine_list_are_explained_too(self):
        self.start("eso es todo")
        self.assertEqual(self.notices[-1], "⚡ orden local · despedida (cierra la conversación)")

    def test_a_question_for_the_model_shows_no_local_reason(self):
        with mock.patch.object(self.e, "_turn_main"):
            self.start("cuéntame algo interesante")
        self.assertEqual(self.notices, [])

    def test_the_chat_notice_can_be_turned_off_but_the_log_keeps_it(self):
        with mock.patch.object(self.eng.config, "TRACE_LOCAL", False):
            out = self.start("modo descanso")
        self.assertEqual(self.notices, [])
        self.assertIn("⚡ orden local · rutina «Descanso»", out)

    def test_a_routine_button_says_it_was_you(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.e.start_routine(self.routine)
        self.assertEqual(self.notices, ["⚡ orden local · rutina «Descanso» · la lanzaste tú (botón)"])


if __name__ == "__main__":
    unittest.main()
