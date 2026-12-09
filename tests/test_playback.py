"""Dónde suena la música y cómo se controla: tu reproductor elegido (MPRIS) o el interno de Nova (mpv); y el modo mini con respuestas largas."""
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.ai import intents, tools
from nova.system import music, players, playback

CHOSEN = {"label": "Mi Player", "cmd": "miplayer", "mpris": "miplayer", "manual": True}


class Fake:
    """playerctl de mentira: guarda lo que se le pide y contesta según `answers` (por el primer argumento tras -p NOMBRE)."""

    def __init__(self, **answers):
        self.calls, self.answers = [], answers

    def __call__(self, args, timeout=5.0):
        self.calls.append(list(args))
        a = [x for x in args if x != "-p"]
        if args[:1] == ["-p"]:
            a = args[2:]
        key = a[0] if a else ""
        res = self.answers.get(key, "")
        return res() if callable(res) else res


class Base(unittest.TestCase):
    def setUp(self):
        self.patches = [mock.patch.object(music, "is_running", return_value=False),
                        mock.patch.object(playback.shutil, "which", side_effect=lambda p: "/usr/bin/" + p),
                        mock.patch.object(players, "chosen", return_value=None),
                        mock.patch.object(players, "mpris_args", return_value=[]),
                        mock.patch.object(playback.time, "sleep")]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.internal = []
        p = mock.patch.object(music, "play", side_effect=lambda q: self.internal.append(q) or "Canción X")
        p.start()
        self.addCleanup(p.stop)

    def pc(self, **answers):
        f = Fake(**answers)
        p = mock.patch.object(playback, "_pc", f)
        p.start()
        self.addCleanup(p.stop)
        return f


class Controls(Base):
    def test_pause_and_next_reach_the_player_you_listen_to_not_just_novas_own_mpv(self):
        f = self.pc(**{"-l": "miplayer", "pause": "", "next": "", "status": "Playing", "metadata": "Artista - Tema"})
        self.assertEqual(playback.control("pause"), "En pausa.")
        self.assertEqual(playback.control("next"), "Suena: Artista - Tema.")
        self.assertIn(["pause"], f.calls)
        self.assertIn(["next"], f.calls)

    def test_it_targets_the_chosen_player_when_it_is_open(self):
        players.mpris_args.return_value = ["-p", "miplayer.instance9"]
        f = self.pc(**{"-l": "miplayer.instance9 otro", "stop": ""})
        self.assertEqual(playback.control("stop"), "Música detenida.")
        self.assertIn(["-p", "miplayer.instance9", "stop"], f.calls)

    def test_novas_own_music_is_controlled_through_its_mpv(self):
        music.is_running.return_value = True
        self.pc(**{"status": ""})
        with mock.patch.object(music, "control", side_effect=lambda a: f"mpv:{a}"), mock.patch.object(music, "status_line", return_value="Playing. X"):
            self.assertEqual(playback.control("pause"), "mpv:pause")

    def test_nothing_open_says_so_instead_of_claiming_there_is_no_music(self):
        self.pc(**{"-l": ""})
        self.assertEqual(playback.control("pause"), "No hay ningún reproductor abierto.")
        self.assertFalse(playback.active())

    def test_what_is_playing(self):
        self.pc(**{"-l": "x", "status": "Paused", "metadata": "A - B"})
        self.assertEqual(playback.control("now"), "En pausa: A - B.")
        self.pc(**{"-l": "x", "status": "Stopped"})
        self.assertEqual(playback.control("now"), "No está sonando nada.")

    def test_the_model_tool_and_the_voice_shortcut_both_use_it(self):
        self.pc(**{"-l": "miplayer", "pause": ""})
        self.assertEqual(tools.music_tool("pause"), "En pausa.")
        self.assertEqual(intents.resolve("pausa")(lambda s: None), "En pausa.")                     # y «pausa» ya no cae en «no hay música sonando»
        self.assertTrue(playback.active())

    def test_the_media_tool_status_for_novas_music_has_the_format_the_control_card_reads(self):
        music.is_running.return_value = True
        with mock.patch.object(music, "status_line", return_value="Playing. Canción X"):
            self.assertEqual(tools.media("status"), "Playing. Canción X")


