#!/usr/bin/env python3
"""Pruebas de los disparadores (triggers.py): horas y días en lenguaje natural, crear/listar/borrar, detección de cambios y lanzamiento de rutinas:
python -m tests.test_triggers"""
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS

from nova.features import triggers

ROUTINES = {"trabajo": NS(id="trabajo", name="Trabajo"), "manana": NS(id="manana", name="Mañana"), "escritorio": NS(id="escritorio", name="Escritorio")}


def find(ref):
    return ROUTINES.get(triggers._norm(str(ref)).replace(" ", "_")) or ROUTINES.get(triggers._norm(str(ref)))


class FakeProbe:
    def __init__(self):
        self.ssid, self.mons, self.ac, self.bt, self.bat, self.net = "", 1, False, set(), (80, "Discharging"), True

    def wifi(self):
        return self.ssid

    def monitors(self):
        return self.mons

    def charger(self):
        return self.ac

    def bluetooth(self):
        return self.bt

    def battery(self):
        return self.bat

    def online(self):
        return self.net


class Base(unittest.TestCase):
    def setUp(self):
        self._old = triggers.PATH
        triggers.PATH = Path(tempfile.mkdtemp()) / "triggers.json"
        self.p = FakeProbe()
        self.fired, self.is_busy = [], [False]
        self.t0 = datetime(2026, 11, 18, 7, 0).timestamp()           # miércoles 7:00
        self.mon = triggers.Monitor(lambda t, r, d: self.fired.append((t["kind"], r.name if r else None, d)), busy=lambda: self.is_busy[0],
                                    probe=self.p, find=find)

    def tearDown(self):
        triggers.PATH = self._old

    def mk(self, kind, routine="trabajo", value="", **kw):
        return triggers.create(kind, routine, value, find=find, **kw)[0]

    def step(self, secs=5):
        self.t0 += secs
        return self.mon.check(self.t0)


class Natural(unittest.TestCase):
    def test_times(self):
        cases = {"7:30": "07:30", "7": "07:00", "7 y media": "07:30", "7 y cuarto": "07:15", "8 de la noche": "20:00", "7 pm": "19:00",
                 "19:30": "19:30", "12 de la noche": "00:00", "12 de la tarde": "12:00", "7 y 15": "07:15", "6 de la mañana": "06:00"}
        for text, want in cases.items():
            self.assertEqual(triggers.parse_time(text), want, text)
        for bad in ("25:00", "abc", "", "7:99", "ayer"):
            self.assertIsNone(triggers.parse_time(bad), bad)

    def test_days(self):
        self.assertEqual(triggers.parse_days("todos los días"), [])
        self.assertEqual(triggers.parse_days("cada día"), [])
        self.assertEqual(triggers.parse_days("de lunes a viernes"), [0, 1, 2, 3, 4])
        self.assertEqual(triggers.parse_days("entre semana"), [0, 1, 2, 3, 4])
        self.assertEqual(triggers.parse_days("los fines de semana"), [5, 6])
        self.assertEqual(triggers.parse_days("los lunes y miércoles"), [0, 2])
        self.assertEqual(triggers.parse_days("de viernes a lunes"), [4, 5, 6, 0])
        self.assertIsNone(triggers.parse_days("hoy"))
        self.assertEqual([triggers.days_text(d) for d in ([], [0, 1, 2, 3, 4], [5, 6], [0, 2], [1, 2, 3])],
                         ["todos los días", "de lunes a viernes", "los fines de semana", "los lunes y miércoles", "los martes, miércoles y jueves"])


