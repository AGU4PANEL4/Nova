#!/usr/bin/env python3
"""Pruebas de «buenos días»/clima, notas, recordatorios recurrentes, dictado y música (sin red ni equipo):  python -m tests.test_daily"""
import json
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path

from nova.features import briefing
from nova.voice import dictation
from nova.ai import intents
from nova.system import music
from nova.features import notes, reminders
from nova.ai import tools


import shutil
import subprocess

_PATCHED = [(music, "play"), (music, "stop"), (music, "control"), (music, "_prop"), (music, "_ipc"), (music, "_proc"),
            (shutil, "which"), (subprocess, "Popen"), (dictation, "_run"), (briefing, "_get_json"), (tools, "_load")]


class Isolated(unittest.TestCase):
    """Guarda y restaura todo lo que las pruebas sustituyen, para que ninguna contamine a otra."""

    def setUp(self):
        super().setUp()
        self._saved = [(o, n, getattr(o, n)) for o, n in _PATCHED]

    def tearDown(self):
        super().tearDown()
        for o, n, v in self._saved:
            setattr(o, n, v)


def fresh():
    d = Path(tempfile.mkdtemp())
    notes.DIR, notes.NOTES, notes.REMS = d, d / "notes.json", d / "reminders.json"
    briefing.PLACE_PATH = d / "place.json"
    reminders.LAST = d / "last_reminder.json"  # que las pruebas no escriban en tu carpeta real
    briefing._cache.update(key=None)


GEO = {"results": [{"name": "Santiago", "admin1": "Región Metropolitana", "country": "Chile", "latitude": -33.45, "longitude": -70.66}]}
FC = {"current": {"temperature_2m": 18.4, "apparent_temperature": 17.2, "weather_code": 2},
      "daily": {"weather_code": [2, 61, 3], "temperature_2m_max": [24.2, 21.0, 22], "temperature_2m_min": [11.6, 10.4, 9],
                "precipitation_probability_max": [10, 60, 0]}}


def fake_net(url, params, timeout=6):
    return GEO if "geocoding" in url else FC


class Weather(Isolated):
    def setUp(self):
        super().setUp()
        fresh()
        briefing._get_json = fake_net

    def test_needs_city(self):
        with self.assertRaises(ValueError):
            briefing.weather_text()

    def test_today_and_tomorrow(self):
        p = briefing.set_city("Santiago")
        self.assertEqual(p["name"], "Santiago, Región Metropolitana, Chile")
        t = briefing.weather_text("today")
        self.assertIn("18 grados (sensación de 17), parcialmente nublado", t)
        self.assertIn("máxima de 24 y mínima de 12", t)
        self.assertNotIn("lluvia", t)  # 10 % no merece mención
        self.assertIn("con lluvia ligera, entre 10 y 21 grados, con 60 % de probabilidad de lluvia", briefing.weather_text("tomorrow"))

    def test_unknown_city(self):
        briefing._get_json = lambda *a, **k: {"results": []}
        with self.assertRaises(ValueError):
            briefing.set_city("Zzzzz")

    def test_forecast_is_cached(self):
        calls = []
        briefing._get_json = lambda u, p, timeout=6: (calls.append(u), fake_net(u, p))[1]
        briefing.set_city("Santiago")
        calls.clear()
        briefing.weather_text()
        briefing.weather_text("tomorrow")
        self.assertEqual(len(calls), 1)

    def test_briefing_assembles_and_survives_failures(self):
        from nova.features import watches
        watches.PATH = notes.DIR / "w.json"
        briefing.set_city("Santiago")
        now = datetime.now().replace(hour=8, minute=0)
        notes.add_reminder("Llamar al banco", "23:30", "daily", now=now)
        notes.add_note("leche", "compras")
        tools._load = lambda: [{"fire_at": time.time() + 600, "message": "té"}]
        text = briefing.briefing(now)
        for frag in ("Buenos días", "Santiago", "a las 23:30 Llamar al banco", "1 temporizador activo", "1 en compras"):
            self.assertIn(frag, text)
        briefing._get_json = lambda *a, **k: (_ for _ in ()).throw(OSError("sin red"))
        briefing._cache.update(key=None)
        self.assertIn("No pude consultar el clima", briefing.briefing(now))


