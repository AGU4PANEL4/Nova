#!/usr/bin/env python3
"""Pruebas del modo concentración (focus.py) y de sus frases (intents.py), con reloj, «no molestar» y música de mentira:  python -m tests.test_focus"""
import json
import tempfile
import unittest
from pathlib import Path

from nova.features import focus
from nova.ai import intents


class FakeDND:
    def __init__(self, available=True, ok=True):
        self.available, self.ok, self.name, self.log = available, ok, "mako", []

    def on(self):
        self.log.append("on")
        return self.ok

    def off(self):
        self.log.append("off")
        return True


class FakeMusic:
    def __init__(self):
        self.log = []

    def play(self, q):
        self.log.append(("play", q))

    def stop(self):
        self.log.append("stop")


class Base(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]
        self.events, self.dnd, self.music = [], FakeDND(), FakeMusic()
        self.f = focus.Focus(lambda k, t: self.events.append((k, t)), dnd=self.dnd, music=self.music, clock=lambda: self.t[0])
        self._state = focus.STATE
        focus.STATE = Path(tempfile.mkdtemp()) / "focus.json"

    def tearDown(self):
        focus.STATE = self._state
        focus._instance = None

    def go(self, minutes):
        self.t[0] += minutes * 60
        self.f.tick()

    def start(self, **kw):
        return self.f.start(threaded=False, **kw)


class Flow(Base):
    def test_single_session_silences_then_restores(self):
        text = self.start(minutes=25, break_min=5, cycles=1)
        self.assertIn("25 minutos", text)
        self.assertEqual((self.f.phase, self.dnd.log), ("focus", ["on"]))
        self.go(24)
        self.assertEqual(self.f.phase, "focus")
        self.go(2)
        self.assertEqual((self.f.phase, self.events[-1][0]), ("idle", "done"))      # una sola ronda: al acabar, termina (sin descanso)
        self.assertEqual(self.dnd.log, ["on", "off"])
        self.assertIn("25 minutos", self.events[-1][1])

    def test_four_rounds_with_breaks(self):
        self.start(minutes=25, break_min=5, cycles=4)
        kinds = []
        for _ in range(7):
            self.go(25 if self.f.phase == "focus" else 5)
            kinds.append(self.events[-1][0])
        self.assertEqual(kinds, ["break", "focus", "break", "focus", "break", "focus", "done"])     # tras la 4.ª concentración, fin (sin descanso)
        self.assertEqual((self.f.phase, self.events[-1][0]), ("idle", "done"))
        self.assertIn("100 minutos en 4 rondas", self.events[-1][1])
        self.assertEqual(self.dnd.log.count("on"), 4)                                # solo se silencia durante la concentración
        self.assertEqual(self.dnd.log[-1], "off")

    def test_break_messages_say_how_long_and_which_round(self):
        self.start(minutes=25, break_min=5, cycles=3)
        self.go(25)
        self.assertEqual(self.events[-1], ("break", "Terminó la concentración. Descansa 5 minutos. Llevas 1 de 3 rondas."))
        self.go(5)
        self.assertEqual(self.events[-1], ("focus", "Se acabó el descanso. Ronda 2 de 3: 25 minutos de concentración."))

    def test_no_break_goes_straight_to_the_next_round(self):
        self.start(minutes=10, break_min=0, cycles=2)
        self.go(10)
        self.assertEqual((self.f.phase, self.f.cycle, self.events[-1][0]), ("focus", 2, "focus"))
        self.go(10)
        self.assertEqual(self.f.phase, "idle")

    def test_status_and_stop_report_real_time(self):
        self.assertIn("No hay ninguna", self.f.status())
        self.start(minutes=30, break_min=5, cycles=2)
        self.go(10)
        self.assertEqual(self.f.status(), "Quedan 20 minutos de concentración (ronda 1 de 2).")
        self.assertEqual(self.f.stop(), "Sesión terminada. Te concentraste 10 minutos.")
        self.assertEqual((self.f.phase, self.dnd.log), ("idle", ["on", "off"]))
        self.assertEqual(self.events[-1][0], "stopped")

    def test_stop_during_break_counts_only_focus_time(self):
        self.start(minutes=20, break_min=10, cycles=2)
        self.go(20)
        self.go(3)
        self.assertIn("Te concentraste 20 minutos", self.f.stop())

    def test_skip_the_break(self):
        self.start(minutes=20, break_min=10, cycles=2)
        self.go(20)
        self.assertEqual(self.f.phase, "break")
        self.assertIn("de concentración", self.f.skip())
        self.assertEqual((self.f.phase, self.f.cycle), ("focus", 2))

    def test_cannot_start_twice(self):
        self.start()
        with self.assertRaisesRegex(focus.FocusError, "Ya hay una sesión"):
            self.start()

    def test_invalid_numbers(self):
        for kw in ({"minutes": 0}, {"minutes": 999}, {"cycles": 0}, {"cycles": 50}, {"break_min": -1}):
            with self.assertRaises(focus.FocusError, msg=str(kw)):
                self.start(**kw)
        with self.assertRaises(focus.FocusError):
            self.start(minutes="mucho")
        self.assertFalse(self.f.active)


