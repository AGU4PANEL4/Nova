"""Modo mini en Hyprland, con un Hyprland de mentira que se comporta como el de verdad: versiones con Lua y clásica, ventana maximizada o en mosaico,
tamaño mínimo mayor que el pedido (el fallo real: pedí 380×330 y la ventana se quedó en 380×372), ventana que no aparece, y la autoprueba del diagnóstico."""
import json
import os
import re
import tempfile
import time as real_time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.system import hyprwin


class FakeTime:
    """Reloj falso: `sleep` solo adelanta la hora, así las esperas de verdad no tardan."""

    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def strftime(self, *a):
        return real_time.strftime(*a)


class FakeHypr:
    """Imita `hyprctl`: versión, ventanas y monitores en JSON, y los dispatch que usa Nova (float, fullscreen, resize, move) en sintaxis Lua o clásica."""

    def __init__(self, version="Hyprland 0.57.2 built from branch v0.57.2 at commit abc", floating=False, fullscreen=0, size=(1908, 1023), min_size=(0, 0),
                 never_resizes=False, hidden=False, monitor=(3840, 2160, 1.0), lua=True):
        self.version, self.min_size, self.never_resizes, self.hidden, self.mon, self.lua = version, min_size, never_resizes, hidden, monitor, lua
        self.win = {"address": "0x5574d21268b0", "class": "asistente", "initialClass": "asistente", "title": "Nova", "pid": os.getpid(), "floating": floating,
                    "size": list(size), "at": [1926, 51], "monitor": 0, "fullscreen": fullscreen, "fullscreenClient": 0}
        self.other = {"address": "0x1", "class": "discord", "title": "Amigos", "pid": 1, "floating": False, "size": [1858, 973], "at": [0, 0], "monitor": 0}
        self.cmds = []

    def __call__(self, cmd, timeout=3):
        self.cmds.append(list(cmd))
        if cmd[:2] == ["hyprctl", "version"]:
            return self.version
        if cmd[:2] == ["hyprctl", "clients"]:
            return json.dumps([self.other] + ([] if self.hidden else [self.win]))
        if cmd[:2] == ["hyprctl", "monitors"]:
            w, h, s = self.mon
            return json.dumps([{"id": 0, "x": 0, "y": 0, "width": w, "height": h, "scale": s, "focused": True}])
        if cmd[:2] == ["hyprctl", "dispatch"]:
            return self.dispatch(" ".join(cmd[2:]))
        raise RuntimeError(f"comando desconocido: {cmd}")

    def dispatch(self, text):
        if text.startswith("hl.dsp."):
            if not self.lua:
                return "Invalid dispatcher"
            name = re.match(r"hl\.dsp\.([\w.]+)", text).group(1)
            nums = {k: int(v) for k, v in re.findall(r"(\w+) = (-?\d+)", text)}
            act = (re.search(r'action = "(\w+)"', text) or [None, None])[1]
        else:
            if self.lua:
                return "Invalid dispatcher"
            head, _, arg = text.partition(" ")
            name = {"setfloating": "window.float", "settiled": "window.float", "resizewindowpixel": "window.resize", "movewindowpixel": "window.move",
                    "fullscreenstate": "window.fullscreen_state", "fullscreen": "window.fullscreen"}[head]
            n = [int(x) for x in re.findall(r"-?\d+", arg.split(",")[0])]
            nums = {"x": n[0], "y": n[1]} if name in ("window.resize", "window.move") and len(n) >= 2 else {}
            act = "unset" if head == "settiled" else "set" if head == "setfloating" else ("unset" if "unset" in arg else None)
        w = self.win
        if name == "window.float":
            w["floating"] = act == "set"
        elif name in ("window.fullscreen_state", "window.fullscreen") and act in (None, "set", "unset"):
            w["fullscreen"] = 0 if (name == "window.fullscreen_state" or act == "unset") else 1
        elif name == "window.resize" and w["floating"] and not w["fullscreen"] and not self.never_resizes:
            w["size"] = [max(nums["x"], self.min_size[0]), max(nums["y"], self.min_size[1])]
        elif name == "window.move":
            w["at"] = [nums["x"], nums["y"]]
        return "ok"


class Base(unittest.TestCase):
    def hypr(self, **kw):
        fake = FakeHypr(**kw)
        self.fake, self.clock = fake, FakeTime()
        for p in (mock.patch.object(hyprwin, "_run", fake), mock.patch.object(hyprwin, "time", self.clock),
                  mock.patch.object(hyprwin, "LOG", Path(tempfile.mkdtemp()) / "mini.log"), mock.patch.object(hyprwin, "_state", {"last": None}),
                  mock.patch.object(hyprwin, "_mode", {"lua": None}), mock.patch.object(hyprwin.shutil, "which", return_value="/usr/bin/hyprctl"),
                  mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "x"}), mock.patch("builtins.print")):
            p.start()
            self.addCleanup(p.stop)
        return fake


