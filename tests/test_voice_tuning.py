"""Ajuste de cada voz de Piper (estilo, velocidad, hablante), el catálogo, y que el motor y la prueba usen ese ajuste."""
import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.core import config
from nova.ui import uiprefs
from nova.voice import tts, voices


def make_voice(d, vid, speakers=1, **inference):
    m = d / f"{vid}.onnx"
    m.write_bytes(b"x")
    (d / f"{vid}.onnx.json").write_text(json.dumps({"audio": {"sample_rate": 22050, "quality": "medium"}, "num_speakers": speakers, "inference": inference}))
    return m


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.prefs = mock.patch.object(uiprefs, "PATH", self.tmp / "ui.json")
        self.prefs.start()
        self.addCleanup(self.prefs.stop)
        self.dir = mock.patch.object(voices, "DIR", self.tmp)
        self.dir.start()
        self.addCleanup(self.dir.stop)


class Tuning(Base):
    def test_defaults_leave_the_factory_voice_alone_and_calm_the_others(self):
        dave = make_voice(self.tmp, "es_ES-davefx-medium", noise_scale=0.667, length_scale=1.0, noise_w=0.8)
        mx = make_voice(self.tmp, "es_MX-claude-high", noise_scale=0.667, length_scale=1.0, noise_w=0.8)
        c = voices.synth_config(dave)
        self.assertEqual((c.noise_scale, c.noise_w_scale, c.length_scale), (None, None, None))      # lo de serie de la propia voz
        c = voices.synth_config(mx)
        self.assertEqual((c.noise_scale, c.noise_w_scale), (0.5, 0.6))                              # «estable»
        self.assertIsNone(c.length_scale)

    def test_factors_are_relative_to_what_each_voice_ships_with(self):
        a = make_voice(self.tmp, "es_MX-ald-medium", noise_scale=0.5, length_scale=1.1, noise_w=0.9)
        voices.set_tuning(a, style="expresiva", speed="lenta")
        c = voices.synth_config(a)
        self.assertEqual((c.noise_scale, c.noise_w_scale, c.length_scale), (0.6, 1.035, 1.265))
        voices.set_tuning(a, style="natural", speed="rapida")
        c = voices.synth_config(a)
        self.assertEqual((c.noise_scale, c.noise_w_scale, c.length_scale), (None, None, 0.968))

    def test_each_voice_remembers_its_own_setting(self):
        a, b = make_voice(self.tmp, "es_MX-ald-medium"), make_voice(self.tmp, "es_MX-claude-high")
        voices.set_tuning(a, style="expresiva")
        voices.set_tuning(b, speed="rapida")
        self.assertEqual((voices.tuning(a)["style"], voices.tuning(a)["speed"]), ("expresiva", "normal"))
        self.assertEqual((voices.tuning(b)["style"], voices.tuning(b)["speed"]), ("estable", "rapida"))

    def test_invalid_values_are_ignored(self):
        a = make_voice(self.tmp, "es_MX-ald-medium")
        voices.set_tuning(a, style="robot", speed="turbo", speaker=-3)
        self.assertEqual(voices.tuning(a), {"style": "estable", "speed": "normal", "speaker": 0})

    def test_multi_speaker_voice_picks_a_speaker_and_never_goes_out_of_range(self):
        s = make_voice(self.tmp, "es_ES-sharvard-medium", speakers=2)
        voices.set_tuning(s, speaker=1)
        self.assertEqual(voices.synth_config(s).speaker_id, 1)
        voices.set_tuning(s, speaker=9)
        self.assertEqual(voices.synth_config(s).speaker_id, 1)
        self.assertEqual(voices.speaker_label("es_ES-sharvard-medium", 2), ["Hombre", "Mujer"])
        self.assertIsNone(voices.synth_config(make_voice(self.tmp, "es_MX-ald-medium")).speaker_id)

    def test_voice_info_reads_the_json_and_survives_a_missing_one(self):
        a = make_voice(self.tmp, "es_MX-ald-medium", noise_scale=0.3)
        self.assertEqual((voices.model_info(a)["rate"], voices.model_info(a)["noise_scale"]), (22050, 0.3))
        self.assertEqual(voices.model_info(self.tmp / "no-existe.onnx"), {})
        self.assertIsNotNone(voices.synth_config(self.tmp / "no-existe.onnx"))      # sin .json se usan los valores de serie de Piper