class Notes(Isolated):
    def setUp(self):
        super().setUp()
        fresh()

    def test_lists_labels_and_dedupe(self):
        a, new = notes.add_note("leche", "la lista de la compra")
        self.assertTrue(new)
        _, new2 = notes.add_note("Leche", "Compras")
        self.assertFalse(new2)
        self.assertEqual(notes.list_key("Mis compras"), notes.list_key("la lista de compra"))
        self.assertEqual(a["label"], "compra")
        notes.add_note("pan", "compras")
        self.assertEqual(len(notes.items("compras")), 2)

    def test_done_remove_toggle_render(self):
        notes.add_note("llamar al banco")
        notes.add_note("llamar a mamá")
        self.assertEqual(notes.mark_done("banco"), ["llamar al banco"])
        self.assertEqual(len(notes.items()), 1)
        self.assertIn("mamá", notes.render())
        i = notes.items(include_done=True)[0]
        self.assertTrue(notes.toggle_id(i["id"]))   # la destacha...
        self.assertEqual(len(notes.items()), 2)
        self.assertTrue(notes.toggle_id(i["id"]))   # ...y la vuelve a tachar
        self.assertEqual(notes.remove_note("mamá"), ["llamar a mamá"])
        self.assertEqual(notes.clear_done(), 1)
        self.assertEqual(notes.render(), "No tienes notas pendientes.")

    def test_limits_and_empty(self):
        with self.assertRaises(ValueError):
            notes.add_note("   ")
        for i in range(notes.MAX_PER_LIST):
            notes.add_note(f"x{i}", "l")
        with self.assertRaises(ValueError):
            notes.add_note("uno más", "l")


class Reminders(Isolated):
    def setUp(self):
        super().setUp()
        fresh()
        self.mon = datetime(2026, 11, 9, 8, 0)  # lunes

    def test_weekly(self):
        r, _ = notes.add_reminder("banco", "09:00", "weekly", ["lunes", "jueves"], now=self.mon)
        self.assertEqual(datetime.fromtimestamp(r["next_fire"]), datetime(2026, 11, 9, 9, 0))
        n = notes.next_fire(r, datetime(2026, 11, 9, 9, 0))
        self.assertEqual(n, datetime(2026, 11, 12, 9, 0))  # el jueves
        self.assertEqual(notes.describe(r), "cada lunes y jueves a las 09:00")

    def test_weekdays_skips_weekend(self):
        r, _ = notes.add_reminder("gym", "07:00", "weekdays", now=datetime(2026, 11, 13, 20, 0))  # viernes tarde
        self.assertEqual(datetime.fromtimestamp(r["next_fire"]), datetime(2026, 11, 16, 7, 0))

    def test_monthly_skips_short_months(self):
        r, _ = notes.add_reminder("pago", "10:00", "monthly", on_date="2026-01-31", now=datetime(2026, 2, 1, 0, 0))
        self.assertEqual(datetime.fromtimestamp(r["next_fire"]), datetime(2026, 3, 31, 10, 0))

    def test_once_today_or_tomorrow_and_past_date(self):
        r, _ = notes.add_reminder("a", "09:00", now=datetime(2026, 11, 9, 8, 0))
        self.assertEqual(datetime.fromtimestamp(r["next_fire"]).day, 9)
        r, _ = notes.add_reminder("b", "07:00", now=datetime(2026, 11, 9, 8, 0))
        self.assertEqual(datetime.fromtimestamp(r["next_fire"]).day, 10)
        with self.assertRaises(ValueError):
            notes.add_reminder("c", "09:00", on_date="2026-11-01", now=self.mon)

    def test_validation(self):
        for args in (("x", "25:00"), ("x", "nueve"), ("", "09:00"), ("x", "09:00", "weekly", [])):
            with self.assertRaises(ValueError, msg=str(args)):
                notes.add_reminder(*args, now=self.mon)
        with self.assertRaises(ValueError):
            notes.add_reminder("x", "09:00", "weekly", ["funday"], now=self.mon)

    def test_time_formats_and_dedupe(self):
        self.assertEqual(notes.parse_time("9"), "09:00")
        self.assertEqual(notes.parse_time("18.30"), "18:30")
        notes.add_reminder("banco", "9:00", "daily", now=self.mon)
        _, new = notes.add_reminder("Banco", "09:00", "daily", now=self.mon)
        self.assertFalse(new)

    def test_fire_reschedules_or_finishes(self):
        a, _ = notes.add_reminder("diario", "09:00", "daily", now=self.mon)
        b, _ = notes.add_reminder("único", "09:30", now=self.mon)
        at = datetime(2026, 11, 9, 9, 31)
        fa, fb = notes.fire(a["id"], at), notes.fire(b["id"], at)
        self.assertTrue(fa["active"])
        self.assertEqual(datetime.fromtimestamp(fa["next_fire"]), datetime(2026, 11, 10, 9, 0))
        self.assertFalse(fb["active"])
        self.assertIsNone(notes.fire(b["id"], at))  # no se dispara dos veces

    def test_scheduler_sweep_and_missed(self):
        got = []
        s = notes.ReminderScheduler(lambda r, missed: got.append((r["text"], missed)))
        notes.add_reminder("a tiempo", "09:00", "daily", now=self.mon)
        notes.add_reminder("perdido", "07:00", "daily", now=datetime(2026, 11, 8, 20, 0))
        notes.add_reminder("antiguo", "01:00", "daily", now=datetime(2026, 11, 1, 20, 0))
        s.sweep(datetime(2026, 11, 9, 9, 0, 30), first=True)
        self.assertEqual(sorted(got), [("a tiempo", False), ("perdido", True)])  # el muy antiguo se reprograma sin avisar
        got.clear()
        s.sweep(datetime(2026, 11, 9, 9, 1))
        self.assertEqual(got, [])  # ya no vuelven a sonar hoy

    def test_today_list(self):
        notes.add_reminder("tarde", "18:00", now=self.mon)
        notes.add_reminder("mañana", "07:00", now=self.mon)
        self.assertEqual(notes.today_reminders(self.mon), [("18:00", "tarde")])
        self.assertIn("tarde", notes.reminders_text())
        self.assertEqual(notes.cancel_reminder("tarde"), ["tarde"])


