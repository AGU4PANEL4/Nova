"""Actualizaciones por git, con repositorios reales en una carpeta temporal (un «remoto», quien desarrolla y quien prueba)."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import bootguard
from nova.core import config, updater
from nova.ui import uiprefs

GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=GIT_ENV)
    assert r.returncode == 0, (args, r.stderr)
    return r.stdout.strip()


class Repos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name)
        self.remote, self.dev, self.user = t / "remote.git", t / "dev", t / "user"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.dev)], check=True, capture_output=True)
        self.commit(self.dev, "main.py", "v1", "primera versión")
        self.commit(self.dev, "requirements.txt", "requests\n", "dependencias")
        git(self.dev, "push", "-q", "-u", "origin", "HEAD:main")
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.user)], check=True, capture_output=True)
        self.old = uiprefs.PATH
        uiprefs.PATH = t / "ui.json"
        self.addCleanup(setattr, uiprefs, "PATH", self.old)
        self.old_state = bootguard.STATE
        bootguard.STATE = t / "update_state.json"  # nunca el estado real de tu Nova
        self.addCleanup(setattr, bootguard, "STATE", self.old_state)

    def commit(self, repo, name, text, msg):
        (Path(repo) / name).write_text(text)
        git(repo, "add", name)
        git(repo, "commit", "-q", "-m", msg)

    def publish(self, name="main.py", text="v2", msg="mejora"):
        self.commit(self.dev, name, text, msg)
        git(self.dev, "push", "-q", "origin", "HEAD:main")


class Check(Repos):
    def test_up_to_date(self):
        info = updater.check(self.user)
        self.assertEqual((info.state, info.behind, info.ahead), (updater.UP_TO_DATE, 0, 0))
        self.assertEqual(info.branch, "main")
        self.assertTrue(info.url.endswith("remote.git"))

    def test_a_new_commit_is_announced_with_what_changed(self):
        self.publish(msg="arreglo el modo mini")
        self.publish("otra.py", "x", "añado el logo")
        info = updater.check(self.user)
        self.assertEqual((info.state, info.behind), (updater.AVAILABLE, 2))
        self.assertEqual(info.commits, ["añado el logo", "arreglo el modo mini"])      # lo más reciente primero
        self.assertEqual(info.remote, git(self.dev, "rev-parse", "--short", "HEAD")[:7])
        self.assertIn("2 cambios nuevos", info.message)
        self.assertEqual((self.user / "main.py").read_text(), "v1")                    # comprobar no toca nada

    def test_singular_message(self):
        self.publish()
        self.assertIn("1 cambio nuevo.", updater.check(self.user).message)

    def test_own_unpublished_commits_are_not_an_update(self):
        self.commit(self.user, "mio.py", "x", "mi cambio")
        info = updater.check(self.user)
        self.assertEqual((info.state, info.ahead, info.behind), (updater.AHEAD, 1, 0))

    def test_diverged_history_is_explained(self):
        self.commit(self.user, "mio.py", "x", "mi cambio")
        self.publish()
        info = updater.check(self.user)
        self.assertEqual((info.state, info.ahead, info.behind), (updater.DIVERGED, 1, 1))
        self.assertIn("rebase", info.message)

    def test_works_without_a_configured_upstream(self):
        git(self.user, "branch", "--unset-upstream")
        self.publish()
        self.assertEqual(updater.check(self.user).state, updater.AVAILABLE)            # cae a origin/<rama>

    def test_not_a_git_checkout_and_no_git_installed(self):
        plain = Path(self.tmp.name) / "zip"
        plain.mkdir()
        info = updater.check(plain)
        self.assertEqual(info.state, updater.NOT_GIT)
        self.assertIn("git clone", info.message)
        saved = updater.shutil.which
        updater.shutil.which = lambda c: None
        self.addCleanup(setattr, updater.shutil, "which", saved)
        self.assertIn("git", updater.check(self.user).message)

    def test_unreachable_remote_is_an_error_not_a_hang(self):
        git(self.user, "remote", "set-url", "origin", str(Path(self.tmp.name) / "no-existe.git"))
        t0 = time.time()
        info = updater.check(self.user, timeout=15)
        self.assertEqual(info.state, updater.ERROR)
        self.assertIn("No pude consultar", info.message)
        self.assertLess(time.time() - t0, 15)

    def test_detached_head_asks_to_switch_branch(self):
        git(self.user, "checkout", "-q", "--detach")
        info = updater.check(self.user)
        self.assertEqual(info.state, updater.ERROR)
        self.assertIn("git switch main", info.message)

    def test_git_never_waits_for_a_password(self):
        env = updater._env()
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertIn("BatchMode=yes", env["GIT_SSH_COMMAND"])

    def test_current_commit_and_branch(self):
        sha, branch = updater.current(self.user)
        self.assertEqual((sha, branch), (git(self.user, "rev-parse", "--short", "HEAD"), "main"))
        self.assertEqual(updater.current(Path(self.tmp.name)), ("", ""))


class Apply(Repos):
    def setUp(self):
        super().setUp()
        self.deps = []
        self.saved = updater.install_deps
        updater.install_deps = lambda root=None: (self.deps.append(1), (True, ""))[1]
        self.addCleanup(setattr, updater, "install_deps", self.saved)

    def test_applies_a_fast_forward(self):
        self.publish(text="v2")
        res = updater.apply(self.user)
        self.assertTrue(res.ok)
        self.assertEqual((self.user / "main.py").read_text(), "v2")
        self.assertNotEqual(res.before, res.after)
        self.assertEqual(updater.check(self.user).state, updater.UP_TO_DATE)
        self.assertEqual(self.deps, [])                                                 # requirements.txt no cambió: no se reinstala nada

    def test_nothing_to_do_is_ok(self):
        self.assertTrue(updater.apply(self.user).ok)

    def test_refuses_when_you_have_unsaved_changes_in_tracked_files(self):
        self.publish(text="v2")
        (self.user / "main.py").write_text("editado a mano")
        res = updater.apply(self.user)
        self.assertFalse(res.ok)
        self.assertIn("main.py", res.message)
        self.assertEqual((self.user / "main.py").read_text(), "editado a mano")        # tu trabajo intacto

    def test_untracked_and_ignored_files_never_block_or_get_touched(self):
        (self.user / ".gitignore").write_text(".env\nvoices/\n")
        git(self.user, "add", ".gitignore")
        git(self.user, "commit", "-q", "-m", "ignore")
        git(self.user, "push", "-q", "origin", "HEAD:main")
        git(self.dev, "pull", "-q")
        (self.user / ".env").write_text("GROQ_API_KEY=secreta")
        (self.user / "voices").mkdir()
        (self.user / "voices/es.onnx").write_text("voz")
        (self.user / "notas.txt").write_text("sin seguimiento")
        self.publish(text="v2")
        self.assertTrue(updater.apply(self.user).ok)
        self.assertEqual((self.user / ".env").read_text(), "GROQ_API_KEY=secreta")
        self.assertEqual((self.user / "voices/es.onnx").read_text(), "voz")
        self.assertEqual((self.user / "notas.txt").read_text(), "sin seguimiento")

    def test_refuses_when_history_diverged_or_you_are_ahead(self):
        self.commit(self.user, "mio.py", "x", "mi cambio")
        self.assertFalse(updater.apply(self.user).ok)
        self.publish()
        res = updater.apply(self.user)
        self.assertFalse(res.ok)
        self.assertEqual((self.user / "mio.py").read_text(), "x")

    def test_new_dependencies_are_installed_only_when_requirements_changed(self):
        self.publish("requirements.txt", "requests\nnuevo-paquete\n", "dependencia nueva")
        res = updater.apply(self.user)
        self.assertTrue(res.ok)
        self.assertEqual((self.deps, res.deps), ([1], "instaladas"))

    def test_failed_dependency_install_is_reported_not_fatal(self):
        updater.install_deps = lambda root=None: (False, "sin uv")
        self.publish("requirements.txt", "otra\n", "cambio")
        res = updater.apply(self.user)
        self.assertTrue(res.ok)
        self.assertEqual(res.deps, "sin uv")

    def test_not_git_is_refused(self):
        plain = Path(self.tmp.name) / "zip"
        plain.mkdir()
        self.assertFalse(updater.apply(plain).ok)


class Schedule(Repos):
    def info(self, sha="a" * 40):
        return updater.Info(updater.AVAILABLE, remote=sha[:7], remote_full=sha)

    def test_skip_applies_to_that_commit_only(self):
        a, b = self.info("a" * 40), self.info("b" * 40)
        self.assertFalse(updater.skipped(a))
        updater.skip(a)
        self.assertTrue(updater.skipped(a))
        self.assertFalse(updater.skipped(b))                                            # un commit más nuevo vuelve a avisar

    def test_due_after_the_configured_hours(self):
        saved = config.UPDATE_CHECK_HOURS
        self.addCleanup(setattr, config, "UPDATE_CHECK_HOURS", saved)
        config.UPDATE_CHECK_HOURS = 6
        self.assertTrue(updater.due())
        updater.mark_checked()
        self.assertFalse(updater.due())
        uiprefs.set(update_checked=time.time() - 7 * 3600)
        self.assertTrue(updater.due())

    def test_auto_can_be_turned_off_in_settings_or_with_zero_hours(self):
        saved = config.UPDATE_CHECK_HOURS
        self.addCleanup(setattr, config, "UPDATE_CHECK_HOURS", saved)
        config.UPDATE_CHECK_HOURS = 6
        self.assertTrue(updater.auto_enabled())
        uiprefs.set(update_auto=False)
        self.assertFalse(updater.auto_enabled())
        uiprefs.set(update_auto=True)
        config.UPDATE_CHECK_HOURS = 0
        self.assertFalse(updater.auto_enabled())


if __name__ == "__main__":
    unittest.main()