class WhoGetsTheOrder(Base):
    """El fallo real: un mpv interno en pausa o abandonado le quitaba la orden a tu reproductor (Orchard) en «reanuda» y «siguiente»."""

    def setUp(self):
        super().setUp()
        music.is_running.return_value = True
        players.chosen.return_value = {"label": "Orchard", "cmd": "orchard", "mpris": "Orchard", "manual": False}
        players.mpris_args.return_value = ["-p", "Orchard"]
        self.stopped = []
        for target, rv in ((music, None),):
            pass
        p = mock.patch.object(music, "stop", side_effect=lambda: self.stopped.append(1))
        p.start()
        self.addCleanup(p.stop)

    def mpv(self, state):
        p = mock.patch.object(music, "status_line", return_value=state)
        p.start()
        self.addCleanup(p.stop)

    def test_a_forgotten_paused_mpv_does_not_steal_resume_from_your_player(self):
        self.mpv("Paused. Canción vieja")
        f = self.pc(**{"-l": "Orchard", "status": "Paused", "play": ""})
        self.assertEqual(playback.route(), "mpris")
        self.assertEqual(playback.control("resume"), "Sigue la música.")
        self.assertIn(["-p", "Orchard", "play"], f.calls)
        self.assertEqual(self.stopped, [1])                                          # y el mpv huérfano se cierra

    def test_next_goes_to_your_player_when_it_is_the_one_playing(self):
        self.mpv("Paused. Canción vieja")
        f = self.pc(**{"-l": "Orchard", "status": "Playing", "next": "", "metadata": "A - B"})
        self.assertEqual(playback.control("next"), "Suena: A - B.")
        self.assertIn(["-p", "Orchard", "next"], f.calls)

    def test_if_novas_own_music_is_the_one_playing_it_gets_the_order(self):
        self.mpv("Playing. Fallback")
        self.pc(**{"-l": "Orchard", "status": "Paused"})
        self.assertEqual(playback.route(), "nova")
        with mock.patch.object(music, "control", side_effect=lambda a: f"mpv:{a}"):
            self.assertEqual(playback.control("next"), "mpv:next")
        self.assertEqual(self.stopped, [])

    def test_when_both_play_pause_silences_both(self):
        self.mpv("Playing. Fallback")
        f = self.pc(**{"-l": "Orchard", "status": "Playing", "pause": ""})
        self.assertEqual(playback.route(), "both")
        with mock.patch.object(music, "control", side_effect=lambda a: f"mpv:{a}"):
            self.assertEqual(playback.control("pause"), "mpv:pause")
        self.assertIn(["-p", "Orchard", "pause"], f.calls)

    def test_without_a_chosen_player_a_paused_mpv_still_gets_resume_as_before(self):
        players.chosen.return_value = None
        players.mpris_args.return_value = []
        self.mpv("Paused. Mi canción")
        self.pc(**{"-l": "otro", "status": "Paused"})
        self.assertEqual(playback.route(), "nova")

    def test_the_control_card_and_the_media_tool_follow_the_same_rule(self):
        self.mpv("Paused. Canción vieja")
        self.pc(**{"-l": "Orchard", "status": "Playing", "metadata": "Artista - Tema"})
        with mock.patch.object(tools, "sh", side_effect=lambda cmd, timeout=10: {"status": "Playing", "metadata": "Artista - Tema"}.get(cmd[-1] if cmd[-1] in ("status",) else "metadata", "")):
            out = tools.media("status")
        self.assertTrue(out.startswith("Playing"), out)
        self.assertNotIn("vieja", out)
        self.assertEqual(self.stopped, [])                                           # mirar el estado no cierra nada
        with mock.patch.object(tools, "sh", return_value=""):
            tools.media("next")
        self.assertEqual(self.stopped, [1])


