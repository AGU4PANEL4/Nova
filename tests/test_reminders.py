#!/usr/bin/env python3
"""Recordatorios: entender frases, mostrarlos con fecha y hora (no cuenta atrás) y tenerlos aparte de los temporizadores:  python -m tests.test_reminders"""
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from nova.ai import tools
from nova.features import notes, reminders, when

NOW = datetime(2026, 12, 12, 15, 40)  # sábado


def parse(text):
    p = when.parse_when(text, NOW)
    return p["when"].strftime("%a %d/%m %H:%M"), p["repeat"], p["days"], p["message"]


class Frases(unittest.TestCase):
    def test_fechas_y_horas_habituales(self):
        casos = {
            "mañana 9:30 llamar al banco": ("Sun 13/12 09:30", "once", [], "llamar al banco"),
            "el lunes a las 8 gimnasio": ("Mon 14/12 08:00", "once", [], "gimnasio"),
            "15/12 10:00 pagar la luz": ("Tue 15/12 10:00", "once", [], "pagar la luz"),
            "hoy a las 20:15 apagar el horno": ("Sat 12/12 20:15", "once", [], "apagar el horno"),
            "a las 7pm sacar la basura": ("Sat 12/12 19:00", "once", [], "sacar la basura"),
            "a las 8 sacar la ropa": ("Sun 13/12 08:00", "once", [], "sacar la ropa"),  # las 8 de hoy ya pasaron: mañana
            "el 20 de diciembre a las 18:00 cena": ("Sun 20/12 18:00", "once", [], "cena"),
            "2027-01-03 12:00 cumpleaños": ("Sun 03/01 12:00", "once", [], "cumpleaños"),
            "pasado mañana 8:00 vuelo": ("Mon 14/12 08:00", "once", [], "vuelo"),
        }
        for frase, esperado in casos.items():
            self.assertEqual(parse(frase), esperado, frase)

    def test_relativos(self):
        self.assertEqual(parse("en 2 horas revisar el horno")[0], "Sat 12/12 17:40")
        self.assertEqual(parse("en 20 min sacar la pizza")[0], "Sat 12/12 16:00")

    def test_repeticiones(self):
        self.assertEqual(parse("todos los lunes 9:00 reunión")[1:3], ("weekly", [0]))
        self.assertEqual(parse("cada martes y jueves a las 6pm yoga")[1:3], ("weekly", [1, 3]))
        self.assertEqual(parse("de lunes a viernes 7:30 vitamina")[1], "weekdays")
        self.assertEqual(parse("todos los días 22:00 tomar agua")[1], "daily")

    def test_el_mensaje_no_arrastra_el_recuerdame(self):
        self.assertEqual(parse("recuérdame hoy a las 20:15 apagar el horno")[3], "apagar el horno")
        self.assertEqual(parse("avísame mañana 8:00 de llamar a mamá")[3], "llamar a mamá")

    def test_un_dia_de_la_semana_que_ya_paso_hoy_pasa_a_la_siguiente_semana(self):
        self.assertEqual(parse("sábado 14:00 partido")[0], "Sat 19/12 14:00")
        self.assertEqual(parse("sábado 17:00 partido")[0], "Sat 12/12 17:00")  # todavía es hoy

    def test_errores_claros(self):
        for frase, trozo in (("llamar al banco", "dime cuándo"), ("mañana 9:30", "qué recordar"), ("", "escribe"), ("el 31/02 9:00 algo", "no existe")):
            with self.assertRaises(ValueError) as cm:
                when.parse_when(frase, NOW)
            self.assertIn(trozo, str(cm.exception), frase)
        with self.assertRaises(ValueError):
            when.parse_when("2026-12-01 10:00 algo viejo", NOW)  # esa fecha ya pasó

    def test_sin_hora_pregunta_en_vez_de_inventarla(self):
        for frase in ("mañana comprar pan", "el 20 de diciembre cena", "todos los lunes gimnasio"):
            with self.assertRaises(when.NeedsInfo) as cm:
                when.parse_when(frase, NOW)
            self.assertIn("a qué hora", str(cm.exception), frase)