class Managing(Base):
    def test_create_describe_list_and_persist(self):
        t = self.mk("wifi_connect", value="CasaWifi")
        self.assertEqual(triggers.describe(t), "Cuando te conectes al Wi‑Fi «CasaWifi» → rutina «Trabajo»")
        self.mk("time", "manana", "7:30", days=[0, 1, 2, 3, 4])
        self.mk("charger_plug", "escritorio")
        self.mk("bluetooth_connect", "trabajo", "AirPods")
        self.mk("battery_below", "manana", "15")
        self.mk("net_down", "manana")
        text = triggers.listing()
        self.assertIn("1. Cuando te conectes al Wi‑Fi «CasaWifi» → rutina «Trabajo»", text)
        self.assertIn("2. De lunes a viernes a las 07:30 → rutina «Mañana»", text)
        self.assertIn("3. Cuando enchufes el cargador", text)
        self.assertIn("«AirPods» por Bluetooth", text)
        self.assertIn("la batería baje de 15 %", text)
        self.assertEqual(len(triggers.all_triggers()), 6)                              # se leen del archivo
        self.assertEqual(triggers.listing().count("\n"), 5)

    def test_validation(self):
        for kw, msg in ((dict(kind="wifi_connect", routine_ref="nada", value="X"), "No tengo ninguna rutina llamada «nada»"),
                        (dict(kind="inventado", routine_ref="trabajo"), "no lo conozco"),
                        (dict(kind="time", routine_ref="trabajo", value="mañana"), "No entendí la hora"),
                        (dict(kind="wifi_connect", routine_ref="trabajo", value=""), "nombre de la red"),
                        (dict(kind="battery_below", routine_ref="trabajo", value="mucho"), "No entendí el porcentaje")):
            with self.assertRaisesRegex(triggers.TriggerError, msg):
                triggers.create(find=find, **kw)
        self.assertEqual(triggers.all_triggers(), [])

    def test_duplicate_and_limit(self):
        a, new = triggers.create("charger_plug", "trabajo", find=find)
        b, new2 = triggers.create("charger_plug", "trabajo", find=find)
        self.assertEqual((new, new2, a["id"] == b["id"]), (True, False, True))
        for i in range(triggers.MAX_TRIGGERS - 1):
            triggers.create("wifi_connect", "trabajo", f"red{i}", find=find)
        with self.assertRaisesRegex(triggers.TriggerError, "Borra alguno"):
            triggers.create("wifi_connect", "trabajo", "una más", find=find)

    def test_battery_value_is_clamped(self):
        self.assertEqual(self.mk("battery_below", "trabajo", "150")["value"], "99")

    def test_delete_by_number_text_and_all(self):
        self.mk("wifi_connect", value="Casa")
        self.mk("charger_plug", "escritorio")
        self.mk("net_up", "manana")
        self.assertEqual(triggers.delete("2"), ["Cuando enchufes el cargador → rutina «Escritorio»"])
        self.assertEqual(len(triggers.all_triggers()), 2)
        self.assertEqual(len(triggers.delete("internet")), 1)                          # por texto, si es único
        self.assertEqual(triggers.delete("99"), [])
        self.assertEqual(triggers.delete("nada que ver"), [])
        self.assertEqual(len(triggers.delete("todos")), 1)
        self.assertEqual(triggers.listing(), "No tienes ningún disparador.")

    def test_pause_and_resume(self):
        self.mk("charger_plug")
        self.assertIn("Cuando enchufes", triggers.set_enabled("1", False))
        self.assertIn("(en pausa)", triggers.listing())
        triggers.set_enabled("1", True)
        self.assertNotIn("(en pausa)", triggers.listing())
        self.assertIsNone(triggers.set_enabled("9", True))