class Enter(Base):
    def test_lua_hyprland_0_57_shrinks_floats_and_places_the_window_top_right(self):
        f = self.hypr()
        res = hyprwin.enter(380, 330)
        self.assertTrue(res["ok"], res)
        self.assertEqual((f.win["floating"], f.win["size"]), (True, [380, 330]))
        self.assertEqual(f.win["at"], [3840 - 380 - 24, 64])                           # arriba a la derecha, como en tu log (x = 3436)
        self.assertIsNone(res.get("adjusted"))

    def test_classic_hyprland_before_0_55_works_too(self):
        f = self.hypr(version="Hyprland 0.54.1 built from branch v0.54.1", lua=False)
        res = hyprwin.enter(380, 330)
        self.assertTrue(res["ok"], res)
        self.assertEqual((f.win["floating"], f.win["size"]), (True, [380, 330]))

    def test_a_maximised_window_is_released_first(self):
        f = self.hypr(fullscreen=1, floating=False)
        res = hyprwin.enter(380, 330)
        self.assertTrue(res["ok"])
        self.assertEqual((f.win["fullscreen"], f.win["size"]), (0, [380, 330]))
        self.assertTrue(res["state"]["fullscreen"] == 1 and res["state"]["floating"] is False)  # y se recuerda para devolverla como estaba

    def test_a_slightly_bigger_minimum_is_accepted_instead_of_failing(self):
        """El fallo real: pedí 380×330, la ventana no baja de 380×372. Antes: «Hyprland no aplicó el tamaño» y se quedaba sin mini."""
        f = self.hypr(min_size=(380, 372))
        res = hyprwin.enter(380, 330)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["adjusted"], [380, 372])
        self.assertEqual(f.win["size"], [380, 372])
        self.assertIn("acepto 380×372", hyprwin.LOG.read_text())

    def test_a_much_bigger_minimum_is_still_a_failure_and_the_window_is_put_back(self):
        f = self.hypr(min_size=(380, 700), floating=False, size=(1908, 1023))
        res = hyprwin.enter(380, 330)
        self.assertFalse(res["ok"])
        self.assertEqual((res["reason"], res["got"], res["wanted"]), ("not_applied", [380, 700], [380, 330]))
        self.assertFalse(f.win["floating"])                                           # volvió a mosaico: no se queda a medias

    def test_a_window_that_never_obeys_is_a_clear_failure_and_restored(self):
        f = self.hypr(never_resizes=True, floating=True, size=(949, 1023))
        res = hyprwin.enter(380, 330)
        self.assertEqual(res["reason"], "not_applied")
        self.assertEqual(f.win["size"], [949, 1023])
        self.assertIn("repito la orden una vez", hyprwin.LOG.read_text())               # reintentó antes de rendirse

    def test_no_window_found_lists_what_hyprland_does_see(self):
        self.hypr(hidden=True)
        res = hyprwin.enter(380, 330, wait_client=0.5)
        self.assertEqual(res["reason"], "no_client")
        self.assertTrue(any("discord" in line for line in res["seen"]))

    def test_leave_puts_everything_back(self):
        f = self.hypr(fullscreen=1, floating=False)
        state = hyprwin.enter(380, 330)["state"]
        self.assertTrue(hyprwin.leave(state))
        self.assertFalse(f.win["floating"])
        self.assertEqual(f.win["fullscreen"], 1)

    def test_a_floating_window_returns_to_its_size_and_place(self):
        f = self.hypr(floating=True, size=(949, 1023))
        f.win["at"] = [2885, 51]
        state = hyprwin.enter(380, 330)["state"]
        hyprwin.leave(state)
        self.assertEqual((f.win["size"], f.win["at"]), ([949, 1023], [2885, 51]))

    def test_acceptable_minimum_has_sane_limits(self):
        self.assertTrue(hyprwin._acceptable_minimum([380, 372], 380, 330))
        self.assertTrue(hyprwin._acceptable_minimum([390, 500], 380, 330))
        self.assertFalse(hyprwin._acceptable_minimum([380, 600], 380, 330))             # demasiado grande: no es «un mínimo», es otra cosa
        self.assertFalse(hyprwin._acceptable_minimum([300, 330], 380, 330))             # más pequeña que lo pedido: tampoco


class Selftest(Base):
    def rows(self):
        return {name: (lvl, detail) for lvl, name, detail, _ in hyprwin.selftest()}

    def test_a_healthy_hyprland_reports_everything_ok(self):
        self.hypr()
        r = self.rows()
        self.assertEqual(r["Versión"][0], "ok")
        self.assertIn("Lua", r["Versión"][1])
        self.assertEqual(r["Ventana de Nova"][0], "ok")
        self.assertEqual(r["Monitores"][0], "ok")

    def test_classic_hyprland_is_named_as_such(self):
        self.hypr(version="Hyprland 0.54.1 built from branch v0.54.1", lua=False)
        self.assertIn("clásico", self.rows()["Versión"][1])

    def test_nova_not_open_is_information_not_a_warning(self):
        self.hypr(hidden=True)
        self.assertEqual(self.rows()["Ventana de Nova"][0], "info")

    def test_a_hyprctl_that_cannot_list_windows_is_a_warning_with_a_reason(self):
        f = self.hypr()
        orig = f.__call__

        def broken(cmd, timeout=3):
            if cmd[:2] == ["hyprctl", "clients"]:
                raise RuntimeError("socket cerrado")
            return orig(cmd, timeout)
        with mock.patch.object(hyprwin, "_run", broken):
            r = self.rows()
        self.assertEqual(r["hyprctl clients"][0], "warn")
        self.assertIn("socket cerrado", r["hyprctl clients"][1])

    def test_without_hyprctl_it_says_qt_is_used(self):
        with mock.patch.object(hyprwin.shutil, "which", return_value=None):
            rows = hyprwin.selftest()
        self.assertEqual(rows[0][0], "info")
        self.assertIn("Qt", rows[0][2])

    def test_it_changes_nothing(self):
        f = self.hypr(floating=False)
        hyprwin.selftest()
        self.assertFalse([c for c in f.cmds if c[:2] == ["hyprctl", "dispatch"]])


if __name__ == "__main__":
    unittest.main()
