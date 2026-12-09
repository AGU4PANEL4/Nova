"""Búsqueda web con varias fuentes: lo que se dice cuando discrepan, el detalle de la última búsqueda, y que «pausa la canción» no lance una rutina."""
import os
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.ai import intents, llm, research, tools

PAGES = [
    {"title": "Final: 3-1", "url": "https://www.marca.com/a", "text": "El equipo ganó 3-1 con dos goles de Ana.", "date": "2026-12-03"},
    {"title": "Resumen", "url": "https://as.com/b", "text": "Victoria 3-1 en la final.", "date": "2026-12-03"},
    {"title": "Crónica", "url": "https://www.sport.es/c", "text": "El partido acabó 2-1 tras un gol anulado.", "date": "2026-12-02"},
]


class Research(unittest.TestCase):
    def setUp(self):
        research._RESULTS.clear()
        research.LAST.update(query="", at=0.0, sources=[])
        self.p = mock.patch.object(research, "_gather", return_value=(PAGES, PAGES, 0.1, 0.1))
        self.p.start()
        self.addCleanup(self.p.stop)

    def test_the_search_tells_the_model_to_name_who_disagrees_when_it_changes_the_answer(self):
        out = research.consensus_search("resultado de la final")
        self.assertIn("discrepa en algo que cambia la respuesta", out)
        self.assertIn("qué sitios dicen otra cosa", out)
        self.assertIn("marca.com", out)                                                # el modelo ve el sitio de cada fuente para poder nombrarlo

    def test_the_last_search_can_be_detailed_per_source_without_searching_again(self):
        self.assertIn("No hay una búsqueda reciente", research.last_digest())
        research.consensus_search("resultado de la final")
        with mock.patch.object(research, "_gather", side_effect=AssertionError("no debe buscar otra vez")):
            d = research.last_digest()
        for dom in ("marca.com", "as.com", "sport.es"):
            self.assertIn(dom, d)
        self.assertIn("2-1 tras un gol anulado", d)                                    # lo que dice la fuente discrepante
        self.assertIn("fecha: 2026-12-02", d)
        self.assertIn("resultado de la final", d)
        self.assertTrue(d.startswith("[TEXTO DE PÁGINAS WEB"))                          # sigue marcado como texto no fiable

    def test_a_cached_search_still_counts_as_the_last_one(self):
        research.consensus_search("resultado de la final")
        research.LAST["at"] = time.time() - 3000
        research.consensus_search("resultado de la final")                              # sale de la caché
        self.assertLess(time.time() - research.LAST["at"], 5)

    def test_an_old_search_is_not_detailed(self):
        research.consensus_search("resultado de la final")
        research.LAST["at"] = time.time() - 7200
        self.assertIn("No hay una búsqueda reciente", research.last_digest())

    def test_nothing_found_does_not_overwrite_the_last_good_search(self):
        research.consensus_search("resultado de la final")
        with mock.patch.object(research, "_gather", return_value=([], [], 0.1, 0.0)):
            research.consensus_search("algo que no existe")
        self.assertEqual(research.LAST["query"], "resultado de la final")