class Detecting(unittest.TestCase):
    def test_changes_become_events_and_missing_data_is_not_a_change(self):
        base = {"wifi": "Casa", "monitors": 1, "charger": False, "bluetooth": {"a"}, "battery": (50, "Discharging"), "online": True}
        self.assertEqual(triggers.detect(base, {**base, "wifi": "Oficina"}), [("wifi_disconnect", "Casa"), ("wifi_connect", "Oficina")])
        self.assertEqual(triggers.detect(base, {**base, "wifi": ""}), [("wifi_disconnect", "Casa")])
        self.assertEqual(triggers.detect(base, {**base, "monitors": 2}), [("monitor_connect", "2")])
        self.assertEqual(triggers.detect(base, {**base, "charger": True}), [("charger_plug", "")])
        self.assertEqual(triggers.detect(base, {**base, "bluetooth": {"b"}}), [("bluetooth_connect", "b"), ("bluetooth_disconnect", "a")])
        self.assertEqual(triggers.detect(base, {**base, "online": False}), [("net_down", "")])
        self.assertEqual(triggers.detect(base, {**base, "wifi": None, "monitors": None, "charger": None, "bluetooth": None, "online": None}), [])
        self.assertEqual(triggers.detect(base, {**base, "battery": (48, "Discharging")}), [("battery", "48")])
        self.assertEqual(triggers.detect({}, base), [])                                # sin foto anterior: nada

    def test_battery_threshold_is_a_crossing_not_a_level(self):
        t = {"kind": "battery_below", "value": "20"}
        self.assertTrue(triggers.matches(t, "battery", "19", 21))
        self.assertTrue(triggers.matches(t, "battery", "20", 22))
        self.assertFalse(triggers.matches(t, "battery", "18", 19))                     # ya estaba por debajo: no vuelve a disparar
        self.assertFalse(triggers.matches(t, "battery", "25", 26))

    def test_name_matching(self):
        wifi = {"kind": "wifi_connect", "value": "CasaWifi"}
        self.assertTrue(triggers.matches(wifi, "wifi_connect", "casawifi"))
        self.assertFalse(triggers.matches(wifi, "wifi_connect", "CasaWifi-5G"))        # el Wi‑Fi se compara entero
        self.assertFalse(triggers.matches(wifi, "wifi_disconnect", "casawifi"))
        bt = {"kind": "bluetooth_connect", "value": "airpods"}
        self.assertTrue(triggers.matches(bt, "bluetooth_connect", "airpods de juan"))  # el Bluetooth, por trozo del nombre
        self.assertTrue(triggers.matches({"kind": "bluetooth_connect", "value": ""}, "bluetooth_connect", "lo que sea"))


class Firing(Base):
    def test_nothing_fires_for_how_things_already_are_at_startup(self):
        self.p.ssid, self.p.ac = "CasaWifi", True
        self.mk("wifi_connect", value="CasaWifi")
        self.mk("charger_plug")
        self.assertEqual(self.step(), [])                                              # primera foto: solo mirar
        self.assertEqual(self.step(), [])
        self.assertEqual(self.fired, [])

    def test_wifi_connect_and_disconnect(self):
        self.mk("wifi_connect", "trabajo", "CasaWifi")
        self.mk("wifi_disconnect", "manana", "CasaWifi")
        self.step()
        self.p.ssid = "CasaWifi"
        self.step()
        self.assertEqual(self.fired, [("wifi_connect", "Trabajo", "CasaWifi")])
        self.p.ssid = ""
        self.step(120)
        self.assertEqual(self.fired[-1], ("wifi_disconnect", "Mañana", "CasaWifi"))
        self.p.ssid = "OtraRed"                                                        # otra red: ninguno coincide
        self.step(120)
        self.assertEqual(len(self.fired), 2)

    def test_cooldown_stops_a_flapping_connection(self):
        self.mk("wifi_connect", "trabajo", "CasaWifi")
        self.step()
        for _ in range(3):
            self.p.ssid = "CasaWifi"
            self.step(10)
            self.p.ssid = ""
            self.step(10)
        self.assertEqual(len(self.fired), 1)                                           # 60 s de enfriamiento
        self.p.ssid = "CasaWifi"
        self.step(120)
        self.assertEqual(len(self.fired), 2)

    def test_monitor_charger_bluetooth_internet(self):
        for kind, routine in (("monitor_connect", "escritorio"), ("monitor_disconnect", "manana"), ("charger_plug", "trabajo"), ("charger_unplug", "manana"),
                              ("bluetooth_connect", "trabajo"), ("net_down", "manana"), ("net_up", "trabajo")):
            self.mk(kind, routine)
        self.step()
        self.p.mons, self.p.ac, self.p.bt = 2, True, {"airpods de juan"}
        self.step()
        self.p.mons, self.p.ac, self.p.net = 1, False, False
        self.step()
        self.p.net = True
        self.step()
        self.assertEqual(sorted((k, r) for k, r, _ in self.fired),
                         sorted([("monitor_connect", "Escritorio"), ("charger_plug", "Trabajo"), ("bluetooth_connect", "Trabajo"),
                                 ("monitor_disconnect", "Mañana"), ("charger_unplug", "Mañana"), ("net_down", "Mañana"), ("net_up", "Trabajo")]))

    def test_battery_below_fires_once_when_crossing_while_discharging(self):
        self.mk("battery_below", "manana", "20")
        self.step()
        for cap in (30, 21, 20, 19, 18):
            self.p.bat = (cap, "Discharging")
            self.step()
        self.assertEqual(self.fired, [("battery_below", "Mañana", "20")])
        self.p.bat = (10, "Charging")                                                  # enchufada: no cuenta
        self.step(300)
        self.assertEqual(len(self.fired), 1)

    def test_unknown_readings_do_not_cause_false_events(self):
        self.mk("wifi_connect", "trabajo", "CasaWifi")
        self.mk("monitor_connect", "escritorio")
        self.step()
        self.p.ssid, self.p.mons = None, None                                          # el equipo no informa
        self.step()
        self.p.ssid, self.p.mons = "", 1
        self.step()
        self.assertEqual(self.fired, [])

    def test_disabled_trigger_is_ignored_and_missing_routine_is_reported(self):
        a = self.mk("charger_plug", "trabajo")
        triggers.set_enabled("1", False)
        self.step()
        self.p.ac = True
        self.step()
        self.assertEqual(self.fired, [])
        triggers.set_enabled("1", True)
        self.p.ac = False
        self.step(120)
        self.mon.find = lambda ref: None                                               # la rutina se borró
        self.p.ac = True
        self.step(120)
        self.assertEqual(self.fired, [("charger_plug", None, "")])                      # el motor avisa de que ya no existe

    def test_waits_while_nova_is_busy_then_fires_once(self):
        self.mk("charger_plug", "trabajo")
        self.step()
        self.is_busy[0] = True
        self.p.ac = True
        self.step()
        self.step(30)
        self.assertEqual(self.fired, [])
        self.is_busy[0] = False
        self.step(5)
        self.assertEqual(len(self.fired), 1)
        self.step(5)
        self.assertEqual(len(self.fired), 1)

    def test_gives_up_after_waiting_too_long(self):
        self.mk("charger_plug", "trabajo")
        self.step()
        self.is_busy[0] = True
        self.p.ac = True
        for _ in range(8):
            self.step(15)
        self.is_busy[0] = False
        self.step(5)
        self.assertEqual(self.fired, [])