class Dictation(Isolated):
    def setUp(self):
        super().setUp()
        self.calls = []
        dictation._run = lambda cmd: self.calls.append(cmd)
        self._which = dictation.shutil.which
        dictation.shutil.which = lambda p: "/usr/bin/wtype"

    def tearDown(self):
        super().tearDown()
        dictation.shutil.which = self._which

    def test_detection(self):
        for t in ("modo dictado", "Empieza a dictar", "activa el dictado", "quiero dictar"):
            self.assertTrue(dictation.is_start(t), t)
        for t in ("fin del dictado", "termina el dictado", "deja de dictar", "Salir del dictado."):
            self.assertTrue(dictation.is_end(t), t)
        for t in ("qué es el dictado en la escuela", "hola"):
            self.assertFalse(dictation.is_start(t) or dictation.is_end(t), t)

    def test_oneshot(self):
        self.assertEqual(dictation.oneshot("Teclea Hola Mundo"), "Hola Mundo")
        self.assertEqual(dictation.oneshot("escribe esto: nos vemos mañana"), "nos vemos mañana")
        self.assertEqual(dictation.oneshot("dicta: la reunión es a las 5"), "la reunión es a las 5")
        for t in ("escribe un poema sobre el mar", "escríbeme un correo", "dicta"):
            self.assertIsNone(dictation.oneshot(t), t)

    def test_session_types_and_never_sends_newlines(self):
        s = dictation.Session()
        self.assertEqual(s.apply("Hola\nmundo\x07 ls -la; rm -rf /")[0], "typed")
        self.assertEqual(self.calls[-1], ["wtype", "--", "Hola mundo ls -la; rm -rf / "])
        self.assertNotIn("\n", self.calls[-1][-1])
        self.assertEqual(s.apply("-k Return")[0], "typed")           # un texto que parece opción no es una opción
        self.assertEqual(self.calls[-1][:2], ["wtype", "--"])

    def test_commands(self):
        s = dictation.Session()
        s.apply("hola")
        self.assertEqual(s.apply("nueva línea")[0], "enter")
        self.assertEqual(self.calls[-1], ["wtype", "-k", "Return"])
        s.apply("nuevo párrafo")
        self.assertEqual(self.calls[-1], ["wtype", "-k", "Return", "-k", "Return"])
        s.apply("hola amigo")
        self.assertEqual(s.apply("borra eso")[0], "deleted")
        self.assertEqual(self.calls[-1].count("BackSpace"), len("hola amigo") + 1)
        self.assertEqual(s.apply("borra eso")[0], "empty")
        self.assertEqual(s.apply("fin del dictado")[0], "end")

    def test_missing_wtype(self):
        dictation.shutil.which = lambda p: None
        with self.assertRaises(dictation.DictationError):
            dictation.Session().type("hola")

    def test_never_exposed_to_the_model(self):
        self.assertNotIn("dictation", " ".join(tools.FUNCS))
        self.assertFalse(any("wtype" in json.dumps(t) for t in tools.TOOLS))