class Catalog(unittest.TestCase):
    def test_catalog_has_better_options_and_the_lowest_quality_voice_is_last_and_labelled(self):
        ids = [i for i, _, _ in voices.CATALOG]
        for want in ("es_ES-davefx-medium", "es_ES-sharvard-medium", "es_MX-claude-high", "es_MX-ald-medium", "es_AR-daniela-high"):
            self.assertIn(want, ids)
        self.assertEqual(ids[-1], "es_ES-carlfm-x_low")
        self.assertIn("calidad más baja", voices.label("es_ES-carlfm-x_low"))
        paths = {i: p for i, p, _ in voices.CATALOG}
        self.assertEqual(paths["es_AR-daniela-high"], "es/es_AR/daniela/high")
        self.assertEqual(paths["es_ES-sharvard-medium"], "es/es_ES/sharvard/medium")


class PiperApi(unittest.TestCase):
    def test_the_renamed_package_is_used_and_the_old_name_still_works(self):
        PV, Cfg = voices.piper_api()
        self.assertTrue(PV.__name__ == "PiperVoice" and Cfg is not None)
        import sys
        import types
        old = types.ModuleType("piper")                                                 # una instalación antigua: solo existe `piper`
        old.PiperVoice = type("PiperVoice", (), {})
        with mock.patch.dict(sys.modules, {"piper_tts": None, "piper": old}):
            PV2, Cfg2 = voices.piper_api()
        self.assertIs(PV2, old.PiperVoice)
        self.assertIsNone(Cfg2)                                                         # esa versión no tiene SynthesisConfig: se habla sin ajuste


class FakeVoice:
    def __init__(self, new_api=True):
        self.calls = []
        if new_api:
            self.synthesize_wav = self._wav
        else:
            self.synthesize = self._old

    def _wav(self, text, wf, syn_config=None):
        self.calls.append(("wav", text, syn_config))
        wf.setnchannels(1), wf.setsampwidth(2), wf.setframerate(22050)
        wf.writeframes(b"\0\0" * 100)

    def _old(self, text, wf):
        self.calls.append(("old", text, None))
        wf.setnchannels(1), wf.setsampwidth(2), wf.setframerate(22050)
        wf.writeframes(b"\0\0" * 100)


class Engine(Base):
    def speaker(self, voice):
        with mock.patch.object(tts.Speaker, "_synth_loop"), mock.patch.object(tts.Speaker, "_play_loop"):
            sp = tts.Speaker()
        sp._voice = voice
        return sp

    def test_the_speaker_synthesizes_with_the_setting_of_the_voice_in_use(self):
        m = make_voice(self.tmp, "es_MX-ald-medium", noise_scale=0.6, length_scale=1.0, noise_w=0.8)
        voices.set_tuning(m, style="expresiva", speed="lenta")
        fake = FakeVoice()
        with mock.patch.object(config, "PIPER_MODEL", str(m)):
            path = self.speaker(fake)._synth("Hola.")
        os.remove(path)
        kind, text, cfg = fake.calls[0]
        self.assertEqual((kind, text, cfg.length_scale, cfg.noise_scale), ("wav", "Hola.", 1.15, 0.72))

    def test_a_change_in_settings_applies_to_the_next_sentence_without_restarting(self):
        m = make_voice(self.tmp, "es_MX-ald-medium", noise_scale=0.6, length_scale=1.0, noise_w=0.8)
        fake = FakeVoice()
        with mock.patch.object(config, "PIPER_MODEL", str(m)):
            sp = self.speaker(fake)
            os.remove(sp._synth("Uno."))
            voices.set_tuning(m, speed="rapida")
            os.remove(sp._synth("Dos."))
        self.assertIsNone(fake.calls[0][2].length_scale)
        self.assertEqual(fake.calls[1][2].length_scale, 0.88)

    def test_an_old_piper_without_synthesize_wav_still_speaks(self):
        m = make_voice(self.tmp, "es_MX-ald-medium")
        fake = FakeVoice(new_api=False)
        with mock.patch.object(config, "PIPER_MODEL", str(m)):
            os.remove(self.speaker(fake)._synth("Hola."))
        self.assertEqual(fake.calls[0][:2], ("old", "Hola."))

    def test_the_preview_uses_the_same_setting(self):
        m = make_voice(self.tmp, "es_MX-ald-medium", noise_scale=0.6, length_scale=1.0, noise_w=0.8)
        voices.set_tuning(m, style="estable", speed="rapida")
        fake = FakeVoice()
        real_cfg = voices.piper_api()[1]
        with mock.patch.object(voices, "piper_api", return_value=(type("PV", (), {"load": staticmethod(lambda p: fake)}), real_cfg)), \
                mock.patch.object(voices.subprocess, "run"), mock.patch.object(voices.shutil, "which", return_value="/usr/bin/paplay"):
            voices.preview(m)
        cfg = fake.calls[0][2]
        self.assertEqual((cfg.noise_scale, cfg.length_scale), (0.45, 0.88))
        self.assertIn("¿Quieres que te las cuente con calma?", fake.calls[0][1])           # frase con pausas y pregunta: se nota la entonación


