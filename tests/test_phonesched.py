#!/usr/bin/env python3
"""Avisos al celular PROGRAMADOS en el servidor (llegan con el PC apagado), contra un servidor ntfy FALSO local:  python -m tests.test_phonesched"""
import json
import threading
import time
import unittest
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

from nova.ai import tools
from nova.core import config
from nova.features import notes, reminders
from nova.notify import phone, phonesched
from tests.test_reminders import Aislado

TOPIC = "nova-pruebaprueba1234"


class FakeNtfy(BaseHTTPRequestHandler):
    posts, deletes, fail_delete = [], [], False

    def log_message(self, *a): pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        FakeNtfy.posts.append(body)
        out = json.dumps({"id": f"msg{len(FakeNtfy.posts)}", "event": "message", "topic": body["topic"]}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(out)

    def do_DELETE(self):
        FakeNtfy.deletes.append(self.path)
        self.send_response(404 if FakeNtfy.fail_delete else 200)
        self.end_headers()
        self.wfile.write(b"{}")


class Base(Aislado):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), FakeNtfy)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        super().setUp()
        FakeNtfy.posts, FakeNtfy.deletes, FakeNtfy.fail_delete = [], [], False
        self.names = ("NTFY_TOPIC", "NTFY_SERVER", "NTFY_TOKEN", "NTFY_LOCAL", "PHONE_REMINDERS", "PHONE_TIMERS", "PHONE_SCHEDULE")
        self.cfg = {n: getattr(config, n) for n in self.names}
        config.NTFY_TOPIC, config.NTFY_SERVER, config.NTFY_TOKEN = TOPIC, f"http://127.0.0.1:{self.srv.server_port}", ""
        config.NTFY_LOCAL, config.PHONE_REMINDERS, config.PHONE_TIMERS, config.PHONE_SCHEDULE = False, True, True, True
        self.old_state, self.old_hook = phonesched.STATE, notes.ON_CHANGE
        phonesched.STATE = self.tmp / "phone_sched.json"
        notes.ON_CHANGE = None
        self.old_sleep = phone.RETRY_DELAY
        phone.RETRY_DELAY = 0

    def tearDown(self):
        for n, v in self.cfg.items():
            setattr(config, n, v)
        phonesched.STATE, notes.ON_CHANGE = self.old_state, self.old_hook
        phone.RETRY_DELAY = self.old_sleep
        super().tearDown()

    def wait(self, cond, secs=3):
        end = time.time() + secs
        while time.time() < end and not cond():
            time.sleep(0.02)
        return cond()


class Programar(Base):
    def test_el_mensaje_viaja_con_su_hora_y_devuelve_el_id(self):
        at = time.time() + 3600
        mid = phonesched.schedule("reminder", "llamar al banco", at)
        self.assertEqual(mid, "msg1")
        sent = FakeNtfy.posts[0]
        self.assertEqual((sent["topic"], sent["message"], sent["delay"]), (TOPIC, "llamar al banco", str(int(at))))
        self.assertIn("alarm_clock", sent["tags"])

    def test_cuando_no_procede_no_se_manda_nada(self):
        now = time.time()
        self.assertIsNone(phonesched.schedule("reminder", "ya", now + 5))                   # demasiado pronto (ntfy pide ≥ 10 s)
        self.assertIsNone(phonesched.schedule("reminder", "lejos", now + 4 * 86400))        # más de 3 días
        config.PHONE_SCHEDULE = False
        self.assertIsNone(phonesched.schedule("reminder", "apagado", now + 3600))
        config.PHONE_SCHEDULE = True
        config.PHONE_TIMERS = False                                                           # los temporizadores no están activados para el celular
        self.assertIsNone(phonesched.schedule("timer", "pasta", now + 3600))
        config.NTFY_LOCAL = True                                                              # servidor en este mismo PC: no sirve con el PC apagado
        self.assertIn("este PC", phonesched.why_not())
        self.assertIsNone(phonesched.schedule("reminder", "local", now + 3600))
        config.NTFY_LOCAL = False
        config.NTFY_TOPIC = ""
        self.assertIn("no está conectado", phonesched.why_not())
        self.assertEqual(FakeNtfy.posts, [])

    def test_si_el_servidor_falla_no_lanza(self):
        config.NTFY_SERVER = "http://127.0.0.1:9"                                             # nadie escucha
        self.assertIsNone(phonesched.schedule("reminder", "x", time.time() + 3600))

    def test_cancelar(self):
        self.assertTrue(phonesched.cancel("msg7"))
        self.assertEqual(FakeNtfy.deletes, [f"/{TOPIC}/msg7"])
        FakeNtfy.fail_delete = True
        self.assertFalse(phonesched.cancel("msg8"))                                           # un servidor que no sabe cancelar: se avisa, no se rompe
        self.assertTrue(phonesched.cancel(""))
        with self.assertRaises(phone.PhoneError):
            phone.cancel_message("../../otra cosa")