class Playing(Base):
    def test_without_a_chosen_player_it_plays_in_novas_own_player_as_before(self):
        self.assertEqual(playback.play("Bad Bunny"), "Reproduciendo Canción X.")
        self.assertEqual(self.internal, ["Bad Bunny"])
        with self.assertRaises(music.MusicError):
            playback.play("música")

    def test_plain_play_music_with_a_chosen_player_presses_play_there_and_never_starts_mpv(self):
        players.chosen.return_value = CHOSEN
        f = self.pc(**{"play": ""})
        with mock.patch.object(players, "ensure_open", return_value=["-p", "miplayer"]):
            for q in ("", "música", "algo", "mi música"):
                self.assertEqual(playback.play(q), "Listo, Mi Player está reproduciendo.")
        self.assertEqual(self.internal, [])
        self.assertIn(["-p", "miplayer", "play"], f.calls)

    def test_a_song_goes_to_the_chosen_player_when_it_accepts_links(self):
        players.chosen.return_value = CHOSEN
        titles = iter(["Lo que sonaba", "Tema Bonito", "Tema Bonito", "Tema Bonito"])
        f = self.pc(**{"open": "", "status": "Playing", "metadata": lambda: next(titles)})
        with mock.patch.object(players, "ensure_open", return_value=["-p", "miplayer"]), \
                mock.patch.object(playback, "_stream", return_value=("Tema Bonito", "VID123", "https://audio/x")):
            self.assertEqual(playback.play("tema bonito"), "Reproduciendo Tema Bonito en Mi Player.")
        self.assertIn(["-p", "miplayer", "open", "https://music.youtube.com/watch?v=VID123"], f.calls)   # primero el enlace de YouTube Music
        self.assertEqual(self.internal, [])

    def test_when_the_chosen_player_cannot_it_falls_back_and_says_where_it_plays(self):
        players.chosen.return_value = CHOSEN
        f = self.pc(**{"open": "", "status": "Paused"})
        with mock.patch.object(players, "ensure_open", return_value=["-p", "miplayer"]), \
                mock.patch.object(playback, "_stream", return_value=("Tema", "VID", "https://audio/x")):
            msg = playback.play("tema")
        self.assertIn(["-p", "miplayer", "open", "https://audio/x"], f.calls)                          # probó también el audio directo
        self.assertIn("Mi Player no acepta", msg)
        self.assertIn("reproductor interno de Nova", msg)
        self.assertEqual(self.internal, ["tema"])

    def test_if_the_player_cannot_even_be_opened_it_says_so_and_falls_back(self):
        players.chosen.return_value = CHOSEN
        with mock.patch.object(players, "ensure_open", return_value=[]):
            msg = playback.play("tema")
        self.assertTrue(msg.startswith("No pude abrir Mi Player."))
        self.assertEqual(self.internal, ["tema"])

    def test_generic_request_with_a_player_that_will_not_open_has_nothing_to_search(self):
        players.chosen.return_value = CHOSEN
        with mock.patch.object(players, "ensure_open", return_value=[]):
            with self.assertRaises(music.MusicError):
                playback.play("")

    def test_voice_shortcut_and_tool_play_through_the_same_path(self):
        players.chosen.return_value = CHOSEN
        self.pc(**{"play": ""})
        with mock.patch.object(players, "ensure_open", return_value=["-p", "miplayer"]):
            self.assertEqual(tools.music_tool("play", ""), "Listo, Mi Player está reproduciendo.")
        players.chosen.return_value = None
        self.assertEqual(intents._play("Daft Punk"), "Reproduciendo Canción X.")


class OpeningThePlayer(unittest.TestCase):
    def test_generic_queries(self):
        for q in ("", "  ", "música", "Música", "mi música", "algo", "algo de música", "mis favoritas"):
            self.assertTrue(players.is_generic_query(q), q)
        for q in ("Bad Bunny", "rock de los 80", "la canción de Toy Story"):
            self.assertFalse(players.is_generic_query(q), q)

    def test_ensure_open_launches_the_chosen_player_and_waits_for_it(self):
        seq = iter([[], [], [], ["-p", "miplayer"], ["-p", "miplayer"]])
        launched = []
        with mock.patch.object(players, "chosen", return_value=CHOSEN), \
                mock.patch.object(players, "mpris_args", side_effect=lambda: next(seq)), \
                mock.patch.object(players.subprocess, "Popen", side_effect=lambda *a, **k: launched.append(a[0])), \
                mock.patch.object(players.time, "sleep"):
            self.assertEqual(players.ensure_open(timeout=30), ["-p", "miplayer"])
        self.assertEqual(launched, [["miplayer"]])

    def test_ensure_open_does_not_relaunch_an_open_player(self):
        with mock.patch.object(players, "mpris_args", return_value=["-p", "miplayer"]), \
                mock.patch.object(players.subprocess, "Popen") as popen:
            self.assertEqual(players.ensure_open(), ["-p", "miplayer"])
        popen.assert_not_called()

    def test_ensure_open_gives_up_without_a_command_or_an_mpris_name(self):
        for c in (None, {"label": "X", "cmd": "", "mpris": "x"}, {"label": "X", "cmd": "x", "mpris": ""}):
            with mock.patch.object(players, "chosen", return_value=c), mock.patch.object(players, "mpris_args", return_value=[]):
                self.assertEqual(players.ensure_open(), [])


class MiniSubtitles(unittest.TestCase):
    def test_a_long_reply_never_raises_the_minimum_size_of_the_window(self):
        from PySide6.QtWidgets import QApplication
        from nova.ui.gui import SubtitleBar
        app = QApplication.instance() or QApplication([])
        s = SubtitleBar()
        s.resize(340, 100)
        s.on_user("pon música")
        s.on_token("Corta.")
        app.processEvents()
        short = s.minimumHeight()
        s.on_token(" Esta es una respuesta larguísima. " * 40)
        app.processEvents()
        self.assertEqual((short, s.minimumHeight()), (s.MIN_H, s.MIN_H))              # el mínimo no depende del texto
        self.assertLessEqual(s.MIN_H, 60)
        self.assertFalse(s.grab().isNull())                                           # y se pinta recortada por arriba, sin fallar


if __name__ == "__main__":
    unittest.main()
