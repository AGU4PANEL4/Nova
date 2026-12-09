#!/usr/bin/env python3
"""Pruebas del asistente de primer uso: comprobación automática de claves (Groq y Gemini), pasos dinámicos, resumen final y ./run.sh --setup:
python -m tests.test_setup"""
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from nova.core import config
from nova.core import envfile
from nova.core import keycheck
from tests.test_polish import QtCase


def api_error(name, code, msg):
    """Una excepción como las del cliente de OpenAI: con status_code y mensaje."""
    return type(name, (Exception,), {"status_code": code})(msg)


ROOT = config.BASE  # la raíz del proyecto
GROQ_KEY = "gsk_" + "a" * 40
GEMINI_KEY = "AIza" + "b" * 35


class KeyCheck(unittest.TestCase):
    def test_clean_strips_what_gets_pasted_along_with_the_key(self):
        self.assertEqual(keycheck.clean('  "gsk_abc"\n'), "gsk_abc")
        self.assertEqual(keycheck.clean("'AIzaXYZ'"), "AIzaXYZ")
        self.assertEqual(keycheck.clean("Bearer gsk_abc"), "gsk_abc")
        self.assertEqual(keycheck.clean(None), "")

    def test_format_errors_are_caught_without_spending_a_request(self):
        self.assertIsNone(keycheck.format_error("groq", GROQ_KEY))
        self.assertIsNone(keycheck.format_error("gemini", GEMINI_KEY))
        self.assertIsNone(keycheck.format_error("groq", ""))
        self.assertIn("gsk_", keycheck.format_error("groq", GEMINI_KEY))                   # la de Gemini en el campo de Groq
        self.assertIn("clave de Groq", keycheck.format_error("gemini", GROQ_KEY))          # y al revés
        self.assertIn("espacios", keycheck.format_error("groq", "gsk_ abc def ghi jkl"))
        self.assertIn("corta", keycheck.format_error("groq", "gsk_abc"))
        self.assertIsNone(keycheck.format_error("gemini", "otraforma" + "x" * 30))         # Gemini: otra forma no se bloquea, que decida la API

    def test_classify_turns_api_errors_into_clear_states(self):
        c = keycheck.classify
        self.assertEqual(c(api_error("AuthenticationError", 401, "Invalid API Key")).status, "invalid")
        self.assertEqual(c(api_error("BadRequestError", 400, "API key not valid. Please pass a valid API key.")).status, "invalid")   # así contesta Gemini
        self.assertEqual(c(api_error("PermissionDeniedError", 403, "User location is not supported for the API use.")).status, "region")
        self.assertEqual(c(api_error("PermissionDeniedError", 403, "Forbidden")).status, "invalid")
        self.assertEqual(c(api_error("RateLimitError", 429, "slow down")).status, "ok_limited")                                    # la clave es buena
        self.assertEqual(c(api_error("BadRequestError", 400, "algo raro")).status, "unknown")
        self.assertEqual(c(OSError("sin red")).status, "offline")
        self.assertEqual(c(type("APIConnectionError", (Exception,), {})("x")).status, "offline")
        self.assertEqual(c(type("APITimeoutError", (Exception,), {})("x")).status, "offline")
        self.assertEqual(c(RuntimeError("???")).status, "unknown")
        self.assertTrue(c(api_error("RateLimitError", 429, "x")).usable)
        self.assertFalse(c(api_error("PermissionDeniedError", 403, "location not supported")).usable)

    def test_run_never_raises_and_reports_models(self):
        self.assertEqual(keycheck.run(lambda k: 14, " gsk_x "), keycheck.KeyResult("ok", 14))
        seen = []
        keycheck.run(lambda k: seen.append(k) or 1, '"gsk_clean"')
        self.assertEqual(seen, ["gsk_clean"])                                             # se limpia antes de preguntar
        self.assertEqual(keycheck.run(lambda k: (_ for _ in ()).throw(OSError("x")), "k").status, "offline")
        self.assertEqual(keycheck.run(lambda k: "no es un número", "k").status, "unknown")

    def test_descriptions(self):
        d = keycheck.describe
        self.assertEqual(d("groq", keycheck.KeyResult("ok", 14)), ("✔ Válida (14 modelos)", "ok"))
        self.assertEqual(d("groq", keycheck.KeyResult("invalid"))[1], "err")
        self.assertIn("región", d("gemini", keycheck.KeyResult("region"))[0])
        self.assertEqual(d("gemini", keycheck.KeyResult("offline"))[1], "wait")
        self.assertIn("sin cupo", d("groq", keycheck.KeyResult("ok_limited"))[0])

    def test_gemini_check_talks_to_the_gemini_endpoint(self):
        import openai
        from nova.ui import settings_ui
        made = []

        class FakeModels:
            def list(self):
                return [1, 2, 3]

        class FakeClient:
            def __init__(self, **kw):
                made.append(kw)
                self.models = FakeModels()
        real = openai.OpenAI
        openai.OpenAI = FakeClient
        try:
            self.assertEqual(settings_ui.check_gemini_key(GEMINI_KEY), 3)
        finally:
            openai.OpenAI = real
        self.assertEqual(made[0]["api_key"], GEMINI_KEY)
        self.assertIn("generativelanguage.googleapis.com", made[0]["base_url"])
        self.assertEqual(made[0]["max_retries"], 0)                                        # una sola petición: no se reintenta una clave mala


