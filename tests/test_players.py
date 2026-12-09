"""Reproductor de música elegible: detección (instalados y abiertos), elección guardada, manual, herramienta, panel y Ajustes."""
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.ai import tools
from nova.system import apps, players
from nova.ui import uiprefs


class Base(unittest.TestCase):
    INSTALLED = {"spotify", "rhythmbox", "tidal-hifi", "playerctl"}
    RUNNING = {"spotify": "Playing", "firefox.instance1234": "Paused"}
    DESKTOP = [{"id": "com.example.Tidal.desktop", "path": "/x/t.desktop", "name": "Tidal Lite", "categories": "AudioVideo;Audio;Player;",
                "exec": "flatpak run com.example.Tidal @@u %U @@", "keys": ["tidal lite"]},
               {"id": "org.gnome.Totem.desktop", "path": "/x/v.desktop", "name": "Vídeos", "categories": "AudioVideo;Video;Player;", "exec": "totem %U", "keys": ["videos"]}]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.saved = (uiprefs.PATH, players.shutil.which, players._run, apps.index)
        uiprefs.PATH = Path(self.tmp.name) / "ui.json"
        players.shutil.which = lambda c: f"/usr/bin/{c}" if c in self.INSTALLED else None

        def fake_run(cmd, timeout=2.0):
            if cmd[:2] == ["playerctl", "-l"]:
                return "\n".join(self.RUNNING)
            if cmd[:2] == ["playerctl", "-p"] and cmd[3] == "status":
                return self.RUNNING.get(cmd[2], "") + "\n"
            return ""
        players._run = fake_run
        apps.index = lambda: self.DESKTOP
        self.addCleanup(lambda: (setattr(uiprefs, "PATH", self.saved[0]), setattr(players.shutil, "which", self.saved[1]),
                                 setattr(players, "_run", self.saved[2]), setattr(apps, "index", self.saved[3])))


class Detect(Base):
    def test_lists_installed_open_and_desktop_players_without_duplicates(self):
        found = players.detect()
        labels = [p.label for p in found]
        self.assertEqual(labels[:2], ["Spotify", "Firefox (navegador)"])              # sonando primero, luego los abiertos
        self.assertIn("Firefox (navegador)", labels)                                  # un navegador con música también cuenta
        self.assertIn("Rhythmbox", labels)
        self.assertIn("Tidal Lite", labels)                                           # de su .desktop
        self.assertNotIn("Vídeos", labels)                                            # un reproductor de vídeo no es de música
        self.assertEqual(len([p for p in found if p.key == "spotify"]), 1)
        sp = next(p for p in found if p.key == "spotify")
        self.assertEqual((sp.running, sp.status, sp.cmd, sp.mpris), (True, "Playing", "spotify", "spotify"))
        rb = next(p for p in found if p.key == "rhythmbox")
        self.assertFalse(rb.running)

    def test_desktop_exec_is_cleaned_for_launching(self):
        tidal = next(p for p in players.detect() if p.label == "Tidal Lite")
        self.assertEqual(tidal.cmd, "flatpak run com.example.Tidal")                  # sin %U ni @@u

    def test_without_playerctl_it_still_lists_what_is_installed(self):
        self.INSTALLED = {"rhythmbox"}
        self.assertEqual([p.label for p in players.detect() if p.cmd == "rhythmbox"], ["Rhythmbox"])

    def test_nothing_anywhere_gives_an_empty_list_and_a_generic_tile(self):
        self.INSTALLED, self.RUNNING, self.DESKTOP = set(), {}, []
        self.assertEqual(players.detect(), [])
        self.assertIsNone(players.effective())
        self.assertEqual(players.tile_label(), "Música")
        self.assertIsNone(players.launch_command())