class Dummy:
    def poll(self):
        return None

    def terminate(self):
        pass

    def wait(self, t=None):
        pass


class Music(Isolated):
    def tearDown(self):
        super().tearDown()
        music._proc = None

    def test_query_guard(self):
        for bad in ("", "https://youtube.com/watch?v=x", "--script=/tmp/x.lua", "file:///etc/passwd"):
            with self.assertRaises(music.MusicError, msg=bad):
                music.clean_query(bad)
        self.assertEqual(music.clean_query("  Soda\nStereo  "), "Soda Stereo")

    def test_play_builds_safe_command_and_returns_title(self):
        seen = {}
        music.shutil.which = lambda p: "/usr/bin/" + p
        music.subprocess.Popen = lambda cmd, **kw: (seen.setdefault("cmd", cmd), Dummy())[1]
        music._prop = lambda n: "Soda Stereo - De Música Ligera"
        music.stop = lambda: None
        title = music.play("soda stereo")
        self.assertEqual(title, "Soda Stereo - De Música Ligera")
        cmd = seen["cmd"]
        self.assertEqual(cmd[0], "mpv")
        self.assertIn("--no-video", cmd)
        self.assertEqual(cmd[-1], "ytdl://ytsearch5:soda stereo")
        self.assertIsInstance(cmd, list)  # nunca por shell

    def test_missing_programs(self):
        music.shutil.which = lambda p: None
        with self.assertRaises(music.MusicError):
            music.play("algo")

    def test_control(self):
        self.assertEqual(music.control("pause"), "No hay música sonando.")
        sent = []
        music._proc = Dummy()
        music._ipc = lambda cmd, timeout=2: (sent.append(cmd), {"error": "success", "data": True})[1]
        music._prop = lambda n: True if n == "pause" else "Tema X"
        self.assertEqual(music.control("pause"), "En pausa.")
        self.assertEqual(sent[-1], ["set_property", "pause", True])
        music.control("resume")
        self.assertEqual(sent[-1], ["set_property", "pause", False])
        music.control("next")
        self.assertEqual(sent[-1], ["playlist-next", "force"])
        self.assertIn("En pausa: Tema X", music.control("now"))

    def test_media_tool_routes_to_mpv_when_running(self):
        music._proc = Dummy()
        got = []
        music.control = lambda a: got.append(a) or "ok"
        self.assertEqual(tools.run_tool("media", json.dumps({"action": "play-pause"})), "ok")
        self.assertEqual(got, ["toggle"])


class Intents(Isolated):
    def setUp(self):
        super().setUp()
        fresh()
        music._proc = None

    def tearDown(self):
        super().tearDown()
        music._proc = None

    def test_routing(self):
        yes = ["buenos días", "Buenos días.", "dame el resumen", "qué tengo hoy", "qué tiempo hace", "va a llover mañana",
               "pon música de Soda Stereo", "pon la canción Persiana Americana", "reproduce Shakira", "quiero escuchar jazz",
               "anota que debo llamar al banco", "añade leche a la lista de compras", "agrega pan a mi lista de compras"]
        no = ["pon el brillo al 50", "apaga el clima", "toca el botón rojo", "buenas noches", "hola", "sube el volumen",
              "enciende la luz del clima", "pon un temporizador de 5 minutos"]
        for t in yes:
            self.assertIsNotNone(intents.resolve(t), t)
        for t in no:
            self.assertIsNone(intents.resolve(t), t)

    def test_city(self):
        briefing._get_json = fake_net
        self.assertEqual(intents.resolve("mi ciudad es Santiago")(lambda s: None), "Listo, tu ciudad es Santiago, Región Metropolitana, Chile.")
        self.assertEqual(briefing.get_place()["lat"], -33.45)
        self.assertIsNone(intents.resolve("estoy en casa"))  # no se adivina la ciudad de frases sueltas

    def test_music_controls_only_when_playing(self):
        self.assertIsNone(intents.resolve("pausa"))
        self.assertIsNone(intents.resolve("siguiente canción"))
        music._proc = Dummy()
        for t in ("pausa", "siguiente canción", "para la música", "qué suena", "sigue la música", "canción anterior"):
            self.assertIsNotNone(intents.resolve(t), t)

    def test_note_jobs(self):
        said = []
        self.assertEqual(intents.resolve("añade leche a la lista de compras")(said.append), "Anotado: leche en compras.")
        self.assertEqual(intents.resolve("Anota que debo llamar al banco")(said.append), "Anotado: debo llamar al banco.")
        self.assertEqual(said, ["Anotado: leche en compras.", "Anotado: debo llamar al banco."])
        self.assertEqual([i["text"] for i in notes.items("compras")], ["leche"])

    def test_play_job_reports_errors(self):
        music.play = lambda q: (_ for _ in ()).throw(music.MusicError("falta mpv"))
        r = intents.resolve("reproduce Shakira")(lambda s: None)
        self.assertIn("No pude poner eso", r)