class TimeTriggers(Base):
    def test_daily_time_fires_once_within_the_catch_up_window(self):
        self.mk("time", "manana", "7:30")
        self.t0 = datetime(2026, 11, 18, 7, 29).timestamp()
        self.mon.check(self.t0)
        self.assertEqual(self.fired, [])                                               # aún no es la hora
        self.t0 += 70
        self.mon.check(self.t0)
        self.assertEqual(self.fired, [("time", "Mañana", "")])
        self.t0 += 300
        self.mon.check(self.t0)
        self.assertEqual(len(self.fired), 1)                                           # una vez al día
        self.t0 = datetime(2026, 11, 19, 7, 31).timestamp()
        self.mon.check(self.t0)
        self.assertEqual(len(self.fired), 2)                                           # al día siguiente, otra vez

    def test_opening_nova_late_does_not_run_this_mornings_routine(self):
        self.mk("time", "manana", "7:30")
        self.mon.check(datetime(2026, 11, 18, 14, 0).timestamp())
        self.assertEqual(self.fired, [])

    def test_weekdays_only(self):
        self.mk("time", "manana", "7:30", days=[0, 1, 2, 3, 4])
        self.mon.check(datetime(2026, 11, 21, 7, 31).timestamp())                      # sábado
        self.assertEqual(self.fired, [])
        self.mon.check(datetime(2026, 11, 23, 7, 31).timestamp())                      # lunes
        self.assertEqual(len(self.fired), 1)

    def test_time_trigger_waits_if_busy_and_is_not_queued_twice(self):
        self.mk("time", "manana", "7:30")
        self.is_busy[0] = True
        for s in (60, 5, 5, 5):
            self.t0 = datetime(2026, 11, 18, 7, 30, 10).timestamp() + s
            self.mon.check(self.t0)
        self.assertEqual((self.fired, len(self.mon.queue)), ([], 1))
        self.is_busy[0] = False
        self.mon.check(self.t0 + 5)
        self.assertEqual(len(self.fired), 1)