class Chosen(Base):
    def test_default_is_spotify_then_the_first_known_one(self):
        self.assertEqual(players.tile_label(), "Spotify")
        self.INSTALLED = {"rhythmbox"}
        self.assertEqual((players.tile_label(), players.launch_command()), ("Rhythmbox", "rhythmbox"))

    def test_choice_is_saved_and_can_be_cleared(self):
        rb = next(p for p in players.detect() if p.key == "rhythmbox")
        players.set_chosen(rb)
        self.assertEqual((players.chosen()["label"], players.tile_label(), players.launch_command()), ("Rhythmbox", "Rhythmbox", "rhythmbox"))
        players.clear()
        self.assertIsNone(players.chosen())
        self.assertEqual(players.tile_label(), "Spotify")

    def test_playerctl_targets_the_chosen_player_only_when_it_is_open(self):
        self.assertEqual(players.mpris_args(), [])                                    # sin elegir: el que suene, como siempre
        players.set_chosen({"label": "Firefox", "cmd": "firefox", "mpris": "firefox"})
        self.assertEqual(players.mpris_args(), ["-p", "firefox.instance1234"])        # con instancia incluida
        players.set_chosen({"label": "Rhythmbox", "cmd": "rhythmbox", "mpris": "rhythmbox"})
        self.assertEqual(players.mpris_args(), [])                                    # cerrado: no se apunta a nada que no existe

    def test_manual_validation(self):
        self.assertFalse(players.validate_manual("")[0])
        ok, msg, _ = players.validate_manual("no-existe --x")
        self.assertFalse(ok)
        self.assertIn("no-existe", msg)
        self.assertFalse(players.validate_manual('tidal-hifi "sin cerrar')[0])
        ok, _, p = players.validate_manual("tidal-hifi --start-minimized")
        self.assertTrue(ok)
        self.assertEqual((p.label, p.cmd, p.mpris, p.manual), ("Tidal-hifi", "tidal-hifi --start-minimized", "tidal-hifi", True))
        self.assertEqual(players.validate_manual("tidal-hifi", "Tidal")[2].mpris, "Tidal")

    def test_assistant_only_picks_detected_players_or_plain_installed_program_names(self):
        self.assertTrue(players.choose_by_name("Rhythmbox")[0])
        self.assertEqual(players.chosen()["label"], "Rhythmbox")
        self.assertTrue(players.choose_by_name("spotify")[0])
        self.INSTALLED.add("tidal-hifi")
        ok, msg, p = players.choose_by_name("tidal-hifi")                              # un programa instalado dicho por su nombre
        self.assertTrue(ok)
        for bad in ("rm -rf /", "curl http://x | sh", "../../bin/sh", "reproductor-inexistente"):
            self.assertFalse(players.choose_by_name(bad)[0], bad)                     # nunca un comando arbitrario
        self.assertEqual(players.chosen()["cmd"], p.cmd)                              # y lo rechazado no cambió lo elegido
        self.assertIn("Ajustes", players.choose_by_name("nada-raro")[1])


class AssistantTools(Base):
    def setUp(self):
        super().setUp()
        self.execs = []
        self.saved_hypr, self.saved_sh = tools.hypr, tools.sh
        tools.hypr = lambda *a: self.execs.append(a)
        self.addCleanup(lambda: (setattr(tools, "hypr", self.saved_hypr), setattr(tools, "sh", self.saved_sh)))

    def test_music_player_tool_lists_sets_and_clears(self):
        self.assertIn("Spotify (sonando)", tools.music_player("list"))
        self.assertIn("Listo", tools.music_player("set", "rhythmbox"))
        self.assertEqual(players.chosen()["label"], "Rhythmbox")
        self.assertIn("modo automático", tools.music_player("clear"))
        self.assertIsNone(players.chosen())
        out = tools.music_player("set", "rm -rf /")
        self.assertTrue(out.startswith(tools.BAD_RESULT))                               # se cuenta como fallo
        self.assertIn("music_player", tools.SENSITIVE)                                  # bloqueada tras leer contenido de internet

    def test_my_player_opens_the_chosen_one_and_spotify_by_default(self):
        tools.open_app("mi reproductor")
        self.assertEqual(self.execs[-1], ("exec", "spotify"))
        players.choose_by_name("rhythmbox")
        self.assertEqual(tools.open_app("reproductor"), "Abriendo Rhythmbox.")
        self.assertEqual(self.execs[-1], ("exec", "rhythmbox"))
        tools.open_app("Rhythmbox")                                                     # por su nombre también
        self.assertEqual(self.execs[-1], ("exec", "rhythmbox"))

    def test_no_player_installed_explains_where_to_set_one(self):
        self.INSTALLED, self.RUNNING, self.DESKTOP = set(), {}, []
        self.assertTrue(tools.open_app("reproductor").startswith("No encontré"))

    def test_media_controls_the_chosen_player_when_open(self):
        calls = []
        tools.sh = lambda cmd, timeout=10: (calls.append(cmd), "Playing")[1]
        players.set_chosen({"label": "Firefox", "cmd": "firefox", "mpris": "firefox"})
        tools.media("next")
        self.assertIn(["playerctl", "-p", "firefox.instance1234", "next"], calls)
        calls.clear()
        players.clear()
        tools.media("next")
        self.assertIn(["playerctl", "next"], calls)                                     # sin elegir, como antes

    def test_the_tool_is_offered_when_talking_about_the_player(self):
        names = lambda t: {x["function"]["name"] for x in tools.select(t)}
        self.assertIn("music_player", names("cambia mi reproductor a rhythmbox"))
        self.assertNotIn("music_player", names("sube el volumen al máximo por favor ahora"))