class Farewell(Isolated):
    def test_detection(self):
        yes = ["eso es todo", "Eso es todo, gracias", "gracias, eso es todo", "ok gracias nada más", "ya está", "ya está, gracias", "hasta luego",
               "Hasta luego, Nova", "adiós", "chao", "nada más", "ya no necesito nada más", "buenas noches", "termina la conversación",
               "muchas gracias, eso es todo por ahora", "listo, es todo",
               "quiero dar por terminada la conversación", "quiero terminar la conversación", "vamos a terminar la conversación", "ya puedes dejar de escuchar",
               "deja de escucharme", "no me escuches más", "ya no quiero hablar más", "finaliza la charla", "duérmete", "nova, da por terminada la conversación",
               "ya puedes cerrar la conversación, gracias", "no respondas más"]
        no = ["gracias", "hola", "qué hora es", "ya está lista la cena?", "nada más sube el volumen", "eso es todo lo que sé sobre el clima de hoy en chile",
              "pon música", "apaga todo", "adiós mundo cruel hasta nunca más me voy",
              "quiero escuchar música", "no quiero escuchar música triste", "termina la descarga", "cierra la ventana", "deja de reproducir",
              "no respondas el correo de juan", "quiero terminar el informe", "dar por terminado el contrato", "para de escuchar música rock en español"]
        for t in yes:
            self.assertTrue(intents.is_farewell(t), t)
        for t in no:
            self.assertFalse(intents.is_farewell(t), t)