class DndAndMusic(Base):
    def test_music_plays_during_focus_only(self):
        self.start(minutes=10, break_min=5, cycles=2, music=True)
        self.assertEqual(self.music.log, [("play", "lofi hip hop")])
        self.go(10)
        self.assertEqual(self.music.log[-1], "stop")                                # en el descanso, silencio
        self.go(5)
        self.assertEqual(self.music.log[-1], ("play", "lofi hip hop"))
        self.f.stop()
        self.assertEqual(self.music.log[-1], "stop")

    def test_no_music_unless_asked(self):
        self.start(minutes=10)
        self.f.stop()
        self.assertEqual(self.music.log, [])

    def test_music_failure_does_not_break_the_session(self):
        self.music.play = lambda q: (_ for _ in ()).throw(RuntimeError("sin red"))
        self.start(minutes=10, music=True)
        self.assertTrue(self.f.active)

    def test_no_notification_manager_is_said_but_timer_still_works(self):
        self.f.dnd = FakeDND(available=False)
        text = self.start(minutes=10)
        self.assertIn("No encontré un gestor de notificaciones", text)
        self.assertTrue(self.f.active)
        self.assertEqual(self.f.dnd.log, [])

    def test_dnd_that_fails_is_reported(self):
        self.f.dnd = FakeDND(ok=False)
        self.assertIn("No pude silenciar", self.start(minutes=10))

    def test_restore_after_a_crash(self):
        d = focus.DND.__new__(focus.DND)
        d.on_cmd = d.off_cmd = ["true"]
        d.name = "x"
        d._run = lambda cmd: True
        d.on()                                                                        # Nova silenció y se cerró a la fuerza
        self.assertTrue(json.loads(focus.STATE.read_text())["dnd_set"])
        fake = FakeDND()
        self.assertTrue(focus.restore_after_crash(fake))
        self.assertEqual(fake.log, ["off"])
        self.assertFalse(focus.restore_after_crash(FakeDND()))                        # ya restaurado: no hace nada

    def test_dnd_backends_are_detected_and_custom_commands_win(self):
        from nova.core import config
        old = (focus.shutil.which, getattr(config, "FOCUS_DND_ON", ""), getattr(config, "FOCUS_DND_OFF", ""))
        try:
            config.FOCUS_DND_ON = config.FOCUS_DND_OFF = ""
            focus.shutil.which = lambda n: "/x/" + n if n == "dunstctl" else None
            d = focus.DND()
            self.assertEqual((d.name, d.on_cmd), ("dunst", ["dunstctl", "set-paused", "true"]))
            focus.shutil.which = lambda n: "/x/" + n if n == "swaync-client" else None
            self.assertEqual(focus.DND().on_cmd, ["swaync-client", "-dn"])
            focus.shutil.which = lambda n: None
            self.assertFalse(focus.DND().available)
            config.FOCUS_DND_ON, config.FOCUS_DND_OFF = "mi-shell dnd on", "mi-shell dnd off"
            d = focus.DND()
            self.assertEqual((d.on_cmd, d.off_cmd), (["mi-shell", "dnd", "on"], ["mi-shell", "dnd", "off"]))
        finally:
            focus.shutil.which, config.FOCUS_DND_ON, config.FOCUS_DND_OFF = old