class Screens(Base):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def spin(self, until, secs=4):
        end = time.time() + secs
        while time.time() < end and not until():
            self.app.processEvents()
            time.sleep(0.01)
        return until()

    def section(self):
        from nova.ui import settings_ui as su
        sec = su.MusicSection()
        self.addCleanup(sec.deleteLater)
        self.assertTrue(self.spin(lambda: sec.combo.count() > 2))                       # la detección corre aparte y rellena la lista
        return sec

    def test_section_lists_what_was_detected_plus_auto_and_other(self):
        sec = self.section()
        texts = [sec.combo.itemText(i) for i in range(sec.combo.count())]
        self.assertTrue(texts[0].startswith("Automático"))
        self.assertTrue(texts[-1].startswith("Otro"))
        self.assertTrue(any("Spotify · sonando" in t for t in texts))
        self.assertTrue(any("Rhythmbox · instalado" in t for t in texts))
        self.assertFalse(sec.dirty())

    def test_picking_a_detected_player_and_saving(self):
        sec = self.section()
        sec.combo.setCurrentIndex(sec.combo.findData("rhythmbox"))
        self.assertTrue(sec.dirty())
        res = []
        sec.apply(res.append)
        self.assertEqual((res, players.chosen()["label"], sec.dirty()), ([True], "Rhythmbox", False))

    def test_other_shows_the_manual_fields_and_validates_before_saving(self):
        sec = self.section()
        sec.combo.setCurrentIndex(sec.combo.findData(sec.OTHER))
        sec._toggle_manual()
        self.assertFalse(sec.manual.isHidden())
        sec.cmd.setText("no-existe")
        res = []
        sec.apply(res.append)
        self.assertEqual(res, [False])
        self.assertIn("no-existe", sec.status.text())
        self.assertIsNone(players.chosen())                                             # un error no guarda nada
        sec.cmd.setText("tidal-hifi")
        sec.apply(res.append)
        self.assertEqual((res[-1], players.chosen()["cmd"], players.chosen()["manual"]), (True, "tidal-hifi", True))

    def test_saved_choice_is_restored_even_if_the_player_is_closed(self):
        players.set_chosen({"label": "Reprod", "cmd": "reprod", "mpris": "reprod", "manual": False})
        sec = self.section()
        self.assertEqual(sec.combo.currentText(), "Reprod · elegido")
        self.assertFalse(sec.dirty())
        players.set_chosen({"label": "Mio", "cmd": "tidal-hifi --x", "mpris": "mio", "manual": True})
        sec2 = self.section()
        self.assertEqual((sec2.combo.currentData(), sec2.cmd.text(), sec2.mpris.text()), (sec2.OTHER, "tidal-hifi --x", "mio"))
        self.assertFalse(sec2.dirty())

    def test_auto_clears_the_choice(self):
        players.choose_by_name("rhythmbox")
        sec = self.section()
        sec.combo.setCurrentIndex(0)
        self.assertTrue(sec.dirty())
        sec.apply(lambda ok: None)
        self.assertIsNone(players.chosen())

    def test_control_tile_follows_the_chosen_player(self):
        from nova.ui import panels
        panel = panels.ControlPanel()
        self.addCleanup(panel.deleteLater)
        self.assertEqual(panel.player_tile.label, "Spotify")
        players.choose_by_name("rhythmbox")
        panel.refresh_player()
        self.assertEqual(panel.player_tile.label, "Rhythmbox")
        self.assertIn("Rhythmbox", panel.m_artist.text())


if __name__ == "__main__":
    unittest.main()