class ToolGating(Isolated):
    def names(self, text, history=()):
        sel = tools.select(text, history)
        return {t["function"]["name"] for t in (sel if sel is not None else tools.TOOLS)}

    def test_core_always_and_optional_on_demand(self):
        n = self.names("sube el volumen al máximo por favor ahora")
        self.assertIn("volume", n)
        self.assertTrue(n.isdisjoint({"notes", "reminder", "weather", "music", "look_at_screen", "watch_create"}))
        self.assertIn("weather", self.names("va a llover mañana por la tarde en mi ciudad"))
        self.assertIn("reminder", self.names("recuérdame todos los lunes a las nueve llamar al banco"))
        self.assertIn("notes", self.names("añade leche y pan a mi lista de compras por favor"))
        self.assertIn("music", self.names("pon algo tranquilo para trabajar un rato"))
        self.assertIn("watch_create", self.names("avísame cuando salga el capítulo nuevo de la serie"))
        self.assertIn("look_at_screen", self.names("qué dice este error que me sale en la ventana"))

    def test_short_texts_get_everything_and_followups_keep_their_group(self):
        self.assertEqual(len(self.names("sí")), len(tools.TOOLS))
        hist = [{"role": "assistant", "tool_calls": [{"function": {"name": "weather"}}]}]
        self.assertIn("weather", self.names("y cómo estará el domingo por la noche", hist))
        self.assertNotIn("weather", self.names("y cómo estará el domingo por la noche"))

    def test_taint_blocks_new_tools(self):
        for name in ("notes", "reminder", "music", "look_at_screen"):
            self.assertIn(name, tools.SENSITIVE)
            self.assertEqual(tools.run_tool(name, json.dumps({"action": "list"}), tainted=True), tools.BLOCKED)

    def test_tool_functions(self):
        fresh()
        r = tools.run_tool("notes", json.dumps({"action": "add", "text": "leche", "lista": "compras"}))
        self.assertIn("Anotado", r)
        self.assertIn("leche", tools.run_tool("notes", json.dumps({"action": "list", "lista": "compras"})))
        r = tools.run_tool("reminder", json.dumps({"action": "add", "text": "banco", "time": "09:00", "repeat": "weekly", "days": ["lunes"]}))
        self.assertIn("cada lunes a las 09:00", r)
        self.assertTrue(tools.run_tool("reminder", json.dumps({"action": "add", "text": "x", "time": "99"})).startswith("Error"))
        self.assertIn("Cancelado", tools.run_tool("reminder", json.dumps({"action": "cancel", "text": "banco"})))
        briefing._get_json = fake_net
        r = tools.run_tool("weather", json.dumps({"day": "today", "city": "Santiago"}))
        self.assertIn("Santiago", r)


    def test_loose_goodbyes_only_decide_whether_the_conversation_stays_open(self):
        yes = ["bueno nova, muchas gracias por todo, hasta luego", "gracias, nos vemos mañana", "abre firefox, es todo", "hasta luego nova",
               "muchas gracias, eso es todo por ahora", "ok, gracias, buenas noches"]
        no = ["qué hora es", "ya está lista la cena?", "eso es todo lo que sé sobre el clima de hoy en chile", "nada más sube el volumen", "gracias",
              "pon música"]
        for t in yes:
            self.assertTrue(intents.ends_with_farewell(t), t)
        for t in no:
            self.assertFalse(intents.ends_with_farewell(t), t)

    def test_her_own_goodbye_is_recognised_in_the_last_sentence(self):
        for r in ["Listo. Hasta luego, que tengas un buen día.", "Hecho. Aquí estaré cuando me necesites.", "Nos vemos mañana, descansa.", "Buenas noches."]:
            self.assertTrue(intents.reply_says_goodbye(r), r)
        for r in ["Son las tres y diez.", "Abrí Firefox. ¿Necesitas algo más?", "", "Hasta luego es una expresión que se usa para despedirse en español cuando alguien se va."]:
            self.assertFalse(intents.reply_says_goodbye(r), r)