class Base(QtCase):
    def setUp(self):
        super().setUp()
        su = self.settings_ui
        self._more = (su.check_gemini_key, su.open_url, su.KeyRow.DEBOUNCE_MS, config.GEMINI_API_KEY, config.GROQ_API_KEY)
        su.KeyRow.DEBOUNCE_MS = 40
        config.GROQ_API_KEY = config.GEMINI_API_KEY = ""
        self.asked = {"groq": [], "gemini": []}
        self.behave = {"groq": 9, "gemini": 12}
        su.check_groq_key = lambda k: self.fake("groq", k)
        su.check_gemini_key = lambda k: self.fake("gemini", k)
        self.opened = []
        su.open_url = self.opened.append

    def tearDown(self):
        su = self.settings_ui
        su.check_gemini_key, su.open_url, su.KeyRow.DEBOUNCE_MS, config.GEMINI_API_KEY, config.GROQ_API_KEY = self._more
        super().tearDown()

    def fake(self, who, key):
        self.asked[who].append(key)
        b = self.behave[who]
        if isinstance(b, Exception):
            raise b
        return b(key) if callable(b) else b

    def apply(self, sec):
        results = []
        sec.apply(results.append)
        self.spin(3, until=lambda: results)
        self.assertTrue(results, "apply no terminó")
        return results[-1]


