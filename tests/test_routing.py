"""Auditoría de órdenes: quién se queda con cada frase (clima, música, archivos, rutinas), y los archivos de estado (temporizadores) a prueba de cortes y carreras."""
import json
import os
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.ai import intents, tools
from nova.core import atomic
from nova.features import routines


class Weather(unittest.TestCase):
    def test_real_weather_questions_still_work(self):
        for q in ("qué tiempo hace hoy", "cómo está el clima", "va a llover mañana", "hace frío", "cuántos grados hay", "cómo está el tiempo", "pronóstico de mañana"):
            self.assertIsNotNone(intents.resolve(q), q)

    def test_other_uses_of_those_words_are_not_the_weather(self):
        for q in ("cuál es la temperatura de la cpu", "dime el tiempo que queda", "cuánto es el tiempo del temporizador", "la temperatura del procesador",
                  "hace calor, enciende el ventilador", "baja la temperatura del equipo", "no tengo el tiempo suficiente para terminar todo esto de hoy ahora"):
            self.assertIsNone(intents.resolve(q), q)


class Music(unittest.TestCase):
    def test_a_video_or_a_show_is_not_searched_as_music(self):
        for q in ("reproduce el video", "reproduce la serie", "reproduce esto", "reproduce el capítulo 3", "reproduce la película"):
            self.assertIsNone(intents.resolve(q), q)
        for q in ("reproduce Shakira", "quiero escuchar jazz", "pon música de Soda Stereo", "quiero escuchar un podcast de historia"):
            self.assertIsNotNone(intents.resolve(q), q)

    def test_put_on_a_song_is_music_not_opening_a_file(self):
        self.assertIsNone(intents.resolve("ponme una canción"))                          # lo decide el modelo: reproductor del usuario
        self.assertIsNotNone(intents.resolve("ponme el pdf que descargué ayer"))         # y «ponme» sigue sirviendo para archivos


class RoutinePhrases(unittest.TestCase):
    def routine(self, *phrases):
        return types.SimpleNamespace(name="R", phrases=list(phrases))

    def test_exact_phrase_detection_allows_polite_fillers(self):
        r = self.routine("modo descanso", "pausa")
        for t in ("modo descanso", "Nova, modo descanso", "pon modo descanso por favor", "activa el modo descanso".replace("el ", ""), "pausa", "nova, pausa"):
            self.assertTrue(routines.says_exactly(r, t), t)
        for t in ("pausa la canción", "ponme una pausa de 5 minutos", "modo descanso para el equipo"):
            self.assertFalse(routines.says_exactly(r, t), t)


class RoutineMatching(unittest.TestCase):
    """Una frase de rutina solo salta si a su alrededor hay palabras de cortesía, no contenido nuevo (así «pausa la canción» no lanza Descanso)."""

    def match(self, text, *routine_defs):
        rs = [types.SimpleNamespace(name=n, phrases=list(ph)) for n, ph in routine_defs]
        with mock.patch.object(routines, "load", return_value=(rs, [])):
            r = routines.match(text)
        return r.name if r else None

    DEFS = (("Estudio", ["modo estudio", "a estudiar"]), ("Descanso", ["modo descanso", "pausa"]), ("Juego", ["a jugar"]), ("Hostil", ["pon"]))

    def test_polite_variants_still_match(self):
        for t, name in (("modo estudio", "Estudio"), ("Nova, ponte en modo estudio ya", "Estudio"), ("activa el modo descanso por favor", "Descanso"),
                        ("pausa", "Descanso"), ("a estudiar", "Estudio"), ("quiero a jugar", "Juego"), ("pon modo estudio", "Estudio")):
            self.assertEqual(self.match(t, *self.DEFS), name, t)

    def test_the_phrase_inside_another_request_does_not_fire_the_routine(self):
        for t in ("pausa la canción", "pausa el temporizador", "pon un temporizador de 5 minutos", "voy a jugar con mis amigos mañana",
                  "pon música tranquila", "ponme una pausa de cinco minutos para el café", "empieza a estudiar matemáticas con calma por la tarde"):
            self.assertIsNone(self.match(t, *self.DEFS), t)

    def test_questions_and_negations_never_fire_a_routine(self):
        for t in ("qué es el modo estudio", "desactiva el modo estudio", "no quiero modo descanso"):
            self.assertIsNone(self.match(t, *self.DEFS), t)

    def test_the_longest_phrase_wins(self):
        self.assertEqual(self.match("modo estudio", ("Corta", ["modo"]), ("Larga", ["modo estudio"])), "Larga")