class EngineDaily(Isolated):
    def setUp(self):
        super().setUp()
        fresh()
        from nova.core import engine as eng

        class UI:
            def __init__(self): self.ev = []
            def __getattr__(self, n): return lambda *a: self.ev.append((n, a))

        class Asst:
            history, providers = [], []
            def ask(self, *a, **k): raise AssertionError("no debe usar el modelo principal")
            def note_exchange(self, u, r): self.history += [u, r]

        class Speaker:
            said = []
            def say(self, t): self.said.append(t)
            def wait(self): pass
            def stop(self): pass
            def reset_marks(self): pass

        self.eng, self.ui, self.a, self.sp = eng, UI(), Asst(), Speaker()
        self.e = eng.Engine(self.a, self.sp, self.ui, speak=True)
        self.typed = []
        dictation._run = lambda cmd: self.typed.append(cmd)
        self._w = dictation.shutil.which
        dictation.shutil.which = lambda p: "/usr/bin/" + p
        self.eng.shutil.which = lambda p: "/usr/bin/" + p

    def tearDown(self):
        super().tearDown()
        dictation.shutil.which = self._w

    def test_note_and_greeting_run_locally(self):
        self.e.start_turn("añade leche a la lista de compras")
        self.e.turn_thread.join(5)
        self.assertEqual(self.sp.said[0], "Anotado: leche en compras.")
        self.assertIn(self.sp.said[1], self.e.FOLLOWUPS)  # al terminar lo pedido, deja claro que sigue atenta
        self.assertEqual(len(self.sp.said), 2)
        self.assertEqual(self.a.history[0], "añade leche a la lista de compras")

    def test_the_followup_can_be_turned_off(self):
        from nova.core import config
        old, config.FOLLOWUP_MODE = config.FOLLOWUP_MODE, "off"
        try:
            self.e.start_turn("añade pan a la lista de compras")
            self.e.turn_thread.join(5)
        finally:
            config.FOLLOWUP_MODE = old
        self.assertEqual(len(self.sp.said), 1)

    def test_the_followup_can_be_a_sound_instead_of_words(self):
        from nova.core import config
        dings = []
        old, config.FOLLOWUP_MODE = config.FOLLOWUP_MODE, "sound"
        self.eng.chime.play = lambda: dings.append(1)
        try:
            self.e.start_turn("añade pan a la lista de compras")
            self.e.turn_thread.join(5)
        finally:
            config.FOLLOWUP_MODE = old
        self.assertEqual(self.sp.said, ["Anotado: pan en compras."])  # no habla de más
        self.assertEqual(dings, [1])

    def test_no_thanks_right_after_the_followup_closes_the_conversation(self):
        e = self.e
        e.start_turn("añade pan a la lista de compras")
        e.turn_thread.join(5)
        self.assertGreater(e._awaiting_more, 0)                      # preguntó «¿algo más?» y espera la respuesta
        e.conv_until = time.time() + 100
        e.start_turn("no, gracias")
        e.turn_thread.join(5)
        self.assertIn(self.sp.said[-1], intents.BYE_REPLIES)
        self.assertEqual(e.conv_until, 0.0)                          # cerró: ya no escucha sin «Nova»
        self.assertEqual(e._awaiting_more, 0.0)

    def test_no_thanks_without_a_question_is_just_a_normal_sentence(self):
        self.assertIsNone(self.e._local_job("no, gracias"))           # nadie preguntó nada: no cierra por su cuenta
        self.e._awaiting_more = time.time() - 600                    # una pregunta vieja tampoco cuenta
        self.assertIsNone(self.e._local_job("no, gracias"))

    def test_the_card_hook_is_connected_and_turns_are_measured(self):
        from nova.core import latency
        got = []
        latency.PATH = Path(tempfile.mkdtemp()) / "lat.jsonl"
        self.e.start_turn("añade leche a la lista de compras")
        self.e.turn_thread.join(5)
        rows = latency.rows()
        self.assertEqual([r["kind"] for r in rows], ["local"])
        self.assertNotIn("leche", latency.PATH.read_text(encoding="utf-8"))  # solo tiempos: nunca lo que dijiste

    def test_farewell_closes_the_conversation_until_wake_word(self):
        e = self.e
        e.conv_until = time.time() + 100              # había una conversación abierta
        e.start_turn("gracias, eso es todo")
        e.turn_thread.join(5)
        self.assertEqual(e.conv_until, 0.0)           # ya no escucha sin «Nova»
        self.assertFalse(e.closing)
        self.assertIn(self.sp.said[-1], intents.BYE_REPLIES)
        self.assertNotIn("nova", self.sp.said[-1].lower())            # el detector del nombre podría oír su propia despedida
        self.assertGreater(e.deaf_until, time.time())                  # un margen corto tras despedirse...
        self.assertLess(e.deaf_until, time.time() + 3)                 # ...que no se queda abierto para siempre
        self.assertIn(("notice", ("💤 Conversación terminada. Di «Nova» para llamarme.",)), self.ui.ev)
        e.start_turn("qué hora es" if False else "añade leche a la lista de compras")  # una orden normal reabre la ventana de seguimiento
        e.turn_thread.join(5)
        self.assertGreater(e.conv_until, time.time())

    def test_a_model_goodbye_does_not_leave_the_conversation_open(self):
        e = self.e
        for user, reply in (("bueno nova, muchas gracias por todo, hasta luego", "De nada."),      # te despediste tú
                            ("gracias por todo", "Hasta luego, que tengas un buen día.")):          # se despidió ella
            e.conv_until, e.deaf_until, e.quiet_until = time.time() + 100, 0.0, 0.0
            e.turn = lambda text, token=None, spoken=None, r=reply: spoken.append(r)
            self.ui.ev.clear()
            e.turn_token = threading.Event()
            e._turn_main(user, e.turn_token, [])
            self.assertEqual(e.conv_until, 0.0, user)
            self.assertGreater(e.deaf_until, time.time())
            self.assertLess(e.deaf_until, time.time() + 3)
            self.assertIn(("notice", ("💤 Conversación terminada. Di «Nova» para llamarme.",)), self.ui.ev)

    def test_a_normal_answer_keeps_the_follow_up_window_open(self):
        e = self.e
        e.conv_until = 0.0
        e.turn = lambda text, token=None, spoken=None: spoken.append("Son las tres y diez.")
        e.turn_token = threading.Event()
        e._turn_main("qué hora es", e.turn_token, [])
        self.assertGreater(e.conv_until, time.time() + 10)

    def test_nothing_is_heard_while_saying_goodbye(self):
        e, seen = self.e, []
        orig = self.sp.say
        self.sp.say = lambda s: (seen.append(e.deaf_until), orig(s))[1]
        e.start_turn("quiero dar por terminada la conversación")
        e.turn_thread.join(5)
        self.assertEqual(seen, [float("inf")])                         # mientras habla, sordo del todo

    def test_dictation_flow(self):
        e = self.e
        e._start_local("modo dictado", e._begin_dictation)
        e.turn_thread.join(5)
        self.assertTrue(e.dictating)
        self.assertGreater(e.conv_until, time.time() + 60)  # sigue escuchando sin decir «Nova»
        e._dictate("Hola, esto es una prueba.")
        self.assertEqual(self.typed[-1], ["wtype", "--", "Hola, esto es una prueba. "])
        e._dictate("fin del dictado")
        self.assertFalse(e.dictating)
        self.assertIn("Dictado terminado.", self.sp.said)

    def test_dictation_idle_timeout(self):
        e = self.e
        e.dictating, e.dsession, e.dictate_until = True, dictation.Session(), time.time() - 1
        e._tick()
        self.assertFalse(e.dictating)

    def test_oneshot_type(self):
        self.e._type_once("hola mundo", None, lambda s: None)
        self.assertEqual(self.typed[-1], ["wtype", "--", "hola mundo "])

    def test_reminder_event(self):
        self.e.on_reminder({"text": "llamar al banco"}, False)
        self.e.on_reminder({"text": "tomar agua"}, True)
        self.assertEqual(self.e.pending_voice, ["Recordatorio: llamar al banco", "Se te pasó un recordatorio: tomar agua"])
        names = [n for n, _ in self.ui.ev]
        self.assertTrue({"notice", "toast", "emotion"} <= set(names))
        self.assertEqual(self.a.history[0], "(recordatorio automático)")


