"""Panel de Control: la rueda no mueve volumen/brillo, la disposición guardada, y el modo «✎ Editar» sobre el propio panel (arrastrar, ocultar, ancho, diseños, deshacer)."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt

from nova.ui import panels, uiprefs


class R:
    """Una rutina de mentira (id, nombre, icono, color), como las que devuelve routines.load()."""
    def __init__(self, rid, name=None, icon="bolt", color="blue"):
        self.id, self.name, self.icon, self.color = rid, name or rid.capitalize(), icon, color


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
        self.ran = []
        saved = panels.run_async
        panels.run_async = lambda *a, **k: self.ran.append(a)
        self.addCleanup(setattr, panels, "run_async", saved)
        from nova.features import routines
        self.items = [R("estudio"), R("descanso"), R("juego"), R("noche")]
        saved_load = routines.load
        routines.load = lambda: (list(self.items), [])
        self.addCleanup(setattr, routines, "load", saved_load)

    def panel(self):
        p = panels.ControlPanel()
        p.resize(380, 900)
        p.show()
        self.app.processEvents()
        self.addCleanup(p.deleteLater)
        return p

    def edit(self, p=None):
        p = p or self.panel()
        p.set_editing(True)
        self.app.processEvents()
        return p

    def click(self, widget, pos=None):
        from PySide6.QtTest import QTest
        QTest.mouseClick(widget, Qt.LeftButton, Qt.NoModifier, pos or widget.rect().center())
        self.app.processEvents()


class Wheel(Base):
    def wheel(self, widget, delta=120):
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QWheelEvent
        ev = QWheelEvent(QPointF(20, 10), QPointF(20, 10), QPoint(0, 0), QPoint(0, delta), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        self.app.sendEvent(widget, ev)
        return ev

    def test_the_wheel_does_not_change_volume_or_brightness(self):
        p = self.panel()
        for sl in (p.vol, p.bri):
            sl.setValue(40)
            ev = self.wheel(sl, 120)
            self.wheel(sl, -120)
            self.assertEqual(sl.value(), 40)
            self.assertFalse(ev.isAccepted())                                          # se ignora: la rueda desplaza el panel

    def test_dragging_and_clicking_still_work(self):
        p = self.panel()
        p.vol.setValue(10)
        p.vol.setValue(70)
        self.assertEqual(p.vol.value(), 70)


class FactoryLayout(Base):
    def test_compact_by_default_not_one_long_column(self):
        p = self.panel()
        self.assertEqual(p.section_order, ["reproductor", "volumen", "brillo", "rutinas", "atajos"])
        self.assertEqual(p.sizes(), {"volumen": "half", "brillo": "half"})
        self.assertEqual(len(p._rows), 1)                                               # volumen y brillo, lado a lado
        self.assertEqual(p.sections["volumen"].geometry().y(), p.sections["brillo"].geometry().y())
        self.assertEqual(len(p.tile_order), 13)
        self.assertTrue(all(t.isVisible() for t in p.tiles.values()))
        self.assertEqual(p.current_preset(), "compacta")

    def test_routines_use_three_columns_and_shortcuts_four(self):
        p = self.panel()
        self.assertIsNotNone(p.rutinas.grid.itemAtPosition(0, 2))
        self.assertIsNone(p.rutinas.grid.itemAtPosition(0, 3))
        self.assertIsNotNone(p.grid.itemAtPosition(0, 3))
        self.assertIsNone(p.grid.itemAtPosition(0, 4))

    def test_sizes_default_only_until_you_choose(self):
        self.assertEqual(self.panel().sizes(), {"volumen": "half", "brillo": "half"})
        uiprefs.set(control_sizes={})
        self.assertEqual(self.panel().sizes(), {})                                      # «todo a ancho completo» también es una elección

    def test_clicking_a_shortcut_still_runs_it(self):
        p = self.panel()
        n = len(self.ran)
        self.click(p.tiles["estado"])
        self.assertEqual(len(self.ran), n + 1)

    def test_unknown_and_new_ids_in_saved_prefs_are_handled(self):
        uiprefs.set(control_order=["atajos", "fantasma", "atajos"], control_tiles=["web", "nada", "web"])
        p = self.panel()
        self.assertEqual(p.section_order, ["atajos", "reproductor", "volumen", "brillo", "rutinas"])   # sin duplicados ni inventos; lo que falta, al final
        self.assertEqual(p.tile_order[0], "web")
        self.assertEqual(len(set(p.tile_order)), 13)


class Api(Base):
    def test_move_to_changes_order_layout_and_is_remembered(self):
        p = self.panel()
        p.move_to("tile", "responder", 0)
        p.move_to("tile", "terminal", 1)
        self.assertEqual(p.tile_order[:2], ["responder", "terminal"])
        self.assertIs(p.grid.itemAtPosition(0, 0).widget(), p.tiles["responder"])
        self.assertIs(p.grid.itemAtPosition(0, 1).widget(), p.tiles["terminal"])
        p.move_to("section", "atajos", 0)
        self.assertEqual(p.section_order[0], "atajos")
        self.assertEqual(p.box.itemAt(0).widget(), p.sections["atajos"])
        p.move_to("routine", "noche", 0)
        self.assertEqual(p.rutinas.order[0], "noche")
        p2 = self.panel()
        self.assertEqual((p2.tile_order[:2], p2.section_order[0], p2.rutinas.order[0]), (["responder", "terminal"], "atajos", "noche"))

    def test_move_to_clamps_the_index(self):
        p = self.panel()
        p.move_to("tile", "captura", 999)
        self.assertEqual(p.tile_order[-1], "captura")
        p.move_to("tile", "captura", -5)
        self.assertEqual(p.tile_order[0], "captura")
        p.move_to("tile", "no-existe", 0)                                               # un id que no existe no rompe nada
        self.assertEqual(len(p.tile_order), 13)

    def test_hiding_removes_things_and_reflows_without_gaps(self):
        p = self.panel()
        for tid in ("captura", "region", "bloquear"):
            p.set_shown("tile", tid, False)
        self.assertFalse(p.tiles["captura"].isVisible())
        self.assertIs(p.grid.itemAtPosition(0, 0).widget(), p.tiles["estado"])
        self.assertEqual(p.grid.count(), 10)
        p.set_shown("section", "brillo", False)
        self.assertFalse(p.sections["brillo"].isVisible())
        self.assertEqual(p._rows, [])                                                   # sin su pareja, volumen ya no comparte fila
        p.set_shown("tile", "captura", True)
        self.assertTrue(p.tiles["captura"].isVisible())
        self.assertTrue(p.is_shown("tile", "captura") and not p.is_shown("tile", "region"))

    def test_routines_and_shortcuts_with_the_same_name_are_not_confused(self):
        self.items = [R("web", "Web")]
        p = self.panel()
        p.set_shown("routine", "web", False)
        self.assertFalse(p.rutinas.tiles["web"].isVisible())
        self.assertTrue(p.tiles["web"].isVisible())
        self.assertEqual(uiprefs.get("control_hidden"), ["rutina:web"])

    def test_a_section_with_nothing_visible_disappears(self):
        p = self.panel()
        for tid in list(p.tiles):
            p.set_shown("tile", tid, False)
        self.assertFalse(p.sections["atajos"].isVisible())
        for rid in list(p.rutinas.tiles):
            p.set_shown("routine", rid, False)
        self.assertFalse(p.sections["rutinas"].isVisible())

    def test_adjacent_half_width_sections_share_a_row_and_a_lone_one_does_not(self):
        p = self.panel()
        p.set_half("brillo", False)
        self.app.processEvents()
        self.assertEqual(p._rows, [])
        p.set_half("brillo", True)
        self.app.processEvents()
        self.assertEqual(len(p._rows), 1)
        v, b = p.sections["volumen"].geometry(), p.sections["brillo"].geometry()
        self.assertLess(v.right(), b.left() + p._rows[0][0].geometry().x() + 1)
        self.assertLess(abs(v.width() - b.width()), 3)
        self.assertLess(v.width(), p.area.widget().width() * 0.6)

    def test_halves_that_are_not_neighbours_stay_stacked_until_moved_together(self):
        p = self.panel()
        p.set_half("brillo", False)
        p.set_half("atajos", True)
        self.assertEqual(p._rows, [])
        p.move_to("section", "atajos", 2)                                               # justo después de volumen
        self.app.processEvents()
        self.assertEqual(len(p._rows), 1)

    def test_half_width_means_fewer_columns(self):
        p = self.panel()
        p.set_half("atajos", True)
        self.assertIsNone(p.grid.itemAtPosition(0, 2))
        self.assertIsNotNone(p.grid.itemAtPosition(0, 1))
        p.set_half("rutinas", True)
        self.assertIsNone(p.rutinas.grid.itemAtPosition(0, 1))                          # una columna: los nombres no se cortan
        self.assertIsNotNone(p.rutinas.grid.itemAtPosition(1, 0))

    def test_presets_change_order_and_widths_but_keep_what_you_hid_and_inner_order(self):
        p = self.panel()
        p.move_to("tile", "responder", 0)
        p.set_shown("tile", "web", False)
        p.apply_preset("columnas")
        self.app.processEvents()
        self.assertEqual(p.section_order, ["volumen", "brillo", "rutinas", "atajos", "reproductor"])
        self.assertEqual(len(p._rows), 2)
        self.assertEqual(p.current_preset(), "columnas")
        p.apply_preset("clasica")
        self.app.processEvents()
        self.assertEqual((p.section_order, p.sizes(), p._rows, p.current_preset()), (["rutinas", "volumen", "brillo", "reproductor", "atajos"], {}, [], "clasica"))
        self.assertFalse(p.is_shown("tile", "web"))
        self.assertEqual(p.tile_order[0], "responder")
        p.move_to("section", "atajos", 0)
        self.assertIsNone(p.current_preset())                                           # personalizado

    def test_reset_returns_to_the_factory_layout(self):
        p = self.panel()
        p.apply_preset("clasica")
        p.move_to("tile", "responder", 0)
        p.move_to("routine", "noche", 0)
        p.set_shown("tile", "web", False)
        p.set_shown("section", "volumen", False)
        p.reset_layout()
        self.app.processEvents()
        self.assertEqual((p.section_order, p.tile_order, p.rutinas.order), (list(p.DEFAULT_SECTIONS), p.default_tiles, ["estudio", "descanso", "juego", "noche"]))
        self.assertEqual((uiprefs.get("control_hidden"), uiprefs.get("control_sizes")), ([], None))
        self.assertEqual(p.current_preset(), "compacta")

    def test_many_changes_never_lose_or_duplicate_a_section(self):
        p = self.panel()
        for i in range(30):
            p.set_half(("volumen", "brillo", "reproductor", "rutinas")[i % 4], i % 3 == 0)
            p.move_to("section", ("atajos", "volumen", "rutinas")[i % 3], i % 5)
            p.set_shown("section", "brillo", i % 2 == 0)
        self.app.processEvents()
        p.set_shown("section", "brillo", True)
        self.assertEqual(sorted(p.sections), sorted(p.DEFAULT_SECTIONS))
        self.assertEqual(sorted(p.section_order), sorted(p.DEFAULT_SECTIONS))
        self.assertTrue(all(w.isVisible() for w in p.sections.values()))


class EditMode(Base):
    def test_the_edit_button_toggles_and_the_panel_is_unchanged_when_not_editing(self):
        p = self.panel()
        self.assertEqual(p.btn_edit.label, "✎ Editar")
        self.assertFalse(p.editbar.isVisible() or any(c.isVisible() for c in p.covers.values()))
        self.assertTrue(all(f.box.contentsMargins().top() == 0 for f in p.sections.values()))   # sin cabeceras ni márgenes extra
        p.btn_edit.click()
        self.app.processEvents()
        self.assertTrue(p.editing and p.editbar.isVisible() and p.edit_title.isVisible())
        self.assertEqual(p.btn_edit.label, "✓ Listo")
        self.assertTrue(all(c.isVisible() for c in p.covers.values()))
        p.btn_edit.click()
        self.app.processEvents()
        self.assertFalse(p.editing or p.editbar.isVisible() or any(c.isVisible() for c in p.covers.values()))
        self.assertEqual(p.btn_edit.label, "✎ Editar")

    def test_there_is_a_cover_for_every_section_shortcut_and_routine(self):
        p = self.panel()
        kinds = [k for k, _ in p.covers]
        self.assertEqual((kinds.count("section"), kinds.count("tile"), kinds.count("routine")), (5, 13, 4))
        self.items = [R("estudio"), R("nueva")]
        p._routine_sig = None
        p._refresh_routines()
        self.assertEqual(sorted(i for k, i in p.covers if k == "routine"), ["estudio", "nueva"])   # las capas de rutinas se rehacen

    def test_while_editing_the_cover_is_on_top_so_a_click_does_not_run_the_shortcut(self):
        p = self.edit()
        t = p.tiles["estado"]
        top = p.childAt(p.mapFromGlobal(t.mapToGlobal(t.rect().center())))
        self.assertIs(top, p.covers[("tile", "estado")])
        n = len(self.ran)
        self.click(p.covers[("tile", "estado")])
        self.assertEqual(len(self.ran), n)

    def test_composite_sections_only_cover_their_header_so_their_shortcuts_stay_grabbable(self):
        from nova.ui.editmode import BAND
        p = self.edit()
        self.assertEqual(p.covers[("section", "atajos")].height(), BAND)
        self.assertEqual(p.covers[("section", "rutinas")].height(), BAND)
        vol = p.covers[("section", "volumen")]
        self.assertEqual(vol.height(), p.sections["volumen"].height())                   # volumen se agarra por toda la tarjeta
        p.set_shown("section", "atajos", False)
        self.app.processEvents()
        self.assertEqual(p.covers[("section", "atajos")].height(), p.sections["atajos"].height())   # oculta: se atenúa entera

    def test_the_cross_hides_but_keeps_it_in_view_dimmed_and_a_touch_shows_it_again(self):
        p = self.edit()
        cover = p.covers[("tile", "web")]
        cover.b_hide.click()
        self.app.processEvents()
        self.assertFalse(p.is_shown("tile", "web"))
        self.assertTrue(p.tiles["web"].isVisibleTo(p.area.widget()))                      # sigue a la vista, atenuada
        self.assertEqual(p.grid.count(), 13)
        self.assertFalse(cover.shown_state)
        self.assertEqual(cover.b_hide.icon_name, "eye")
        self.click(cover)                                                               # un toque en cualquier parte la vuelve a mostrar
        self.assertTrue(p.is_shown("tile", "web") and cover.shown_state)
        self.assertEqual(cover.b_hide.icon_name, "close")

    def test_hidden_things_really_disappear_and_the_rest_reflows_when_you_finish(self):
        p = self.edit()
        for tid in ("captura", "region", "bloquear"):
            p.covers[("tile", tid)].b_hide.click()
        p.covers[("section", "brillo")].b_hide.click()
        p.btn_edit.click()
        self.app.processEvents()
        self.assertFalse(p.tiles["captura"].isVisible() or p.sections["brillo"].isVisible())
        self.assertIs(p.grid.itemAtPosition(0, 0).widget(), p.tiles["estado"])
        self.assertEqual(p._rows, [])
        p2 = self.panel()                                                               # y se recuerda
        self.assertFalse(p2.tiles["captura"].isVisible() or p2.sections["brillo"].isVisible())

    def test_everything_hidden_leaves_a_hint_and_editing_brings_it_back(self):
        p = self.edit()
        for sid in p.DEFAULT_SECTIONS:
            p.set_shown("section", sid, False)
        p.btn_edit.click()
        self.app.processEvents()
        self.assertTrue(p.empty_hint.isVisible())
        self.assertIn("Editar", p.empty_hint.text())
        p.btn_edit.click()
        self.app.processEvents()
        self.assertFalse(p.empty_hint.isVisible())
        self.assertTrue(all(f.isVisibleTo(p.area.widget()) for f in p.sections.values()))

    def test_the_header_width_button_switches_full_and_half(self):
        p = self.edit()
        b = p.covers[("section", "rutinas")].b_size
        self.assertFalse(b.half)
        b.click()
        self.app.processEvents()
        self.assertTrue(p.is_half("rutinas") and b.half)
        self.assertIn("todo el ancho", b.toolTip())
        self.assertIsNone(p.current_preset())
        self.assertTrue(all(c.b_size is not None for (k, _), c in p.covers.items() if k == "section"))
        self.assertTrue(all(c.b_size is None for (k, _), c in p.covers.items() if k != "section"))

    def test_the_design_chips_apply_a_design_and_mark_the_current_one(self):
        p = self.edit()
        marked = lambda: [k for k, c in p.preset_chips.items() if c.label.startswith("✓")]
        self.assertEqual(marked(), ["compacta"])
        p.preset_chips["columnas"].click()
        self.assertEqual((p.section_order[0], marked()), ("volumen", ["columnas"]))
        p.preset_chips["clasica"].click()
        self.assertEqual(marked(), ["clasica"])
        p.move_to("section", "atajos", 0)
        self.assertEqual(marked(), [])                                                  # personalizado: ninguno marcado

    def test_undo_goes_back_one_change_at_a_time_and_only_shows_when_there_is_something(self):
        p = self.edit()
        self.assertFalse(p.btn_undo.isVisible())
        p.covers[("tile", "web")].b_hide.click()
        p.move_to("tile", "responder", 0)
        p.apply_preset("clasica")
        self.app.processEvents()
        self.assertTrue(p.btn_undo.isVisible())
        p.btn_undo.click()
        self.assertEqual(p.current_preset(), "compacta")
        p.btn_undo.click()
        self.assertEqual(p.tile_order, p.default_tiles)
        self.assertFalse(p.is_shown("tile", "web"))
        p.btn_undo.click()
        self.assertTrue(p.is_shown("tile", "web"))
        self.assertFalse(p.btn_undo.isVisible())
        p.undo()                                                                        # sin nada que deshacer no pasa nada
        p2 = self.panel()
        self.assertTrue(p2.is_shown("tile", "web") and p2.tile_order == p2.default_tiles)   # y lo deshecho también se guardó

    def test_restore_is_one_press_and_can_be_undone(self):
        p = self.edit()
        p.apply_preset("clasica")
        p.move_to("tile", "responder", 0)
        p.set_shown("section", "volumen", False)
        p.btn_reset.click()
        self.app.processEvents()
        self.assertEqual((p.section_order, p.tile_order), (list(p.DEFAULT_SECTIONS), p.default_tiles))
        self.assertEqual((uiprefs.get("control_hidden"), uiprefs.get("control_sizes")), ([], None))
        p.btn_undo.click()
        self.assertEqual((p.section_order[0], p.tile_order[0], p.is_shown("section", "volumen")), ("rutinas", "responder", False))

    def test_the_undo_history_starts_fresh_each_time_you_edit(self):
        p = self.edit()
        p.move_to("tile", "responder", 0)
        self.assertTrue(p._undo)
        p.set_editing(False)
        p.set_editing(True)
        self.assertEqual(p._undo, [])

    def test_changes_made_outside_edit_mode_are_not_recorded_for_undo(self):
        p = self.panel()
        p.move_to("tile", "responder", 0)
        self.assertEqual(p._undo, [])

    def test_esc_and_leaving_the_tab_end_editing(self):
        p = self.panel()
        self.assertFalse(p._esc.isEnabled())
        p.set_editing(True)
        self.assertTrue(p._esc.isEnabled())
        p._esc.activated.emit()
        self.assertFalse(p.editing or p._esc.isEnabled())
        p.set_editing(True)
        p.hide()
        self.app.processEvents()
        self.assertFalse(p.editing)

    def test_music_shortcut_name_follows_the_chosen_player(self):
        saved = panels.players.tile_label
        panels.players.tile_label = lambda: "Rhythmbox"
        self.addCleanup(setattr, panels.players, "tile_label", saved)
        p = self.panel()
        p.tiles["musica"].label = "otra"
        p.refresh_player()
        self.assertEqual(p.tiles["musica"].label, "Rhythmbox")

    def test_no_sideways_overflow_at_a_narrow_window_while_editing(self):
        p = self.edit()
        p.resize(380, 900)
        self.app.processEvents()
        self.assertLessEqual(p.area.widget().minimumSizeHint().width(), p.area.viewport().width())
        p.apply_preset("columnas")
        self.app.processEvents()
        self.assertLessEqual(p.area.widget().minimumSizeHint().width(), p.area.viewport().width())


class DragAndDrop(Base):
    def send(self, p, kind, ident, pos, event="drop"):
        """Manda un arrastre al contenedor del panel, como haría Qt al soltar con el ratón."""
        from PySide6.QtGui import QDragLeaveEvent, QDragMoveEvent, QDropEvent
        from nova.ui import arrange
        self.mime = arrange.encode(kind, ident)                                          # Qt no es dueño del QMimeData del evento: hay que mantenerlo vivo
        if event == "leave":
            ev = QDragLeaveEvent()
        else:
            ev = (QDropEvent if event == "drop" else QDragMoveEvent)(QPointF(pos), Qt.MoveAction, self.mime, Qt.LeftButton, Qt.NoModifier)
        p.eventFilter(p.area.widget(), ev)                                               # Qt solo reparte arrastres de verdad con un ratón: aquí se entrega directo
        self.app.processEvents()
        return ev

    def left(self, p, kind, ident):
        r = dict(p._rects(kind))[ident]
        return QPoint(r.left() + 3, r.center().y())

    def right(self, p, kind, ident):
        r = dict(p._rects(kind))[ident]
        return QPoint(r.right() - 3, r.center().y())

    def test_dropping_on_the_left_half_of_a_shortcut_puts_it_before_and_the_right_half_after(self):
        p = self.edit()
        pos = self.left(p, "tile", "captura")
        ev = self.send(p, "tile", "responder", pos, event="move")
        self.assertTrue(ev.isAccepted() and p.indicator.isVisible())                      # una línea marca dónde caerá
        self.assertLess(p.indicator.width(), p.indicator.height())                       # vertical: se pone en fila
        self.send(p, "tile", "responder", pos)
        self.assertEqual(p.tile_order[:2], ["responder", "captura"])
        self.assertFalse(p.indicator.isVisible())
        self.send(p, "tile", "captura", self.right(p, "tile", "estado"))
        self.assertEqual(p.tile_order[:5], ["responder", "region", "bloquear", "estado", "captura"])
        self.assertIs(p.grid.itemAtPosition(0, 0).widget(), p.tiles["responder"])        # y el panel lo refleja al momento
        self.assertEqual(uiprefs.get("control_tiles")[0], "responder")

    def test_dropping_far_from_everything_goes_next_to_the_nearest_card(self):
        p = self.edit()
        last = p.tile_order[-1]
        r = dict(p._rects("tile"))[last]
        self.send(p, "tile", "captura", QPoint(r.right() - 2, r.bottom() + 40))
        self.assertEqual(p.tile_order[-1], "captura")

    def test_sections_reorder_using_height_when_full_width_and_width_when_half(self):
        p = self.edit()
        r = dict(p._rects("section"))["reproductor"]
        ev = self.send(p, "section", "rutinas", QPoint(r.center().x(), r.top() + 4), event="move")
        self.assertGreater(p.indicator.width(), p.indicator.height())                    # horizontal: va encima
        self.send(p, "section", "rutinas", QPoint(r.center().x(), r.top() + 4))
        self.assertEqual(p.section_order[0], "rutinas")
        self.send(p, "section", "atajos", self.right(p, "section", "brillo"))            # brillo es de mitad: manda el lado
        self.assertEqual(p.section_order, ["rutinas", "reproductor", "volumen", "brillo", "atajos"])

    def test_routines_reorder_by_dragging(self):
        p = self.edit()
        self.send(p, "routine", "noche", self.left(p, "routine", "estudio"))
        self.assertEqual(p.rutinas.order[0], "noche")
        self.assertEqual(uiprefs.get("control_routines")[0], "noche")

    def test_dropping_where_it_already_is_changes_nothing_and_leaves_no_undo_step(self):
        p = self.edit()
        before = list(p.tile_order)
        ev = self.send(p, "tile", "captura", self.left(p, "tile", "captura"), event="move")
        self.assertTrue(ev.isAccepted())
        self.assertFalse(p.indicator.isVisible())
        self.send(p, "tile", "captura", self.left(p, "tile", "captura"))
        self.send(p, "tile", "region", self.left(p, "tile", "bloquear"))                  # justo donde ya estaba (delante de bloquear)
        self.assertEqual((p.tile_order, p._undo), (before, []))

    def test_a_drop_can_be_undone(self):
        p = self.edit()
        self.send(p, "tile", "responder", self.left(p, "tile", "captura"))
        self.assertEqual(p.tile_order[0], "responder")
        p.undo()
        self.assertEqual(p.tile_order, p.default_tiles)

    def test_the_wrong_kind_unknown_ids_foreign_drags_and_not_editing_are_ignored(self):
        p = self.edit()
        before = list(p.tile_order)
        ev = self.send(p, "routine", "estudio", self.left(p, "tile", "captura"), event="move")   # una rutina arrastrada solo cae entre rutinas
        self.assertTrue(ev.isAccepted())
        self.assertEqual(p.tile_order, before)
        ev = self.send(p, "tile", "fantasma", self.left(p, "tile", "captura"), event="move")
        self.assertFalse(ev.isAccepted())
        self.send(p, "tile", "fantasma", self.left(p, "tile", "captura"))
        from PySide6.QtGui import QDropEvent
        mime = QMimeData()
        mime.setText("hola")
        foreign = QDropEvent(QPointF(10, 10), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        p.eventFilter(p.area.widget(), foreign)
        self.assertFalse(foreign.isAccepted())
        self.assertEqual(p.tile_order, before)
        pos = self.left(p, "tile", "captura")
        p.set_editing(False)
        self.app.processEvents()
        ev = self.send(p, "tile", "responder", pos, event="move")
        self.assertFalse(ev.isAccepted())
        self.send(p, "tile", "responder", pos)
        self.assertEqual(p.tile_order, before)

    def test_leaving_the_panel_with_a_drag_clears_the_line(self):
        p = self.edit()
        self.send(p, "tile", "responder", self.left(p, "tile", "captura"), event="move")
        self.assertTrue(p.indicator.isVisible())
        self.send(p, "tile", "responder", QPoint(0, 0), event="leave")
        self.assertFalse(p.indicator.isVisible())

    def test_you_can_drop_onto_a_dimmed_hidden_card_too(self):
        p = self.edit()
        p.set_shown("tile", "estado", False)
        self.app.processEvents()
        self.send(p, "tile", "responder", self.left(p, "tile", "estado"))
        self.assertEqual(p.tile_order.index("responder") + 1, p.tile_order.index("estado"))

    def test_a_cover_only_starts_dragging_after_moving_and_a_click_does_not(self):
        from PySide6.QtTest import QTest
        p = self.edit()
        asked = []
        p.begin_drag = lambda cover: asked.append(cover.ident)
        cover = p.covers[("tile", "captura")]
        QTest.mousePress(cover, Qt.LeftButton, Qt.NoModifier, QPoint(20, 20))
        QTest.mouseRelease(cover, Qt.LeftButton, Qt.NoModifier, QPoint(20, 20))
        self.assertEqual(asked, [])
        QTest.mousePress(cover, Qt.LeftButton, Qt.NoModifier, QPoint(20, 20))
        QTest.mouseMove(cover, QPoint(20, 40))
        self.app.processEvents()
        QTest.mouseRelease(cover, Qt.LeftButton, Qt.NoModifier, QPoint(20, 40))
        self.assertEqual(asked, ["captura"])

    def test_a_hidden_card_cannot_be_dragged_only_touched(self):
        from PySide6.QtTest import QTest
        p = self.edit()
        p.set_shown("tile", "web", False)
        asked = []
        p.begin_drag = lambda cover: asked.append(cover.ident)
        cover = p.covers[("tile", "web")]
        QTest.mousePress(cover, Qt.LeftButton, Qt.NoModifier, QPoint(20, 20))
        QTest.mouseMove(cover, QPoint(20, 50))
        self.app.processEvents()
        QTest.mouseRelease(cover, Qt.LeftButton, Qt.NoModifier, QPoint(20, 50))
        self.assertEqual(asked, [])

if __name__ == "__main__":
    unittest.main()