class Atomic(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.state = self.tmp / "timers.json"
        p = mock.patch.object(tools, "STATE", self.state)
        p.start()
        self.addCleanup(p.stop)

    def test_write_json_is_atomic_and_leaves_no_temporary_files(self):
        atomic.write_json(self.tmp / "a.json", {"x": 1})
        self.assertEqual(json.loads((self.tmp / "a.json").read_text()), {"x": 1})
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.suffix == ".tmp"], [])

    def test_a_failed_write_keeps_the_old_file(self):
        atomic.write_json(self.tmp / "a.json", {"x": 1})
        with mock.patch.object(atomic.os, "replace", side_effect=OSError("disco lleno")):
            with self.assertRaises(OSError):
                atomic.write_json(self.tmp / "a.json", {"x": 2})
        self.assertEqual(json.loads((self.tmp / "a.json").read_text()), {"x": 1})
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.suffix == ".tmp"], [])

    def test_a_corrupt_timers_file_is_set_aside_not_silently_lost(self):
        self.state.write_text('[{"unit": "a", "mess')
        self.assertEqual(tools._load(), [])
        self.assertTrue((self.tmp / "timers.json.corrupto").exists())

    def test_concurrent_timer_updates_do_not_lose_any(self):
        def add(i):
            tools._update(lambda cur, i=i: cur + [{"unit": f"u{i}", "message": "m", "fire_at": time.time() + 99, "total": 99}])
        threads = [threading.Thread(target=add, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(t["unit"] for t in tools._load()), sorted(f"u{i}" for i in range(12)))

    def test_marking_a_timer_fired_and_scheduling_another_do_not_step_on_each_other(self):
        tools._save([{"unit": "viejo", "message": "x", "fire_at": time.time() + 50, "total": 50}])
        with mock.patch.object(tools, "_run_unit"):
            ths = [threading.Thread(target=tools._schedule, args=(30 + i, f"t{i}")) for i in range(6)] + [threading.Thread(target=tools.mark_fired, args=("viejo",))]
            for t in ths:
                t.start()
            for t in ths:
                t.join()
        left = [t["message"] for t in tools._load()]
        self.assertEqual(sorted(left), sorted(f"t{i}" for i in range(6)))


class DoctorPhrases(unittest.TestCase):
    def test_the_doctor_warns_about_phrases_that_are_also_music_commands(self):
        from nova.core import doctor
        rows = []

        class D:
            def section(self, t): pass
            def row(self, status, name, detail="", hint=""): rows.append((status, name, detail))

        fake = [types.SimpleNamespace(name="Descanso", phrases=["modo descanso", "pausa"], steps=[]),
                types.SimpleNamespace(name="Foco", phrases=["foco"], steps=[])]
        with mock.patch.object(routines, "load", return_value=(fake, [])), mock.patch.object(routines, "PATH", Path(__file__)):
            doctor.rutinas(D())
        warn = [r for r in rows if r[0] == doctor.WARN]
        self.assertEqual(len(warn), 1)
        self.assertIn("«pausa»", warn[0][1])
        self.assertTrue(any("«foco»" in r[1] and r[0] == doctor.INFO for r in rows))      # una sola palabra: aviso suave


# Frases de conversación normal (con palabras que también aparecen en órdenes: tiempo, tema, temperatura, pausa, nota, pantalla…). Ninguna debe
# ser capturada por una orden local: tienen que llegar al modelo. Si una orden nueva se come una de estas, este test lo avisa.
CONVERSATION = [
    'cuéntame algo interesante',
    'cuál es la capital de Francia',
    'cuánto es 15 por 12',
    'qué significa la palabra efímero',
    'explícame cómo funciona un motor',
    'me siento cansado hoy',
    'tengo mucho trabajo que hacer',
    'necesito un consejo',
    'cómo se dice hola en inglés',
    'traduce hola al francés',
    'dime un dato curioso',
    'qué pasó en 1969',
    'quién ganó el mundial de 2010',
    'dame una receta de pasta',
    'cuántos días faltan para navidad',
    'cuánto tiempo tarda en hervir el agua',
    'cuánto tiempo se tarda en llegar a la luna',
    'qué tiempo verbal es "comeré"',
    'el tiempo pasa muy rápido',
    'no tengo tiempo para leer',
    'hace mucho tiempo que no salgo',
    'me gustaría tener más tiempo libre',
    'la temperatura de ebullición del agua',
    'a qué temperatura se derrite el hielo',
    'cuántos grados tiene un círculo',
    'hoy es un buen día',
    'mañana tengo un examen',
    'mañana voy a viajar',
    'el clima político está tenso',
    'me gusta la música clásica',
    'la canción de ayer estuvo buena',
    'esa canción me recuerda a mi infancia',
    'quién canta esa canción',
    'qué disco sacó Soda Stereo en 1990',
    'la pantalla de mi celular está rota',
    'mi ventana está sucia',
    'la reunión estuvo larga',
    'anoté mal el número',
    'mi nota en matemáticas fue un 6',
    'la lista de invitados es larga',
    'tengo que ir a comprar leche',
    'no encuentro mis llaves',
    'abre tu mente',
    'para qué sirve la memoria RAM',
    'sube de nivel en el juego',
    'baja la voz por favor',
    'la batería de mi teléfono dura poco',
    'cuánto cuesta un iphone',
    'recomiéndame una película',
    'pon atención a lo que te digo',
    'pon cuidado',
    'ponte cómodo',
    'sigue hablando',
    'sigue con lo que decías',
    'continúa con la historia',
    'para ya',
    'salta de alegría',
    'siguiente pregunta',
    'otra pregunta',
    'cambia de tema',
    'pausa para pensar',
    'hagamos una pausa',
    'tomemos un descanso',
    'estoy en modo estudio hoy',
    'quiero estudiar',
    'descansa un poco',
    'termina la frase',
    'la sesión estuvo buena',
    'sal de ahí',
    'busca la palabra en el diccionario',
    'busca el significado de efímero',
    'copia la receta que te dije',
    'lee el libro conmigo',
    'traduce esta frase al inglés: buenos días',
    'recuérdame qué dijiste antes',
    'qué dijiste',
    'repite lo último',
    'resume lo anterior',
    'qué hora es en Tokio',
    'qué día es hoy',
    'en qué año estamos',
    'cuántos años tiene la luna',
    'mi ciudad favorita es Roma',
    'vivo en una ciudad pequeña',
    'mándale saludos a mi mamá',
    'dile a mi hermano que venga',
    'envíame un chiste',
    'dime un trabalenguas',
    'qué opinas del café',
    'apaga la luz',
    'enciende el ventilador',
    'subí de peso',
    'me duele la cabeza',
    'hace calor aquí',
    'qué calor hace',
]


class ConversationIsNotHijacked(unittest.TestCase):
    def test_ordinary_sentences_reach_the_model(self):
        from nova.system import playback, vision
        with mock.patch.object(playback, "active", return_value=True):                      # lo peor para las órdenes de música: hay algo sonando
            grabbed = []
            for t in CONVERSATION:
                if (intents.resolve(t) or vision.match_grab(t) or vision.match_reply(t) or vision.match(t) or vision.match_follow(t)
                        or routines.list_query(t) or intents.is_farewell(t)):
                    grabbed.append(t)
        self.assertEqual(grabbed, [], "frases normales capturadas por una orden local")

    def test_change_the_subject_is_not_next_song(self):
        from nova.system import playback
        with mock.patch.object(playback, "active", return_value=True):
            self.assertIsNone(intents.resolve("cambia de tema"))
            self.assertIsNotNone(intents.resolve("cambia de canción"))
            self.assertIsNotNone(intents.resolve("siguiente tema"))


if __name__ == "__main__":
    unittest.main()
