"""Vigía: «Entendido» quita una cumplida de la lista (web y del equipo) y el panel lo refleja."""
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.features import watches
from nova.system import sysmon


def fired_web(topic="Capítulo nuevo", summary="Ya salió el capítulo 6"):
    w, _ = watches.create(topic, "capitulo 6 estreno", "ya está disponible")
    data = watches._load()
    for x in data["watches"]:
        if x["id"] == w["id"]:
            x.update(status="fired", fired_at=time.time() - 120, summary=summary)
    watches._save(data)
    return w["id"]


def fired_equipo(label="termine la descarga", summary="La descarga terminó"):
    data = sysmon._load()
    wid = os.urandom(4).hex()
    data["watches"].append({"id": wid, "kind": "download_done", "value": None, "target": "", "label": label, "created": time.time() - 500,
                            "expires": time.time() + 9999, "next": 0, "hits": 1, "status": "fired", "fired_at": time.time() - 60, "summary": summary})
    sysmon._save(data)
    return wid


def active_equipo(label="batería baja de 20 %"):
    data = sysmon._load()
    wid = os.urandom(4).hex()
    data["watches"].append({"id": wid, "kind": "battery_below", "value": 20, "target": "", "label": label, "created": time.time(),
                            "expires": time.time() + 99999, "next": 0, "hits": 0, "status": "active"})
    sysmon._save(data)
    return wid


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.saved = (watches.PATH, sysmon.PATH)
        watches.PATH, sysmon.PATH = Path(self.tmp.name) / "watches.json", Path(self.tmp.name) / "sysmon.json"
        self.addCleanup(lambda: (setattr(watches, "PATH", self.saved[0]), setattr(sysmon, "PATH", self.saved[1])))


class WebWatches(Base):
    def test_acknowledging_hides_the_fired_watch_everywhere(self):
        wid = fired_web()
        self.assertEqual((len(watches.recent_fired()), watches.count_unseen()), (1, 1))
        self.assertIn("CUMPLIDA", watches.listing())
        self.assertTrue(watches.acknowledge(wid))
        self.assertEqual((watches.recent_fired(), watches.count_unseen()), ([], 0))
        self.assertNotIn("CUMPLIDA", watches.listing())                                 # ni el modelo ni el resumen la mencionan ya
        self.assertEqual(watches.count_active(), 0)

    def test_acknowledge_only_applies_to_fired_ones_and_is_idempotent(self):
        w, _ = watches.create("Algo", "algo", "pase algo")
        self.assertFalse(watches.acknowledge(w["id"]))                                   # una activa no se «entiende»: se cancela
        self.assertEqual(watches.count_active(), 1)
        self.assertFalse(watches.acknowledge("no-existe"))
        wid = fired_web("Otro", "listo")
        self.assertTrue(watches.acknowledge(wid))
        self.assertFalse(watches.acknowledge(wid))

    def test_acknowledge_all(self):
        fired_web("Uno", "a")
        fired_web("Dos", "b")
        self.assertEqual(watches.acknowledge_all(), 2)
        self.assertEqual(watches.acknowledge_all(), 0)
        self.assertEqual(watches.count_unseen(), 0)


class EquipoWatches(Base):
    def test_acknowledge_and_cancel_by_id(self):
        done, act = fired_equipo(), active_equipo()
        self.assertEqual((sysmon.count_unseen(), sysmon.count_active()), (1, 1))
        self.assertFalse(sysmon.cancel_id(done))                                         # una cumplida no se cancela: se marca Entendido
        self.assertTrue(sysmon.acknowledge(done))
        self.assertEqual(sysmon.count_unseen(), 0)
        self.assertFalse(sysmon.acknowledge(act))
        self.assertTrue(sysmon.cancel_id(act))
        self.assertEqual(sysmon.count_active(), 0)
        self.assertNotIn("descarga", sysmon.listing())

    def test_acknowledge_all(self):
        fired_equipo("a")
        fired_equipo("b")
        self.assertEqual(sysmon.acknowledge_all(), 2)
        self.assertEqual(sysmon.count_unseen(), 0)


class Panel(Base):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def panel(self):
        from nova.ui import panels
        p = panels.WatchPanel()
        p.resize(380, 600)
        p.show()
        self.counts = []
        p.count.connect(self.counts.append)
        p.toasts = []
        p.toast.connect(p.toasts.append)
        p.refresh(force=True)
        self.app.processEvents()
        self.addCleanup(p.deleteLater)
        return p

    def buttons(self, p, text):
        from nova.ui.ui_kit import ChipButton
        return [b for b in p.findChildren(ChipButton) if b.label == text and b.isVisible()]

    def test_every_fired_watch_has_an_understood_button_and_it_removes_only_that_one(self):
        fired_web("Capítulo")
        fired_equipo()
        p = self.panel()
        self.assertEqual(len(self.buttons(p, "Entendido")), 2)
        self.assertEqual(p.total(), 2)
        self.buttons(p, "Entendido")[0].click()
        self.app.processEvents()
        self.assertEqual(len(self.buttons(p, "Entendido")), 1)
        self.assertEqual(self.counts[-1], 1)                                             # el badge de la pestaña baja
        self.buttons(p, "Entendido")[0].click()
        self.assertEqual((len(self.buttons(p, "Entendido")), self.counts[-1]), (0, 0))

    def test_understood_all_appears_only_with_more_than_one_and_clears_everything(self):
        fired_web("Uno")
        p = self.panel()
        self.assertEqual(self.buttons(p, "Entendido todas"), [])
        fired_equipo()
        p.refresh(force=True)
        self.app.processEvents()
        self.assertEqual(len(self.buttons(p, "Entendido todas")), 1)
        self.buttons(p, "Entendido todas")[0].click()
        self.app.processEvents()
        self.assertEqual(self.buttons(p, "Entendido"), [])
        self.assertEqual(p.total(), 0)
        self.assertTrue(any("quité" in t for t in p.toasts))

    def test_equipment_watches_are_listed_and_can_be_cancelled(self):
        active_equipo("batería baja de 20 %")
        p = self.panel()
        self.assertEqual(sysmon.count_active(), 1)
        from nova.ui.ui_kit import IconButton
        xs = [b for b in p.findChildren(IconButton) if b.icon_name == "close" and b.isVisible()]
        self.assertEqual(len(xs), 1)
        xs[0].click()
        self.assertEqual(sysmon.count_active(), 0)
        self.assertTrue(any("Dejé de vigilar" in t for t in p.toasts))

    def test_the_badge_counts_active_plus_unseen_so_a_new_completion_is_noticed(self):
        w, _ = watches.create("Algo", "algo", "pase algo")
        fired_web("Cumplida")
        active_equipo()
        from nova.ui import panels
        self.assertEqual(panels.WatchPanel.total(), 3)                                   # 1 activa web + 1 cumplida + 1 activa del equipo

    def test_empty_state_returns_once_everything_is_understood(self):
        fired_web()
        p = self.panel()
        self.buttons(p, "Entendido")[0].click()
        self.app.processEvents()
        texts = " ".join(l.text() for l in p.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel))
        self.assertIn("No vigilo nada todavía", texts)


if __name__ == "__main__":
    unittest.main()
