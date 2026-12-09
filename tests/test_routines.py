#!/usr/bin/env python3
"""Pruebas de las rutinas (sin micrófono, sin red y sin tocar tu sistema):  python -m tests.test_routines"""
import json
import tempfile
import threading
import unittest
from pathlib import Path

from nova.features import routines
from nova.core.timeparse import parse_duration

SAMPLE = """
[estudio]
nombre = "Estudio"
frases = ["modo estudio", "a estudiar"]
decir = "Vamos."
pasos = [
  { abrir = "editor" }, { brillo = 45 }, { volumen = 25 },
  { temporizador = "25m Pomodoro: descansa 5 minutos" },
]

[nocturno]
nombre = "Noche"
frases = ["modo noche"]
pasos = [{ media = "pause" }, { brillo = 15 }]

[roto]
nombre = "Roto"
pasos = [{ abrir = "x", brillo = 3 }, { brillo = 500 }, { hacer = "algo" }, { temporizador = "ya" }, { bloquear = true }]
"""


def use(text):
    """Apunta routines a un archivo temporal con ese contenido."""
    tmp = Path(tempfile.mkdtemp()) / "routines.toml"
    tmp.write_text(text, encoding="utf-8")
    routines.PATH = tmp
    routines._cache.update(mtime=None)
    return tmp


