#!/usr/bin/env python3
"""Pruebas del uso/cuota de las APIs (usage.py), su enganche en llm.py y el aviso del motor:  python -m tests.test_usage"""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
from openai import RateLimitError

from nova.core import config
from nova.core import engine
from nova.ai import llm
from nova.core import usage


class Base(unittest.TestCase):
    def setUp(self):
        self._old = usage.PATH
        usage.PATH = Path(tempfile.mkdtemp()) / "usage.json"

    def tearDown(self):
        usage.PATH = self._old


class Counters(Base):
    def test_requests_and_tokens_accumulate_per_api(self):
        usage.note_request("groq", 1200)
        usage.note_request("groq", 800)
        usage.note_request("gemini", 300)
        s = usage.snapshot()["stats"]
        self.assertEqual((s["groq"]["req"], s["groq"]["tok"], s["gemini"]["req"]), (2, 2000, 1))

    def test_counters_restart_each_day_but_an_active_limit_is_kept(self):
        d1 = time.mktime((2026, 11, 17, 12, 0, 0, 0, 0, -1))
        usage.note_request("groq", 500, now=d1)
        usage.note_limit("groq", 20 * 3600, "tokens per day", now=d1)   # límite diario: dura hasta el día siguiente
        snap = usage.snapshot(now=d1 + 13 * 3600)                       # ya es el día siguiente (01:00)
        self.assertNotIn("groq", snap["stats"])
        self.assertIn("groq", snap["limited"])

    def test_daily_limit_is_told_apart_from_the_per_minute_one(self):
        self.assertFalse(usage.note_limit("groq", 7.5, "Rate limit reached ... tokens per minute (TPM). Please try again in 7.5s"))
        self.assertTrue(usage.note_limit("groq", 30, "Rate limit reached for model on tokens per day (TPD): Limit 100000"))
        self.assertTrue(usage.note_limit("gemini", 3600, ""))            # esperas largas: es el cupo del día

    def test_a_limit_ends_when_time_passes_or_the_api_answers_again(self):
        now = time.time()
        usage.note_limit("groq", 60, now=now)
        self.assertIsNotNone(usage.limited("groq", now + 10))
        self.assertIsNone(usage.limited("groq", now + 61))
        usage.note_limit("gemini", 600)
        usage.note_request("gemini", 10)                                 # contestó: el límite ya pasó
        self.assertIsNone(usage.limited("gemini"))

    def test_survives_corrupt_file(self):
        usage.PATH.parent.mkdir(parents=True, exist_ok=True)
        usage.PATH.write_text("{no es json")
        usage.note_request("groq", 5)
        self.assertEqual(usage.snapshot()["stats"]["groq"]["req"], 1)


class Display(Base):
    def test_status_lines(self):
        now = time.time()
        usage.note_request("groq", 58_000, now=now)
        usage.note_request("groq", 100, now=now)
        usage.note_limit("gemini", 14 * 60, "per day", now=now)
        lines = usage.status_lines([("groq", "Groq · modelo-a"), ("gemini", "Gemini · modelo-b"), ("extra", "Otra · modelo-c")], now=now)
        self.assertEqual(lines[0], "Groq · modelo-a: 2 peticiones hoy (~58 mil tokens) · disponible")
        self.assertEqual(lines[1], "Gemini · modelo-b: sin uso hoy · ⚠ límite diario alcanzado: vuelve en 14 min")
        self.assertEqual(lines[2], "Otra · modelo-c: sin uso hoy · disponible")

    def test_formatting(self):
        self.assertEqual([usage.fmt_wait(s) for s in (0, 7, 89, 120, 3600, 7200)], ["1 s", "7 s", "89 s", "2 min", "60 min", "2 h"])
        self.assertEqual([usage.fmt_tokens(n) for n in (500, 1500, 12_400, 58_000)], ["500", "1.5 mil", "12 mil", "58 mil"])

    def test_provider_names_follow_the_config(self):
        old = (config.GROQ_API_KEY, config.GEMINI_API_KEY, config.EXTRA_API_KEY, config.GROQ_MODEL, config.GROQ_MODEL_2)
        config.GROQ_API_KEY, config.GEMINI_API_KEY, config.EXTRA_API_KEY = "k", "", ""
        config.GROQ_MODEL, config.GROQ_MODEL_2 = "m1", "m2"
        try:
            self.assertEqual(llm.provider_names(), [("groq", "Groq · m1"), ("groq-2", "Groq · m2")])
        finally:
            config.GROQ_API_KEY, config.GEMINI_API_KEY, config.EXTRA_API_KEY, config.GROQ_MODEL, config.GROQ_MODEL_2 = old


def chunks(text):
    yield NS(choices=[NS(delta=NS(content=text, tool_calls=None), finish_reason=None)])
    yield NS(choices=[NS(delta=NS(content=None, tool_calls=None), finish_reason="stop")])