class LiveValidation(Base):
    def test_a_pasted_key_is_checked_by_itself(self):
        sec = self.settings_ui.KeySection()
        sec.show()
        sec.groq.setText(GROQ_KEY)
        self.assertIn("comprobará", sec.groq_row.note.text())                              # nada más pegar: avisa de que va a comprobarla
        self.spin(2, until=lambda: sec.groq_row.state == "ok")
        self.assertEqual(sec.groq_row.note.text(), "✔ Válida (9 modelos)")                 # sin pulsar ningún botón
        self.assertEqual(self.asked, {"groq": [GROQ_KEY], "gemini": []})
        self.assertTrue(sec.groq_row.usable())

    def test_both_providers_are_checked_with_their_own_endpoint(self):
        sec = self.settings_ui.KeySection()
        sec.groq.setText(GROQ_KEY)
        sec.gemini.setText(GEMINI_KEY)
        self.spin(2, until=lambda: sec.groq_row.state == "ok" and sec.gemini_row.state == "ok")
        self.assertEqual((sec.groq_row.note.text(), sec.gemini_row.note.text()), ("✔ Válida (9 modelos)", "✔ Válida (12 modelos)"))
        self.assertEqual(self.asked, {"groq": [GROQ_KEY], "gemini": [GEMINI_KEY]})

    def test_invalid_key_is_flagged(self):
        self.behave["gemini"] = api_error("BadRequestError", 400, "API key not valid. Please pass a valid API key.")
        sec = self.settings_ui.KeySection()
        sec.gemini.setText(GEMINI_KEY)
        self.spin(2, until=lambda: sec.gemini_row.state == "invalid")
        self.assertIn("✘ Esa clave no es válida", sec.gemini_row.note.text())
        self.assertFalse(sec.gemini_row.usable())

    def test_a_key_in_the_wrong_field_is_caught_without_asking_the_api(self):
        sec = self.settings_ui.KeySection()
        sec.gemini.setText(GROQ_KEY)                                                       # la de Groq en el campo de Gemini
        self.spin(1, until=lambda: sec.gemini_row.state == "badformat")
        self.assertIn("clave de Groq", sec.gemini_row.note.text())
        self.assertEqual(self.asked["gemini"], [])

    def test_unreachable_or_blocked_region_are_warnings_not_valid(self):
        self.behave["groq"] = OSError("sin red")
        self.behave["gemini"] = api_error("PermissionDeniedError", 403, "User location is not supported for the API use.")
        sec = self.settings_ui.KeySection()
        sec.groq.setText(GROQ_KEY)
        sec.gemini.setText(GEMINI_KEY)
        self.spin(2, until=lambda: sec.groq_row.state == "offline" and sec.gemini_row.state == "region")
        self.assertIn("no pude comprobarla", sec.groq_row.note.text())
        self.assertIn("región", sec.gemini_row.note.text())
        self.assertFalse(sec.groq_row.usable() or sec.gemini_row.usable())

    def test_rate_limited_key_still_counts_as_valid(self):
        self.behave["groq"] = api_error("RateLimitError", 429, "too many")
        sec = self.settings_ui.KeySection()
        sec.groq.setText(GROQ_KEY)
        self.spin(2, until=lambda: sec.groq_row.state == "ok_limited")
        self.assertTrue(sec.groq_row.usable())

    def test_clearing_the_field_goes_back_to_the_saved_key(self):
        envfile.set_values({"GROQ_API_KEY": "gsk_guardada_" + "z" * 30})
        sec = self.settings_ui.KeySection()
        self.assertEqual(sec.groq_row.note.text(), "✔ Ya tienes una guardada.")
        self.assertIn("termina en …zzzz", sec.groq.placeholderText())
        sec.groq.setText(GROQ_KEY)
        self.spin(2, until=lambda: sec.groq_row.state == "ok")
        sec.groq.setText("")
        self.assertEqual(sec.groq_row.note.text(), "✔ Ya tienes una guardada.")
        self.assertEqual(sec.groq_row.state, "empty")

    def test_typing_again_discards_the_old_result(self):
        slow = []

        def go(k):
            slow.append(k)
            time.sleep(0.25)
            return 5
        self.behave["groq"] = go
        sec = self.settings_ui.KeySection()
        first, second = "gsk_" + "1" * 40, "gsk_" + "2" * 40
        sec.groq.setText(first)
        self.spin(2, until=lambda: sec.groq_row.state == "checking")
        sec.groq.setText(second)                                                           # cambia mientras se comprobaba la primera
        self.spin(3, until=lambda: sec.groq_row.state == "ok" and sec.groq_row._checked == second)
        self.assertEqual((sec.groq_row.state, sec.groq_row._checked), ("ok", second))
        self.assertEqual(slow, [first, second])                                            # la segunda se comprobó; el resultado de la primera no vale
        self.assertEqual(sec.groq_row.key(), second)

    def test_buttons_open_each_page_to_get_the_key(self):
        sec = self.settings_ui.KeySection()
        sec.groq_link.click()
        sec.gemini_link.click()
        self.assertEqual(self.opened, [self.settings_ui.GROQ_KEYS_URL, self.settings_ui.GEMINI_KEYS_URL])
        self.assertIn("console.groq.com", self.opened[0])
        self.assertIn("aistudio.google.com", self.opened[1])