class Temporizadores(Base):
    def test_un_recordatorio_a_una_hora_queda_programado_en_el_servidor(self):
        target = datetime.now() + timedelta(hours=2)
        tools.reminder_add_at(target, "llamar al banco")
        self.assertTrue(self.wait(lambda: FakeNtfy.posts))
        self.assertEqual(FakeNtfy.posts[0]["delay"], str(int(target.timestamp())))
        item = tools._load()[0]
        self.assertTrue(self.wait(lambda: tools._load()[0].get("phone")))
        unit = tools._load()[0]["unit"]
        self.assertEqual(tools.timer_phone(unit), "msg1")                                     # alert.py sabrá que NO debe mandar otro aviso
        tools.timer_cancel_unit(unit)                                                         # cancelar / posponer / deshacer…
        self.assertTrue(self.wait(lambda: FakeNtfy.deletes))
        self.assertEqual(FakeNtfy.deletes, [f"/{TOPIC}/msg1"])

    def test_cancelar_por_texto_tambien_cancela_el_del_servidor(self):
        tools.reminder_add_at(datetime.now() + timedelta(hours=2), "sacar la basura")
        self.assertTrue(self.wait(lambda: tools._load()[0].get("phone")))
        self.assertIn("Cancelado", tools.cancel_timer("basura"))
        self.assertTrue(self.wait(lambda: FakeNtfy.deletes))

    def test_si_se_cancela_antes_de_que_el_servidor_responda_no_queda_un_aviso_fantasma(self):
        tools._schedule(7200, "x", "reminder", fire_at=time.time() + 7200)
        unit = tools._load()[0]["unit"]
        tools._update(lambda cur: [])                                                         # lo cancelaron antes de que llegara el id
        tools._attach_phone(unit, "msg99")
        self.assertTrue(self.wait(lambda: f"/{TOPIC}/msg99" in FakeNtfy.deletes))

    def test_un_temporizador_corto_o_con_el_celular_apagado_sigue_como_antes(self):
        tools.timer_add(10, "huevo")                                                          # 10 s: ntfy no lo admite
        time.sleep(0.2)
        self.assertEqual(FakeNtfy.posts, [])
        self.assertEqual(tools.timer_phone(tools._load()[0]["unit"]), "")                     # → alert.py manda el aviso él mismo

    def test_alert_no_manda_doble_aviso(self):
        import importlib.util
        import sys
        import types
        tools.reminder_add_at(datetime.now() + timedelta(hours=1), "pagar la luz")
        self.assertTrue(self.wait(lambda: tools._load()[0].get("phone")))
        unit = tools._load()[0]["unit"]
        sent = []
        stub = types.ModuleType("nova.voice.tts")
        stub.Speaker = type("S", (), {"say": lambda s, t: None, "wait": lambda s: None})
        saved = (sys.modules.get("nova.voice.tts"), phone.notify, reminders.notify_with_snooze)
        sys.modules["nova.voice.tts"] = stub
        phone.notify = lambda *a, **k: sent.append(a) or True
        reminders.notify_with_snooze = lambda *a, **k: None
        try:
            spec = importlib.util.spec_from_file_location("alert_script", config.BASE / "scripts" / "alert.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod.main([unit, "pagar la luz"])                                                   # suena en el PC…
            self.assertEqual(sent, [])                                                         # …y NO se manda otro aviso al celular
            config.PHONE_SCHEDULE = False                                                      # (antes de crearlo: así no hay ningún hilo programando en segundo plano)
            tools.reminder_add_at(datetime.now() + timedelta(hours=1), "sin servidor")
            unit2 = [t for t in tools._load() if t["message"] == "sin servidor"][0]["unit"]
            self.assertEqual(tools.timer_phone(unit2), "")
            mod.main([unit2, "sin servidor"])
            self.assertEqual(len(sent), 1)                                                     # sin programar, el PC sí avisa (como antes)
        finally:
            if saved[0] is None:
                sys.modules.pop("nova.voice.tts", None)
            else:
                sys.modules["nova.voice.tts"] = saved[0]
            phone.notify, reminders.notify_with_snooze = saved[1], saved[2]


class Diagnostico(Base):
    def test_el_autodiagnostico_programa_y_cancela(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(phonesched.selftest(), 0)
        self.assertEqual(len(FakeNtfy.posts), 2)
        self.assertEqual(len(FakeNtfy.deletes), 1)
        self.assertIn("Prueba 1", out.getvalue())
        config.PHONE_SCHEDULE = False
        with contextlib.redirect_stdout(out):
            self.assertEqual(phonesched.selftest(), 1)


class Agenda(Base):
    def add(self, text="gimnasio", hhmm=None, repeat="daily"):
        hhmm = hhmm or f"{(datetime.now() + timedelta(minutes=30)):%H:%M}"
        return notes.add_reminder(text, hhmm, repeat)[0]

    def test_un_recordatorio_diario_programa_los_proximos_dias(self):
        self.add()
        made, cancelled = phonesched.sync()
        self.assertEqual((made, cancelled), (3, 0))                                           # hoy, mañana y pasado (cabe en 2,9 días)
        ats = sorted(int(p["delay"]) for p in FakeNtfy.posts)
        self.assertEqual([b - a for a, b in zip(ats, ats[1:])], [86400, 86400])
        self.assertEqual(phonesched.sync(), (0, 0))                                           # sincronizar otra vez no repite nada

    def test_borrarlo_cancela_lo_programado(self):
        rem = self.add()
        phonesched.sync()
        notes.cancel_id(rem["id"])
        self.assertEqual(phonesched.sync(), (0, 3))
        self.assertEqual(len(FakeNtfy.deletes), 3)

    def test_cambiarle_la_hora_o_el_texto_reprograma(self):
        rem = self.add("gimnasio")
        phonesched.sync()
        notes.set_time(rem["id"], f"{datetime.now() + timedelta(minutes=45):%H:%M}")  # (a una hora «de reloj» fija el número de veces dentro de 2,9 días dependería de cuándo corras la prueba)
        made, cancelled = phonesched.sync()
        self.assertEqual((made, cancelled), (3, 3))
        FakeNtfy.posts.clear()
        data = notes._read(notes.REMS)
        data["items"][0]["text"] = "yoga"
        notes._write(notes.REMS, data)
        self.assertEqual(phonesched.sync(), (3, 3))
        self.assertEqual({p["message"] for p in FakeNtfy.posts}, {"yoga"})

    def test_uno_unico_dentro_y_fuera_de_la_ventana(self):
        soon = datetime.now() + timedelta(hours=5)
        far = datetime.now() + timedelta(days=9)
        notes.add_reminder("cerca", f"{soon:%H:%M}", "once", on_date=soon.date().isoformat())
        notes.add_reminder("lejos", f"{far:%H:%M}", "once", on_date=far.date().isoformat())
        self.assertEqual(phonesched.sync(), (1, 0))                                           # el lejano espera a que entre en los 3 días
        self.assertEqual(FakeNtfy.posts[0]["message"], "cerca")

    def test_los_cambios_avisan_al_sincronizador(self):
        seen = []
        notes.ON_CHANGE = lambda: seen.append(1)
        rem = self.add()
        notes.cancel_id(rem["id"])
        self.assertEqual(len(seen), 2)

    def test_si_suena_en_el_pc_no_se_manda_otro_al_celular(self):
        rem = self.add()
        phonesched.sync()
        at = datetime.fromtimestamp(min(int(p["delay"]) for p in FakeNtfy.posts)).timestamp()
        self.assertTrue(phonesched.consume(rem["id"], at + 20))                               # el motor lo avisa aquí: ya estaba en el servidor
        self.assertFalse(phonesched.consume(rem["id"], at + 20))                              # solo una vez
        self.assertFalse(phonesched.consume("otro", at))

    def test_dos_procesos_sincronizando_a_la_vez_no_programan_doble(self):
        """El servicio del celular y Nova pueden sincronizar a la vez: el candado de archivo hace que el segundo espere y vea lo ya programado."""
        import threading
        from nova.core import atomic
        self.add()
        done = []
        with atomic.locked(phonesched.STATE):                                                   # «otro proceso» tiene el candado
            t = threading.Thread(target=lambda: done.append(phonesched.sync()))
            t.start()
            time.sleep(0.3)
            self.assertEqual(done, [])                                                          # espera, no programa por su cuenta
            self.assertEqual(FakeNtfy.posts, [])
        t.join(10)
        self.assertEqual(done, [(3, 0)])
        self.assertEqual(phonesched.sync(), (0, 0))
        self.assertEqual(len(FakeNtfy.posts), 3)

    def test_apagado_no_hace_nada(self):
        self.add()
        config.PHONE_SCHEDULE = False
        self.assertIsNone(phonesched.sync())
        self.assertEqual(FakeNtfy.posts, [])


if __name__ == "__main__":
    unittest.main()
