#!/usr/bin/env python3
"""Pruebas de la agenda .ics (agenda.py): lectura, repeticiones, zonas horarias, frases y avisos:  python -m tests.test_agenda"""
import os
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from nova.features import agenda

ICS = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:single@x
DTSTART;TZID=America/Bogota:20261118T150000
DTEND;TZID=America/Bogota:20261118T160000
SUMMARY:Reunión con Juan
LOCATION:Sala 2\\, piso 3
END:VEVENT
BEGIN:VEVENT
UID:utc@x
DTSTART:20261118T230000Z
DTEND:20261119T000000Z
SUMMARY:Llamada con proveedor (UTC)
END:VEVENT
BEGIN:VEVENT
UID:allday@x
DTSTART;VALUE=DATE:20261119
DTEND;VALUE=DATE:20261120
SUMMARY:Feriado
END:VEVENT
BEGIN:VEVENT
UID:standup@x
DTSTART:20261102T090000
DTEND:20261102T091500
RRULE:FREQ=WEEKLY;BYDAY=MO,WE
EXDATE:20261118T090000
SUMMARY:Standup
END:VEVENT
BEGIN:VEVENT
UID:standup@x
RECURRENCE-ID:20261125T090000
DTSTART:20261125T103000
DTEND:20261125T104500
SUMMARY:Standup (movido)
END:VEVENT
BEGIN:VEVENT
UID:monthly2tue@x
DTSTART:20261001T180000
DTEND:20261001T190000
RRULE:FREQ=MONTHLY;BYDAY=2TU
SUMMARY:Club de lectura
END:VEVENT
BEGIN:VEVENT
UID:rent@x
DTSTART;VALUE=DATE:20260115
RRULE:FREQ=MONTHLY;BYMONTHDAY=15;UNTIL=20261215
SUMMARY:Pagar arriendo
END:VEVENT
BEGIN:VEVENT
UID:bday@x
DTSTART;VALUE=DATE:19900305
RRULE:FREQ=YEARLY
SUMMARY:Cumpleaños de Ana
END:VEVENT
BEGIN:VEVENT
UID:daily3@x
DTSTART:20261116T070000
DTEND:20261116T073000
RRULE:FREQ=DAILY;COUNT=3
SUMMARY:Vitamina
END:VEVENT
BEGIN:VEVENT
UID:cancel@x
DTSTART:20261118T170000
DTEND:20261118T180000
STATUS:CANCELLED
SUMMARY:Cancelado
END:VEVENT
BEGIN:VEVENT
UID:fold@x
DTSTART:20261120T100000
DTEND:20261120T110000
SUMMARY:Planificación trimestral con un nombre muy largo que el archivo
  parte en dos líneas