class Saving(Base):
    def test_both_valid_keys_are_saved_clean(self):
        sec = self.settings_ui.KeySection()
        restarts = []
        sec.needs_restart.connect(lambda: restarts.append(1))
        sec.groq.setText(f'  "{GROQ_KEY}"  ')                                              # pegada con comillas y espacios
        sec.gemini.setText(GEMINI_KEY)
        self.assertTrue(self.apply(sec))
        env = envfile.read()
        self.assertEqual((env["GROQ_API_KEY"], env["GEMINI_API_KEY"]), (GROQ_KEY, GEMINI_KEY))
        self.assertEqual(sec.status.text(), "✔ Claves válidas: Groq (9 modelos) y Gemini (12 modelos). Se aplica al reiniciar.")
        self.assertEqual(restarts, [1])
        self.assertFalse(sec.dirty())                                                      # los campos se vacían: la clave ya no se ve
        self.assertIn("Ya tienes una guardada", sec.groq_row.note.text())

    def test_pressing_save_right_after_pasting_checks_only_once(self):
        sec = self.settings_ui.KeySection()
        sec.groq.setText(GROQ_KEY)
        self.assertTrue(self.apply(sec))                                                   # antes de que acabe la espera automática
        self.spin(0.3)
        self.assertEqual(self.asked["groq"], [GROQ_KEY])
        self.assertEqual(sec.status.text(), "✔ Clave válida (9 modelos). Se aplica al reiniciar.")

    def test_the_good_key_is_saved_even_if_the_other_is_bad(self):
        self.behave["gemini"] = api_error("BadRequestError", 400, "API key not valid")
        sec = self.settings_ui.KeySection()
        sec.groq.setText(GROQ_KEY)
        sec.gemini.setText(GEMINI_KEY)
        self.assertFalse(self.apply(sec))
        self.assertEqual(envfile.read().get("GROQ_API_KEY"), GROQ_KEY)
        self.assertNotIn("GEMINI_API_KEY", envfile.read())
        self.assertIn("Gemini:", sec.status.text())
        self.assertIn("La otra sí se guardó", sec.status.text())

    def test_nothing_bad_is_ever_saved(self):
        self.behave["groq"] = api_error("AuthenticationError", 401, "bad")
        sec = self.settings_ui.KeySection()
        sec.groq.setText(GROQ_KEY)
        self.assertFalse(self.apply(sec))
        self.assertNotIn("GROQ_API_KEY", envfile.read())
        self.assertTrue(sec.status.text().startswith("✘ Groq: "))
        self.assertTrue(sec.btn.isEnabled())

    def test_empty_apply_asks_for_a_key(self):
        sec = self.settings_ui.KeySection()
        self.assertFalse(self.apply(sec))
        self.assertEqual(sec.status.text(), "Pega una clave primero.")


