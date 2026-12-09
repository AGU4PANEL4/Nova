"""scripts/actualizar.py: actualiza el código conservando .env, voces, modelos y entorno."""
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts import actualizar as up


def write(root, rel, text="x"):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


class Update(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name)
        self.old, self.new, self.bk = t / "old", t / "new", t / "bk"
        for rel, txt in (("main.py", "v1"), ("nova/a.py", "a1"), ("nova/viejo.py", "bye"), ("README.md", "r1"), (".env", "GROQ_API_KEY=secreta"),
                         (".env.example", "GROQ_API_KEY=\n"), ("voices/es.onnx", "voz"), ("models/vosk/x", "modelo"), (".venv/bin/python", "py"),
                         ("mis_notas.txt", "mío")):
            write(self.old, rel, txt)
        for rel, txt in (("main.py", "v2"), ("nova/a.py", "a2"), ("nova/nuevo.py", "n"), ("README.md", "r1"), (".env.example", "GROQ_API_KEY=\nVISION_KEEP=300\n"),
                         ("nova/__pycache__/x.pyc", "basura")):
            write(self.new, rel, txt)
        (self.new / "nova/a.py").touch()

    def test_plan_classifies_files(self):
        added, changed, removed, same = up.plan(self.new, self.old)
        self.assertEqual([str(p) for p in added], ["nova/nuevo.py"])
        self.assertEqual(sorted(str(p) for p in changed), [".env.example", "main.py", "nova/a.py"])
        self.assertEqual([str(p) for p in removed], ["nova/viejo.py"])   # solo se borra lo obsoleto del código; mis_notas.txt de la raíz se queda
        self.assertEqual(same, 1)

    def test_apply_keeps_user_data_and_removes_stale_code(self):
        up.apply(self.new, self.old)
        self.assertEqual((self.old / "main.py").read_text(), "v2")
        self.assertTrue((self.old / "nova/nuevo.py").exists())
        self.assertFalse((self.old / "nova/viejo.py").exists())
        self.assertEqual((self.old / ".env").read_text(), "GROQ_API_KEY=secreta")      # la clave no se toca
        for keep in ("voices/es.onnx", "models/vosk/x", ".venv/bin/python", "mis_notas.txt"):
            self.assertTrue((self.old / keep).exists(), keep)
        self.assertFalse((self.old / "nova/__pycache__").exists())                    # no se copia basura

    def test_env_never_overwritten_even_if_the_new_zip_has_one(self):
        write(self.new, ".env", "GROQ_API_KEY=del_zip")
        up.apply(self.new, self.old)
        self.assertEqual((self.old / ".env").read_text(), "GROQ_API_KEY=secreta")

    def test_backup_contains_code_but_not_data_and_is_rotated(self):
        import tarfile
        self.bk.mkdir()
        for i in range(8):  # copias viejas ya existentes: solo se conservan las últimas
            (self.bk / f"asistente-20200101-00000{i}.tar.gz").write_bytes(b"x")
        up.backup(self.old, self.bk)
        newest = sorted(self.bk.glob("asistente-*.tar.gz"))[-1]
        names = tarfile.open(newest).getnames()
        self.assertIn("asistente/nova/a.py", names)
        self.assertFalse(any("voices" in n or ".env" == n.split("/")[-1] or ".venv" in n for n in names))
        self.assertLessEqual(len(list(self.bk.glob("asistente-*.tar.gz"))), up.KEEP_BACKUPS)

    def test_new_env_vars_lists_only_options_the_update_added(self):
        before = up._env_keys(self.old / ".env.example")
        up.apply(self.new, self.old)
        self.assertEqual(up.new_env_vars(before, self.old), ["VISION_KEEP"])      # no avisa de lo que ya tenías

    def test_locate_project_in_a_zip_with_a_top_folder(self):
        z = Path(self.tmp.name) / "asistente.zip"
        with zipfile.ZipFile(z, "w") as zf:
            for rel in up._files(self.new):
                zf.write(self.new / rel, f"asistente/{rel}")
        out = Path(self.tmp.name) / "x"
        zipfile.ZipFile(z).extractall(out)
        self.assertEqual(up.locate_project(out), out / "asistente")
        self.assertIsNone(up.locate_project(self.bk.parent / "bk"))

    def test_dry_run_changes_nothing_and_bad_inputs_fail(self):
        up.ROOT = self.old
        self.addCleanup(setattr, up, "ROOT", Path(up.__file__).resolve().parent.parent)
        self.assertEqual(up.main([str(self.new), "--dry-run"]), 0)
        self.assertEqual((self.old / "main.py").read_text(), "v1")
        self.assertEqual(up.main([str(self.old / "README.md")]), 2)                   # no es un zip
        self.assertEqual(up.main([str(self.old)]), 2)                                 # el origen es la propia carpeta


if __name__ == "__main__":
    unittest.main()