class RealProbe(unittest.TestCase):
    def test_reading_the_real_machine_never_crashes(self):
        p = triggers.Probe()
        for fn in (p.wifi, p.monitors, p.charger, p.bluetooth, p.battery, p.online):
            fn()                                                                       # pueden ser None según el equipo; solo que no lancen

    def test_wifi_parsing_handles_escaped_colons_and_locales(self):
        p = triggers.Probe()
        old = (triggers._run, triggers.shutil.which)
        triggers.shutil.which = lambda n: "/x/" + n if n == "nmcli" else None
        try:
            triggers._run = lambda cmd, timeout=3: "no:Otra\nyes:Mi\\:Red 5G\n"
            self.assertEqual(p.wifi(), "Mi:Red 5G")
            triggers._run = lambda cmd, timeout=3: "no:Otra\nsí:Casa\n"
            self.assertEqual(p.wifi(), "Casa")
            triggers._run = lambda cmd, timeout=3: "no:Otra\n"
            self.assertEqual(p.wifi(), "")                                             # sin red activa
            triggers._run = lambda cmd, timeout=3: None
            triggers.shutil.which = lambda n: None
            self.assertIsNone(p.wifi())                                                # sin herramientas: no se sabe
        finally:
            triggers._run, triggers.shutil.which = old

    def test_bluetooth_parsing(self):
        p = triggers.Probe()
        old = (triggers._run, triggers.shutil.which)
        triggers.shutil.which = lambda n: "/x/bluetoothctl"
        triggers._run = lambda cmd, timeout=3: "Device AA:BB:CC:DD:EE:FF AirPods de Juan\nDevice 11:22:33:44:55:66 JBL Flip\n"
        try:
            self.assertEqual(p.bluetooth(), {"airpods de juan", "jbl flip"})
        finally:
            triggers._run, triggers.shutil.which = old


