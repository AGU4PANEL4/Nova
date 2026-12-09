#!/usr/bin/env python3
"""Pruebas de las vigilancias del equipo (sysmon.py) y de las frases «avísame cuando…» que las crean:  python -m tests.test_sysmon"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from nova.core import config
from nova.ai import intents
from nova.system import sysmon


class FakeProbe(sysmon.Probe):
    def __init__(self):
        self.bat, self.mem, self.disk, self.temp_c, self.net = (80, "Discharging"), 40.0, 50.0, 55.0, True
        self.procs, self.dl = [(10, "ffmpeg")], ["video.mp4.part"]

    def battery(self):
        return self.bat

    def mem_percent(self):
        return self.mem

    def disk_percent(self, path="/"):
        return self.disk

    def temp(self):
        return self.temp_c

    def online(self):
        return self.net

    def processes(self, name):
        return [p for p in self.procs if p[1] == str(name).lower()]

    def downloads(self, now=None):
        return list(self.dl)


class Base(unittest.TestCase):
    def setUp(self):
        self._old = sysmon.PATH
        sysmon.PATH = Path(tempfile.mkdtemp()) / "sysmon.json"
        self.p = FakeProbe()
        self.t = 1_000_000.0

    def tearDown(self):
        sysmon.PATH = self._old

    def mk(self, kind, value=None, target=None, **kw):
        return sysmon.create(kind, value, target, probe=self.p, now=self.t, **kw)[0]

    def tick(self, wid, secs=30):
        """Pasa el tiempo y comprueba una vez."""
        self.t += secs
        return sysmon.run_check(wid, self.p, self.t)


class Creating(Base):
    def test_a_condition_already_true_is_not_created_and_says_how_things_are(self):
        self.p.bat = (15, "Discharging")
        with self.assertRaisesRegex(sysmon.SysmonError, "ya está al 15"):
            self.mk("battery_below", 20)
        self.p.net = True
        with self.assertRaisesRegex(sysmon.SysmonError, "Ya hay internet"):
            self.mk("net_up")
        self.p.net = False
        with self.assertRaisesRegex(sysmon.SysmonError, "no hay internet"):
            self.mk("net_down")
        self.p.disk = 95
        with self.assertRaisesRegex(sysmon.SysmonError, "ya pasa de 90"):
            self.mk("disk_above", 90)
        self.assertEqual(sysmon.count_active(), 0)

    def test_nothing_to_watch_is_explained(self):
        self.p.dl = []
        with self.assertRaisesRegex(sysmon.SysmonError, "ninguna descarga"):
            self.mk("download_done")
        with self.assertRaisesRegex(sysmon.SysmonError, "ningún programa llamado «blender»"):
            self.mk("process_exit", target="blender")
        with self.assertRaisesRegex(sysmon.SysmonError, "Qué programa"):
            self.mk("process_exit")
        self.p.bat = None
        with self.assertRaisesRegex(sysmon.SysmonError, "no tiene batería"):
            self.mk("battery_full")
        self.p.temp_c = None
        with self.assertRaisesRegex(sysmon.SysmonError, "temperatura"):
            self.mk("temp_above", 80)

    def test_values_are_validated(self):
        for kind, bad in (("battery_below", 0), ("battery_below", 101), ("battery_below", "abc"), ("mem_above", 100), ("temp_above", 10)):
            with self.assertRaises(sysmon.SysmonError, msg=f"{kind} {bad}"):
                self.mk(kind, bad)
        with self.assertRaises(sysmon.SysmonError):
            self.mk("inventada")

    def test_same_watch_is_not_duplicated_and_there_is_a_limit(self):
        a = sysmon.create("battery_below", 10, probe=self.p, now=self.t)
        b = sysmon.create("battery_below", 10, probe=self.p, now=self.t)
        self.assertEqual((a[1], b[1], a[0]["id"] == b[0]["id"]), (True, False, True))
        for v in range(11, 11 + sysmon.MAX_ACTIVE - 1):
            sysmon.create("battery_below", v, probe=self.p, now=self.t)
        with self.assertRaisesRegex(sysmon.SysmonError, "Cancela alguna"):
            sysmon.create("battery_below", 70, probe=self.p, now=self.t)

    def test_watches_survive_a_restart(self):
        w = self.mk("process_exit", target="ffmpeg")
        self.assertEqual([x["id"] for x in sysmon.active()], [w["id"]])


class Firing(Base):
    def test_download_done_needs_two_checks_in_a_row(self):
        w = self.mk("download_done")
        self.assertIsNone(self.tick(w["id"]))                           # sigue descargando
        self.p.dl = []
        self.assertIsNone(self.tick(w["id"]))                           # primera vez sin parciales: aún no (podría ser un cambio de archivo)
        ev = self.tick(w["id"])
        self.assertEqual((ev["kind"], ev["summary"]), ("met", "La descarga terminó."))
        self.assertEqual(sysmon.count_active(), 0)                      # avisa UNA vez
        self.assertIsNone(self.tick(w["id"]))

    def test_download_flicker_resets_the_count(self):
        w = self.mk("download_done")
        self.p.dl = []
        self.assertIsNone(self.tick(w["id"]))
        self.p.dl = ["otro.part"]                                       # empezó otro archivo enseguida
        self.assertIsNone(self.tick(w["id"]))
        self.p.dl = []
        self.assertIsNone(self.tick(w["id"]))                           # la cuenta volvió a empezar

    def test_process_exit(self):
        w = self.mk("process_exit", target="ffmpeg")
        self.assertIsNone(self.tick(w["id"]))
        self.p.procs = []
        self.tick(w["id"])
        ev = self.tick(w["id"])
        self.assertEqual(ev["summary"], "«ffmpeg» terminó.")

    def test_battery_below_ignores_charging_and_fires_on_discharge(self):
        w = self.mk("battery_below", 20)
        self.p.bat = (15, "Charging")                                   # baja de 20 pero enchufada: no avisa
        self.assertIsNone(self.tick(w["id"]))
        self.p.bat = (19, "Discharging")
        self.assertEqual(self.tick(w["id"])["summary"], "La batería bajó al 19 %.")

    def test_battery_above_and_full(self):
        a, f = self.mk("battery_above", 90), self.mk("battery_full")
        self.p.bat = (91, "Charging")
        self.assertEqual(self.tick(a["id"])["summary"], "La batería llegó al 91 %.")
        self.assertIsNone(self.tick(f["id"]))
        self.p.bat = (100, "Full")
        self.assertIn("100", self.tick(f["id"])["summary"])

    def test_memory_must_be_sustained_not_a_spike(self):
        w = self.mk("mem_above", 90)
        self.p.mem = 95
        self.assertIsNone(self.tick(w["id"], 15))
        self.p.mem = 50                                                 # fue un pico
        self.assertIsNone(self.tick(w["id"], 15))
        self.p.mem = 95
        self.assertIsNone(self.tick(w["id"], 15))
        self.assertIsNone(self.tick(w["id"], 15))
        self.assertIn("95 %", self.tick(w["id"], 15)["summary"])

    def test_disk_and_temperature(self):
        d, c = self.mk("disk_above", 90), self.mk("temp_above", 85)
        self.p.disk, self.p.temp_c = 93.4, 88.2
        self.assertEqual(self.tick(d["id"], 60)["summary"], "El disco / está al 93 % de uso.")
        self.tick(c["id"])
        self.assertEqual(self.tick(c["id"])["summary"], "El equipo está a 88 °C.")

    def test_internet_back_and_internet_down(self):
        self.p.net = False
        up = self.mk("net_up")
        self.assertIsNone(self.tick(up["id"], 10))
        self.p.net = True
        self.assertEqual(self.tick(up["id"], 10)["summary"], "Ya hay internet otra vez.")
        down = self.mk("net_down")
        self.p.net = False
        self.assertIsNone(self.tick(down["id"], 10))
        self.assertIsNone(self.tick(down["id"], 10))
        self.assertEqual(self.tick(down["id"], 10)["summary"], "Se cayó el internet.")      # 3 comprobaciones seguidas, no un parpadeo

    def test_expiry(self):
        self.p.net = False
        w = self.mk("net_up", days=1)
        ev = self.tick(w["id"], 86400 + 10)
        self.assertEqual(ev["kind"], "expired")
        self.assertEqual(sysmon.count_active(), 0)

    def test_due_only_lists_what_is_ready(self):
        w = self.mk("battery_below", 10)                                # se comprueba cada 20 s
        self.assertEqual(sysmon.due(self.t + 5), [])
        self.assertEqual([x["id"] for x in sysmon.due(self.t + 25)], [w["id"]])


class ListingAndCancel(Base):
    def test_listing_cancel_and_recent(self):
        self.assertIn("No vigilo nada", sysmon.listing(self.t))
        self.mk("battery_below", 20)
        w = self.mk("process_exit", target="ffmpeg")
        text = sysmon.listing(self.t)
        self.assertIn("Batería por debajo de 20 %", text)
        self.assertIn("«ffmpeg»", text)
        self.assertEqual(sysmon.cancel("ffmpeg"), ["El programa «ffmpeg»"])
        self.assertEqual(sysmon.count_active(), 1)
        self.assertEqual(sysmon.cancel("batería"), ["Batería por debajo de 20 %"])
        self.assertEqual(sysmon.cancel("nada de nada"), [])
        self.mk("battery_below", 20)
        self.assertTrue(sysmon.cancel("todo"))
        self.assertEqual(sysmon.count_active(), 0)

    def test_fired_ones_show_in_the_list_with_their_result(self):
        w = self.mk("battery_above", 90)
        self.p.bat = (92, "Charging")
        self.tick(w["id"])
        self.assertIn("✔ Batería por encima de 90 %: La batería llegó al 92 %.", sysmon.listing(self.t))


class RealProcesses(unittest.TestCase):
    """Con procesos de verdad (Linux): el reconocimiento por nombre y la detección de que terminó."""

    @unittest.skipUnless(sys.platform.startswith("linux"), "solo Linux")
    def test_finds_a_running_program_and_notices_when_it_ends(self):
        child = subprocess.Popen(["sleep", "30"])
        try:
            self.assertTrue(sysmon.find_process("sleep"))
            self.assertFalse(sysmon.find_process("programa-que-no-existe-xyz"))
            self.assertFalse(sysmon.find_process(""))
        finally:
            child.kill()
            child.wait()

    @unittest.skipUnless(sys.platform.startswith("linux"), "solo Linux")
    def test_zombies_do_not_count_as_running(self):
        child = subprocess.Popen(["sleep", "30"])
        child.kill()
        time.sleep(0.2)                                                 # muerto pero sin recoger (zombi)
        pids = [pid for pid, _ in sysmon.Probe().processes("sleep")]
        self.assertNotIn(child.pid, pids)
        child.wait()

    @unittest.skipUnless(sys.platform.startswith("linux"), "solo Linux")
    def test_real_probe_reads_do_not_crash(self):
        p = sysmon.Probe()
        self.assertTrue(0 <= p.mem_percent() <= 100)
        self.assertTrue(0 <= p.disk_percent("/") <= 100)
        p.battery(), p.temp(), p.downloads()                            # pueden ser None/[] según el equipo; solo que no fallen

    def test_stale_partial_downloads_are_not_in_progress(self):
        d = Path(tempfile.mkdtemp())
        fresh, stale = d / "a.mp4.part", d / "b.zip.crdownload"
        fresh.write_text("x")
        stale.write_text("x")
        old = time.time() - sysmon.FRESH - 60
        os.utime(stale, (old, old))
        p = sysmon.Probe()
        p.download_dirs = staticmethod(lambda: [str(d)])
        self.assertEqual(p.downloads(), ["a.mp4.part"])


class Phrases(Base):
    """«Avísame cuando…» sobre el equipo se resuelve sin modelo; lo demás se deja al modelo."""

    def setUp(self):
        super().setUp()
        self._probe = sysmon.Probe
        fake = self.p
        sysmon.Probe = lambda: fake                                     # intents crea la sonda con sysmon.Probe()
        self._create = sysmon.create
        sysmon.create = lambda *a, **k: self._create(*a, probe=fake, now=self.t, **k)

    def tearDown(self):
        sysmon.Probe, sysmon.create = self._probe, self._create
        super().tearDown()

    def run_phrase(self, text):
        job = intents.resolve(text)
        if job is None:
            return None
        said = []
        return job(said.append)

    def test_download(self):
        self.assertEqual(self.run_phrase("avísame cuando termine la descarga"), "Listo, te aviso cuando termine la descarga.")
        self.assertEqual(sysmon.active()[0]["kind"], "download_done")

    def test_battery_phrases(self):
        self.assertEqual(self.run_phrase("avísame cuando la batería baje de 20"), "Listo, te aviso cuando la batería baje de 20 %.")
        self.assertEqual(self.run_phrase("avísame cuando la batería llegue al 90%"), "Listo, te aviso cuando la batería llegue a 90 %.")
        self.assertEqual(sysmon.active()[-1]["kind"], "battery_above")  # estaba al 80: llegar a 90 es subir
        self.assertIn("cargada del todo", self.run_phrase("avísame cuando la batería esté cargada"))
        self.assertEqual(self.run_phrase("avísame cuando me quede 15% de batería"), "Listo, te aviso cuando la batería baje de 15 %.")

    def test_reach_depends_on_where_the_battery_is_now(self):
        self.p.bat = (95, "Discharging")
        self.run_phrase("avísame cuando la batería llegue a 50")
        self.assertEqual(sysmon.active()[-1]["kind"], "battery_below")

    def test_internet_temp_disk_ram(self):
        self.p.net = False
        self.assertIn("vuelva el internet", self.run_phrase("avísame cuando vuelva el internet"))
        self.p.net = True
        self.assertIn("se caiga el internet", self.run_phrase("avísame si se cae el internet"))
        self.assertIn("85 °C", self.run_phrase("avísame cuando el equipo pase de 85 grados"))
        self.assertIn("disco / pase de 90 %", self.run_phrase("avísame cuando el disco pase del 90%"))
        self.assertIn("RAM pase de 90 %", self.run_phrase("avísame cuando la ram pase de 90 por ciento"))

    def test_running_program(self):
        self.assertIn("«ffmpeg»", self.run_phrase("avísame cuando termine ffmpeg"))
        self.assertIn("«ffmpeg»", self.run_phrase("avísame cuando termine el proceso ffmpeg"))

    def test_things_for_the_model_are_left_alone(self):
        for t in ("avísame cuando termine el capítulo de la serie", "avísame cuando salga la nueva temporada", "avísame si baja el precio del dólar",
                  "avísame cuando termine blender", "avísame cuando el equipo gane el partido", "cuando termine la descarga",
                  "avísame cuando termine la reunión con juan", "avísame cuando mi hermana llegue a casa"):
            self.assertIsNone(self.run_phrase(t), t)                    # «blender»: no está en marcha → cosa del modelo

    def test_a_condition_already_true_answers_with_how_it_is(self):
        self.p.bat = (15, "Discharging")
        self.assertIn("ya está al 15", self.run_phrase("avísame cuando la batería baje de 20"))
        self.assertEqual(sysmon.count_active(), 0)

    def test_disabled_by_config(self):
        old = config.SYSMON
        config.SYSMON = False
        try:
            self.assertIsNone(self.run_phrase("avísame cuando termine la descarga"))
        finally:
            config.SYSMON = old


class ToolAndEvents(Base):
    def test_tool_creates_lists_and_cancels(self):
        from nova.ai import tools
        old = sysmon.create
        sysmon.create = lambda *a, **k: old(*a, probe=self.p, now=self.t, **k)
        try:
            self.assertIn("te aviso cuando la batería baje de 25 %", tools.sys_watch("battery_below", 25))
            self.assertIn("Ya estaba vigilando", tools.sys_watch("battery_below", 25))
            self.assertIn("Batería por debajo de 25 %", tools.watch_list())
            self.assertIn("Dejo de vigilar", tools.watch_cancel("batería"))
            self.assertIn("No encontré", tools.watch_cancel("batería"))
            self.assertIn("ya está al 80", tools.sys_watch("battery_below", 90))        # el mensaje de «ya se cumple» llega tal cual
        finally:
            sysmon.create = old

    def test_tool_group_is_offered_for_relevant_words_only(self):
        from nova.ai import tools
        names = lambda text: {x["function"]["name"] for x in (tools.select(text) or tools.TOOLS)}
        self.assertIn("sys_watch", names("avísame cuando termine la descarga que dejé puesta"))
        self.assertIn("sys_watch", names("cuánta batería me queda en el portátil ahora mismo"))
        self.assertNotIn("sys_watch", names("sube el volumen al máximo por favor ahora"))

    def test_monitor_thread_delivers_events(self):
        got = []
        self.p.net = False
        w = sysmon.create("net_up", probe=self.p, now=time.time() - 100)[0]
        self.p.net = True
        mon = sysmon.Monitor(got.append, probe=self.p)
        mon.TICK = 0.05
        mon.start()
        deadline = time.time() + 3
        while not got and time.time() < deadline:
            time.sleep(0.05)
        mon.stop()
        self.assertEqual(got[0]["summary"], "Ya hay internet otra vez.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