class ToolAndPrompt(unittest.TestCase):
    def names(self, text, history=()):
        sel = tools.select(text, history)
        return {t["function"]["name"] for t in (sel if sel is not None else tools.TOOLS)}

    def test_the_detail_tool_shows_up_for_follow_up_questions_only(self):
        for q in ("¿qué dicen las otras fuentes?", "¿en qué no coinciden?", "¿quién dice eso?", "dame más detalle de las fuentes"):
            self.assertIn("research_sources", self.names(q), q)
        for q in ("pon música tranquila", "qué hora es en Tokio", "sube el volumen al 40"):
            self.assertNotIn("research_sources", self.names(q), q)

    def test_after_a_web_search_the_detail_stays_available_for_short_follow_ups(self):
        hist = [{"role": "assistant", "content": None, "tool_calls": [{"id": "1", "type": "function", "function": {"name": "web_research", "arguments": "{}"}}]}]
        self.assertIn("research_sources", self.names("¿y las demás?", hist))

    def test_the_tool_runs_and_is_treated_as_untrusted_web_text(self):
        self.assertIn("research_sources", tools.UNTRUSTED)
        research.LAST.update(query="x", at=time.time(), sources=[{"title": "T", "domain": "a.com", "date": "", "text": "dato"}])
        out = tools.run_tool("research_sources", "{}")
        self.assertIn("a.com", out)
        self.assertIn("fecha: desconocida", out)

    def test_the_prompt_asks_for_disagreements_that_matter_and_detail_on_demand(self):
        s = llm.SYSTEM
        for needle in ("discrepa en algo que cambia la respuesta", "qué sitios dicen otra cosa", "No cuentes diferencias de redacción",
                       "si todas coinciden no añadas nada", "research_sources", "NO busques de nuevo"):
            self.assertIn(needle, s)


class RoutinePhraseVsMusic(unittest.TestCase):
    def test_transport_commands_are_recognised(self):
        for t in ("Pausa la canción", "pausa", "pausa la música", "reanuda", "siguiente canción", "Nova, pausa la canción", "para la música"):
            self.assertTrue(intents.is_music_control(t), t)
        for t in ("modo descanso", "pausa para el café", "hora de descansar", "abre firefox"):
            self.assertFalse(intents.is_music_control(t), t)
        self.assertTrue(intents.mentions_music("pausa la canción"))
        self.assertFalse(intents.mentions_music("pausa"))

    def test_the_example_routines_no_longer_use_a_bare_pausa(self):
        from nova.features import routines
        txt = routines.EXAMPLE.read_text(encoding="utf-8")
        self.assertNotIn('"pausa"]', txt)
        self.assertNotIn(', "pausa"', txt)


class EngineGuard(unittest.TestCase):
    """«Pausa la canción» ejecutó la rutina Descanso entera (pausar, brillo 60 %, temporizador) porque su frase «pausa» aparecía en la orden."""

    def setUp(self):
        from nova.core import engine as eng

        class UI:
            def __getattr__(self, n): return lambda *a, **k: None

        class Asst:
            history, providers = [], []

        class Speaker:
            def say(self, t): pass
            def wait(self): pass
            def stop(self): pass
            def reset_marks(self): pass

        self.e = eng.Engine(Asst(), Speaker(), UI(), speak=True)
        self.ran = []
        self.e._run_routine = lambda r, token, say: self.ran.append(r)
        import types
        self.routine = types.SimpleNamespace(name="Descanso", phrases=["modo descanso", "pausa"])
        p = mock.patch.object(eng.routines, "match", side_effect=lambda t: self.routine if "pausa" in t.lower() or "descanso" in t.lower() else None)
        p.start()
        self.addCleanup(p.stop)
        self.active = mock.patch.object(eng.playback, "active", return_value=False)
        self.active.start()
        self.addCleanup(self.active.stop)

    def run_job(self, text):
        job = self.e._local_job(text)
        if job:
            try:
                job(threading.Event(), lambda t: None)
            except Exception:
                pass

    def test_pause_the_song_does_not_launch_the_routine(self):
        self.run_job("Pausa la canción")
        self.run_job("pausa la música")
        self.assertEqual(self.ran, [])

    def test_a_routine_phrase_still_works(self):
        self.run_job("modo descanso")
        self.assertEqual(self.ran, [self.routine])

    def test_a_bare_pausa_is_music_when_something_is_playing_and_the_routine_when_nothing_is(self):
        self.run_job("pausa")
        self.assertEqual(self.ran, [self.routine])                                      # nada suena: la frase de la rutina sigue valiendo
        self.ran.clear()
        self.active.stop()
        with mock.patch("nova.core.engine.playback.active", return_value=True):
            self.run_job("pausa")
        self.assertEqual(self.ran, [])
        self.active.start()


if __name__ == "__main__":
    unittest.main()