class Phrases(Base):
    """Crear, listar, borrar y pausar disparadores hablando (sin modelo)."""

    def setUp(self):
        super().setUp()
        from nova.ai import intents
        from nova.features import routines
        self.intents, self.routines = intents, routines
        self._find, self._load = routines.find, routines.load
        routines.find = find
        routines.load = lambda: (list(ROUTINES.values()), [])
        self._create = triggers.create
        triggers.create = lambda kind, ref, value="", days=None, cooldown=None, find_=None: self._create(kind, ref, value, days=days, cooldown=cooldown, find=find)

    def tearDown(self):
        self.routines.find, self.routines.load = self._find, self._load
        triggers.create = self._create
        super().tearDown()

    def run_phrase(self, text):
        job = self.intents.resolve(text)
        return None if job is None else job(lambda s: None)

    def kinds(self):
        return [(t["kind"], t["value"], t["routine"], t["days"]) for t in triggers.all_triggers()]

    def test_event_phrases_in_both_orders(self):
        cases = [("cuando me conecte al wifi CasaWifi ejecuta la rutina trabajo", ("wifi_connect", "casawifi", "trabajo", [])),
                 ("cuando conecte el monitor externo ejecuta modo escritorio", ("monitor_connect", "", "escritorio", [])),
                 ("ejecuta la rutina trabajo cuando enchufe el cargador", ("charger_plug", "", "trabajo", [])),
                 ("cada vez que desenchufe el cargador lanza mi rutina mañana", ("charger_unplug", "", "manana", [])),
                 ("cuando me desconecte del wifi CasaWifi activa trabajo", ("wifi_disconnect", "casawifi", "trabajo", [])),
                 ("cuando se conecten mis audífonos ejecuta trabajo", ("bluetooth_connect", "", "trabajo", [])),
                 ("cuando conecte los airpods ejecuta trabajo", ("bluetooth_connect", "airpods", "trabajo", [])),
                 ("cuando conecte mis audífonos sony ejecuta trabajo", ("bluetooth_connect", "sony", "trabajo", [])),
                 ("cuando la batería baje de 15 ejecuta modo escritorio", ("battery_below", "15", "escritorio", [])),
                 ("cuando se caiga el internet ejecuta mañana", ("net_down", "", "manana", [])),
                 ("cuando vuelva el internet ejecuta trabajo", ("net_up", "", "trabajo", []))]
        for text, want in cases:
            triggers.delete("todos")
            reply = self.run_phrase(text)
            self.assertTrue(reply.startswith("Listo. "), f"{text} → {reply}")
            self.assertEqual(self.kinds(), [want], text)

    def test_time_phrases(self):
        self.assertIn("Todos los días a las 07:30, ejecuto la rutina «Mañana»", self.run_phrase("todos los días a las 7:30 ejecuta mi rutina mañana"))
        self.assertEqual(self.kinds(), [("time", "07:30", "manana", [])])
        triggers.delete("todos")
        self.assertIn("De lunes a viernes a las 08:00", self.run_phrase("de lunes a viernes a las 8 de la mañana ejecuta trabajo"))
        self.assertEqual(self.kinds()[0][3], [0, 1, 2, 3, 4])
        triggers.delete("todos")
        self.run_phrase("ejecuta la rutina trabajo los fines de semana a las 10")
        self.assertEqual(self.kinds(), [("time", "10:00", "trabajo", [5, 6])])
        triggers.delete("todos")
        self.run_phrase("los lunes y miércoles a las 6 y media ejecuta modo escritorio")
        self.assertEqual(self.kinds(), [("time", "06:30", "escritorio", [0, 2])])

    def test_confirmation_is_clear_and_duplicates_are_noticed(self):
        r = self.run_phrase("cuando conecte el monitor externo ejecuta modo escritorio")
        self.assertEqual(r, "Listo. Cuando conectes un monitor, ejecuto la rutina «Escritorio». Di «qué disparadores tengo» para verlos.")
        self.assertTrue(self.run_phrase("cuando conecte el monitor externo ejecuta modo escritorio").startswith("Ya estaba así."))
        self.assertEqual(len(triggers.all_triggers()), 1)

    def test_unknown_routine_lists_the_ones_that_exist(self):
        r = self.run_phrase("cuando me conecte al wifi Casa ejecuta la rutina fiesta")
        self.assertIn("No tengo ninguna rutina llamada «fiesta»", r)
        self.assertIn("Tus rutinas: Trabajo, Mañana, Escritorio.", r)
        self.assertEqual(triggers.all_triggers(), [])

    def test_list_delete_pause(self):
        self.assertEqual(self.run_phrase("qué disparadores tengo"), "No tienes ningún disparador.")
        self.run_phrase("cuando enchufe el cargador ejecuta trabajo")
        self.run_phrase("cuando vuelva el internet ejecuta mañana")
        self.assertIn("2. Cuando vuelva el internet", self.run_phrase("lista mis disparadores"))
        self.assertEqual(self.run_phrase("pausa el disparador 1"), "En pausa: Cuando enchufes el cargador → rutina «Trabajo»")
        self.assertIn("(en pausa)", self.run_phrase("mis automatizaciones"))
        self.assertIn("Activado:", self.run_phrase("activa el disparador uno"))
        self.assertEqual(self.run_phrase("borra el disparador 2"), "Borrado: Cuando vuelva el internet → rutina «Mañana».")
        self.assertIn("¿Cuál borro?", self.run_phrase("borra el disparador"))
        self.assertIn("No encontré", self.run_phrase("borra el disparador 9"))
        self.assertEqual(self.run_phrase("borra todos los disparadores"), "Borrado: Cuando enchufes el cargador → rutina «Trabajo».")

    def test_other_phrases_are_not_hijacked(self):
        for t in ("cuando llegue el carro ejecuta el plan", "activa el wifi", "ejecuta la rutina trabajo", "desactiva el wifi",
                  "cuando termine la descarga avísame", "cuando me conecte al trabajo", "qué rutinas tengo"):
            self.assertIsNone(self.run_phrase(t), t)

    def test_tool(self):
        from nova.ai import tools
        self.assertIn("No tienes", tools.trigger_manage("list"))
        out = tools.trigger_manage("create", kind="time", routine="Mañana", value="7:30", days="de lunes a viernes")
        self.assertIn("Listo. De lunes a viernes a las 07:30", out)
        self.assertIn("No tengo ninguna rutina llamada «x»", tools.trigger_manage("create", kind="net_up", routine="x"))
        self.assertIn("No entendí los días", tools.trigger_manage("create", kind="time", routine="trabajo", value="7", days="cuando haga sol"))
        self.assertIn("En pausa:", tools.trigger_manage("pause", ref="1"))
        self.assertIn("Borrado:", tools.trigger_manage("delete", ref="1"))
        self.assertIn("trigger_manage", tools.SENSITIVE)                                # no lo puede disparar un texto leído de internet


