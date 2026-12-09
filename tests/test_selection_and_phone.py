"""«Explica lo que seleccioné» (selección primaria de Wayland) y avisos al celular cuando una respuesta termina."""
import unittest

from nova.ai import tools
from nova.core import config
from nova.core import engine as eng
from nova.notify import phone
from nova.system import clip


class Selection(unittest.TestCase):
    def setUp(self):
        self.state = {"types": "text/plain;charset=utf-8\nSTRING", "text": "def f(x): return x * 2", "fail": False}
        self.cmds = []

        def fake(cmd, data=None, timeout=3):
            self.cmds.append(cmd)
            if self.state["fail"]:
                raise clip.ClipError("nada")
            return (self.state["types"] if "--list-types" in cmd else self.state["text"]).encode()
        self.saved = (clip._run, clip.shutil.which)
        clip._run, clip.shutil.which = fake, lambda p: "/usr/bin/" + p
        self.addCleanup(lambda: setattr(clip, "_run", self.saved[0]) or setattr(clip.shutil, "which", self.saved[1]))

    def test_reads_the_primary_selection_not_the_clipboard(self):
        self.assertEqual(clip.read_selection(), "def f(x): return x * 2")
        self.assertTrue(all("--primary" in c for c in self.cmds))

    def test_nothing_selected_or_not_text_is_a_clear_error(self):
        self.state["fail"] = True
        with self.assertRaisesRegex(clip.ClipError, "no hay texto seleccionado"):
            clip.read_selection()
        self.state.update(fail=False, types="image/png")
        with self.assertRaisesRegex(clip.ClipError, "no hay texto seleccionado"):
            clip.read_selection()

    def test_secrets_are_never_read(self):
        self.state["text"] = "-----BEGIN RSA PRIVATE KEY-----\nabc"
        with self.assertRaisesRegex(clip.ClipError, "clave"):
            clip.read_selection()

    def test_tool_text_marks_data_and_failures_count_as_failures(self):
        self.assertTrue(clip.selection_tool_text().startswith(clip.SEL_MARKER))
        self.state["fail"] = True
        self.assertTrue(clip.selection_tool_text().startswith(tools.BAD_RESULT))     # «No pude…»

    def test_the_tool_is_untrusted_optional_and_offered_only_when_it_fits(self):
        self.assertIn("read_selection", tools.UNTRUSTED)                            # tras leerla se bloquean las acciones sensibles
        names = lambda t: {x["function"]["name"] for x in tools.select(t)}
        self.assertIn("read_selection", names("explica lo que seleccioné por favor"))
        self.assertIn("read_selection", names("traduce el texto que marqué"))
        self.assertNotIn("read_selection", names("sube el volumen al máximo por favor ahora"))


class SplitNotify(unittest.TestCase):
    def test_strips_the_phone_clause_and_keeps_the_task(self):
        for text, want in (
                ("investiga el mejor teclado y avísame al celular cuando termines", "investiga el mejor teclado"),
                ("avísame al celular cuando termines de investigar las gpus", "investigar las gpus"),
                ("investiga las gpus, cuando termines avísame en mi celular", "investiga las gpus"),
                ("Compara estos dos portátiles. Avísame en el teléfono cuando acabes", "Compara estos dos portátiles."),
        ):
            out, flag = eng.split_notify_request(text)
            self.assertTrue(flag, text)
            self.assertEqual(out.strip(" ."), want.strip(" ."), text)

    def test_other_requests_are_left_alone(self):
        for text in ("avísame al celular cuando termines",                      # no queda nada que hacer
                     "avísame cuando salga el nuevo kernel", "avísame en el celular cuando termine la descarga",   # eso es una vigilancia
                     "abre la terminal", "avísame al celular a las 5", "qué hora es"):
            self.assertEqual(eng.split_notify_request(text), (text, False), text)


class Turns(unittest.TestCase):
    def setUp(self):
        class UI:
            def __init__(self): self.toasts = []
            def toast(self, t): self.toasts.append(t)
            def __getattr__(self, n): return lambda *a: None

        class Speaker:
            def say(self, t): pass
            def wait(self): pass
            def stop(self): pass
            def reset_marks(self): pass

        class Asst:
            history = []
            def __init__(self): self.seen, self.boom = [], False
            def ask(self, text, on_text, on_tool, cancel=None, on_result=None, on_wait=None):
                self.seen.append(text)
                if self.boom:
                    raise RuntimeError("fallo")
                on_text("Aquí tienes el resumen largo de la investigación. " * 10)
            def note_exchange(self, u, r): pass

        self.calls = []
        self.saved = (phone.notify, phone.configured, config.PHONE_LONG, config.LONG_TASK_SECS)
        phone.notify = lambda kind, title, msg, **k: self.calls.append((kind, title, msg))
        phone.configured = lambda: True
        config.PHONE_LONG, config.LONG_TASK_SECS = True, 45
        self.addCleanup(lambda: (setattr(phone, "notify", self.saved[0]), setattr(phone, "configured", self.saved[1]),
                                 setattr(config, "PHONE_LONG", self.saved[2]), setattr(config, "LONG_TASK_SECS", self.saved[3])))
        self.a, self.ui = Asst(), UI()
        self.e = eng.Engine(self.a, Speaker(), self.ui, speak=False)

    def run_turn(self, text):
        self.e.start_turn(text)
        self.e.turn_thread.join(5)

    def test_explicit_request_notifies_when_done_and_the_model_never_sees_the_clause(self):
        self.run_turn("investiga las gpus y avísame al celular cuando termines")
        self.assertEqual(self.a.seen, ["investiga las gpus"])              # el modelo no manda un aviso él mismo antes de tiempo
        kind, title, msg = self.calls[0]
        self.assertEqual((kind, title), ("task", "Nova terminó"))
        self.assertIn("investiga las gpus", msg)
        self.assertIn("resumen largo", msg)
        self.assertLessEqual(len(msg), 80 + 1 + 300 + 1)

    def test_quick_answers_do_not_ping_the_phone(self):
        self.run_turn("cuéntame un dato curioso")
        self.assertEqual(self.calls, [])

    def test_long_answers_ping_only_the_start_and_only_if_enabled(self):
        config.LONG_TASK_SECS = 0
        self.run_turn("investiga las gpus")
        self.assertEqual(self.calls[0][0], "long")
        self.assertLessEqual(len(self.calls[0][2].split("\n", 1)[1]), 161)    # sin que lo pidas, solo el principio
        self.calls.clear()
        config.PHONE_LONG = False
        self.run_turn("investiga las gpus")
        self.assertEqual(self.calls, [])

    def test_a_failed_turn_does_not_say_it_finished(self):
        self.a.boom = True
        self.run_turn("investiga las gpus y avísame al celular cuando termines")
        self.assertEqual(self.calls, [])

    def test_explicit_request_without_phone_configured_explains_and_still_does_the_task(self):
        phone.configured = lambda: False
        self.run_turn("investiga las gpus y avísame al celular cuando termines")
        self.assertEqual(self.a.seen, ["investiga las gpus"])
        self.assertEqual(self.calls, [])
        self.assertTrue(any("celular" in t for t in self.ui.toasts))

    def test_the_flag_does_not_leak_into_the_next_turn(self):
        self.run_turn("investiga las gpus y avísame al celular cuando termines")
        self.calls.clear()
        self.run_turn("cuéntame un dato curioso")
        self.assertEqual(self.calls, [])

    def test_kinds_exist_in_the_phone_module(self):
        self.assertEqual((phone.KINDS["long"], phone.KINDS["task"]), ("PHONE_LONG", None))


if __name__ == "__main__":
    unittest.main()