END:VEVENT
END:VCALENDAR
"""


class Base(unittest.TestCase):
    def setUp(self):
        self._tz = os.environ.get("TZ")
        os.environ["TZ"] = "America/Bogota"
        time.tzset()
        self._env = (os.environ.get("ICS_URL"), os.environ.get("ICS_ALERT_MIN"), agenda.ALERTS_PATH)
        os.environ["ICS_URL"], os.environ["ICS_ALERT_MIN"] = "calendario.ics", "10"
        agenda.ALERTS_PATH = Path(tempfile.mkdtemp()) / "alerts.json"
        agenda.clear_cache()
        self.fetch = lambda src: ICS
        self.now = datetime(2026, 11, 18, 12, 0).timestamp()      # miércoles 18, mediodía en Bogotá

    def tearDown(self):
        for k, v in zip(("ICS_URL", "ICS_ALERT_MIN"), self._env):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        agenda.ALERTS_PATH = self._env[2]
        agenda.clear_cache()
        if self._tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = self._tz
        time.tzset()

    def day(self, d):
        s, e = agenda._day_bounds(d)
        return agenda.events_between(s, e, self.now, self.fetch)

    def names(self, d):
        return [(ev.start.strftime("%H:%M"), ev.summary) for ev in self.day(d)]


class Parsing(Base):
    def test_single_utc_allday_and_cancelled(self):
        evs = self.day(date(2026, 11, 18))
        self.assertEqual([(e.start.strftime("%H:%M"), e.summary) for e in evs],
                         [("07:00", "Vitamina"), ("15:00", "Reunión con Juan"), ("18:00", "Llamada con proveedor (UTC)")])  # 23:00Z = 18:00 Bogotá; el cancelado no sale
        meeting = evs[1]
        self.assertEqual(meeting.location, "Sala 2, piso 3")                                              # \, desescapado
        self.assertEqual(meeting.end - meeting.start, timedelta(hours=1))
        all_day = self.day(date(2026, 11, 19))
        self.assertEqual([(e.summary, e.all_day) for e in all_day], [("Feriado", True)])

    def test_timezone_conversion_respects_the_system_zone(self):
        os.environ["TZ"] = "Europe/Madrid"
        time.tzset()
        agenda.clear_cache()
        evs = agenda.events_between(datetime(2026, 11, 18).astimezone(), datetime(2026, 11, 19).astimezone(), self.now, self.fetch)
        meeting = next(e for e in evs if e.summary == "Reunión con Juan")
        self.assertEqual(meeting.start.strftime("%H:%M"), "21:00")                                        # 15:00 Bogotá = 21:00 Madrid

    def test_folded_lines_and_unknown_garbage_are_survived(self):
        agenda.clear_cache()
        text = ICS.replace("END:VCALENDAR", "BEGIN:VEVENT\nDTSTART:no-es-fecha\nSUMMARY:roto\nEND:VEVENT\nBASURA\nEND:VCALENDAR")
        self.fetch = lambda src: text
        names = [n for _, n in self.names(date(2026, 11, 20))]
        self.assertIn("Planificación trimestral con un nombre muy largo que el archivo parte en dos líneas", names)
        self.assertNotIn("roto", names)


class Recurrence(Base):
    def test_weekly_byday_with_exdate_and_moved_instance(self):
        self.assertEqual(self.names(date(2026, 11, 16)), [("07:00", "Vitamina"), ("09:00", "Standup")])    # lunes
        self.assertNotIn("Standup", [n for _, n in self.names(date(2026, 11, 18))])                        # miércoles excluido (EXDATE)
        self.assertNotIn("Standup", [n for _, n in self.names(date(2026, 11, 17))])                        # martes: no toca
        self.assertEqual([x for x in self.names(date(2026, 11, 23))], [("09:00", "Standup")])
        self.assertEqual(self.names(date(2026, 11, 25)), [("10:30", "Standup (movido)")])                  # el miércoles 25 se movió

    def test_monthly_nth_weekday_and_monthday_with_until(self):
        self.assertEqual(self.names(date(2026, 11, 10)), [("18:00", "Club de lectura")])                   # segundo martes de noviembre
        self.assertNotIn("Club de lectura", [n for _, n in self.names(date(2026, 11, 17))])
        self.assertEqual(self.names(date(2026, 12, 8)), [("18:00", "Club de lectura")])
        self.assertEqual([n for _, n in self.names(date(2026, 11, 15))], ["Pagar arriendo"])
        self.assertEqual([n for _, n in self.names(date(2026, 12, 15))], ["Pagar arriendo"])              # UNTIL es inclusivo: el 15/12 todavía cuenta
        self.assertEqual([n for _, n in self.names(date(2027, 1, 15))], [])

    def test_yearly_and_count(self):
        self.assertEqual([n for _, n in self.names(date(2027, 3, 5))], ["Cumpleaños de Ana"])
        self.assertEqual([n for _, n in self.names(date(2026, 3, 5))], ["Cumpleaños de Ana"])
        self.assertEqual([n for _, n in self.names(date(2026, 11, 17))].count("Vitamina"), 1)
        self.assertEqual([n for _, n in self.names(date(2026, 11, 18))].count("Vitamina"), 1)
        self.assertEqual([n for _, n in self.names(date(2026, 11, 19))].count("Vitamina"), 0)              # COUNT=3: 16, 17 y 18

    def test_interval_and_biweekly(self):
        text = ICS.replace("BEGIN:VEVENT\nUID:single@x", "BEGIN:VEVENT\nUID:bi@x\nDTSTART:20261102T080000\nDTEND:20261102T083000\nRRULE:FREQ=WEEKLY;INTERVAL=2\nSUMMARY:Quincenal\nEND:VEVENT\nBEGIN:VEVENT\nUID:single@x", 1)
        self.fetch = lambda src: text
        got = {d: [n for _, n in self.names(d)] for d in (date(2026, 11, 2), date(2026, 11, 9), date(2026, 11, 16), date(2026, 11, 30))}
        self.assertIn("Quincenal", got[date(2026, 11, 2)])
        self.assertNotIn("Quincenal", got[date(2026, 11, 9)])
        self.assertIn("Quincenal", got[date(2026, 11, 16)])
        self.assertIn("Quincenal", got[date(2026, 11, 30)])

    def test_last_friday_and_day_31_skips_short_months(self):
        text = ICS.replace("BEGIN:VEVENT\nUID:single@x", "BEGIN:VEVENT\nUID:lf@x\nDTSTART:20261001T120000\nRRULE:FREQ=MONTHLY;BYDAY=-1FR\nSUMMARY:Ultimo viernes\nEND:VEVENT\nBEGIN:VEVENT\nUID:d31@x\nDTSTART:20261031T120000\nRRULE:FREQ=MONTHLY;BYMONTHDAY=31\nSUMMARY:Treinta y uno\nEND:VEVENT\nBEGIN:VEVENT\nUID:single@x", 1)
        self.fetch = lambda src: text
        self.assertIn("Ultimo viernes", [n for _, n in self.names(date(2026, 11, 27))])
        self.assertIn("Treinta y uno", [n for _, n in self.names(date(2026, 12, 31))])
        self.assertNotIn("Treinta y uno", [n for _, n in self.names(date(2026, 11, 30))])                 # noviembre no tiene 31

    def test_a_far_future_window_does_not_hang(self):
        t0 = time.time()
        agenda.events_between(datetime(2040, 1, 1).astimezone(), datetime(2040, 1, 8).astimezone(), self.now, self.fetch)
        self.assertLess(time.time() - t0, 2)


class Phrases(Base):
    def test_today_tomorrow_week_next(self):
        self.assertEqual(agenda.day_text(date(2026, 11, 18), self.now, self.fetch),
                         "Hoy tienes 3 eventos: a las 7:00: Vitamina; a las 15:00: Reunión con Juan, en Sala 2, piso 3; a las 18:00: Llamada con proveedor (UTC).")
        self.assertEqual(agenda.day_text(date(2026, 11, 19), self.now, self.fetch), "Mañana tienes 1 evento: todo el día: Feriado.")
        self.assertEqual(agenda.day_text(date(2026, 11, 22), self.now, self.fetch), "No tienes eventos el domingo 22.")
        self.assertIn("En los próximos 7 días tienes", agenda.week_text(self.now, self.fetch))
        self.assertEqual(agenda.next_text(self.now, self.fetch), "Tu próximo evento es Reunión con Juan hoy, a las 15:00, en Sala 2, piso 3.")

    def test_next_skips_all_day_and_finished_events(self):
        late = datetime(2026, 11, 18, 19, 0).timestamp()                          # ya pasaron todos los de hoy; mañana solo hay uno de todo el día
        text = agenda.next_text(late, self.fetch)
        self.assertTrue(text.startswith("Tu próximo evento es Planificación trimestral"), text)
        self.assertTrue(text.endswith("pasado mañana, a las 10:00."), text)

    def test_answer_dispatch_and_not_configured(self):
        os.environ["ICS_URL"] = ""
        self.assertEqual(agenda.answer("today", self.now), agenda.NOT_CONFIGURED)
        self.assertEqual(agenda.brief_text(self.now), "")

    def test_brief_text(self):
        old = agenda._read_source
        agenda._read_source = lambda src: ICS
        try:
            self.assertIn("En tu calendario hoy: a las 7:00: Vitamina; a las 15:00: Reunión con Juan", agenda.brief_text(self.now))
        finally:
            agenda._read_source = old


class Loading(Base):
    def test_cache_and_stale_on_failure(self):
        calls = []

        def fetch(src):
            calls.append(src)
            return ICS
        agenda.load(self.now, fetcher=fetch)
        agenda.load(self.now + 60, fetcher=fetch)
        self.assertEqual(len(calls), 1)                                          # dentro del TTL: no se vuelve a descargar
        agenda.load(self.now + agenda.CACHE_TTL + 5, fetcher=fetch)
        self.assertEqual(len(calls), 2)

        def broken(src):
            raise OSError("sin red")
        self.assertTrue(agenda.load(self.now + 3 * agenda.CACHE_TTL, fetcher=broken))      # falla la red: se usa lo último que se leyó

    def test_first_load_failure_is_a_readable_error(self):
        def broken(src):
            raise OSError("sin red")
        with self.assertRaisesRegex(agenda.AgendaError, "No pude leer tu calendario: sin red"):
            agenda.load(self.now, fetcher=broken)

    def test_local_file_webcal_and_several_sources(self):
        p = Path(tempfile.mkdtemp()) / "mi.ics"
        p.write_text(ICS, encoding="utf-8")
        agenda.clear_cache()
        os.environ["ICS_URL"] = f"{p}, webcal://ejemplo.com/cal.ics"
        seen = []
        real = agenda._read_source

        def fake(src):
            seen.append(src)
            return real(src) if not src.startswith("webcal") else ICS.replace("Reunión con Juan", "Otro calendario")
        agenda._read_source = fake
        try:
            names = [e.summary for e in agenda.events_between(*agenda._day_bounds(date(2026, 11, 18)), self.now)]
        finally:
            agenda._read_source = real
        self.assertEqual(len(seen), 2)
        self.assertIn("Reunión con Juan", names)
        self.assertIn("Otro calendario", names)


class AlertTests(Base):
    def alerts(self):
        self.sent = []
        return agenda.Alerts(lambda k, t: self.sent.append(t))

    def test_alert_once_within_the_window(self):
        a = self.alerts()
        t = datetime(2026, 11, 18, 14, 40).timestamp()                           # 20 min antes: aún no
        self.assertEqual(a.check(t, self.fetch), [])
        t = datetime(2026, 11, 18, 14, 51).timestamp()                           # 9 min antes
        self.assertEqual(a.check(t, self.fetch), ["Reunión con Juan, en 9 minutos (Sala 2, piso 3)."])
        self.assertEqual(a.check(t + 60, self.fetch), [])                        # no se repite
        self.assertEqual(len(self.sent), 1)

    def test_not_repeated_after_restart_and_all_day_events_never_alert(self):
        a = self.alerts()
        a.check(datetime(2026, 11, 18, 14, 55).timestamp(), self.fetch)
        b = self.alerts()                                                        # Nova reinició
        self.assertEqual(b.check(datetime(2026, 11, 18, 14, 56).timestamp(), self.fetch), [])
        c = self.alerts()
        self.assertEqual(c.check(datetime(2026, 11, 19, 0, 1).timestamp(), self.fetch), [])   # «Feriado» es de todo el día

    def test_alert_now_and_disabled_or_unconfigured(self):
        a = self.alerts()
        self.assertEqual(a.check(datetime(2026, 11, 18, 15, 0, 20).timestamp(), self.fetch), ["Reunión con Juan, ahora (Sala 2, piso 3)."])
        os.environ["ICS_ALERT_MIN"] = "0"
        self.assertEqual(self.alerts().check(datetime(2026, 11, 18, 17, 55).timestamp(), self.fetch), [])
        os.environ["ICS_ALERT_MIN"] = "10"
        os.environ["ICS_URL"] = ""
        self.assertEqual(self.alerts().check(datetime(2026, 11, 18, 17, 55).timestamp(), self.fetch), [])

    def test_alert_minutes_are_clamped(self):
        os.environ["ICS_ALERT_MIN"] = "999"
        self.assertEqual(agenda.alert_minutes(), 120)
        os.environ["ICS_ALERT_MIN"] = "abc"
        self.assertEqual(agenda.alert_minutes(), 10)


class Integration(Base):
    """Frases, herramienta, resumen y motor."""

    def setUp(self):
        super().setUp()
        from nova.ai import intents
        self.intents = intents
        self._read = agenda._read_source
        agenda._read_source = lambda src: ICS

    def tearDown(self):
        agenda._read_source = self._read
        super().tearDown()

    def run_phrase(self, text):
        job = self.intents.resolve(text)
        return None if job is None else job(lambda s: None)

    def test_phrases_answer_from_the_calendar(self):
        real = agenda.answer
        agenda.answer = lambda what, now=None: real(what, self.now)                  # congela «hoy» en el 18/11 a mediodía
        try:
            self.assertIn("Hoy tienes 3 eventos", self.run_phrase("qué eventos tengo hoy"))
            self.assertEqual(self.run_phrase("qué tengo mañana"), "Mañana tienes 1 evento: todo el día: Feriado.")
            self.assertIn("Tu próximo evento es Reunión con Juan hoy", self.run_phrase("cuál es mi próxima reunión"))
            self.assertIn("En los próximos 7 días", self.run_phrase("mi agenda de la semana"))
            self.assertIn("Mañana tienes", self.run_phrase("tengo algo mañana"))
        finally:
            agenda.answer = real

    def test_without_a_calendar_it_explains_how_but_does_not_hijack_vague_phrases(self):
        os.environ["ICS_URL"] = ""
        self.assertEqual(self.run_phrase("cuál es mi próxima reunión"), agenda.NOT_CONFIGURED)
        self.assertEqual(self.run_phrase("qué eventos tengo hoy"), agenda.NOT_CONFIGURED)
        self.assertIsNone(self.run_phrase("qué tengo mañana"))                       # puede ser un recordatorio o una nota: lo decide el modelo
        self.assertIsNone(self.run_phrase("qué tengo que comprar"))

    def test_tool(self):
        from nova.ai import tools
        os.environ["ICS_URL"] = ""
        self.assertEqual(tools.agenda_query("today"), agenda.NOT_CONFIGURED)
        self.assertIn("agenda_query", tools.UNTRUSTED)                                # los títulos vienen de fuera: no mandan órdenes

    def test_morning_brief_includes_the_calendar(self):
        from nova.features import briefing
        text = briefing.briefing(datetime(2026, 11, 18, 8, 0))
        self.assertIn("En tu calendario hoy: a las 7:00: Vitamina", text)

    def test_engine_speaks_the_alert(self):
        from nova.core import engine
        from types import SimpleNamespace as NS
        notes = []
        e = engine.Engine(NS(history=[], providers=[]), None, ui=NS(notice=notes.append, toast=lambda t: None, emotion=lambda x: None), speak=False)
        e.on_agenda_event("alert", "Reunión con Juan, en 10 minutos (Sala 2).")
        self.assertEqual(notes, ["📅 Reunión con Juan, en 10 minutos (Sala 2)."])


class SettingsCard(Base):
    def setUp(self):
        super().setUp()
        try:
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("sin PySide6")
        self.app = QApplication.instance() or QApplication([])
        from nova.core import envfile
        from nova.ui import settings_ui
        self.ui, self.envfile = settings_ui, envfile
        self._path = envfile.PATH
        envfile.PATH = Path(tempfile.mkdtemp()) / ".env"
        envfile.PATH.write_text("", encoding="utf-8")
        os.environ["ICS_URL"] = ""
        self._read = agenda._read_source

    def tearDown(self):
        agenda._read_source = self._read
        self.envfile.PATH = self._path
        super().tearDown()

    def wait(self, sec, pred):
        end = time.time() + sec
        while time.time() < end and not pred():
            self.app.processEvents()
            time.sleep(0.01)

    def test_good_link_is_tested_then_saved(self):
        agenda._read_source = lambda src: ICS
        sec = self.ui.AgendaSection()
        sec.input.setText("https://ejemplo.com/cal.ics")
        sec.minutes.setCurrentIndex(sec.minutes.findData(15))
        self.assertTrue(sec.dirty())
        done = []
        sec.apply(done.append)
        self.wait(5, lambda: done)
        self.assertEqual(done, [True])
        self.assertIn("Calendario leído", sec.status.text())
        self.assertEqual((os.environ["ICS_URL"], os.environ["ICS_ALERT_MIN"]), ("https://ejemplo.com/cal.ics", "15"))
        self.assertFalse(sec.dirty())

    def test_bad_link_is_reported_and_not_saved(self):
        def broken(src):
            raise OSError("404")
        agenda._read_source = broken
        sec = self.ui.AgendaSection()
        sec.input.setText("https://ejemplo.com/roto.ics")
        done = []
        sec.apply(done.append)
        self.wait(5, lambda: done)
        self.assertEqual(done, [False])
        self.assertIn("No pude leer tu calendario", sec.status.text())
        self.assertEqual(os.environ.get("ICS_URL"), "")                              # sigue como estaba
        self.assertTrue(sec.dirty())

    def test_empty_removes_the_calendar_and_the_link_is_masked(self):
        sec = self.ui.AgendaSection()
        self.assertEqual(sec.input.echoMode(), self.ui.QLineEdit.PasswordEchoOnEdit)
        os.environ["ICS_URL"] = "https://ejemplo.com/cal.ics"
        sec._saved = ("https://ejemplo.com/cal.ics", 10)
        sec.input.setText("")
        done = []
        sec.apply(done.append)
        self.assertEqual((done, os.environ["ICS_URL"]), ([True], ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
