"""Actualizar por VERSIONES (etiquetas vX.Y.Z), con repositorios git reales en una carpeta temporal: orden de versiones, canales, alpha/beta y qué se instala."""
import unittest
from unittest import mock

from nova.core import config, updater
from nova.ui import uiprefs
from tests.test_updater import Repos, git


class Semver(unittest.TestCase):
    def test_versions_sort_the_way_people_expect(self):
        order = ["v0.1.0-alpha.1", "v0.1.0-alpha.2", "v0.1.0-alpha.10", "v0.1.0-beta.1", "v0.1.0-beta.2", "v0.1.0-rc.1", "v0.1.0", "v0.1.1",
                 "v0.2.0-alpha.1", "v0.2.0", "v0.10.0", "v1.0.0-beta.1", "v1.0.0", "v1.2.3", "v2.0.0"]
        self.assertEqual(sorted(reversed(order), key=updater.semver_key), order)

    def test_a_final_version_beats_its_own_prereleases(self):
        self.assertGreater(updater.semver_key("v1.0.0"), updater.semver_key("v1.0.0-rc.5"))
        self.assertGreater(updater.semver_key("v0.1.0-alpha.10"), updater.semver_key("v0.1.0-alpha.9"))       # 10 > 9 como números, no como texto
        self.assertGreater(updater.semver_key("v0.1.0-beta.1"), updater.semver_key("v0.1.0-alpha.99"))

    def test_things_that_are_not_versions_are_ignored(self):
        for t in ("backup", "1.0.0", "v1", "v1.0", "release-2", "vfoo", "v1.0.0+build5", "v01.0.0x", "", None):
            self.assertIsNone(updater.semver_key(t), t)

    def test_prerelease_detection(self):
        self.assertTrue(updater.is_prerelease("v0.1.0-alpha.1"))
        self.assertTrue(updater.is_prerelease("v1.0.0-rc.1"))
        self.assertFalse(updater.is_prerelease("v0.1.0"))
        self.assertFalse(updater.is_prerelease("nope"))


class Tagged(Repos):
    def tag(self, name, msg=None):
        git(self.dev, "tag", "-a", name, "-m", msg or name)
        git(self.dev, "push", "-q", "origin", name)

    def setUp(self):
        super().setUp()
        p = mock.patch.object(config, "UPDATE_CHANNEL", "tags")
        p.start()
        self.addCleanup(p.stop)


