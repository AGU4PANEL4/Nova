"""El repositorio de GitHub: qué se sube y qué no, que la documentación no tenga enlaces rotos y que el instalador apunte a la copia nueva."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from nova.core import config, services

ROOT = Path(__file__).resolve().parent.parent
REPO_URL = "https://github.com/AGU4PANEL4/Nova.git"
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def tracked_in_a_fresh_repo(extra_private):
    """Copia el proyecto a una carpeta temporal, le añade archivos privados, hace `git add -A` y devuelve lo que git subiría."""
    tmp = tempfile.TemporaryDirectory()
    dst = Path(tmp.name) / "Nova"
    shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns("__pycache__", ".git"))
    for rel, text in extra_private.items():
        f = dst / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    subprocess.run(["git", "init", "-q", "-b", "main", str(dst)], check=True)
    subprocess.run(["git", "-C", str(dst), "add", "-A"], check=True, env=GIT_ENV)
    files = subprocess.run(["git", "-C", str(dst), "ls-files", "-s"], capture_output=True, text=True, check=True).stdout.splitlines()
    return tmp, files


class WhatGetsPublished(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp, lines = tracked_in_a_fresh_repo({
            ".env": "GROQ_API_KEY=gsk_secreta", ".env.local": "x", "voices/es.onnx": "v", "models/vosk/m": "m", ".venv/bin/python": "p",
            "bin/ntfy": "b", "backups/a.tar.gz": "z", "paquete.zip": "z", "app.log": "l", "nova/__pycache__/x.pyc": "c"})
        cls.modes = {ln.split("\t")[1]: ln.split()[0] for ln in lines}
        cls.files = set(cls.modes)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_nothing_private_or_downloaded_would_be_uploaded(self):
        banned = re.compile(r"^(\.env($|\.(?!example$))|\.venv/|voices/|models/|bin/|backups/)|\.(zip|log|pyc)$|\.tar\.gz$")
        self.assertEqual([f for f in self.files if banned.search(f)], [])

    def test_the_example_env_is_published_but_not_the_real_one(self):
        self.assertIn(".env.example", self.files)
        self.assertNotIn(".env", self.files)

    def test_the_project_files_a_friend_needs_are_there(self):
        for need in ("README.md", "LICENSE", ".gitignore", ".gitattributes", "CONTRIBUTING.md", "main.py", "install.sh", "run.sh", "requirements.txt",
                     "docs/GUIA.md", "docs/img/inicio.png", "docs/img/social-preview.png", "assets/logo.svg", "assets/icons/512.png",
                     ".github/ISSUE_TEMPLATE/fallo.md", "nova/core/updater.py", "tests/test_updater.py"):
            self.assertIn(need, self.files, need)

    def test_scripts_keep_their_executable_bit(self):
        for sh in ("install.sh", "run.sh", "actualizar.sh", "autostart.sh", "wake.sh", "start-session.sh"):
            self.assertEqual(self.modes[sh], "100755", sh)                              # si no, tras clonar habría que hacer chmod a mano

    def test_runtime_folders_are_anchored_so_code_folders_with_those_names_are_not_hidden(self):
        text = (ROOT / ".gitignore").read_text()
        for pat in ("/voices/", "/models/", "/bin/"):
            self.assertIn(pat, text)
        self.assertIn("nova/voice/voices.py", self.files)                              # un archivo «voices.py» no se ignora

    def test_no_real_looking_secret_in_any_published_file(self):
        secret = re.compile(r"gsk_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|ghp_[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY")
        hits = []
        for f in self.files:
            p = ROOT / f
            if p.suffix in (".png", ".svg", ".onnx") or not p.is_file() or f.startswith("tests/"):  # las pruebas traen claves FALSAS a propósito
                continue
            if secret.search(p.read_text(errors="ignore")):
                hits.append(f)
        self.assertEqual(hits, [])


class Docs(unittest.TestCase):
    def links(self, md):
        text = (ROOT / md).read_text()
        out = re.findall(r'\]\(([^)#\s]+)(?:#[^)]*)?\)', text) + re.findall(r'src="([^"]+)"', text)
        return [(l, (ROOT / md).parent / l) for l in out if not re.match(r"^(https?:|mailto:)", l) and not l.startswith("../../")]

    def test_relative_links_and_images_in_the_docs_exist(self):
        for md in ("README.md", "CONTRIBUTING.md", "docs/GUIA.md"):
            for link, path in self.links(md):
                self.assertTrue(path.exists(), f"{md}: {link}")

    def test_readme_has_the_install_steps_with_the_real_repo_url(self):
        text = (ROOT / "README.md").read_text()
        self.assertIn(f"git clone {REPO_URL}", text)
        for step in ("./install.sh", "./run.sh", "mkdir -p ~/Apps", "cd Nova", "sudo pacman -S --needed git", "./autostart.sh install"):
            self.assertIn(step, text)
        self.assertIn("otra copia de Nova", text)                                      # la nota para quien ya tiene una copia
        self.assertIn("Actualizar", text)

    def test_readme_and_defaults_agree_on_the_update_interval(self):
        self.assertEqual(config.UPDATE_CHECK_HOURS, 6)
        self.assertIn("cada 6 horas", (ROOT / "README.md").read_text())
        self.assertIn("UPDATE_CHECK_HOURS=6", (ROOT / ".env.example").read_text())

    def test_the_guide_documents_the_new_features(self):
        text = (ROOT / "docs/GUIA.md").read_text()
        for needle in ("Personalizar el panel de Control", "La rueda del ratón ya no cambia", "Actualizaciones desde GitHub", "git merge --ff-only", "Entendido todas", "pantalla de inicio por temas", "Volver a Ajustes", "Guardar y volver", "no hay pantalla aparte", "Deshacer", "atenuado"):
            self.assertIn(needle, text)

    def test_example_env_has_no_filled_in_keys(self):
        for ln in (ROOT / ".env.example").read_text().splitlines():
            m = re.match(r"^([A-Z_]*(KEY|TOKEN|SECRET)[A-Z_]*)=(.*)$", ln)
            if m:
                self.assertEqual(m.group(3).strip(), "", ln)


class InstallerPointsToThisCopy(unittest.TestCase):
    def test_repoint_rewrites_an_old_exec_but_normal_start_does_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            desk = home / ".local/share/applications/asistente.desktop"
            desk.parent.mkdir(parents=True)
            desk.write_text("[Desktop Entry]\nType=Application\nName=Nova\nExec=/vieja/carpeta/run.sh\nIcon=asistente\n")
            services.ensure_desktop_entry(home=home)
            self.assertIn("Exec=/vieja/carpeta/run.sh", desk.read_text())               # arrancar normal respeta tu entrada
            services.ensure_desktop_entry(home=home, repoint=True)
            text = desk.read_text()
            self.assertIn(f"Exec={config.BASE}/run.sh", text)
            self.assertNotIn("/vieja/carpeta", text)
            self.assertEqual(text.count("Icon="), 1)

    def test_install_script_repoints_and_mentions_updates(self):
        text = (ROOT / "install.sh").read_text()
        self.assertIn("ensure_desktop_entry(repoint=True)", text)
        self.assertEqual(subprocess.run(["bash", "-n", str(ROOT / "install.sh")]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