class EngineHook(unittest.TestCase):
    def test_firing_notifies_and_starts_the_routine(self):
        from nova.core import engine
        notes, started = [], []
        e = engine.Engine(NS(history=[], providers=[]), None, ui=NS(notice=notes.append, toast=lambda t: None, emotion=lambda x: None), speak=False)
        e.start_routine = lambda r, text=None: started.append((r.name, text))
        t = {"kind": "charger_plug", "value": "", "days": [], "routine": "trabajo", "routine_name": "Trabajo"}
        e.on_trigger(t, ROUTINES["trabajo"], "")
        self.assertEqual(started, [("Trabajo", "⚡ Trabajo")])
        self.assertEqual(notes, ["⚡ Cuando enchufes el cargador → rutina «Trabajo»"])
        e.on_trigger(t, None, "")                                                      # la rutina ya no existe
        self.assertEqual(len(started), 1)
        self.assertIn("esa rutina ya no existe", notes[-1])

    def test_busy_while_nova_talks_or_thinks(self):
        from nova.core import engine
        e = engine.Engine(NS(history=[], providers=[]), None, ui=NS(notice=lambda t: None, toast=lambda t: None), speak=False)
        busy = e.triggers.busy
        e.state = "idle"
        self.assertFalse(busy())
        e.state = "muted"
        self.assertFalse(busy())
        for s in ("thinking", "speaking", "listening"):
            e.state = s
            self.assertTrue(busy(), s)


class SettingsCard(Base):
    def setUp(self):
        super().setUp()
        try:
            import os
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("sin PySide6")
        self.app = QApplication.instance() or QApplication([])
        from nova.features import routines
        from nova.ui import settings_ui
        self.ui, self.routines = settings_ui, routines
        self._load = routines.load
        routines.load = lambda: (list(ROUTINES.values()), [])
        self._create = triggers.create
        triggers.create = lambda kind, ref, value="", days=None, cooldown=None: self._create(kind, ref, value, days=days, cooldown=cooldown, find=find)

    def tearDown(self):
        self.routines.load = self._load
        triggers.create = self._create
        super().tearDown()

    def test_add_toggle_and_remove(self):
        sec = self.ui.TriggersSection()
        sec.show()
        self.assertEqual(sec.routine.count(), 3)
        sec.kind.setCurrentIndex(sec.kind.findData("wifi_connect"))
        sec._kind_changed()
        self.assertFalse(sec.value.isHidden())
        self.assertTrue(sec.days.isHidden())
        sec.value.setText("CasaWifi")
        sec.routine.setCurrentIndex(sec.routine.findData("trabajo"))
        sec.add()
        self.assertEqual(sec.status.text(), "✔ Añadido.")
        self.assertEqual([(t["kind"], t["value"], t["routine"]) for t in triggers.all_triggers()], [("wifi_connect", "CasaWifi", "trabajo")])
        sec.kind.setCurrentIndex(sec.kind.findData("time"))
        sec._kind_changed()
        self.assertFalse(sec.days.isHidden())
        sec.value.setText("7:30")
        sec.days.setCurrentIndex(1)
        sec.add()
        self.assertEqual(triggers.all_triggers()[1]["days"], [0, 1, 2, 3, 4])
        cb = sec.findChildren(self.ui.QCheckBox)[0]
        cb.setChecked(False)
        self.assertFalse(triggers.all_triggers()[0]["enabled"])
        sec._remove(1)
        self.assertEqual(len(triggers.all_triggers()), 1)

    def test_errors_are_shown_and_nothing_is_created(self):
        sec = self.ui.TriggersSection()
        sec.kind.setCurrentIndex(sec.kind.findData("wifi_connect"))
        sec.value.setText("")
        sec.add()
        self.assertIn("nombre de la red", sec.status.text())
        sec.kind.setCurrentIndex(sec.kind.findData("time"))
        sec.value.setText("cuando sea")
        sec.add()
        self.assertIn("No entendí la hora", sec.status.text())
        self.assertEqual(triggers.all_triggers(), [])

    def test_no_routines_yet(self):
        self.routines.load = lambda: ([], [])
        sec = self.ui.TriggersSection()
        sec.add()
        self.assertIn("crea una rutina", sec.status.text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