class TagsChannel(Tagged):
    def test_without_any_version_tag_commits_are_followed_like_before(self):
        self.publish(msg="primer cambio")
        info = updater.check(self.user)
        self.assertEqual((info.state, info.behind, info.target), (updater.AVAILABLE, 1, ""))

    def test_app_releases_in_the_same_repo_do_not_count_as_nova_versions(self):
        """El APK de la app móvil se publica en este mismo repositorio con etiquetas app-vX.Y.Z: Nova no debe tomarlas por sus versiones."""
        self.tag("v0.1.0")
        git(self.user, "pull", "-q", "--tags")
        self.publish(msg="cambio de la app")
        self.tag("app-v9.0.0")                                                         # una versión de la app «más alta» que cualquiera de Nova
        git(self.user, "pull", "-q", "--tags")
        self.assertTrue(updater.version(self.user).startswith("v0.1.0"), updater.version(self.user))   # lo que Nova muestra como SU versión
        info = updater.check(self.user)
        self.assertEqual(info.target, "v0.1.0")                                        # la versión de referencia es la de Nova…
        self.assertNotEqual(info.state, updater.AVAILABLE)                             # …y la etiqueta de la app no se ofrece como actualización

    def test_untagged_commits_are_not_an_update_once_versions_exist(self):
        self.tag("v0.1.0-alpha.1")
        git(self.user, "pull", "-q", "--tags")
        self.publish(msg="trabajo a medias en main")                                   # sin etiqueta: los que usan versiones NO lo reciben
        info = updater.check(self.user)
        self.assertEqual((info.state, info.target), (updater.UP_TO_DATE, "v0.1.0-alpha.1"))
        self.assertIn("al día (v0.1.0-alpha.1)", info.message)

    def test_a_new_tag_is_announced_by_name_with_what_it_brings(self):
        self.publish(msg="mejora del modo mini")
        self.publish("otra.py", "x", "arreglo de voz")
        self.tag("v0.1.0-alpha.1")
        info = updater.check(self.user)                                                # el fetch trae también las etiquetas, sin hacer nada a mano
        self.assertEqual((info.state, info.target, info.behind, info.channel), (updater.AVAILABLE, "v0.1.0-alpha.1", 2, "tags"))
        self.assertEqual(info.commits, ["arreglo de voz", "mejora del modo mini"])
        self.assertIn("v0.1.0-alpha.1", info.message)

    def test_it_updates_to_the_tag_not_to_whatever_came_after(self):
        self.publish(msg="incluido")
        self.tag("v0.1.0-alpha.1")
        self.publish("despues.py", "x", "posterior a la versión")
        res = updater.apply(self.user)
        self.assertTrue(res.ok, res.message)
        self.assertEqual(git(self.user, "rev-parse", "HEAD"), git(self.dev, "rev-parse", "v0.1.0-alpha.1^{commit}"))
        self.assertFalse((self.user / "despues.py").exists())
        self.assertEqual(updater.version(self.user), "v0.1.0-alpha.1")
        self.assertEqual(updater.check(self.user).state, updater.UP_TO_DATE)

    def test_the_result_message_says_which_versions(self):
        self.tag("v0.1.0-alpha.1")
        updater.apply(self.user)
        self.publish(msg="siguiente")
        self.tag("v0.1.0-alpha.2")
        res = updater.apply(self.user)
        self.assertEqual(res.message, "Actualizada (v0.1.0-alpha.1 → v0.1.0-alpha.2).")

    def test_the_highest_version_wins_not_the_newest_tag_created(self):
        for n in ("v0.1.0-alpha.1", "v0.1.0-alpha.2", "v0.1.0-alpha.10", "v0.1.0-beta.1"):
            self.publish(f"{n}.py", n, f"versión {n}")
            self.tag(n)
        self.publish("f.py", "x", "final")
        self.tag("v0.1.0")
        self.publish("g.py", "x", "parche antiguo etiquetado tarde")
        self.tag("v0.0.9")                                                             # creada después, pero es una versión MENOR
        self.assertEqual(updater.check(self.user).target, "v0.1.0")

    def test_non_version_tags_and_tags_on_other_branches_are_ignored(self):
        self.publish(msg="algo")
        self.tag("backup-antes-de-cambiar")
        self.tag("release-2")
        git(self.dev, "checkout", "-q", "-b", "experimento")
        self.commit(self.dev, "exp.py", "x", "probando algo")
        git(self.dev, "tag", "-a", "v9.9.9", "-m", "en otra rama")
        git(self.dev, "push", "-q", "origin", "v9.9.9")
        git(self.dev, "checkout", "-q", "main")
        info = updater.check(self.user)
        self.assertEqual((info.state, info.target), (updater.AVAILABLE, ""))           # ninguna cuenta como versión: se siguen los commits

    def test_being_ahead_of_the_latest_version_is_not_an_update(self):
        self.tag("v0.1.0-alpha.1")
        git(self.user, "pull", "-q", "--tags")
        self.commit(self.user, "mio.py", "x", "cambio mío")
        info = updater.check(self.user)
        self.assertEqual((info.state, info.ahead), (updater.AHEAD, 1))
        self.assertIn("ya incluye v0.1.0-alpha.1", info.message)
        self.assertFalse(updater.apply(self.user).ok)

    def test_own_commits_and_a_newer_version_diverge_and_nothing_is_overwritten(self):
        self.commit(self.user, "mio.py", "x", "cambio mío")
        self.publish(msg="del repositorio")
        self.tag("v0.1.0-alpha.1")
        info = updater.check(self.user)
        self.assertEqual(info.state, updater.DIVERGED)
        res = updater.apply(self.user)
        self.assertFalse(res.ok)
        self.assertTrue((self.user / "mio.py").exists())

    def test_skip_applies_to_that_version_only(self):
        self.tag("v0.1.0-alpha.1")
        info = updater.check(self.user)
        updater.skip(info)
        self.assertTrue(updater.skipped(updater.check(self.user)))
        self.publish(msg="siguiente")
        self.tag("v0.1.0-alpha.2")
        self.assertFalse(updater.skipped(updater.check(self.user)))                    # una versión más nueva vuelve a avisar

    def test_version_text_for_display(self):
        self.assertEqual(updater.version(self.user), updater.current(self.user)[0])    # sin etiquetas: el commit corto
        self.tag("v0.1.0-alpha.1")
        updater.apply(self.user)
        self.assertEqual(updater.version(self.user), "v0.1.0-alpha.1")
        self.commit(self.user, "x.py", "x", "cambio local")
        self.assertRegex(updater.version(self.user), r"^v0\.1\.0-alpha\.1-1-g[0-9a-f]+$")
        self.assertEqual(updater.version("/no/existe"), "")


