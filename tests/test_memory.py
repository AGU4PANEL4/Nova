#!/usr/bin/env python3
"""Pruebas de la memoria a largo plazo (memory.py) y de las preguntas sobre ella que se contestan sin modelo:  python -m tests.test_memory"""
import random
import tempfile
import unittest
from pathlib import Path

from nova.ai import intents
from nova.ai import memory


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self._old = memory.DIR
        memory.DIR = self.dir
        self.m = memory.Memory()
        self.old_max = memory.MAX_FACTS
        self._mem_in_intents = intents.MEMORY
        intents.MEMORY = self.m

    def tearDown(self):
        memory.DIR, memory.MAX_FACTS, intents.MEMORY = self._old, self.old_max, self._mem_in_intents

    def fill(self, *facts):
        for f in facts:
            self.m.add(f)


def many(prefix, n, seed=1):
    """n datos distintos entre sí (add() fusiona los que se parecen más de un 85 %, así que no sirven «dato 1», «dato 2»…)."""
    rnd = random.Random(seed)
    return [f"{prefix} {''.join(rnd.choice('bcdfghjklmnpqrstvwxz') + rnd.choice('aeiou') for _ in range(7))}" for _ in range(n)]


FACTS = ["Su perro se llama Toby y es un labrador", "Le gusta el café sin azúcar", "Trabaja como ingeniero en Medellín",
         "Su mamá se llama Rosa y cumple años en mayo", "Está aprendiendo piano los domingos", "Tiene una bicicleta roja de montaña",
         "Prefiere que le hablen de tú", "Su contador se llama Andrés Pérez"]


class Search(Base):
    def test_finds_related_facts_ignoring_accents_and_plurals(self):
        self.fill(*FACTS)
        self.assertEqual(self.m.search("cómo se llama mi perro")[0]["text"], FACTS[0])        # la palabra rara («perro») pesa más que «llama»
        self.assertEqual(self.m.search("mis perros")[0]["text"], FACTS[0])                    # plural → misma raíz
        self.assertEqual(self.m.search("cumple años mamá")[0]["text"], FACTS[3])
        self.assertIn("piano", self.m.search("qué instrumento toco: el piano")[0]["text"])
        self.assertEqual(self.m.search("el clima de mañana"), [])
        self.assertEqual(self.m.search(""), [])

    def test_rarer_words_weigh_more(self):
        self.fill("Su hermana se llama Laura", "Su amiga se llama Camila", "Su jefe se llama Pedro")
        self.assertEqual(self.m.search("cómo se llama mi jefe")[0]["text"], "Su jefe se llama Pedro")

    def test_ties_go_to_the_most_recent(self):
        self.fill("Toma chocolate caliente por las mañanas", "Toma chocolate caliente cuando hace frío en la noche")
        self.assertIn("frío", self.m.search("chocolate caliente")[0]["text"])


class Capacity(Base):
    def test_identity_facts_are_pinned_and_survive_trimming(self):
        memory.MAX_FACTS = 5
        books = many("Compró el libro", 8)
        self.fill("Su perro se llama Toby", *books)
        texts = [f["text"] for f in self.m.facts()]
        self.assertEqual(len(texts), 5)
        self.assertIn("Su perro se llama Toby", texts)                  # de identidad: se queda aunque sea el más viejo
        self.assertNotIn(books[0], texts)
        self.assertIn(books[-1], texts)

    def test_default_capacity_is_large(self):
        self.assertGreaterEqual(memory.MAX_FACTS, 300)


class PromptBlock(Base):
    def test_small_memory_goes_whole_like_before(self):
        self.fill(*FACTS[:3])
        block = self.m.prompt_block("hola")
        for f in FACTS[:3]:
            self.assertIn(f, block)
        self.assertNotIn("solo la parte relevante", block)

    def test_big_memory_sends_identity_plus_what_the_request_needs(self):
        self.fill("Su perro se llama Toby", "Vive en Itagüí")
        self.fill(*many("Vio la película", 60))
        self.fill("Le encanta el helado de mora")
        self.fill(*many("Leyó el libro", 10, seed=7))
        block = self.m.prompt_block("qué helado me gusta", budget=700)
        self.assertLess(len(block), 900)
        self.assertIn("Su perro se llama Toby", block)                  # identidad: siempre
        self.assertIn("helado de mora", block)                          # lo que se pide
        self.assertIn("solo la parte relevante", block)
        self.assertLess(block.count("película"), 20)                    # el resto no entra

    def test_short_request_still_gets_recent_facts(self):
        films = many("Vio la película", 60)
        self.fill(*films)
        block = self.m.prompt_block("hola", budget=500)
        self.assertIn(films[-1], block)

    def test_empty_memory_adds_nothing(self):
        self.assertEqual(self.m.prompt_block("lo que sea"), "")


class ListingTool(Base):
    def test_with_and_without_query(self):
        self.assertIn("nada guardado", self.m.listing())
        self.fill(*FACTS)
        self.assertIn("perro", self.m.listing("mi perro"))
        self.assertNotIn("piano", self.m.listing("mi perro"))
        self.assertEqual(self.m.listing("astronomía"), "No tengo nada guardado sobre eso.")
        self.assertTrue(self.m.listing().startswith("Tengo 8 datos guardados:"))

    def test_without_query_big_memory_shows_count_and_recent(self):
        facts = many("Dato curioso", 60)
        self.fill(*facts)
        out = self.m.listing()
        self.assertIn("Tengo 60 datos guardados; estos son los 40 más recientes", out)
        self.assertIn(facts[-1], out)
        self.assertNotIn(facts[0], out)


class Phrases(Base):
    def run_phrase(self, text):
        job = intents.resolve(text)
        if job is None:
            return None, []
        said = []
        return job(said.append), said

    def test_what_do_you_know_about_me(self):
        self.assertEqual(self.run_phrase("¿qué sabes de mí?")[0], "Todavía no tengo nada guardado sobre ti.")
        self.fill(*FACTS)
        text, said = self.run_phrase("¿Qué sabes de mí?")
        self.assertIn("Tengo 8 cosas guardadas", said[0])
        self.assertIn("Su contador se llama Andrés Pérez.", said[0])    # lo más reciente, hablado
        self.assertIn("Su perro", text)                                 # en el chat, todo
        self.assertIsNotNone(self.run_phrase("qué tienes guardado en tu memoria")[0])

    def test_what_did_i_tell_you_about(self):
        self.fill(*FACTS)
        text, said = self.run_phrase("¿qué te dije sobre mi perro?")
        self.assertIn("Toby", said[0])
        self.assertEqual(self.run_phrase("qué te conté de mi gato")[0], "No tengo nada guardado sobre eso.")

    def test_do_you_remember_answers_only_when_there_is_something(self):
        self.fill(*FACTS)
        text, said = self.run_phrase("¿recuerdas cómo se llama mi perro?")
        self.assertTrue(said[0].startswith("Sí.") and "Toby" in said[0])
        self.assertIsNone(self.run_phrase("¿te acuerdas de la capital de Francia?")[0])    # nada guardado: lo decide el modelo

    def test_general_knowledge_questions_are_not_hijacked(self):
        self.fill(*FACTS)
        for t in ("qué sabes de Einstein", "qué sabes sobre los perros", "recuérdame llamar al banco mañana", "qué tal tu día"):
            self.assertIsNone(self.run_phrase(t)[0], t)


if __name__ == "__main__":
    unittest.main(verbosity=2)
