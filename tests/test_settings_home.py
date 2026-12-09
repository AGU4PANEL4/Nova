"""Ajustes en dos niveles: inicio con tarjetas por tema (y buscador) + una página por tema."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.core import config
from nova.ui import settings_ui as su
from nova.ui import uiprefs


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old = uiprefs.PATH
        uiprefs.PATH = Path(self.tmp.name) / "ui.json"
        self.addCleanup(setattr, uiprefs, "PATH", self.old)
        self.saved = {k: getattr(config, k) for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "CITY", "ICS_URL", "AUDIO_INPUT_DEVICE")}
        self.addCleanup(lambda: [setattr(config, k, v) for k, v in self.saved.items()])
        self.page_ = None

    def page(self):
        p = su.SettingsPage()
        p.resize(400, 700)
        p.show()
        self.app.processEvents()
        self.addCleanup(p.deleteLater)
        return p

    def titles(self, p):
        return [c.title for c in p._visible_cats]


class Structure(Base):
    def test_home_has_a_card_per_topic_in_two_columns(self):
        p = self.page()
        self.assertEqual(self.titles(p), ["Claves y modelos", "Voz y audio", "Ciudad y agenda", "Música", "Automatización", "Avisos al celular",
                                           "Actualizaciones", "Ventana y opciones"])
        self.assertEqual(p.grid.count(), 8)
        self.assertIsNotNone(p.grid.itemAtPosition(0, 1))
        self.assertIsNone(p.grid.itemAtPosition(0, 2))                                   # dos columnas, no una lista larga
        self.assertEqual(p.stack.currentWidget(), p.home_area)
        self.assertFalse(p.back.isVisible())
        self.assertEqual(p.title_lbl.text(), "Ajustes")

    def test_every_section_lives_on_exactly_one_page(self):
        p = self.page()
        placed = [sec for c in p.cats for sec in c.sections]
        self.assertEqual(sorted(map(id, placed)), sorted(map(id, p.sections)))            # ninguna se pierde ni se repite
        for c in p.cats:
            for sec in c.sections:
                self.assertTrue(p.pages[c.key].isAncestorOf(sec), (c.key, type(sec).__name__))

    def test_the_section_order_other_code_relies_on_is_unchanged(self):
        p = self.page()
        self.assertIsInstance(p.sections[0], su.KeySection)
        self.assertIs(p.sections[-1], p.options)
        self.assertIs(p.updates, p.sections[-2])

    def test_opening_a_topic_shows_its_page_and_a_way_back(self):
        p = self.page()
        p.cards["voz"].click()
        self.app.processEvents()
        self.assertIs(p.stack.currentWidget(), p.pages["voz"])
        self.assertTrue(p.back.isVisible())
        self.assertEqual(p.title_lbl.text(), "Voz y audio")
        self.assertEqual(p.current_category(), "voz")
        self.assertTrue(all(isinstance(s, (su.MicSection, su.WakeSection, su.VoiceSection)) for s in p.cats[1].sections))
        p.back.click()
        self.assertIs(p.stack.currentWidget(), p.home_area)
        self.assertFalse(p.back.isVisible())
        self.assertIsNone(p.current_category())

    def test_area_is_the_scroll_area_of_the_visible_page(self):
        p = self.page()
        self.assertIs(p.area, p.home_area)
        p.open_category("musica")
        self.assertIs(p.area, p.pages["musica"])

    def test_the_restart_banner_and_save_bar_are_visible_from_any_page(self):
        p = self.page()
        p.open_category("claves")
        p.banner.show()
        self.assertTrue(p.banner.isVisible() and p.leave_bar.parent() is p)
        p.go_home()
        self.assertTrue(p.banner.isVisible())


class Search(Base):
    def test_search_filters_cards_ignoring_accents_and_case(self):
        p = self.page()
        p.search.setText("MÚSICA")
        self.assertEqual(self.titles(p), ["Música"])
        self.assertEqual(p.grid.count(), 1)
        p.search.setText("microfono")
        self.assertEqual(self.titles(p), ["Voz y audio"])
        p.search.setText("celular")
        self.assertEqual(self.titles(p), ["Avisos al celular"])

    def test_every_word_must_match_and_nothing_found_says_so(self):
        p = self.page()
        p.search.setText("voz microfono")
        self.assertEqual(self.titles(p), ["Voz y audio"])
        p.search.setText("voz spotify")
        self.assertEqual(self.titles(p), [])
        self.assertTrue(p.nomatch.isVisible())
        p.search.setText("")
        self.assertEqual(len(self.titles(p)), 8)
        self.assertFalse(p.nomatch.isVisible())

    def test_search_finds_things_by_what_they_do_not_only_by_title(self):
        p = self.page()
        for text, expect in (("groq", "Claves y modelos"), ("calendario", "Ciudad y agenda"), ("wifi", "Automatización"), ("github", "Actualizaciones"),
                             ("icono", "Ventana y opciones"), ("clima", "Ciudad y agenda"), ("ntfy", "Avisos al celular")):
            p.search.setText(text)
            self.assertIn(expect, self.titles(p), text)

    def test_enter_opens_the_first_match(self):
        p = self.page()
        p.search.setText("musica")
        p.search.returnPressed.emit()
        self.assertEqual(p.current_category(), "musica")

    def test_visible_cards_are_packed_without_gaps(self):
        p = self.page()
        p.search.setText("a")                                                            # casi todas
        n = p.grid.count()
        self.assertEqual(n, len(p._visible_cats))
        for i in range(n):
            self.assertIsNotNone(p.grid.itemAtPosition(i // 2, i % 2))


class Status(Base):
    def status(self, p, key):
        c = p.cards[key]
        return c.text, c.kind

    def test_keys_card_says_what_is_missing(self):
        config.GROQ_API_KEY = config.GEMINI_API_KEY = ""
        p = self.page()
        self.assertEqual(self.status(p, "claves"), ("Falta tu clave gratuita", "warn"))
        config.GROQ_API_KEY = "gsk_x"
        p.refresh_cards()
        self.assertEqual(self.status(p, "claves"), ("Groq ✔ · Gemini —", "ok"))
        config.GEMINI_API_KEY = "AIza_x"
        p.refresh_cards()
        self.assertEqual(self.status(p, "claves")[0], "Groq ✔ · Gemini ✔")

    def test_place_card_and_voice_card(self):
        config.CITY, config.ICS_URL, config.AUDIO_INPUT_DEVICE = "", "", ""
        p = self.page()
        self.assertEqual(self.status(p, "lugar"), ("Sin ciudad · sin calendario", "warn"))
        config.CITY, config.ICS_URL, config.AUDIO_INPUT_DEVICE = "Medellín", "https://x/y.ics", "USB Mic"
        p.refresh_cards()
        self.assertEqual(self.status(p, "lugar"), ("Medellín · calendario conectado", "ok"))
        self.assertIn("USB Mic", self.status(p, "voz")[0])
        self.assertLessEqual(len(self.status(p, "voz")[0]), 30)                         # cabe en la tarjeta sin cortarse
        self.assertIn(config.WAKE_WORDS[0], self.status(p, "voz")[0])

    def test_music_phone_and_update_cards(self):
        from nova.notify import phone
        from nova.system import players
        saved = (phone.configured, players.tile_label)
        self.addCleanup(lambda: (setattr(phone, "configured", saved[0]), setattr(players, "tile_label", saved[1])))
        players.tile_label = lambda: "Spotify"
        phone.configured = lambda: False
        p = self.page()
        self.assertEqual(self.status(p, "musica"), ("Automático (Spotify)", "dim"))
        players.set_chosen({"label": "Rhythmbox", "cmd": "rhythmbox", "mpris": "rhythmbox"})
        phone.configured = lambda: True
        p.refresh_cards()
        self.assertEqual(self.status(p, "musica"), ("Rhythmbox", "ok"))
        self.assertEqual(self.status(p, "celular"), ("Conectado", "ok"))
        from nova.core import updater
        p.updates.info = updater.Info(updater.AVAILABLE)
        p.refresh_cards()
        self.assertEqual(self.status(p, "update"), ("⬆ Hay una versión nueva", "warn"))

    def test_a_status_function_that_fails_never_breaks_the_page(self):
        p = self.page()
        p.cats[3].status = lambda: 1 / 0
        p.refresh_cards()
        self.assertEqual(p.cards["musica"].text, "")


class Unsaved(Base):
    def test_a_pending_change_marks_its_card_and_shows_save_everywhere(self):
        config.CITY = "Cali"
        p = self.page()
        self.assertFalse(any(c.unsaved for c in p.cards.values()))
        city = next(s for s in p.sections if isinstance(s, su.CitySection))
        city.input.setText("Bogotá")
        city.changed.emit()
        self.assertTrue(p.cards["lugar"].unsaved)
        self.assertFalse(p.cards["voz"].unsaved)
        self.assertTrue(p.save_btn.isVisible())
        p.open_category("musica")
        self.assertTrue(p.save_btn.isVisible())                                          # Guardar sigue ahí aunque estés en otra página
        p.go_home()
        self.assertTrue(p.cards["lugar"].unsaved)

    def test_leaving_with_changes_asks_from_any_page_and_scrolls_to_the_question(self):
        config.CITY = "Cali"
        p = self.page()
        city = next(s for s in p.sections if isinstance(s, su.CitySection))
        orig = city.input.text()
        city.input.setText("Bogotá")
        city.changed.emit()
        p.open_category("lugar")
        went = []
        p.request_leave(lambda: went.append(1))
        self.assertTrue(p.leave_bar.isVisible())
        self.assertEqual(went, [])
        self.assertEqual(p.area.verticalScrollBar().value(), 0)
        p._leave_discard()
        self.assertEqual(went, [1])
        self.assertEqual(city.input.text(), orig)                                        # descartar devuelve lo que había
        self.assertFalse(any(c.unsaved for c in p.cards.values()))

    def test_leaving_without_changes_goes_straight_out(self):
        p = self.page()
        went = []
        p.request_leave(lambda: went.append(1))
        self.assertEqual(went, [1])


class NoSidewaysOverflow(Base):
    def test_no_topic_page_is_wider_than_the_window(self):
        """Antes, un selector con una opción muy larga ensanchaba la página y el contenido se cortaba por la derecha (sin barra para verlo)."""
        p = self.page()
        p.resize(400, 700)
        self.app.processEvents()
        for c in p.cats:
            p.open_category(c.key)
            self.app.processEvents()
            area = p.pages[c.key]
            self.assertLessEqual(area.widget().minimumSizeHint().width(), area.viewport().width(), c.key)

    def test_a_long_combo_option_does_not_widen_its_box(self):
        from PySide6.QtWidgets import QApplication
        box = su.QComboBox()
        box.addItem("x" * 200)
        self.assertLess(box.minimumSizeHint().width(), 300)


class Navigation(Base):
    """Volver tiene que ser obvio: botón grande arriba, salida abajo, saltar entre temas, Esc y el botón «atrás» del ratón."""

    def test_home_shows_done_and_no_back_controls(self):
        p = self.page()
        self.assertTrue(p.done.isVisible())
        self.assertFalse(p.back.isVisible() or p.footer.isVisible() or p.switcher.isVisible())

    def test_inside_a_topic_you_see_two_clear_ways_back_and_the_topic_icons(self):
        p = self.page()
        p.open_category("voz")
        self.app.processEvents()
        self.assertEqual(p.back.label, "← Volver")
        self.assertTrue(p.back.isVisible() and p.back_bottom.isVisible() and p.switcher.isVisible())
        self.assertFalse(p.done.isVisible())                                             # «Listo» no se confunde con volver
        self.assertEqual(p.back_bottom.label, "← Volver a Ajustes")
        self.assertEqual(len(p.tabs), 8)
        self.assertEqual([k for k, t in p.tabs.items() if t.current], ["voz"])           # el tema actual va resaltado
        self.assertEqual(p.tabs["voz"].toolTip(), "Voz y audio")

    def test_both_back_buttons_return_to_the_home_screen(self):
        p = self.page()
        for btn in ("back", "back_bottom"):
            p.open_category("musica")
            getattr(p, btn).click()
            self.assertIs(p.stack.currentWidget(), p.home_area, btn)
            self.assertTrue(p.done.isVisible() and not p.footer.isVisible(), btn)

    def test_jump_between_topics_without_going_home(self):
        p = self.page()
        p.open_category("voz")
        p.tabs["celular"].click()
        self.assertEqual((p.current_category(), p.title_lbl.text()), ("celular", "Avisos al celular"))
        self.assertEqual([k for k, t in p.tabs.items() if t.current], ["celular"])
        self.assertTrue(p.back.isVisible())

    def test_escape_goes_back_and_on_home_clears_the_search(self):
        p = self.page()
        p.open_category("claves")
        p._escape()
        self.assertIsNone(p.current_category())
        p.search.setText("voz")
        p._escape()
        self.assertEqual(p.search.text(), "")
        p._escape()                                                                      # no hace nada más, ni cierra Ajustes
        self.assertIsNone(p.current_category())

    def test_the_mouse_back_button_goes_back(self):
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        p = self.page()
        p.open_category("lugar")
        ev = QMouseEvent(QMouseEvent.MouseButtonPress, QPointF(5, 5), QPointF(5, 5), Qt.BackButton, Qt.BackButton, Qt.NoModifier)
        p.mousePressEvent(ev)
        self.assertIsNone(p.current_category())

    def test_save_and_go_back_appears_only_with_pending_changes_and_does_both(self):
        config.CITY = "Cali"
        p = self.page()
        p.open_category("lugar")
        self.assertFalse(p.save_back.isVisible())
        city = next(s for s in p.sections if isinstance(s, su.CitySection))
        city.input.setText("Bogotá")
        city.changed.emit()
        self.app.processEvents()
        self.assertTrue(p.save_back.isVisible())
        saved = []
        city.apply = lambda cb: (saved.append(1), cb(True))
        p.save_back.click()
        self.assertEqual(saved, [1])
        self.assertIsNone(p.current_category())                                          # guardó y volvió

    def test_failed_save_keeps_you_on_the_page_to_see_the_error(self):
        config.CITY = "Cali"
        p = self.page()
        p.open_category("lugar")
        city = next(s for s in p.sections if isinstance(s, su.CitySection))
        city.input.setText("Bogotá")
        city.changed.emit()
        city.apply = lambda cb: cb(False)
        p.save_back.click()
        self.assertEqual(p.current_category(), "lugar")

    def test_going_back_with_pending_changes_keeps_them_marked_on_the_card(self):
        config.CITY = "Cali"
        p = self.page()
        p.open_category("lugar")
        city = next(s for s in p.sections if isinstance(s, su.CitySection))
        city.input.setText("Bogotá")
        city.changed.emit()
        p.back.click()
        self.assertTrue(p.cards["lugar"].unsaved)                                        # no se pierde nada ni se pregunta por volver
        self.assertTrue(p.save_btn.isVisible())


if __name__ == "__main__":
    unittest.main()