class WizardSteps(Base):
    def wizard(self):
        wz = self.settings_ui.Wizard()
        wz.show()
        self.spin(0.1)
        return wz

    def test_starts_with_the_keys_and_cannot_be_skipped_without_one(self):
        wz = self.wizard()
        self.assertEqual((wz.stack.currentIndex(), wz.title.text()), (wz.KEYS, "Conecta tus claves gratis"))
        self.assertEqual(wz.step_lbl.text(), "PASO 1 DE 7")                                 # sin dos claves no hay paso de «orden de APIs»
        self.assertTrue(wz.skip.isHidden())                                                # sin ninguna clave, Nova no puede funcionar
        wz.advance()
        self.assertEqual(wz.stack.currentIndex(), wz.KEYS)                                 # no avanza
        self.assertIn("Pega al menos una clave", wz.step_sections[wz.KEYS][0].status.text())

    def test_a_valid_key_unlocks_the_rest_and_saves_on_next(self):
        wz = self.wizard()
        sec = wz.step_sections[wz.KEYS][0]
        sec.groq.setText(GROQ_KEY)
        wz.advance()
        self.spin(3, until=lambda: wz.stack.currentIndex() != wz.KEYS)
        self.assertEqual((wz.stack.currentIndex(), envfile.read()["GROQ_API_KEY"]), (wz.MIC, GROQ_KEY))
        self.assertTrue(wz.restart)                                                        # una clave nueva pide reiniciar al final
        wz.go(wz.KEYS)
        self.assertFalse(wz.skip.isHidden())                                               # ya hay una: ahora sí se puede omitir

    def test_an_invalid_key_blocks_the_wizard(self):
        self.behave["groq"] = api_error("AuthenticationError", 401, "bad")
        wz = self.wizard()
        wz.step_sections[wz.KEYS][0].groq.setText(GROQ_KEY)
        wz.advance()
        self.spin(1.5)
        self.assertEqual(wz.stack.currentIndex(), wz.KEYS)
        self.assertTrue(wz.next.isEnabled())
        self.assertNotIn("GROQ_API_KEY", envfile.read())

    def test_the_api_order_step_appears_only_with_two_keys(self):
        envfile.set_values({"GROQ_API_KEY": GROQ_KEY})
        wz = self.wizard()
        self.assertEqual(wz.step_lbl.text(), "PASO 1 DE 7")
        wz.step_sections[wz.KEYS][0].gemini.setText(GEMINI_KEY)
        wz.advance()
        self.spin(3, until=lambda: wz.stack.currentIndex() != wz.KEYS)
        self.assertEqual(wz.stack.currentIndex(), wz.ORDER)                                # con la segunda clave aparece «¿Cuál usa primero?»
        self.assertEqual((wz.title.text(), wz.step_lbl.text()), ("¿Cuál usa primero?", "PASO 2 DE 8"))
        self.assertIsInstance(wz.step_sections[wz.ORDER][0], self.settings_ui.ProviderSection)

    def test_back_and_skip_jump_over_the_hidden_step(self):
        envfile.set_values({"GROQ_API_KEY": GROQ_KEY})
        wz = self.wizard()
        wz.skip.click()
        self.assertEqual(wz.stack.currentIndex(), wz.MIC)                                  # de las claves, directo al micrófono
        wz.back.click()
        self.assertEqual(wz.stack.currentIndex(), wz.KEYS)
        envfile.set_values({"GEMINI_API_KEY": GEMINI_KEY})
        wz.skip.click()
        self.assertEqual(wz.stack.currentIndex(), wz.ORDER)
        wz.go(wz.MIC)
        wz.back.click()
        self.assertEqual(wz.stack.currentIndex(), wz.ORDER)

    def test_every_area_is_reachable(self):
        envfile.set_values({"GROQ_API_KEY": GROQ_KEY})
        wz = self.wizard()
        su = self.settings_ui
        kinds = [{type(s) for s in secs} for secs in wz.step_sections]
        self.assertEqual(kinds[wz.KEYS], {su.KeySection})
        self.assertEqual(kinds[wz.MIC], {su.MicSection, su.WakeSection})
        self.assertEqual(kinds[wz.VOICE], {su.VoiceSection})
        self.assertEqual(kinds[wz.CITY], {su.CitySection})
        self.assertEqual(kinds[wz.MUSIC], {su.MusicSection})
        self.assertEqual(kinds[wz.EXTRAS], {su.AgendaSection, su.OptionsSection})
        self.assertEqual(kinds[wz.DONE], set())

    def test_summary_shows_what_ended_up_configured(self):
        from nova.features import briefing
        envfile.set_values({"GROQ_API_KEY": GROQ_KEY, "GEMINI_API_KEY": GEMINI_KEY, "PROVIDER_PRIMARY": "gemini", "AUDIO_INPUT_DEVICE": "USB Mic",
                            "PIPER_MODEL": "/x/voces/es_MX-ald-medium.onnx", "ICS_URL": "https://ejemplo.com/cal.ics"})
        briefing.PLACE_PATH.write_text(json.dumps({"name": "Medellín"}), encoding="utf-8")
        wz = self.wizard()
        text = wz.summary()
        for line in ("✔ Groq (principal)", "✔ Gemini (respaldo)", "✔ Responde primero: Gemini", "✔ Micrófono: USB Mic", "✔ Voz: es_MX-ald-medium",
                     "✔ Ciudad: Medellín", "✔ Calendario conectado"):
            self.assertIn(line, text)

    def test_summary_is_honest_about_what_is_missing(self):
        envfile.set_values({"GROQ_API_KEY": GROQ_KEY})
        text = self.wizard().summary()
        self.assertIn("✔ Groq (principal)", text)
        self.assertIn("– Gemini: sin clave (opcional)", text)
        self.assertIn("– Ciudad: sin elegir", text)
        self.assertIn("– Calendario: sin conectar", text)
        self.assertIn("el predeterminado del sistema", text)
        self.assertNotIn("Responde primero", text)                                         # sin dos claves no hay nada que ordenar

    def test_last_page_shows_the_summary_and_finishes(self):
        envfile.set_values({"GROQ_API_KEY": GROQ_KEY})
        wz = self.wizard()
        done = []
        wz.finished.connect(done.append)
        wz.go(wz.DONE)
        self.assertIn("✔ Groq (principal)", wz.final.text())
        self.assertIn("Prueba con:", wz.final.text())
        self.assertEqual(wz.step_lbl.text(), "PASO 7 DE 7")
        self.assertEqual(wz.next.label, "Empezar")
        wz.advance()
        self.assertEqual(done, [False])
        self.assertTrue(self.settings_ui.uiprefs.get("onboarded"))


class EntryPoints(unittest.TestCase):
    def test_setup_flag_exists(self):
        out = subprocess.run([sys.executable, "main.py", "--help"], capture_output=True, text=True, timeout=60, cwd=str(ROOT)).stdout
        self.assertIn("--setup", out)
        self.assertIn("claves", out)

    def test_installer_points_to_the_setup_screen_not_to_editing_files(self):
        sh = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn("pantalla de configuración", sh)
        self.assertIn("./run.sh --setup", sh)
        self.assertNotIn("Edita .env", sh)
        self.assertEqual(subprocess.run(["bash", "-n", str(ROOT / "install.sh")]).returncode, 0)
        env = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("--setup", env)


if __name__ == "__main__":
    unittest.main(verbosity=2)
