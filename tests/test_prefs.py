"""Que las preferencias (reproductor, ajuste de voz, panel…) y la ciudad no se pierdan «solas»: escritura con candado y copia, y estado que muestra lo que Nova usa de verdad."""
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.core import config
from nova.features import briefing
from nova.system import players
from nova.ui import uiprefs


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        p = mock.patch.object(uiprefs, "PATH", self.tmp / "ui.json")
        p.start()
        self.addCleanup(p.stop)


class Safety(Base):
    def test_simultaneous_writers_in_threads_lose_nothing(self):
        ts = [threading.Thread(target=uiprefs.set, kwargs={f"k{i}": i}) for i in range(30)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual({f"k{i}": i for i in range(30)}, {k: v for k, v in json.loads(uiprefs.PATH.read_text()).items()})

    def test_simultaneous_writers_in_different_processes_lose_nothing(self):
        code = "import sys; from pathlib import Path; from nova.ui import uiprefs; uiprefs.PATH = Path(sys.argv[1]); uiprefs.set(**{sys.argv[2]: 1})"
        root = Path(__file__).resolve().parents[1]
        procs = [subprocess.Popen([sys.executable, "-c", code, str(uiprefs.PATH), f"p{i}"], cwd=root) for i in range(8)]
        for p in procs:
            self.assertEqual(p.wait(timeout=60), 0)
        self.assertEqual(sorted(json.loads(uiprefs.PATH.read_text())), sorted(f"p{i}" for i in range(8)))

    def test_a_damaged_file_is_recovered_from_the_backup_and_nothing_else_is_lost(self):
        uiprefs.set(music_player={"label": "Orchard", "mpris": "Orchard"}, onboarded=True)
        uiprefs.set(mini=False)                                                       # crea la copia con lo anterior
        uiprefs.PATH.write_text('{"music_player": {"lab')                             # archivo a medias, como tras un corte
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(uiprefs.get("music_player")["label"], "Orchard")        # sigue ahí
            uiprefs.set(mini=True)                                                    # y un guardado posterior NO borra el resto
        d = json.loads(uiprefs.PATH.read_text())
        self.assertEqual((d["music_player"]["label"], d["onboarded"], d["mini"]), ("Orchard", True, True))
        self.assertTrue((self.tmp / "ui.json.corrupto").exists())                     # lo dañado se conserva por si se quiere mirar
        self.assertIn("recuperé tus preferencias", buf.getvalue())

    def test_a_damaged_file_without_a_backup_is_kept_aside_not_overwritten_silently(self):
        uiprefs.PATH.write_text("esto no es json")
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(uiprefs.get("x"), None)
            uiprefs.set(x=1)
        self.assertEqual(uiprefs.get("x"), 1)
        self.assertEqual((self.tmp / "ui.json.corrupto").read_text(), "esto no es json")
        self.assertIn("no hay copia", buf.getvalue())

    def test_every_change_keeps_a_copy_of_the_previous_good_version(self):
        uiprefs.set(a=1)
        uiprefs.set(a=2)
        self.assertEqual(json.loads((self.tmp / "ui.json.bak").read_text())["a"], 1)

    def test_a_non_dictionary_file_counts_as_damaged(self):
        uiprefs.set(a=1)
        uiprefs.set(a=2)
        uiprefs.PATH.write_text("[1, 2, 3]")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(uiprefs.get("a"), 1)

    def test_the_chosen_player_survives_a_broken_file(self):
        players.set_chosen({"label": "Orchard", "cmd": "orchard", "mpris": "Orchard", "manual": False})
        uiprefs.set(mini=False)
        uiprefs.PATH.write_text("")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(players.chosen()["label"], "Orchard")

    def test_no_shared_temporary_file_is_left_behind(self):
        for i in range(5):
            uiprefs.set(i=i)
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.suffix == ".tmp"], [])


class PlayerLog(Base):
    def test_changing_the_player_leaves_a_line_with_who_did_it(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            players.set_chosen({"label": "Orchard", "cmd": "orchard", "mpris": "Orchard"})
            players.clear()
        out = buf.getvalue()
        self.assertIn("reproductor elegido: Orchard", out)
        self.assertIn("reproductor → modo automático", out)
        self.assertIn("test_prefs.py", out)                                           # el llamador: así se sabe qué lo cambió

    def test_the_model_is_told_not_to_touch_the_player_setting_unless_asked(self):
        from nova.ai import tools
        desc = next(t["function"]["description"] for t in tools.TOOLS if t["function"]["name"] == "music_player")
        self.assertIn("SOLO si el usuario pide expresamente", desc)
        self.assertIn("NUNCA para pausar", desc)


class City(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(briefing, "PLACE_PATH", self.tmp / "place.json")
        p.start()
        self.addCleanup(p.stop)

    def card(self):
        from nova.ui import settings_ui
        return settings_ui.SettingsPage._st_place()

    def test_the_card_shows_the_city_you_chose_even_if_the_env_has_none(self):
        briefing.PLACE_PATH.write_text(json.dumps({"name": "Itagüí, Antioquia, Colombia", "lat": 6.17, "lon": -75.6}))
        with mock.patch.object(config, "CITY", ""), mock.patch.object(config, "ICS_URL", ""):
            text, level = self.card()
        self.assertEqual((text, level), ("Itagüí · sin calendario", "ok"))

    def test_without_a_city_it_still_says_so(self):
        with mock.patch.object(config, "CITY", ""), mock.patch.object(config, "ICS_URL", "https://x/c.ics"):
            self.assertEqual(self.card(), ("Sin ciudad · calendario conectado", "warn"))

    def test_the_env_city_is_the_fallback(self):
        with mock.patch.object(config, "CITY", "Lima"), mock.patch.object(config, "ICS_URL", ""):
            self.assertEqual(self.card(), ("Lima · sin calendario", "ok"))

    def test_a_broken_place_file_falls_back_without_crashing(self):
        briefing.PLACE_PATH.write_text("{roto")
        with mock.patch.object(config, "CITY", ""):
            self.assertEqual(briefing.saved_place_name(), "")

    def test_it_never_goes_to_the_network(self):
        with mock.patch.object(briefing, "geocode", side_effect=AssertionError("no debe consultar la red")), mock.patch.object(config, "CITY", "Lima"):
            self.assertEqual(briefing.saved_place_name(), "Lima")


if __name__ == "__main__":
    unittest.main()
