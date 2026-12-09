#!/usr/bin/env python3
"""Pruebas del control de ventanas por voz (winctl.py + frases en intents.py), con un hyprctl falso:  python -m tests.test_winctl"""
import json
import re
import time
import unittest

from nova.system import hyprwin
from nova.ai import intents
from nova.system import winctl


class Base(unittest.TestCase):
    def setUp(self):
        self.calls, self.version, self.replies = [], "Hyprland 0.57.2 built from branch v0.57.2", {}
        self.win = {"address": "0xabc", "floating": False, "fullscreen": 0, "monitor": 0, "size": [900, 700], "at": [10, 20]}
        self.monitors = [{"id": 0, "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.0, "reserved": [0, 40, 0, 0], "focused": True}]
        self._old = (hyprwin._run, hyprwin.available, hyprwin._mode.copy(), time.sleep)
        hyprwin._mode["lua"] = None
        hyprwin._run = self.fake
        hyprwin.available = lambda: True
        winctl.time.sleep = lambda s: None

    def tearDown(self):
        hyprwin._run, hyprwin.available, mode, winctl.time.sleep = self._old
        hyprwin._mode.update(mode)

    def fake(self, cmd, timeout=3):
        self.calls.append(cmd[1:])
        if cmd[1] == "version":
            return self.version
        if cmd[1:3] == ["activewindow", "-j"]:
            return json.dumps(self.win if self.win else {})
        if cmd[1:3] == ["monitors", "-j"]:
            return json.dumps(self.monitors)
        if cmd[1] == "dispatch":
            lua_hyprland = int(re.search(r"(\d+)\.(\d+)", self.version).group(2)) >= 55
            if len(cmd) == 3:                                             # Lua
                if not lua_hyprland:
                    return "Invalid dispatcher"
                expr = cmd[2]
                for key, fn in (("window.float", self._float), ("window.resize", self._resize), ("window.move({ x", self._move),
                                ("window.fullscreen_state", self._fs)):
                    if key in expr:
                        fn(expr)
                for name, reply in self.replies.items():
                    if name in expr:
                        return reply
                return "ok"
            if lua_hyprland:
                raise RuntimeError(f"error: 3 [string \"return hl.dispatch({cmd[2]} {cmd[3]})\"]:1: ')' expected near 'address'")
            return self.replies.get(cmd[2], "ok")
        return ""

    def _float(self, e):
        self.win["floating"] = 'action = "set"' in e

    def _resize(self, e):
        self.win["size"] = [int(v) for v in re.findall(r"[xy] = (-?\d+)", e)]

    def _move(self, e):
        self.win["at"] = [int(v) for v in re.findall(r"[xy] = (-?\d+)", e)]

    def _fs(self, e):
        self.win["fullscreen"] = 0

    def lua(self):
        return [c[1] for c in self.calls if c[0] == "dispatch" and len(c) == 2]


class Geometry(unittest.TestCase):
    def test_halves_corners_and_center_fit_inside_the_usable_area(self):
        usable = (0, 40, 1920, 1040)                                      # una barra de 40 px arriba
        for pos in ("left", "right", "top", "bottom", "top_left", "top_right", "bottom_left", "bottom_right", "center"):
            x, y, w, h = winctl.geometry(pos, usable)
            self.assertTrue(x >= 0 and y >= 40 and x + w <= 1920 and y + h <= 1080, (pos, x, y, w, h))
        l, r = winctl.geometry("left", usable), winctl.geometry("right", usable)
        self.assertEqual((l[2], r[2]), (l[2], l[2]))                      # mismo ancho
        self.assertLessEqual(l[0] + l[2], r[0])                           # no se pisan
        tl, br = winctl.geometry("top_left", usable), winctl.geometry("bottom_right", usable)
        self.assertLess(tl[1] + tl[3], br[1])
        cx, cy, cw, ch = winctl.geometry("center", usable)
        self.assertEqual(cx * 2 + cw, 1920)                               # centrada en horizontal


class Placing(Base):
    def test_left_half_floats_the_window_resizes_and_moves_it_below_the_bar(self):
        self.assertEqual(winctl.place("left"), "Ventana a la izquierda.")
        steps = self.lua()
        self.assertTrue(steps[0].startswith("hl.dsp.window.float") and 'action = "set"' in steps[0])
        self.assertEqual(self.win["floating"], True)
        x, y, w, h = winctl.geometry("left", (0, 40, 1920, 1040))
        self.assertEqual((self.win["size"], self.win["at"]), ([w, h], [x, y]))
        self.assertTrue(all('window = "address:0xabc"' in s for s in steps))        # por dirección: la ventana activa de verdad

    def test_already_floating_window_is_not_floated_again(self):
        self.win["floating"] = True
        winctl.place("top_right")
        self.assertFalse(any("window.float" in s for s in self.lua()))

    def test_fullscreen_is_removed_first_or_hyprland_refuses_the_resize(self):
        self.win["fullscreen"] = 2
        winctl.place("right")
        steps = self.lua()
        self.assertIn("fullscreen_state", steps[0])
        self.assertEqual(self.win["fullscreen"], 0)

    def test_tile_returns_to_the_layout_and_maximize_uses_maximized(self):
        self.win["floating"] = True
        self.assertEqual(winctl.place("tile"), "Ventana en mosaico.")
        self.assertIn('action = "unset"', self.lua()[-1])
        winctl.place("maximize")
        self.assertIn('mode = "maximized"', self.lua()[-1])

    def test_no_active_window_and_unknown_position(self):
        self.win = {}
        with self.assertRaisesRegex(winctl.WinError, "ninguna ventana activa"):
            winctl.place("left")
        self.win = {"address": "0xabc"}
        with self.assertRaisesRegex(winctl.WinError, "no la conozco"):
            winctl.place("diagonal")

    def test_hyprland_refusal_becomes_a_readable_error(self):
        self.replies["window.resize"] = "warning: =[C]:-1: Window is fullscreen"
        with self.assertRaisesRegex(winctl.WinError, "no lo aceptó.*fullscreen"):
            winctl.place("left")

    def test_older_hyprland_uses_classic_syntax(self):
        self.version = "Hyprland 0.54.3 built from branch v0.54.3"
        self.win["floating"] = True
        self.assertEqual(winctl.place("center"), "Ventana al centro.")
        classic = [c[1:] for c in self.calls if c[0] == "dispatch" and len(c) == 3]
        self.assertTrue(any(c[0] == "resizewindowpixel" for c in classic))


class Misc(Base):
    def test_pin_unpin_float(self):
        self.assertIn("fijada", winctl.misc("pin"))
        self.assertIn('hl.dsp.window.pin({ action = "set", window = "address:0xabc" })', self.lua())
        winctl.misc("unpin")
        self.assertIn('hl.dsp.window.pin({ action = "unset", window = "address:0xabc" })', self.lua())

    def test_move_monitor_scratchpad_and_cycle(self):
        winctl.misc("move_left")
        winctl.misc("next_monitor")
        winctl.misc("prev_monitor")
        winctl.misc("scratchpad_send")
        winctl.misc("scratchpad_toggle")
        winctl.misc("next_window")
        winctl.misc("prev_window")
        l = self.lua()
        self.assertIn('hl.dsp.window.move({ direction = "left", window = "address:0xabc" })', l)
        self.assertIn('hl.dsp.window.move({ monitor = "+", window = "address:0xabc" })', l)
        self.assertIn('hl.dsp.window.move({ monitor = "-", window = "address:0xabc" })', l)
        self.assertIn('hl.dsp.window.move({ workspace = "special", window = "address:0xabc" })', l)
        self.assertIn("hl.dsp.workspace.toggle_special()", l)
        self.assertIn("hl.dsp.window.cycle_next({ next = true })", l)
        self.assertIn("hl.dsp.window.cycle_next({ next = false })", l)

    def test_workspace(self):
        self.assertEqual(winctl.workspace(3), "Espacio 3.")
        self.assertEqual(winctl.workspace("2", move_window=True), "Ventana al espacio 2.")
        l = self.lua()
        self.assertIn('hl.dsp.focus({ workspace = "3" })', l)
        self.assertIn('hl.dsp.window.move({ workspace = "2" })', l)
        with self.assertRaises(winctl.WinError):
            winctl.workspace("tres")

    def test_workspace_falls_back_to_the_other_lua_name_if_focus_is_rejected(self):
        self.replies['focus({ workspace'] = "error: attempt to call a nil value"
        winctl.workspace(4)
        self.assertIn('hl.dsp.workspace.change({ workspace = "4" })', self.lua())


class Phrases(Base):
    def run_phrase(self, text):
        job = intents.resolve(text)
        if job is None:
            return None
        said = []
        return job(said.append)

    def test_placing_phrases(self):
        cases = {"pon la ventana a la izquierda": "Ventana a la izquierda.", "ponla a la derecha": "Ventana a la derecha.",
                 "pon esto en la esquina superior derecha": "Ventana arriba a la derecha.", "centra la ventana": "Ventana al centro.",
                 "maximiza esto": "Ventana maximizada.", "pon la ventana en mosaico": "Ventana en mosaico.",
                 "mueve la ventana abajo a la izquierda": "Ventana abajo a la izquierda.", "acomoda la ventana arriba": "Ventana arriba."}
        for text, reply in cases.items():
            self.win.update(floating=False, fullscreen=0)
            self.assertEqual(self.run_phrase(text), reply, text)

    def test_other_phrases(self):
        self.assertIn("fijada", self.run_phrase("fija la ventana"))
        self.assertEqual(self.run_phrase("desfija la ventana"), "Ventana desfijada.")
        self.assertIn("otro monitor", self.run_phrase("manda la ventana al otro monitor"))
        self.assertIn("scratchpad", self.run_phrase("manda esta ventana al scratchpad"))
        self.assertEqual(self.run_phrase("muestra el scratchpad"), "Listo.")
        self.assertEqual(self.run_phrase("cambia a la siguiente ventana"), "Siguiente ventana.")
        self.assertEqual(self.run_phrase("ve al espacio tres"), "Espacio 3.")
        self.assertEqual(self.run_phrase("manda esta ventana al escritorio 2"), "Ventana al espacio 2.")

    def test_errors_are_spoken_not_raised(self):
        self.win = {}
        self.assertEqual(self.run_phrase("pon la ventana a la izquierda"), "No hay ninguna ventana activa.")

    def test_unrelated_phrases_are_left_to_the_model(self):
        for t in ("pon la tele a la izquierda", "pon la alarma a las siete", "manda un mensaje a juan", "centra la mesa", "haz la ventana más grande",
                  "pon el volumen al máximo", "ve a la tienda", "lleva a juan al aeropuerto"):
            self.assertIsNone(self.run_phrase(t), t)

    def test_without_hyprland_the_phrases_are_not_hijacked(self):
        hyprwin.available = lambda: False
        self.assertIsNone(self.run_phrase("pon la ventana a la izquierda"))


class Tools(Base):
    def test_tools_return_text_and_errors_as_text(self):
        from nova.ai import tools
        self.assertEqual(tools.window_place("top_left"), "Ventana arriba a la izquierda.")
        self.assertIn("fijada", tools.window_misc("pin"))
        self.win = {}
        self.assertEqual(tools.window_place("left"), "No hay ninguna ventana activa.")

    def test_hypr_workspace_tool_uses_the_lua_focus_form(self):
        from nova.ai import tools
        tools.hypr_workspace(5)
        tools.hypr_workspace(2, move_active_window=True)
        l = self.lua()
        self.assertIn('hl.dsp.focus({ workspace = "5" })', l)
        self.assertIn('hl.dsp.window.move({ workspace = "2" })', l)


if __name__ == "__main__":
    unittest.main(verbosity=2)