class Mostrar(unittest.TestCase):
    def test_fecha_y_hora_legibles(self):
        ts = lambda *a: datetime(*a).timestamp()  # noqa: E731
        self.assertEqual(when.when_parts(ts(2026, 12, 12, 18, 30), NOW), ("Hoy", "18:30", "sáb 12 dic"))
        self.assertEqual(when.when_parts(ts(2026, 12, 13, 9, 0), NOW), ("Mañana", "09:00", "dom 13 dic"))
        self.assertEqual(when.when_parts(ts(2026, 12, 16, 9, 0), NOW)[0], "Miércoles")
        self.assertEqual(when.when_parts(ts(2026, 12, 28, 9, 0), NOW)[0], "Lun 28 dic")
        self.assertEqual(when.when_parts(ts(2027, 1, 3, 12, 0), NOW)[0], "Dom 3 ene 2027")
        self.assertEqual(when.when_text(ts(2026, 12, 12, 18, 30), NOW), "hoy a las 18:30")
        self.assertEqual(when.when_text(ts(2026, 12, 13, 9, 0), NOW), "mañana a las 09:00")
        self.assertEqual(when.when_text(ts(2026, 12, 17, 9, 0), NOW), "el jue 17 dic a las 09:00")


class Aislado(unittest.TestCase):
    """Los recordatorios y los temporizadores de las pruebas viven en una carpeta temporal y no se lanza systemd."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._saved = (tools.STATE, tools._run_unit, notes.REMS, notes.NOTES)
        tools.STATE = self.tmp / "timers.json"
        tools._run_unit = lambda *a, **k: None
        notes.REMS, notes.NOTES = self.tmp / "rem.json", self.tmp / "notes.json"
        self.stopped = []
        self._sh = tools.subprocess.run
        tools.subprocess.run = lambda cmd, *a, **k: self.stopped.append(cmd) or type("R", (), {"stdout": "", "returncode": 0})()

    def tearDown(self):
        tools.STATE, tools._run_unit, notes.REMS, notes.NOTES = self._saved
        tools.subprocess.run = self._sh
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)


class Separados(Aislado):
    def test_un_recordatorio_no_es_un_temporizador(self):
        tools.timer_add(600, "pasta")
        target = datetime.now() + timedelta(hours=3)
        ts = tools.reminder_add_at(target, "llamar al banco")
        self.assertAlmostEqual(ts, target.timestamp(), delta=1)
        self.assertEqual([t["message"] for t in tools.timers_active()], ["pasta"])                  # Timers: solo cuenta atrás
        self.assertEqual([t["message"] for t in tools.timers_active("reminder")], ["llamar al banco"])
        self.assertEqual(len(tools.timers_active(None)), 2)

    def test_la_hora_guardada_es_la_pedida_sin_perder_segundos(self):
        target = (datetime.now() + timedelta(days=1)).replace(hour=9, minute=30, second=0, microsecond=0)
        tools.reminder_add_at(target, "x")
        self.assertEqual(datetime.fromtimestamp(tools.timers_active("reminder")[0]["fire_at"]), target)

    def _pending_hours(self):
        return [datetime.fromtimestamp(i["when"]).strftime("%d/%m %H:%M") for i in reminders.pending()]

    def test_posponer_el_que_nombras_y_el_ultimo_que_sono(self):
        self.addCleanup(setattr, reminders, "LAST", reminders.LAST)
        reminders.LAST = self.tmp / "last.json"                                  # nunca el archivo real
        now = datetime.now().replace(second=0, microsecond=0)
        t1 = now + timedelta(hours=3)
        reminders.add_from_text(f"{t1:%Y-%m-%d %H:%M} llamar al banco")          # temporizador interno
        reminders.add_from_text(f"{t1:%Y-%m-%d %H:%M} comprar pan")
        what, ts = reminders.snooze(10, "banco")
        self.assertEqual(what, "llamar al banco")
        self.assertEqual(datetime.fromtimestamp(ts), t1 + timedelta(minutes=10))
        self.assertEqual(len(reminders.pending()), 2)                            # se movió, no se duplicó
        with self.assertRaises(ValueError):
            reminders.snooze(10, "no existe")
        with self.assertRaises(ValueError):                                      # sin nada que posponer
            reminders.snooze(10)
        reminders.remember_fired("sacar la basura")
        what, ts = reminders.snooze(15)                                          # «pospón eso»: el último que sonó
        self.assertEqual(what, "sacar la basura")
        self.assertAlmostEqual(ts, (datetime.now() + timedelta(minutes=15)).timestamp(), delta=5)

    def test_posponer_uno_que_se_repite_no_toca_la_serie(self):
        notes.add_reminder("gimnasio", "07:00", "daily")
        item = [i for i in reminders.pending() if i["repeat"]][0]
        reminders.shift(item, 20)
        self.assertEqual(len(notes.active_reminders()), 1)                       # la serie sigue
        self.assertEqual(len([i for i in reminders.pending() if not i["repeat"]]), 1)  # y hay un aviso único nuevo

    def test_mover_hora_y_dia(self):
        now = datetime.now().replace(second=0, microsecond=0)
        day = (now + timedelta(days=2)).date()
        reminders.add_from_text(f"{day:%Y-%m-%d} 10:00 renovar el seguro")
        what, ts = reminders.move("seguro", "18:30")
        self.assertEqual(datetime.fromtimestamp(ts), datetime(day.year, day.month, day.day, 18, 30))
        later = day + timedelta(days=1)
        what, ts = reminders.move("seguro", None, later.isoformat())            # solo el día: conserva la hora
        self.assertEqual(datetime.fromtimestamp(ts), datetime(later.year, later.month, later.day, 18, 30))
        with self.assertRaises(ValueError):
            reminders.move("seguro", None, "2020-01-01")                         # pasado
        notes.add_reminder("vitaminas", "08:00", "daily")
        what, ts = reminders.move("vitaminas", "09:15")                          # se repite: cambia la hora de la serie
        self.assertEqual(notes.active_reminders()[0]["time"], "09:15")
        with self.assertRaises(ValueError):
            reminders.move("vitaminas", None, None)

    def test_la_voz_pospone_y_mueve_sin_inventar(self):
        now = datetime.now().replace(second=0, microsecond=0) + timedelta(hours=5)
        reminders.add_from_text(f"{now:%Y-%m-%d %H:%M} dentista")
        self.assertTrue(tools.reminder_tool("snooze", text="dentista").startswith("Error: faltan los minutos"))
        self.assertTrue(tools.reminder_tool("snooze", text="dentista", minutes=10).startswith("Pospuesto"))
        self.assertTrue(tools.reminder_tool("move", text="dentista").startswith("Error: falta la nueva hora"))
        self.assertTrue(tools.reminder_tool("move", text="dentista", time="23:00").startswith("Cambiado"))
        self.assertTrue(tools.reminder_tool("snooze", text="fantasma", minutes=5).startswith("Error"))

    def test_falta_la_hora_abre_la_tarjeta_en_pantalla(self):
        seen = []
        old, tools.need_info_hook = tools.need_info_hook, seen.append
        try:
            tools.reminder_tool("add", text="llamar al banco", date="2026-12-20")
            tools.set_reminder_at("2026-12-20 09:00", "pagar la luz", False)
            tools.reminder_tool("add", text="gimnasio", time="08:00", repeat="weekly")  # falla por los días: no es la tarjeta de la hora
        finally:
            tools.need_info_hook = old
        self.assertEqual([(i["kind"], i["text"]) for i in seen], [("reminder", "llamar al banco"), ("reminder", "pagar la luz")])
        self.assertEqual(seen[0]["date"], "2026-12-20")                         # lo que ya se sabe viaja con la pregunta
        self.assertEqual(reminders.pending(), [])                                # y no se creó nada

    def test_la_frase_de_la_tarjeta_se_entiende(self):
        for info, day, esperado in (({"text": "pagar la luz"}, "mañana", ("once", "pagar la luz")),
                                    ({"text": "llamar", "date": "2099-01-05"}, None, ("once", "llamar")),
                                    ({"text": "vitaminas", "repeat": "daily"}, None, ("daily", "vitaminas")),
                                    ({"text": "stand up", "repeat": "weekdays"}, None, ("weekdays", "stand up")),
                                    ({"text": "gimnasio", "repeat": "weekly", "days": ["lunes", "jueves"]}, None, ("weekly", "gimnasio"))):
            p = when.parse_when(reminders.phrase_for(info, day, "18:30"), NOW)
            self.assertEqual((p["repeat"], p["message"]), esperado, info)
            self.assertEqual(p["when"].strftime("%H:%M"), "18:30")

    def test_la_herramienta_no_crea_con_datos_supuestos(self):
        target = datetime.now() + timedelta(days=2)
        out = tools.set_reminder_at(f"{target:%Y-%m-%d %H:%M}", "renovar el seguro", False)  # el modelo supuso la hora
        self.assertTrue(out.startswith("Error"))
        self.assertEqual(tools.timers_active("reminder"), [])
        self.assertTrue(tools.reminder_tool("add", text="llamar al banco", date="2026-12-20").startswith("Error: falta la hora"))
        self.assertTrue(tools.reminder_tool("add", text="gimnasio", time="08:00", repeat="weekly").startswith("Error: faltan los días"))

    def test_la_herramienta_de_voz_crea_un_recordatorio_con_su_fecha(self):
        target = datetime.now() + timedelta(days=2)
        out = tools.set_reminder_at(f"{target:%Y-%m-%d %H:%M}", "renovar el seguro", True)
        self.assertIn("Recordatorio creado", out)
        self.assertNotIn(" en ", out)  # se dice la fecha y la hora, no una cuenta atrás
        self.assertEqual(tools.timers_active(), [])
        listado = tools.list_timers()
        self.assertIn("Recordatorio: renovar el seguro", listado)
        self.assertNotIn("(en ", listado.split("renovar el seguro")[1])

    def test_el_tipo_se_conserva_al_sonar(self):
        tools.reminder_add_at(datetime.now() + timedelta(hours=1), "a")
        unit = tools.timers_active("reminder")[0]["unit"]
        self.assertEqual(tools.timer_kind(unit), "reminder")
        tools.timer_add(60, "b")
        self.assertEqual(tools.timer_kind(tools.timers_active()[0]["unit"]), "timer")
        self.assertEqual(tools.timer_kind("asistente-que-no-existe"), "timer")


class Unificados(Aislado):
    def test_una_lista_con_los_de_fecha_y_los_que_se_repiten(self):
        reminders.add_from_text("mañana 9:30 llamar al banco")
        reminders.add_from_text("todos los lunes 8:00 gimnasio")
        reminders.add_from_text("hoy 23:59 apagar luces") if datetime.now().hour < 23 else None
        items = reminders.pending()
        textos = [i["text"] for i in items]
        self.assertIn("llamar al banco", textos)
        self.assertIn("gimnasio", textos)
        self.assertEqual([i["when"] for i in items], sorted(i["when"] for i in items))   # por orden de hora
        gim = next(i for i in items if i["text"] == "gimnasio")
        self.assertEqual((gim["src"], gim["repeat"]), ("notes", "cada lunes a las 08:00"))
        banco = next(i for i in items if i["text"] == "llamar al banco")
        self.assertEqual((banco["src"], banco["repeat"]), ("timer", ""))

    def test_cancelar_cada_tipo(self):
        reminders.add_from_text("mañana 9:30 llamar al banco")
        reminders.add_from_text("todos los lunes 8:00 gimnasio")
        for item in reminders.pending():
            reminders.cancel(item)
        self.assertEqual(reminders.pending(), [])

    def test_frase_que_no_se_entiende_no_crea_nada(self):
        with self.assertRaises(ValueError):
            reminders.add_from_text("llamar al banco")
        self.assertEqual(reminders.pending(), [])


class Pestana(Aislado):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            raise unittest.SkipTest("falta PySide6")
        cls.app = QApplication.instance() or QApplication([])

    def spin(self, secs=0.1):
        t0 = time.time()
        while time.time() - t0 < secs:
            self.app.processEvents()
            time.sleep(0.01)

    def test_el_panel_enseña_fecha_y_hora_y_avisa_al_sonar(self):
        from nova.ui.reminders_panel import RemindersPanel
        panel = RemindersPanel()
        panel.show()
        self.spin()
        from PySide6.QtWidgets import QLabel

        def textos():
            out = []
            for label in panel.findChildren(QLabel):
                try:
                    out.append(label.text())
                except RuntimeError:  # una etiqueta que se está borrando justo ahora
                    pass
            return " | ".join(out)
        self.assertIn("Sin recordatorios", textos())
        panel.input.line.setText("mañana 9:30 llamar al banco")
        self.spin()
        self.assertIn("Sonará mañana a las 09:30", panel.preview.text())
        panel.add("mañana 9:30 llamar al banco")
        self.spin()
        t = textos()
        self.assertIn("09:30", t)
        self.assertIn("Mañana", t)
        self.assertIn("llamar al banco", t)
        self.assertNotIn("restante", t)  # nada de cuenta atrás
        panel.add("llamar al banco otra vez")  # sin cuándo: no crea nada y lo explica
        self.assertIn("Dime cuándo", panel.preview.text())
        self.assertEqual(len(reminders.pending()), 1)
        # al cancelar desaparece
        reminders.cancel(reminders.pending()[0])
        panel.refresh(force=True)
        self.assertIn("Sin recordatorios", textos())

    def test_la_ventana_agrupa_las_paginas_parecidas_y_no_mezcla_timers_con_recordatorios(self):
        from nova.ui.gui import AssistantWindow, QtUI

        class E:
            assistant = speaker = None
            def __getattr__(self, n): return lambda *a, **k: None
        w = AssistantWindow(QtUI(), E())
        self.addCleanup(lambda: (w.hide(), w.deleteLater()))
        w.show()
        self.spin(0.5)
        self.assertEqual([name for _, name in w.TABS], ["Chat", "Tiempo", "Sistema", "Personal", "Archivos"])   # la barra de abajo: pocos grupos grandes
        self.assertEqual([[p for p in hub.panels] for hub in w.hubs], [[w.timers, w.reminders], [w.control, w.watch], [w.notes, w.memory], [w.sendfiles, w.received]])
        reminders.add_from_text("mañana 9:30 llamar al banco")
        tools.timer_add(300, "té")
        w.timers.refresh()
        w.reminders.refresh(force=True)
        self.assertEqual(len(tools.timers_active()), 1)           # el temporizador, solo él, en Timers
        self.assertEqual(len(reminders.pending()), 1)             # el recordatorio, solo él, en Recordatorios
        self.assertEqual(w.hub_time.bar.badges, {0: 1, 1: 1})     # cada página con su número…
        self.assertEqual(w.tabs.badges.get(1), 2)                 # …y el grupo, con el total
        w.show_panel(w.reminders)                                 # ir a una página concreta elige el grupo y la página
        self.assertEqual((w.stack.currentIndex(), w.tabs.cur, w.hub_time.current_panel()), (1, 1, w.reminders))
        w.show_panel(w.memory)
        self.assertEqual((w.stack.currentIndex(), w.tabs.cur, w.hub_personal.current_panel()), (3, 3, w.memory))
        w.show_panel(w.received)                                  # «Archivos» es su propio grupo, con Enviar y Recibidos
        self.assertEqual((w.stack.currentIndex(), w.tabs.cur, w.hub_files.current_panel()), (4, 4, w.received))


class Aviso(unittest.TestCase):
    """Cómo se programa en systemd: un recordatorio a la HORA de pared (así una suspensión no lo retrasa); un temporizador, en segundos."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._saved = (tools.STATE, tools.sh)
        tools.STATE = self.tmp / "timers.json"
        self.cmds = []
        tools.sh = lambda cmd, *a, **k: self.cmds.append(cmd)

    def tearDown(self):
        tools.STATE, tools.sh = self._saved
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_recordatorio_a_la_hora_de_pared_y_temporizador_en_segundos(self):
        target = (datetime.now() + timedelta(days=1)).replace(hour=9, minute=30, second=0, microsecond=0)
        tools.reminder_add_at(target, "llamar al banco")
        tools.timer_add(120, "pasta")
        rem, tim = self.cmds
        self.assertIn(f"--on-calendar={target:%Y-%m-%d %H:%M:%S}", rem)
        self.assertFalse([a for a in rem if a.startswith("--on-active")])
        self.assertTrue([a for a in tim if a.startswith("--on-active=")])
        self.assertFalse([a for a in tim if a.startswith("--on-calendar")])

    def test_al_reabrir_nova_se_reprograma_a_la_misma_hora(self):
        target = datetime.now() + timedelta(hours=5)
        tools.reminder_add_at(target, "x")
        self.cmds.clear()
        saved = tools.subprocess.run
        tools.subprocess.run = lambda cmd, *a, **k: type("R", (), {"stdout": "inactive", "returncode": 3})()  # systemd las perdió (reinicio)
        try:
            tools.restore_timers()
        finally:
            tools.subprocess.run = saved
        self.assertEqual(len(self.cmds), 1)
        self.assertIn(f"--on-calendar={target.replace(microsecond=0):%Y-%m-%d %H:%M:%S}", self.cmds[0])


class Grupos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            raise unittest.SkipTest("falta PySide6")
        cls.app = QApplication.instance() or QApplication([])

    def test_selector_y_totales(self):
        from PySide6.QtWidgets import QLabel

        from nova.ui.hubs import Hub
        a, b = QLabel("a"), QLabel("b")
        hub = Hub([("timer", "Uno", a), ("bell", "Dos", b)])
        hub.resize(400, 300)
        hub.show()
        cambios, totales = [], []
        hub.bar.changed.connect(cambios.append)
        hub.count.connect(totales.append)
        self.assertIs(hub.current_panel(), a)
        hub.bar.select(1)
        self.assertIs(hub.current_panel(), b)
        self.assertEqual(cambios, [1])
        hub.show_panel(a)                      # ir a una página por código no dispara «changed»
        self.assertEqual((hub.bar.cur, hub.current_panel(), cambios), (0, a, [1]))
        hub.set_badge(a, 2)
        hub.set_badge(b, 3)
        self.assertEqual(totales, [2, 5])
        hub.bar.select(5)                      # un índice que no existe no hace nada
        self.assertEqual(hub.bar.cur, 0)


if __name__ == "__main__":
    unittest.main()
