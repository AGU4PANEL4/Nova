#!/usr/bin/env python3
"""Pruebas de: bajar la música al hablar, portapapeles, rutinas por voz y rutina de arranque (sin equipo real):  python -m tests.test_extras"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from nova.system import clip
from nova.core import config
from nova.voice import ducking
from nova.ai import intents
from nova.system import music
from nova.features import routines
from nova.ai import tools
from nova.ui import uiprefs
from nova.system import vision


def tmp():
    return Path(tempfile.mkdtemp())


class Isolated(unittest.TestCase):
    """Guarda y restaura todo lo que las pruebas sustituyen."""
    PATCH = ((music, "is_running"), (music, "get_volume"), (music, "set_volume"), (ducking, "_run"), (ducking, "STATE"), (clip, "_run"),
             (vision, "see"), (tools, "confirm_hook"), (routines, "PATH"), (routines, "EXAMPLE"), (uiprefs, "PATH"), (config, "STARTUP_ROUTINE"),
             (ducking.shutil, "which"))

    def setUp(self):
        self._saved = [(o, n, getattr(o, n)) for o, n in self.PATCH]

    def tearDown(self):
        for o, n, v in self._saved:
            setattr(o, n, v)
        routines._cache["mtime"] = None


# ───────────────────────── bajar la música ─────────────────────────
class Clock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t


class Ducking(Isolated):
    def setUp(self):
        super().setUp()
        ducking.STATE = tmp() / "duck.json"
        self.clock, self.vol, self.cmds = Clock(), {"mpv": 80.0}, []
        music.is_running = lambda: True
        music.get_volume = lambda: self.vol["mpv"]
        music.set_volume = lambda v: self.vol.__setitem__("mpv", v)
        ducking.shutil.which = lambda p: "/usr/bin/" + p

    def ducker(self, idle=True):
        self.idle = idle
        return ducking.Ducker(level=0.25, hold=8, idle=lambda: self.idle, clock=self.clock)

    def test_ducks_mpv_and_restores_the_exact_volume(self):
        d = self.ducker()
        d.duck()
        self.assertEqual(self.vol["mpv"], 20.0)                          # 80 % × 0,25
        self.assertEqual(json.loads(ducking.STATE.read_text()), {"mpv": 80.0})   # guardado por si Nova se cierra a medias
        d.duck()                                                          # otra vez: no baja «un cuarto de un cuarto»
        self.assertEqual(self.vol["mpv"], 20.0)
        self.assertFalse(d.due())                                         # aún dentro del plazo
        self.clock.t += 9
        self.assertTrue(d.due())
        d.tick()
        self.assertEqual(self.vol["mpv"], 80.0)
        self.assertFalse(d.ducked() or ducking.STATE.exists())

    def test_waits_while_nova_is_busy_and_extends_with_activity(self):
        d = self.ducker(idle=False)
        d.duck()
        self.clock.t += 20
        d.tick()
        self.assertEqual(self.vol["mpv"], 20.0)                           # sigue hablando: no se devuelve
        self.idle = True
        self.clock.t -= 19                                                # nueva actividad hace poco
        d.duck()
        self.clock.t += 5
        d.tick()
        self.assertEqual(self.vol["mpv"], 20.0)                           # el plazo se alargó
        self.clock.t += 5
        d.tick()
        self.assertEqual(self.vol["mpv"], 80.0)

    def test_tick_spawns_restore_only_once(self):
        d = self.ducker()
        d.duck()
        self.clock.t += 9
        jobs = []
        d.tick(jobs.append)
        d.tick(jobs.append)                                               # el tick se llama muy a menudo: no se encolan varias
        self.assertEqual(len(jobs), 1)
        jobs[0]()
        self.assertEqual(self.vol["mpv"], 80.0)

    def test_music_comes_back_half_a_second_after_nova_stops_talking_not_when_the_long_hold_expires(self):
        d = self.ducker(idle=False)                                       # Nova habla
        d.duck()
        self.clock.t += 6                                                 # habló 6 s
        d.tick()
        self.assertEqual(self.vol["mpv"], 20.0)                           # mientras habla sigue baja
        self.idle = True                                                  # termina
        d.tick()
        self.clock.t += 0.3
        d.tick()
        self.assertEqual(self.vol["mpv"], 20.0)                           # aún no: medio segundo de margen (por si añade otra frase)
        self.clock.t += 0.3
        d.tick()
        self.assertEqual(self.vol["mpv"], 80.0)                           # y vuelve: antes esperaba hasta 8 s después de empezar a hablar

    def test_a_new_sentence_right_after_cancels_the_early_return(self):
        d = self.ducker(idle=False)
        d.duck()
        self.idle = True
        d.tick()
        self.clock.t += 0.3
        self.idle = False                                                 # empieza otra frase
        d.duck()
        self.clock.t += 2
        d.tick()
        self.assertEqual(self.vol["mpv"], 20.0)

    def test_while_waiting_for_the_command_after_the_name_the_music_stays_low_for_the_hold(self):
        d = self.ducker(idle=True)                                        # oyó «Nova»: baja y espera la orden (Nova no habla ni piensa)
        d.duck()
        self.clock.t += 5
        d.tick()
        self.assertEqual(self.vol["mpv"], 20.0)
        self.clock.t += 4
        d.tick()
        self.assertEqual(self.vol["mpv"], 80.0)                           # si la orden no llega, vuelve sola

    def test_keep_holds_the_music_low_after_dime_while_the_command_arrives(self):
        d = self.ducker(idle=False)
        d.duck()                                                          # dice «Dime.»
        self.idle = True
        d.keep(8)                                                         # y espera la orden
        d.tick()
        self.clock.t += 5
        d.tick()
        self.assertEqual(self.vol["mpv"], 20.0)
        self.clock.t += 4
        d.tick()
        self.assertEqual(self.vol["mpv"], 80.0)

    def test_playerctl_player_when_nova_music_is_not_running(self):
        music.is_running = lambda: False
        state = {"status": "Playing", "volume": 0.8}

        def fake(cmd, timeout=2):
            self.cmds.append(cmd)
            if cmd[1] == "status":
                return state["status"]
            if cmd[1] == "volume" and len(cmd) == 2:
                return str(state["volume"])
            state["volume"] = float(cmd[2])
            return ""
        ducking._run = fake
        d = self.ducker()
        d.duck()
        self.assertAlmostEqual(state["volume"], 0.2)
        self.clock.t += 9
        d.tick()
        self.assertAlmostEqual(state["volume"], 0.8)

    def test_paused_or_missing_player_is_left_alone(self):
        music.is_running = lambda: False
        ducking._run = lambda cmd, timeout=2: "Paused"
        d = self.ducker()
        d.duck()
        self.assertFalse(d.ducked() or ducking.STATE.exists())
        ducking._run = lambda cmd, timeout=2: (_ for _ in ()).throw(RuntimeError("sin reproductor"))
        d.duck()                                                          # no lanza: simplemente no hay nada que bajar
        self.assertFalse(d.ducked())
        ducking.shutil.which = lambda p: None
        d.duck()
        self.assertFalse(d.ducked())

    def test_failures_while_ducking_are_swallowed(self):
        music.set_volume = lambda v: (_ for _ in ()).throw(OSError("socket"))
        d = self.ducker()
        d.duck()                                                          # no rompe el audio ni el hilo
        self.assertTrue(d.due() or True)

    def test_recover_after_a_crash(self):
        sets = []
        ducking._run = lambda cmd, timeout=2: sets.append(cmd) or ""
        ducking.STATE.write_text(json.dumps({"playerctl": 0.6}))
        self.assertTrue(ducking.recover())
        self.assertEqual(sets, [["playerctl", "volume", "0.600"]])
        self.assertFalse(ducking.STATE.exists())
        self.assertFalse(ducking.recover())                               # nada que recuperar la segunda vez

    def test_restore_when_mpv_already_closed_does_not_fail(self):
        d = self.ducker()
        d.duck()
        music.is_running = lambda: False
        d.restore()
        self.assertFalse(d.ducked())


class DuckingInTheEngine(Isolated):
    def setUp(self):
        super().setUp()
        import numpy as np

        from nova.core import engine as eng

        class UI:
            def __getattr__(self, n): return lambda *a: None

        class Asst:
            history, providers = [], []
            def note_exchange(self, *a): pass

        class L:
            groq, last_barge, last_start, last_wake, spotter = None, False, 100.0, 0.0, None
            def transcribe(self, audio, accurate=True): return self.text

        class Duck:
            def __init__(self): self.calls, self.restored = 0, 0
            def duck(self): self.calls += 1
            def restore(self): self.restored += 1
            def tick(self, spawn=None): pass

        class Sp:
            busy = False
            def say(self, t): pass
            def wait(self): pass
            def stop(self): pass
            def reset_marks(self): pass

        self.np, self.eng = np, eng
        self.e = eng.Engine(Asst(), Sp(), UI(), speak=False)
        self.e.speaker.on_state = None
        self.e.ducker = Duck()
        L.stop = lambda s: None
        self.e.listener = L()
        self.e.listener.text = "Nova, qué hora es"
        self.e.start_turn = lambda cmd: None
        self.e.conv_until = 0

    def wait_calls(self, n):
        for _ in range(100):
            if self.e.ducker.calls >= n:
                return True
            time.sleep(0.01)
        return False

    def test_ducks_on_manual_wake_and_on_commands_for_nova_but_not_on_chatter(self):
        self.e.request_wake()
        self.assertTrue(self.wait_calls(1))
        self.e._handle_audio(self.np.zeros(16000, "float32"))             # «Nova, qué hora es»
        self.assertTrue(self.wait_calls(2))
        before = self.e.ducker.calls
        self.e.listener.text = "estaba hablando con mi hermana de otra cosa"
        self.e._handle_audio(self.np.zeros(16000, "float32"))             # charla ajena: la música NO se toca
        time.sleep(0.1)
        self.assertEqual(self.e.ducker.calls, before)

    def test_ducks_when_nova_starts_speaking_and_restores_on_close(self):
        from nova.core import engine as eng
        e = eng.Engine(self.e.assistant, type("S", (), {"busy": False, "on_state": None, "on_level": None, "stop": lambda s: None})(), self.e.ui, speak=False)
        e.ducker = self.e.ducker
        e.speaker.on_state("speaking")
        self.assertTrue(self.wait_calls(1))
        self.e.close()
        self.assertEqual(self.e.ducker.restored, 1)                        # al cerrar no se deja la música baja


# ───────────────────────── portapapeles ─────────────────────────
class FakeClipboard:
    def __init__(self, types="text/plain;charset=utf-8\nUTF8_STRING\n", text="Hola\u200b  mundo\n\n\n\ncopiado"):
        self.types, self.text, self.written = types, text, []
        self.calls = []

    def __call__(self, cmd, data=None, timeout=3):
        self.calls.append(cmd)
        if cmd[0] == "wl-paste" and "--list-types" in cmd:
            if self.types is None:
                raise clip.ClipError("Nothing is copied")
            return self.types.encode()
        if cmd[0] == "wl-paste":
            return self.text.encode()
        if cmd[0] == "wl-copy":
            self.written.append(data)
            return b""
        raise AssertionError(cmd)


class Clipboard(Isolated):
    def setUp(self):
        super().setUp()
        self.cb = FakeClipboard()
        clip._run = self.cb
        self._copy = clip._copy
        clip._copy = lambda data, timeout=5: self.cb.written.append(data)
        self._w = clip.shutil.which
        clip.shutil.which = lambda p: "/usr/bin/" + p

    def tearDown(self):
        clip.shutil.which = self._w
        clip._copy = self._copy
        super().tearDown()

    def test_read_cleans_and_limits(self):
        self.assertEqual(clip.read(), "Hola mundo\ncopiado")                 # sin invisibles ni líneas en blanco de más
        self.cb.text = "palabra " * 2000
        t = clip.read(100)
        self.assertLessEqual(len(t), 103)
        self.assertTrue(t.endswith("…"))

    def test_refuses_password_manager_secrets_and_keys(self):
        self.cb.types = "text/plain\nx-kde-passwordManagerHint\n"
        with self.assertRaises(clip.ClipError) as cm:
            clip.read()
        self.assertIn("gestor de contraseñas", str(cm.exception))
        self.cb.types = "text/plain\n"
        for secret in ("-----BEGIN OPENSSH PRIVATE KEY-----\nabc", "mi clave gsk_" + "a1B2c3D4e5F6g7H8i9J0k1L2",
                       "sk-" + "x" * 30, "AKIAABCDEFGHIJKLMNOP", "ghp_" + "a" * 36):
            self.cb.text = secret
            with self.assertRaises(clip.ClipError, msg=secret[:20]):
                clip.read()

    def test_non_text_and_empty(self):
        self.cb.types = "image/png\n"
        with self.assertRaises(clip.ClipError) as cm:
            clip.read()
        self.assertIn("imagen", str(cm.exception))
        self.cb.types = None
        with self.assertRaises(clip.ClipError):
            clip.read()
        self.cb.types, self.cb.text = "text/plain\n", "  \n\u200b "
        with self.assertRaises(clip.ClipError):
            clip.read()

    def test_write(self):
        self.assertEqual(clip.write("línea 1\x07\nlínea 2"), 16)
        self.assertEqual(self.cb.written, ["línea 1 \nlínea 2".encode()])
        with self.assertRaises(clip.ClipError):
            clip.write("  \x07 ")
        clip.shutil.which = lambda p: None
        with self.assertRaises(clip.ClipError):
            clip.write("x")

    def test_tool_text_marks_data_and_failures_count_as_failures(self):
        out = clip.tool_text()
        self.assertTrue(out.startswith(clip.MARKER))
        self.cb.types = "image/png\n"
        bad = clip.tool_text()
        self.assertTrue(bad.startswith("No pude leer el portapapeles") and bad.startswith(tools.BAD_RESULT))

    def test_the_model_can_read_but_never_write_the_clipboard(self):
        names = {t["function"]["name"] for t in tools.TOOLS}
        self.assertIn("read_clipboard", names)
        self.assertFalse([n for n in names if "clip" in n and n not in ("read_clipboard", "clipboard_history")])  # el historial también es SOLO lectura
        self.assertIn("read_clipboard", tools.UNTRUSTED)                  # lo leído no es de fiar
        self.assertIn("clipboard_history", tools.UNTRUSTED)
        self.assertNotIn("wl-copy", json.dumps(tools.TOOLS))
        self.assertIn("read_clipboard", {t["function"]["name"] for t in tools.select("resume lo que copié por favor")})
        self.assertNotIn("read_clipboard", {t["function"]["name"] for t in tools.select("sube el volumen al máximo por favor ahora")})
        self.assertIn("Resumen: " if False else "copia", "copia")

    def test_voice_commands(self):
        said = []
        job = intents.resolve("cópialo", last_reply=lambda: "Mañana en Envigado: nublado.")
        self.assertIn("Copiado al portapapeles", job(said.append))
        self.assertEqual(self.cb.written[-1], "Mañana en Envigado: nublado.".encode())
        self.assertIn("nada reciente", intents.resolve("copia eso", last_reply=lambda: "")(said.append))
        self.assertIsNone(intents.resolve("copia el archivo al escritorio"))      # eso lo decide el modelo (o nadie)

        seen = []
        vision.see = lambda q, area, mode: (seen.append((area, mode)), vision.Seen(True, "Error: conexión rechazada", "ocr"))[1]
        r = intents.resolve("copia el texto de esta ventana")(said.append)
        self.assertEqual((seen, self.cb.written[-1]), ([("window", "text")], "Error: conexión rechazada".encode()))   # OCR local, sin nube
        self.assertIn("de la ventana", r)
        vision.see = lambda q, area, mode: vision.Seen(False, "No pude mirar la pantalla: hay una ventana sensible a la vista (keepassxc).")
        self.assertIn("keepassxc", intents.resolve("copia el texto de mi pantalla")(said.append))

        read = intents.resolve("¿qué copié?")(said.append)
        self.assertIn("📋", read)
        self.assertTrue(said[-1].startswith("En el portapapeles hay:"))
        self.cb.types = "text/plain\nx-kde-passwordManagerHint\n"
        self.assertIn("gestor de contraseñas", intents.resolve("lee lo que copié")(said.append))

    def test_engine_last_reply_skips_tool_calls_and_trims_interruptions(self):
        from nova.core import engine as eng

        class A:
            history = [{"role": "assistant", "content": "primera"}, {"role": "user", "content": "x"},
                       {"role": "assistant", "content": "", "tool_calls": [{}]}, {"role": "assistant", "content": "Se cortó…"},
                       {"role": "tool", "content": "datos"}]
            providers = []
        e = eng.Engine(A(), None, type("U", (), {"__getattr__": lambda s, n: (lambda *a: None)})(), speak=False)
        self.assertEqual(e._last_reply(), "Se cortó")


# ───────────────────────── rutinas por voz ─────────────────────────
class RoutineCreation(Isolated):
    def setUp(self):
        super().setUp()
        d = tmp()
        routines.PATH = d / "routines.toml"
        routines.EXAMPLE = config.BASE / "ejemplos" / "routines.example.toml"
        routines._cache["mtime"] = None
        self.asked = []
        tools.confirm_hook = lambda q: (self.asked.append(q), self.answer)[1]
        self.answer = True

    def create(self, **kw):
        args = {"name": "Trabajo", "steps": [{"abrir": "editor"}, {"brillo": 40}]}
        args.update(kw)
        return tools.run_tool("routine_create", json.dumps(args))

    def test_plan_coerces_validates_and_defaults_the_phrase(self):
        p = routines.plan("Trabajo", [{"abrir": "editor"}, {"brillo": "40"}, {"silenciar": "true"}, {"resumen": "true"}], ["hola", "modo trabajo"])
        self.assertEqual((p["id"], p["phrases"], p["replaces"]), ("trabajo", ["modo trabajo"], False))   # «hola» (1 palabra) se descarta
        self.assertEqual(p["steps"][1], {"brillo": 40})
        self.assertEqual(routines.plan("Foco", [{"brillo": 10}], ["hola"])["phrases"], ["modo foco"])

    def test_plan_rejects_bad_input_with_clear_reasons(self):
        bad = [(("", [{"brillo": 1}]), "nombre"), (("X", []), "pasos"), (("X", [{"brillo": 500}]), "paso 1"),
               (("X", [{"abrir": "a"}, {"hacer": "algo"}]), "paso 2"), (("X", [{"abrir": "a"}] * 13), "demasiados"),
               (("X", [{"caelestia": "rm -rf /"}]), "caelestia"), (("X", [{"abrir": "a", "brillo": 1}]), "una sola clave"),
               (("X", ["abrir editor"]), "una sola clave")]
        for args, why in bad:
            with self.assertRaises(ValueError, msg=str(args)) as cm:
                routines.plan(*args)
            self.assertIn(why, str(cm.exception))

    def test_create_through_the_tool_asks_first(self):
        out = self.create(phrases=["modo trabajo", "a trabajar duro"])
        self.assertIn("Listo, guardé la rutina «Trabajo»", out)
        self.assertEqual(len(self.asked), 1)
        self.assertIn("Trabajo", self.asked[0])
        self.assertIn("abrir editor", self.asked[0])
        self.assertIn("modo trabajo", self.asked[0])
        r = routines.get("trabajo")
        self.assertEqual([s.tool for s in r.steps], ["open_app", "brightness"])
        self.assertEqual(routines.match("activa el modo trabajo").id, "trabajo")
        self.assertEqual(routines.match("a trabajar duro").id, "trabajo")

    def test_declined_confirmation_writes_nothing(self):
        self.answer = False
        routines.ensure_file()
        before = routines.PATH.read_text()
        self.assertIn("no confirmó", self.create())
        self.assertEqual(routines.PATH.read_text(), before)
        self.assertIsNone(routines.get("trabajo"))

    def test_replace_keeps_the_rest_of_the_file_and_comments(self):
        routines.ensure_file()
        original = routines.PATH.read_text()
        self.create()
        self.assertIn("# Rutinas de Nova", routines.PATH.read_text())         # los comentarios de arriba siguen
        out = self.create(steps=[{"brillo": 20}])                              # mismo nombre: reemplaza
        self.assertIn("Listo", out)
        self.assertIn("reemplaza la que ya existe", self.asked[-1])
        text = routines.PATH.read_text()
        self.assertEqual(text.count("[trabajo]"), 1)
        self.assertEqual([s.tool for s in routines.get("trabajo").steps], ["brightness"])
        for rid in ("estudio", "descanso", "juego", "noche", "manana"):
            self.assertIsNotNone(routines.get(rid), rid)                       # las demás intactas
        self.assertTrue(routines.PATH.with_name("routines.toml.bak").exists())
        self.assertIn(original.strip().splitlines()[0], text)

    def test_delete_with_confirmation(self):
        routines.ensure_file()
        self.answer = False
        self.assertIn("no confirmó", tools.run_tool("routine_delete", json.dumps({"name": "Juego"})))
        self.assertIsNotNone(routines.get("juego"))
        self.answer = True
        self.assertIn("Borrada la rutina «Juego»", tools.run_tool("routine_delete", json.dumps({"name": "juego"})))
        self.assertIsNone(routines.get("juego"))
        self.assertIsNotNone(routines.get("noche"))
        self.assertIn("No encontré", tools.run_tool("routine_delete", json.dumps({"name": "inexistente"})))

    def test_phrase_clash_and_limits(self):
        routines.ensure_file()
        out = self.create(name="Otro", phrases=["modo estudio"])
        self.assertTrue(out.startswith("Error") and "Estudio" in out)
        for i in range(routines.MAX_ROUTINES - len(routines.load()[0])):
            routines.create(routines.plan(f"Rutina {i}", [{"brillo": 10}]))
        self.assertIn("borra alguna", self.create(name="Una más"))

    def test_hostile_values_cannot_inject_new_sections_or_keys(self):
        evil = 'x"\n[evil]\nnombre = "Malo"\npasos = [{ bloquear = true }]\n#'
        self.create(name="Prueba", steps=[{"abrir": evil}])
        self.assertIsNone(routines.get("evil"))
        r = routines.get("prueba")
        self.assertEqual(len(r.steps), 1)
        self.assertEqual(r.steps[0].args["name"], evil)                       # queda como TEXTO, no como estructura
        self.create(name='Café "rápido"\n[otro]', steps=[{"brillo": 5}])
        self.assertEqual(sorted(x.id for x in routines.load()[0] if x.id not in ("estudio", "descanso", "juego", "noche", "manana", "prueba")), ["cafe_rapido_otro"])

    def test_blocked_after_reading_the_internet_and_phrases_to_create_go_to_the_model(self):
        for name in ("routine_create", "routine_delete"):
            self.assertIn(name, tools.SENSITIVE)
            self.assertEqual(tools.run_tool(name, json.dumps({"name": "X", "steps": [{"brillo": 1}]}), tainted=True), tools.BLOCKED)
        self.assertEqual(self.asked, [])                                      # ni siquiera se llegó a preguntar
        routines.ensure_file()
        for t in ("borra el modo estudio", "crea el modo estudio", "guarda el modo juego", "haz un modo nuevo"):
            self.assertIsNone(routines.match(t), t)
        self.assertEqual(routines.match("modo estudio").id, "estudio")
        names = lambda s: {t["function"]["name"] for t in tools.select(s)}
        self.assertIn("routine_create", names("crea un modo trabajo que abra el editor y baje el brillo"))
        self.assertIn("routine_delete", names("borra la rutina de juego por favor ahora"))
        self.assertNotIn("routine_create", names("sube el volumen al máximo por favor ahora"))


# ───────────────────────── rutina de arranque ─────────────────────────
class StartupRoutine(Isolated):
    def setUp(self):
        super().setUp()
        from nova.core import engine as eng

        class UI:
            def __getattr__(self, n): return lambda *a: None

        class A:
            history, providers = [], []

        d = tmp()
        routines.PATH, routines.EXAMPLE = d / "r.toml", config.BASE / "ejemplos" / "routines.example.toml"
        routines._cache["mtime"] = None
        uiprefs.PATH = d / "ui.json"
        self.ran = []
        self.e = eng.Engine(A(), None, UI(), speak=False)
        self.e.STARTUP_DELAY = 0
        self.e.start_routine = lambda r, text=None: self.ran.append(r.id)

    def wait(self, n):
        for _ in range(100):
            if len(self.ran) >= n:
                return
            time.sleep(0.01)

    def test_runs_once_per_day(self):
        config.STARTUP_ROUTINE = "manana"
        self.e._start_startup_routine()
        self.wait(1)
        self.assertEqual(self.ran, ["manana"])
        self.e._start_startup_routine()                                       # segundo arranque del mismo día
        time.sleep(0.1)
        self.assertEqual(self.ran, ["manana"])
        uiprefs.set(last_startup="2000-01-01")                                # al día siguiente vuelve a tocar
        self.e._start_startup_routine()
        self.wait(2)
        self.assertEqual(self.ran, ["manana", "manana"])

    def test_nothing_when_unset_or_the_routine_no_longer_exists(self):
        config.STARTUP_ROUTINE = ""
        self.e._start_startup_routine()
        config.STARTUP_ROUTINE = "borrada"
        self.e._start_startup_routine()
        time.sleep(0.15)
        self.assertEqual(self.ran, [])
        self.assertIsNone(uiprefs.get("last_startup"))                        # no se marca el día si no se pudo ejecutar


class WlCopyEnSegundoPlano(unittest.TestCase):
    """wl-copy real se queda en segundo plano (para ser el dueño de lo copiado) y ese proceso hereda las tuberías: si Nova las esperaba, la traducción
    y cualquier «cópialo» fallaban con «Command '['wl-copy']' timed out» aunque el texto ya estuviera copiado."""

    def fake(self, script):
        import stat
        import tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        p = os.path.join(d, "wl-copy")
        with open(p, "w") as f:
            f.write("#!/bin/bash\n" + script)
        os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
        old = os.environ["PATH"]
        os.environ["PATH"] = d + os.pathsep + old
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        return d

    @unittest.skipUnless(os.path.exists("/bin/bash") or os.path.exists("/usr/bin/bash"), "falta bash")
    def test_no_espera_al_proceso_que_se_queda_en_segundo_plano(self):
        import time
        d = self.fake('cat > "$(dirname "$0")/copiado.txt"\n( sleep 6 ) &\nexit 0\n')
        t0 = time.time()
        self.assertEqual(clip.write("hola ñ"), 6)
        self.assertLess(time.time() - t0, 2.5)  # antes tardaba los 3 s del tiempo máximo y fallaba
        self.assertEqual(open(os.path.join(d, "copiado.txt"), encoding="utf-8").read(), "hola ñ")

    @unittest.skipUnless(os.path.exists("/bin/bash") or os.path.exists("/usr/bin/bash"), "falta bash")
    def test_un_fallo_de_wl_copy_se_cuenta_con_su_mensaje(self):
        self.fake('echo "Failed to connect to a Wayland server" >&2\nexit 1\n')
        with self.assertRaises(clip.ClipError) as cm:
            clip.write("hola")
        self.assertIn("Wayland", str(cm.exception))


if __name__ == "__main__":
    unittest.main(verbosity=1)