class Parse(unittest.TestCase):
    def test_example_file_is_valid(self):
        items, problems = routines.parse(routines.EXAMPLE.read_text(encoding="utf-8"))
        self.assertEqual(problems, [])
        self.assertGreaterEqual(len(items), 3)

    def test_timer_counts_only_leading_duration(self):
        st = routines.compile_step({"temporizador": "25m Pomodoro: descansa 5 minutos"})
        self.assertEqual(st.args["seconds"], 1500)
        self.assertEqual(st.args["message"], "Pomodoro: descansa 5 minutos")
        self.assertEqual(routines.compile_step({"temporizador": "1h30 horno"}).args["seconds"], 5400)

    def test_bad_steps_are_dropped_and_reported(self):
        items, problems = routines.parse(SAMPLE)
        roto = next(r for r in items if r.id == "roto")
        self.assertEqual([s.tool for s in roto.steps], ["system_power"])
        self.assertEqual(len(problems), 4)

    def test_rejects_non_whitelisted_stuff(self):
        for bad in ({"caelestia": "rm -rf /"}, {"caelestia": "shell lock"}, {"bloquear": False}, {"esperar": 99},
                    {"abrir": ""}, {"media": "stop"}, {"shell": "ls"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                routines.compile_step(bad)

    def test_new_steps_summary_and_music(self):
        s = routines.compile_step({"resumen": True})
        self.assertEqual((s.tool, s.args), ("briefing", {}))
        m = routines.compile_step({"musica": "lofi hip hop"})
        self.assertEqual((m.tool, m.args), ("music", {"action": "play", "query": "lofi hip hop"}))
        for bad in ({"resumen": False}, {"musica": ""}):
            with self.assertRaises(ValueError):
                routines.compile_step(bad)

    def test_summary_step_runs_briefing_without_a_tool(self):
        from nova.features import briefing
        briefing.briefing = lambda now=None: "Buenos días. Todo tranquilo."
        said = []
        routines.parse('[m]\nnombre="M"\npasos=[{resumen=true}]\n')
        r = routines.parse('[m]\nnombre="M"\npasos=[{resumen=true}]\n')[0][0]
        res = routines.run(r, say=said.append, runner=lambda n, a: self.fail("no debe usar herramientas"), sleep=lambda s: None)
        self.assertEqual((said, res.ok), (["Buenos días. Todo tranquilo."], True))

    def test_invalid_toml_and_missing_steps(self):
        self.assertTrue(routines.parse("esto no [es toml")[1])
        items, problems = routines.parse('[a]\nnombre="A"\n')
        self.assertEqual(items, [])
        self.assertTrue(problems)

    def test_parse_duration_unchanged(self):
        self.assertEqual(parse_duration("7m té"), (420, "té"))
        self.assertEqual(parse_duration("45s"), (45, ""))


class Match(unittest.TestCase):
    def setUp(self):
        use(SAMPLE)

    def test_positive(self):
        for t in ("modo estudio", "Modo Estudio", "pon el modo estudio", "activa el modo estudio por favor", "a estudiar",
                  "Modo estudio."):
            self.assertEqual(getattr(routines.match(t), "id", None), "estudio", t)
        self.assertEqual(routines.match("modo noche").id, "nocturno")

    def test_negative(self):
        for t in ("qué hace el modo estudio", "cómo funciona el modo estudio", "desactiva el modo estudio",
                  "no quiero el modo estudio", "termina el modo estudio", "sal del modo estudio",
                  "hola", "ponme música", "ayer estuve en modo estudio toda la tarde con mis amigos de clase"):
            self.assertIsNone(routines.match(t), t)

    def test_list_query(self):
        self.assertIn("estudio", routines.list_query("¿qué rutinas tienes?"))
        self.assertIsNone(routines.list_query("pon un temporizador"))

    def test_reload_on_change(self):
        tmp = use(SAMPLE)
        self.assertIsNotNone(routines.get("estudio"))
        tmp.write_text('[otra]\nnombre="Otra"\npasos=[{brillo=10}]\n', encoding="utf-8")
        self.assertIsNone(routines.get("estudio"))
        self.assertIsNotNone(routines.get("otra"))


class Run(unittest.TestCase):
    def setUp(self):
        use(SAMPLE)
        self.calls, self.said = [], []

    def runner(self, name, raw):
        self.calls.append((name, json.loads(raw)))
        return "Error: falta algo" if name == "brightness" else "Hecho."

    def go(self, rid, cancel=None):
        return routines.run(routines.get(rid), say=self.said.append, cancel=cancel, runner=self.runner, sleep=lambda s: None)

    def test_order_and_failure_does_not_stop(self):
        res = self.go("estudio")
        self.assertEqual([c[0] for c in self.calls], ["open_app", "brightness", "volume", "set_timer"])
        self.assertEqual(self.said, ["Vamos."])
        self.assertEqual([lbl for lbl, _ in res.failed], ["brillo 45%"])
        self.assertEqual(len(res.done), 3)
        self.assertFalse(res.ok)
        self.assertIn("falló: brillo 45%", routines.summary(routines.get("estudio"), res))

    def test_cancel_stops_between_steps(self):
        ev = threading.Event()
        ev.set()
        res = self.go("estudio", cancel=ev)
        self.assertEqual(self.calls, [])
        self.assertTrue(res.cancelled)

    def test_blocked_results_count_as_failures(self):
        r = routines.run(routines.get("nocturno"), runner=lambda n, a: "Bloqueado por seguridad: x", sleep=lambda s: None)
        self.assertEqual(len(r.failed), 2)


class EngineIntegration(unittest.TestCase):
    """El motor atiende la rutina sin tocar el modelo y deja constancia en la charla."""

    def test_voice_text_runs_routine_without_llm(self):
        from nova.core import engine as eng

        class UI:
            def __init__(self): self.ev = []
            def __getattr__(self, n): return lambda *a: self.ev.append((n, a))

        class Fake:
            history = []
            def ask(self, *a, **k): raise AssertionError("no debe llamar al modelo")
            def note_exchange(self, u, r): self.history += [u, r]

        use(SAMPLE)
        calls = []
        self.addCleanup(setattr, eng.tools, "run_tool", eng.tools.run_tool)   # es global: sin restaurarlo contaminaba a las suites que corren después
        self.addCleanup(setattr, routines, "STEP_GAP", routines.STEP_GAP)
        eng.tools.run_tool = lambda n, a, **k: (calls.append(n), "Hecho.")[1]
        routines.STEP_GAP = 0
        ui, fake = UI(), Fake()
        e = eng.Engine(fake, None, ui, speak=False)
        e.start_turn("pon el modo noche")
        e.turn_thread.join(5)
        self.assertEqual(calls, ["media", "brightness"])
        names = [n for n, _ in ui.ev]
        self.assertIn("tool", names)
        self.assertIn("reply_done", names)
        self.assertEqual(fake.history[0], "pon el modo noche")
        self.assertIn("Noche", fake.history[1])


if __name__ == "__main__":
    unittest.main(verbosity=1)