class ReadScreen(unittest.TestCase):
    """«Léeme la pantalla»: OCR local leído en voz alta (el principio) y completo en el chat."""

    def setUp(self):
        from nova.system import vision
        self.vision, self._see = vision, vision.see
        self.asked = []

        def fake_see(q, area="screen", mode="visual"):
            self.asked.append((q, area, mode))
            return self.result
        vision.see = fake_see
        self.result = vision.Seen(True, "Hola mundo. Esto es una prueba.", "ocr")

    def tearDown(self):
        self.vision.see = self._see

    def run_phrase(self, text):
        job = intents.resolve(text)
        if job is None:
            return None, []
        said = []
        return job(said.append), said

    def test_reads_screen_or_window_with_local_ocr(self):
        for text, area in (("lee la pantalla", "screen"), ("léeme esta ventana", "window"), ("léeme el texto de la pantalla", "screen"),
                           ("lee en voz alta la ventana", "window"), ("nova, lee lo que dice la ventana", "window")):
            self.asked.clear()
            reply, said = self.run_phrase(text)
            self.assertEqual(self.asked, [("", area, "text")], text)           # OCR local, sin modelo
            self.assertEqual(said, ["Hola mundo. Esto es una prueba."])
            self.assertTrue(reply.startswith("📖 "))

    def test_long_text_is_cut_for_the_voice_but_complete_in_chat(self):
        self.result = self.vision.Seen(True, "Una frase corta. " * 60, "ocr")
        reply, said = self.run_phrase("lee la pantalla")
        self.assertLess(len(said[0]), 520)
        self.assertTrue(said[0].endswith("Hay más; está en el chat."))
        self.assertGreater(len(reply), 900)

    def test_failures_are_spoken(self):
        self.result = self.vision.Seen(False, "No encuentro texto en la pantalla.", "")
        reply, said = self.run_phrase("lee la pantalla")
        self.assertEqual((reply, said), ("No encuentro texto en la pantalla.", ["No encuentro texto en la pantalla."]))

    def test_other_phrases_still_go_elsewhere(self):
        for t in ("lee mi correo", "lee la nota", "qué dice la pantalla"):
            self.assertIsNone(self.run_phrase(t)[0], t)
        self.assertEqual(self.asked, [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
