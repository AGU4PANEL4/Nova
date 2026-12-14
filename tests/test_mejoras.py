#!/usr/bin/env python3
"""Mejoras de uso diario: respuesta a «¿algo más?», el «ding», la medición de latencia y la copia de seguridad:  python -m tests.test_mejoras"""
import json
import os
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path

from nova.ai import intents
from nova.core import backup, latency
from nova.voice import chime


class Respuestas(unittest.TestCase):
    def test_respuestas_cortas_a_algo_mas(self):
        for t in ("no", "No, gracias", "nada más", "no gracias nova", "así está bien", "eso es todo", "no, por ahora no", "gracias", "ya está bien"):
            self.assertTrue(intents.is_followup_decline(t), t)
        for t in ("no sé", "sí, pon música", "no pongas eso", "nada más, apaga la luz y pon jazz suave", "dime la hora", "no me gusta esa canción"):
            self.assertFalse(intents.is_followup_decline(t), t)

    def test_cuando_ofrece_mas_ayuda(self):
        for r in ("Listo. ¿Algo más?", "Hecho. ¿Necesitas algo más?", "Dime si necesitas algo más.", "¿Te ayudo con otra cosa?"):
            self.assertTrue(intents.asks_for_more(r), r)
        for r in ("Son las tres y diez.", "Hay algo más que debes saber sobre la configuración de tu equipo de trabajo y de tus archivos.", ""):
            self.assertFalse(intents.asks_for_more(r), r)


class Ding(unittest.TestCase):
    def test_se_genera_un_wav_corto(self):
        path = Path(tempfile.mkdtemp()) / "d.wav"
        chime.make(str(path))
        with wave.open(str(path)) as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth()), (1, 2))
            self.assertLess(w.getnframes() / w.getframerate(), 0.6)


class Latencia(unittest.TestCase):
    def setUp(self):
        self.old = latency.PATH
        latency.PATH = Path(tempfile.mkdtemp()) / "lat.jsonl"

    def tearDown(self):
        latency.PATH = self.old

    def test_resumen_y_etapa_mas_pesada(self):
        self.assertIn("aún no hay turnos", latency.summary()[0])
        for i in range(10):
            latency.record("modelo", stt=0.5, token=1.0 + i * 0.1, sentence=1.2, audio=1.8, total=4.0 + i, tools=1 if i % 2 else None)
        latency.record("local", total=0.4, audio=0.2)
        text = "\n".join(latency.summary())
        self.assertIn("11 turnos medidos", text)
        self.assertIn("modelo (10 turnos)", text)
        self.assertIn("local (1 turnos)", text)
        self.assertIn("lo que más pesa", text)
        self.assertIn("los 5 turnos más lentos", text)
        self.assertEqual(latency.stats(latency.rows())["modelo"]["stt"][0], 0.5)

    def test_se_recorta_y_no_guarda_texto(self):
        latency.record("modelo", total=1.0, texto="me llamo Ana", stt=None)
        self.assertNotIn("Ana", latency.PATH.read_text(encoding="utf-8"))
        self.assertNotIn("stt", latency.rows()[0])                              # lo que no se midió no se inventa
        latency.PATH.write_text("basura\n" + json.dumps({"kind": "local", "total": 1}) + "\n", encoding="utf-8")
        self.assertEqual(len(latency.rows()), 1)                                # una línea rota no tumba el resumen


class Copia(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.d = d
        self.old = (backup.FILES, backup.DATA, backup._env_path, backup.HOME)
        backup.DATA, backup.HOME = d / "data", d
        backup.FILES = {"datos/notes.json": d / "data/notes.json", "datos/reminders.json": d / "data/reminders.json",
                        "config/routines.toml": d / "conf/routines.toml"}
        backup._env_path = lambda: d / ".env"
        (d / "data").mkdir()
        (d / "conf").mkdir()
        (d / "data/notes.json").write_text(json.dumps({"items": [{"text": "leche"}]}), encoding="utf-8")
        (d / "data/reminders.json").write_text(json.dumps({"items": []}), encoding="utf-8")
        (d / "conf/routines.toml").write_text('[[rutina]]\nname = "Estudio"\n', encoding="utf-8")
        (d / ".env").write_text("GROQ_API_KEY=gsk_secreta123\nNTFY_TOPIC=nova-abc12345\nCITY=Santiago\nFOLLOWUP_MODE=sound\n", encoding="utf-8")

    def tearDown(self):
        backup.FILES, backup.DATA, backup._env_path, backup.HOME = self.old

    def test_exportar_sin_claves_por_defecto(self):
        path, saved = backup.export(self.d / "out.zip")
        with zipfile.ZipFile(path) as z:
            env = z.read("ajustes/env").decode()
        self.assertIn("FOLLOWUP_MODE=sound", env)
        self.assertNotIn("gsk_", env)
        self.assertNotIn("NTFY_TOPIC", env)
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")           # puede llevar tus notas
        with_keys, _ = backup.export(self.d / "k.zip", with_keys=True)
        with zipfile.ZipFile(with_keys) as z:
            self.assertIn("GROQ_API_KEY", z.read("ajustes/env").decode())

    def test_restaurar_guarda_lo_anterior_y_no_borra_tus_claves(self):
        path, _ = backup.export(self.d / "out.zip")
        (self.d / "data/notes.json").write_text(json.dumps({"items": [{"text": "OTRA"}]}), encoding="utf-8")
        (self.d / ".env").write_text("GROQ_API_KEY=gsk_nueva999\nCITY=Lima\n", encoding="utf-8")
        done, safe = backup.restore(path)
        self.assertIn("datos/notes.json", done)
        self.assertEqual(json.loads((self.d / "data/notes.json").read_text())["items"][0]["text"], "leche")
        env = (self.d / ".env").read_text()
        self.assertIn("GROQ_API_KEY=gsk_nueva999", env)                         # tus claves actuales se quedan
        self.assertIn("CITY=Santiago", env)                                     # los ajustes de la copia se aplican
        self.assertIn("FOLLOWUP_MODE=sound", env)
        self.assertTrue(safe and any(safe.iterdir()))                           # y lo de antes quedó aparte

    def test_un_zip_ajeno_no_escribe_donde_quiere(self):
        bad = self.d / "bad.zip"
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr(backup.MANIFEST, "{}")
            z.writestr("../../.bashrc", "malo")
            z.writestr("datos/notes.json", "esto no es json")
        with self.assertRaises(backup.BackupError):
            backup.restore(bad)
        self.assertFalse((self.d.parent / ".bashrc").exists())
        sin_manifiesto = self.d / "x.zip"
        with zipfile.ZipFile(sin_manifiesto, "w") as z:
            z.writestr("datos/notes.json", "{}")
        with self.assertRaises(backup.BackupError):
            backup.restore(sin_manifiesto)
        with self.assertRaises(backup.BackupError):
            backup.restore(self.d / "no-existe.zip")

    def test_sin_nada_que_guardar(self):
        for f in backup.FILES.values():
            f.unlink()
        (self.d / ".env").unlink()
        with self.assertRaises(backup.BackupError):
            backup.export(self.d / "vacio.zip")


if __name__ == "__main__":
    unittest.main()