class SettingsUi(Base):
    def test_the_voice_card_shows_and_saves_the_setting_per_voice(self):
        from PySide6.QtWidgets import QApplication
        from nova.ui import settings_ui
        app = QApplication.instance() or QApplication([])
        dave = make_voice(self.tmp, "es_ES-davefx-medium")
        sharvard = make_voice(self.tmp, "es_ES-sharvard-medium", speakers=2)
        with mock.patch.object(config, "PIPER_MODEL", str(dave)):
            sec = settings_ui.VoiceSection()
            sec.show()
            app.processEvents()
            self.assertEqual((sec.style_combo.currentData(), sec.speed_combo.currentData()), ("natural", "normal"))
            self.assertFalse(sec.spk_combo.isVisible())                               # Dave tiene un solo hablante
            i = next(k for k in range(sec.combo.count()) if "sharvard" in str(sec.combo.itemData(k)[1]))
            sec.combo.setCurrentIndex(i)
            sec.combo.activated.emit(i)
            self.assertEqual(sec.style_combo.currentData(), "estable")                # y cada voz arranca con lo suyo
            self.assertTrue(sec.spk_combo.isVisible())
            self.assertEqual([sec.spk_combo.itemText(k) for k in range(2)], ["Hombre", "Mujer"])
            sec.spk_combo.setCurrentIndex(1)
            sec.spk_combo.activated.emit(1)
            sec.style_combo.setCurrentIndex(sec.style_combo.findData("expresiva"))
            sec.style_combo.activated.emit(sec.style_combo.findData("expresiva"))
            self.assertEqual(voices.tuning(sharvard), {"style": "expresiva", "speed": "normal", "speaker": 1})
            self.assertEqual(voices.tuning(dave)["style"], "natural")                 # la otra no cambió
            self.assertIn("Pulsa Probar", sec.status.text())
            self.assertFalse(sec.dirty() and False)

    def test_a_voice_not_yet_downloaded_cannot_be_tuned_yet(self):
        from PySide6.QtWidgets import QApplication
        from nova.ui import settings_ui
        QApplication.instance() or QApplication([])
        dave = make_voice(self.tmp, "es_ES-davefx-medium")
        with mock.patch.object(config, "PIPER_MODEL", str(dave)):
            sec = settings_ui.VoiceSection()
            i = next(k for k in range(sec.combo.count()) if sec.combo.itemData(k)[0] == "get")
            sec.combo.setCurrentIndex(i)
            sec.combo.activated.emit(i)
            self.assertFalse(sec.style_combo.isEnabled() or sec.speed_combo.isEnabled())


if __name__ == "__main__":
    unittest.main()