class RealThread(unittest.TestCase):
    def test_background_thread_advances_and_stops(self):
        events, now = [], [0.0]
        f = focus.Focus(lambda k, t: events.append(k), dnd=FakeDND(), clock=lambda: now[0])
        focus.STATE = Path(tempfile.mkdtemp()) / "focus.json"
        f.start(minutes=1, break_min=0, cycles=1)
        now[0] += 61
        f._wake.set()
        import time
        deadline = time.time() + 3
        while f.active and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual((f.active, events), (False, ["done"]))


class Phrases(Base):
    def setUp(self):
        super().setUp()
        focus.set_instance(self.f)
        self._start = self.f.start
        self.f.start = lambda *a, **kw: self._start(*a, threaded=False, **kw)

    def run_phrase(self, text):
        job = intents.resolve(text)
        return None if job is None else job(lambda s: None)

    def test_start_phrases_parse_the_numbers(self):
        cases = [("activa el modo concentración 45 minutos", "Concentración de 45 minutos, y luego 5 de descanso."),
                 ("voy a concentrarme 50 minutos con música", "Concentración de 50 minutos, y luego 5 de descanso. Con música de fondo."),
                 ("pomodoro", "Concentración de 25 minutos, 4 rondas con descansos de 5 minutos."),
                 ("pomodoro de 30 con descanso de 10 tres rondas", "Concentración de 30 minutos, 3 rondas con descansos de 10 minutos."),
                 ("modo concentración una hora", "Concentración de 60 minutos, y luego 5 de descanso."),
                 ("quiero una sesión de concentración de media hora", "Concentración de 30 minutos, y luego 5 de descanso.")]
        for text, reply in cases:
            self.assertEqual(self.run_phrase(text), reply, text)
            self.f.stop(announce=False)

    def test_status_skip_and_stop_phrases(self):
        self.assertIn("No hay ninguna", self.run_phrase("cuánto falta de la concentración"))
        self.run_phrase("modo concentración 20 minutos")
        self.assertIn("20 minutos de concentración", self.run_phrase("cuánto falta de la concentración"))
        self.go(5)
        self.assertIn("Te concentraste 5 minutos", self.run_phrase("termina el modo concentración"))
        self.assertFalse(self.f.active)

    def test_already_running_is_explained(self):
        self.run_phrase("pomodoro")
        self.assertIn("Ya hay una sesión", self.run_phrase("activa el modo concentración"))

    def test_unrelated_phrases_are_not_hijacked(self):
        for t in ("concentración de potasio en la sangre", "cuánto falta del temporizador", "salta el descanso", "tengo que concentrarme mejor",
                  "qué es el modo avión", "apaga el foco de la sala"):
            self.assertIsNone(self.run_phrase(t), t)

    def test_skip_only_when_a_session_is_active(self):
        self.assertIsNone(self.run_phrase("salta el descanso"))
        self.run_phrase("pomodoro")
        self.go(25)
        self.assertIn("de concentración", self.run_phrase("salta el descanso"))


class Tool(Base):
    def test_tool_actions(self):
        from nova.ai import tools
        focus.set_instance(self.f)
        orig = self.f.start
        self.f.start = lambda *a, **kw: orig(*a, threaded=False, **kw)
        self.assertIn("Concentración de 40 minutos", tools.focus_mode("start", minutes=40))
        self.assertIn("Quedan 40 minutos", tools.focus_mode("status"))
        self.assertIn("Ya hay una sesión", tools.focus_mode("start"))
        self.go(10)
        self.assertIn("Te concentraste 10 minutos", tools.focus_mode("stop"))
        self.assertIn("No hay ninguna", tools.focus_mode("skip"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