class FakeClient:
    """Sustituye a OpenAI: responde con `text` o falla con un 429 con el mensaje dado."""

    def __init__(self, text="hola", limit_msg=None):
        self.text, self.limit_msg, self.calls = text, limit_msg, 0
        self.chat = NS(completions=self)

    def create(self, **kw):
        self.calls += 1
        if self.limit_msg:
            req = httpx.Request("POST", "http://x")
            raise RateLimitError(self.limit_msg, response=httpx.Response(429, request=req, headers={"retry-after": "900"}), body=None)
        return chunks(self.text)


class Hooks(Base):
    def setUp(self):
        super().setUp()
        self.p1, self.p2 = llm.Provider("groq", "k", "http://x", "m1"), llm.Provider("gemini", "k", "http://x", "m2")
        self.c1, self.c2 = FakeClient("de groq"), FakeClient("de gemini")
        self.p1.client, self.p2.client = self.c1, self.c2
        self._bp, self._ls = llm.build_providers, llm.MEMORY.load_session
        llm.build_providers, llm.MEMORY.load_session = (lambda: [self.p1, self.p2]), (lambda: [])
        self.a = llm.Assistant()
        self.events = []
        self.a.on_provider_event = lambda kind, **kw: self.events.append((kind, kw))

    def tearDown(self):
        llm.build_providers, llm.MEMORY.load_session = self._bp, self._ls
        super().tearDown()

    def ask(self):
        return self.a._stream_once([{"role": "user", "content": "hola"}], lambda t: None, no_tools=True, patient=False)

    def test_each_request_is_counted_and_no_event_without_a_change(self):
        self.assertEqual(self.ask()[0], "de groq")
        self.ask()
        self.assertEqual(usage.snapshot()["stats"]["groq"]["req"], 2)
        self.assertEqual(self.events, [])

    def test_rate_limit_is_recorded_and_the_other_api_takes_over_with_both_events(self):
        self.c1.limit_msg = "Rate limit reached on tokens per day (TPD). Please try again in 15m"
        self.assertEqual(self.ask()[0], "de gemini")
        self.assertEqual(self.events[0][0], "limit")
        self.assertEqual((self.events[0][1]["name"], self.events[0][1]["daily"]), ("groq", True))
        self.assertIsNotNone(usage.limited("groq"))
        self.assertEqual(usage.snapshot()["stats"]["gemini"]["req"], 1)

    def test_switch_event_when_the_answering_api_changes_and_when_it_comes_back(self):
        self.ask()                                                        # groq
        self.p1.cooldown_until = time.time() + 60                         # groq se «cae» un rato
        self.ask()                                                        # gemini
        self.p1.cooldown_until = 0
        self.ask()                                                        # vuelve groq
        self.assertEqual([(k, v["frm"], v["to"]) for k, v in self.events if k == "switch"], [("switch", "groq", "gemini"), ("switch", "gemini", "groq")])

    def test_judge_style_calls_with_explicit_providers_do_not_flap_the_notice(self):
        self.ask()
        self.a._stream_once([{"role": "user", "content": "x"}], lambda t: None, no_tools=True, patient=False, providers=[self.p2])
        self.assertEqual([k for k, _ in self.events], [])


class EngineNotice(unittest.TestCase):
    def setUp(self):
        self.notes, self.toasts = [], []
        ui = NS(notice=self.notes.append, toast=self.toasts.append)
        self.e = engine.Engine(NS(history=[], providers=[]), None, ui=ui, speak=False)

    def test_limit_notice_is_clear_and_not_repeated(self):
        self.e.on_provider_event("limit", name="groq", wait=840, daily=True)
        self.e.on_provider_event("limit", name="groq", wait=830, daily=True)      # otra petición, mismo límite: no se repite
        self.assertEqual(len(self.notes), 1)
        self.assertEqual(self.notes[0], "⚠️ groq llegó a su límite diario: vuelve en 14 min.")
        self.assertEqual(len(self.toasts), 1)
        self.e.on_provider_event("limit", name="gemini", wait=20, daily=False)
        self.assertIn("gemini llegó a su límite del minuto: vuelve en 20 s", self.notes[-1])

    def test_switch_notice(self):
        self.e.on_provider_event("switch", frm="groq", to="gemini")
        self.assertEqual(self.notes, ["↔ Ahora respondo con gemini (antes groq)."])
        self.assertEqual(self.toasts, [])                                         # un cambio normal no molesta con aviso emergente

    def test_engine_registers_itself_on_the_assistant(self):
        a = NS(history=[], providers=[])
        e = engine.Engine(a, None, ui=NS(notice=lambda t: None, toast=lambda t: None), speak=False)
        self.assertEqual(a.on_provider_event, e.on_provider_event)


if __name__ == "__main__":
    unittest.main(verbosity=2)