class StableChannel(Tagged):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(config, "UPDATE_CHANNEL", "stable")
        p.start()
        self.addCleanup(p.stop)

    def test_prereleases_are_not_offered(self):
        self.publish(msg="beta")
        self.tag("v0.1.0-beta.1")
        info = updater.check(self.user)
        self.assertEqual(info.state, updater.UP_TO_DATE)
        self.assertIn("Todavía no hay una versión estable", info.message)
        self.assertEqual(updater.apply(self.user).ok, True)                            # nada que hacer, sin error
        self.assertFalse((self.user / "main.py").read_text() == "v2")

    def test_a_final_version_is_offered_and_the_beta_before_it_is_skipped(self):
        self.publish(msg="beta")
        self.tag("v0.1.0-beta.1")
        self.publish("f.py", "x", "final")
        self.tag("v0.1.0")
        self.assertEqual(updater.check(self.user).target, "v0.1.0")
        self.publish("g.py", "x", "siguiente beta")
        self.tag("v0.2.0-beta.1")
        self.assertEqual(updater.check(self.user).target, "v0.1.0")                    # la beta de la siguiente no se ofrece

    def test_with_no_tags_at_all_it_follows_commits(self):
        self.publish(msg="algo")
        self.assertEqual(updater.check(self.user).state, updater.AVAILABLE)


class DevChannel(Tagged):
    def test_dev_follows_every_commit_even_when_tags_exist(self):
        self.tag("v0.1.0-alpha.1")
        self.publish(msg="en desarrollo")
        with mock.patch.object(config, "UPDATE_CHANNEL", "dev"):
            info = updater.check(self.user)
        self.assertEqual((info.state, info.behind, info.target), (updater.AVAILABLE, 1, ""))

    def test_the_channel_chosen_in_settings_beats_the_env_and_a_bad_value_falls_back(self):
        with mock.patch.object(config, "UPDATE_CHANNEL", "tags"):
            self.assertEqual(updater.channel(), "tags")
            uiprefs.set(update_channel="dev")
            self.assertEqual(updater.channel(), "dev")
            uiprefs.set(update_channel="inventado")
            self.assertEqual(updater.channel(), "tags")
        with mock.patch.object(config, "UPDATE_CHANNEL", "otra-cosa"):
            uiprefs.set(update_channel=None)
            self.assertEqual(updater.channel(), "tags")


class Settings(unittest.TestCase):
    def test_the_settings_card_offers_the_three_channels_and_saves_the_choice(self):
        import os
        import tempfile
        from pathlib import Path
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from nova.ui import settings_ui
        QApplication.instance() or QApplication([])
        with mock.patch.object(uiprefs, "PATH", Path(tempfile.mkdtemp()) / "ui.json"):
            sec = settings_ui.UpdatesSection()
            self.assertEqual([sec.channel.itemData(i) for i in range(3)], ["tags", "stable", "dev"])
            sec.channel.setCurrentIndex(sec.channel.findData("stable"))
            sec.channel.activated.emit(sec.channel.findData("stable"))
            self.assertEqual(uiprefs.get("update_channel"), "stable")
            self.assertIn("estables", sec.status.text())
            self.assertEqual(updater.channel(), "stable")


if __name__ == "__main__":
    unittest.main()
