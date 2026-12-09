"""El registro de la consola (nova.log) y `--report`: se ve qué pasó, se tapan las claves y una sección que falle no estropea el resto."""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.core import eventlog, report


class Redact(unittest.TestCase):
    def test_keys_and_tokens_are_hidden(self):
        for raw, secret in (("clave gsk_abcdefghijklmnopqrstuvwxyz1234 ok", "gsk_abcdefghijklmnopqrstuvwxyz1234"),
                            ("AIzaSyA1234567890abcdefghijklmnopqrstuv", "AIzaSyA1234567890abcdefghijklmnopqrstuv"),
                            ("Authorization: Bearer abcdefghijklmnop1234567890", "abcdefghijklmnop1234567890"),
                            ("NTFY_TOPIC=mi-tema-secreto-123", "mi-tema-secreto-123"),
                            ("GROQ_API_KEY: abc123def456", "abc123def456"),
                            ("token=ghp_abcdefghijklmnopqrstuvwxyz0123456789", "ghp_abcdefghijklmnopqrstuvwxyz0123456789")):
            out = eventlog.redact(raw)
            self.assertNotIn(secret, out, raw)
            self.assertIn("oculta", out)

    def test_normal_text_is_untouched(self):
        for t in ("🎤 Pausa la canción.", "  ⚡ orden local · música: pause", "Proveedores: groq (openai/gpt-oss-120b)"):
            self.assertEqual(eventlog.redact(t), t)


class Log(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        p = mock.patch.object(eventlog, "LOG", self.tmp / "nova.log")
        p.start()
        self.addCleanup(p.stop)
        self.out, self.err = sys.stdout, sys.stderr
        self.addCleanup(lambda: (setattr(sys, "stdout", self.out), setattr(sys, "stderr", self.err)))

    def test_console_lines_are_kept_with_a_time_and_without_secrets(self):
        sys.stdout = io.StringIO()
        eventlog.install()
        print("🎤 Pausa la canción.")
        print("usando GROQ_API_KEY=gsk_abcdefghijklmnopqrstuvwxyz1234")
        sys.stderr.write("Traceback algo\n")
        lines = eventlog.tail()
        self.assertEqual(len(lines), 3)
        self.assertRegex(lines[0], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d 🎤 Pausa la canción\.$")
        self.assertNotIn("gsk_abcdefghijklmnopqrstuvwxyz1234", "\n".join(lines))
        self.assertIn("[err] Traceback algo", lines[2])
        self.assertIn("Pausa la canción", sys.stdout.getvalue())                          # y la consola sigue viéndose igual

    def test_installing_twice_does_not_duplicate_lines_and_a_big_log_is_rotated(self):
        eventlog.LOG.write_text("x" * (eventlog.MAX_BYTES + 10))
        sys.stdout = io.StringIO()
        eventlog.install()
        eventlog.install()
        print("una vez")
        self.assertTrue((self.tmp / "nova.log.1").exists())
        self.assertEqual(sum("una vez" in l for l in eventlog.tail()), 1)

    def test_a_logging_failure_never_breaks_the_assistant(self):
        sys.stdout = io.StringIO()
        eventlog.install()
        with mock.patch("builtins.open", side_effect=OSError("disco lleno")):
            print("sigue funcionando")
        self.assertIn("sigue funcionando", sys.stdout.getvalue())

    def test_tail_without_a_log_is_empty(self):
        self.assertEqual(eventlog.tail(), [])


class Report(unittest.TestCase):
    def test_the_report_has_every_section_and_hides_secrets_and_the_home_folder(self):
        with mock.patch.object(report, "diagnostico", return_value="todo bien"), \
                mock.patch.object(eventlog, "tail", return_value=["20:00:00 🎤 hola gsk_abcdefghijklmnopqrstuvwxyz1234", f"20:00:01 {Path.home()}/x"]), \
                mock.patch.object(report.config, "GROQ_API_KEY", "gsk_abcdefghijklmnopqrstuvwxyz1234"):
            text = report.build()
        for title in ("Sistema", "Hyprland y modo mini", "Música", "Voz", "Rutinas", "Configuración (sin secretos)", "Diagnóstico (--doctor)", "Últimos eventos"):
            self.assertIn(f"## {title}", text)
        self.assertNotIn("gsk_abcdefghijklmnopqrstuvwxyz1234", text)
        self.assertIn("GROQ_API_KEY → definida (oculta)", text)
        self.assertNotIn(str(Path.home()) + "/", text)
        self.assertIn("revísalo antes de compartirlo", text)

    def test_a_section_that_fails_does_not_spoil_the_rest(self):
        with mock.patch.object(report, "musica", side_effect=RuntimeError("boom")), mock.patch.object(report, "diagnostico", return_value="ok"):
            text = report.build()
        self.assertIn("no pude obtener esta parte: RuntimeError: boom", text)
        self.assertIn("## Rutinas", text)

    def test_run_writes_one_file_and_says_where(self):
        d = Path(tempfile.mkdtemp())
        buf = io.StringIO()
        with mock.patch.object(report, "diagnostico", return_value="ok"), mock.patch.object(report.shutil, "which", return_value=None), \
                mock.patch("sys.stdout", buf):
            self.assertEqual(report.run(out_dir=d), 0)
        files = list(d.glob("nova-reporte-*.txt"))
        self.assertEqual(len(files), 1)
        self.assertIn(str(files[0]), buf.getvalue())
        self.assertIn("## Música", files[0].read_text())

    def test_the_command_line_flag_exists(self):
        src = Path(__file__).resolve().parents[1].joinpath("main.py").read_text(encoding="utf-8")
        self.assertIn('"--report"', src)
        self.assertIn("eventlog.install()", src)


if __name__ == "__main__":
    unittest.main()
