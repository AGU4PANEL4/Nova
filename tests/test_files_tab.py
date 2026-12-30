#!/usr/bin/env python3
"""La pestaña «Archivos» de Nova (Enviar / Recibidos) y los archivos recibidos del celular:  python -m unittest tests.test_files_tab"""
import contextlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.companion import files
from tests.test_companion import Entorno


class Recibidos(Entorno):
    """files.received / trash / delete_received, sobre carpetas de mentira."""

    def put(self, name, data=b"x", age=0):
        p = files.inbox() / name
        p.write_bytes(data)
        if age:
            os.utime(p, (time.time() - age, time.time() - age))
        return p

    def test_lista_lo_mas_nuevo_primero_e_ignora_lo_oculto(self):
        self.put("viejo.txt", age=500)
        self.put("nuevo.txt", age=5)
        self.put(".oculto", age=1)
        (files.inbox() / "subcarpeta").mkdir()
        got = files.received()
        self.assertEqual([f["name"] for f in got], ["nuevo.txt", "viejo.txt"])
        self.assertTrue(all(Path(f["path"]).is_file() and f["size"] == 1 for f in got))

    def test_borrar_va_a_la_papelera_si_la_hay(self):
        p = self.put("a.txt")
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            p.unlink()                                                # lo que haría gio trash
            return mock.Mock(returncode=0)
        self.assertEqual(files.delete_received(p, run=run, which=lambda n: f"/usr/bin/{n}" if n == "gio" else None), "papelera")
        self.assertEqual(calls, [["gio", "trash", str(p)]])

    def test_sin_papelera_se_borra_de_verdad(self):
        p = self.put("a.txt")
        self.assertEqual(files.delete_received(p, which=lambda n: None), "borrado")
        self.assertFalse(p.exists())

    def test_si_la_papelera_falla_se_borra_igual(self):
        p = self.put("a.txt")
        self.assertEqual(files.delete_received(p, run=lambda *a, **k: mock.Mock(returncode=1), which=lambda n: "/usr/bin/" + n), "borrado")
        self.assertFalse(p.exists())

    def test_solo_se_borra_lo_de_la_carpeta_de_entrada(self):
        fuera = Path(tempfile.mkdtemp()) / "importante.txt"
        fuera.write_text("no tocar")
        with self.assertRaises(ValueError):
            files.delete_received(fuera, which=lambda n: None)
        self.assertTrue(fuera.exists())
        outbox_file = files.outbox() / "para-el-celular.txt"
        outbox_file.write_text("1")
        with self.assertRaises(ValueError):                           # tampoco lo que está esperando en la carpeta de salida
            files.delete_received(outbox_file, which=lambda n: None)
        link = files.inbox() / "enlace"
        link.symlink_to(fuera)
        with self.assertRaises(ValueError):                           # ni un enlace que apunte fuera
            files.delete_received(link, which=lambda n: None)
        self.assertTrue(fuera.exists())
        with self.assertRaises(ValueError):                           # ni algo que no existe
            files.delete_received(files.inbox() / "nada.txt", which=lambda n: None)


class Pestana(Entorno):
    """Los dos paneles, dentro de Qt «offscreen»."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        from nova.ui import transfer_panels as tp
        self.tp = tp
        self.prefs = {}
        patcher = mock.patch.multiple("nova.ui.uiprefs", get=lambda k, d=None: self.prefs.get(k, d), set=lambda **kw: self.prefs.update(kw))
        patcher.start()
        self.addCleanup(patcher.stop)
        sync = lambda fn, cb: cb((True, fn()))  # noqa: E731 - el trabajo «en segundo plano» corre en el acto
        patcher = mock.patch.object(tp, "run_bg", sync)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.said = []

    def spin(self, secs=0.1):
        t0 = time.time()
        while time.time() - t0 < secs:
            self.app.processEvents()
            time.sleep(0.01)

    def panel(self, cls, *a):
        w = cls(*a)
        w.toast.connect(self.said.append)
        w.resize(440, 640)
        self.addCleanup(lambda: (w.hide(), w.deleteLater()))
        return w

    def put(self, name, data=b"hola", age=0):
        p = files.inbox() / name
        p.write_bytes(data)
        if age:
            os.utime(p, (time.time() - age, time.time() - age))
        return p

    def texts(self, panel):
        from PySide6.QtWidgets import QLabel
        return [l.text() for w in panel.items for l in w.findChildren(QLabel)]

    # ---------------- Recibidos
    def test_recibidos_vacio_explica_como_llenarlo(self):
        w = self.panel(self.tp.ReceivedPanel)
        w.show()
        self.spin()
        self.assertEqual(w.pill.text, "0 archivos")
        self.assertFalse(w.clear_btn.isVisible())
        self.assertTrue(any("Compartir" in t for t in self.texts(w)))

    def test_recibidos_muestra_lo_nuevo_primero_con_su_tamano(self):
        self.put("viejo.pdf", b"x" * 2048, age=7200)
        self.put("foto.jpg", b"y" * 10, age=30)
        w = self.panel(self.tp.ReceivedPanel)
        w.show()
        self.spin()
        names = [t for t in self.texts(w) if t in ("viejo.pdf", "foto.jpg")]
        self.assertEqual(names, ["foto.jpg", "viejo.pdf"])
        joined = " | ".join(self.texts(w))
        self.assertIn("2 KB", joined)
        self.assertIn("hace 2 h", joined)
        self.assertEqual(w.pill.text, "2 archivos")
        self.assertTrue(w.clear_btn.isVisible())

    def test_lo_nuevo_se_marca_y_el_contador_se_pone_a_cero_al_mirarlo(self):
        self.prefs["files_seen"] = time.time() - 600
        self.put("antes.txt", age=3600)                               # recibido antes de la última visita
        self.put("ahora.txt", age=5)                                  # después
        self.assertEqual(self.tp.ReceivedPanel.unseen(), 1)
        w = self.panel(self.tp.ReceivedPanel)
        counts = []
        w.count.connect(counts.append)
        w.show()
        self.spin()
        news = [t for t in self.texts(w) if "nuevo" in t]
        self.assertEqual(len(news), 1)
        self.assertEqual(counts[-1], 0)
        self.assertEqual(self.tp.ReceivedPanel.unseen(), 0)           # ya lo has visto
        w.hide()

    def test_abrir_y_ver_carpeta(self):
        p = self.put("informe.pdf")
        w = self.panel(self.tp.ReceivedPanel)
        opened, shown = [], []
        with mock.patch.object(files, "open_path", opened.append), mock.patch.object(files, "show_in_folder", shown.append):
            w.open_file(str(p))
            w.show_folder(str(p))
        self.assertEqual((opened, shown), ([str(p)], [str(p)]))

    def test_borrar_uno_con_papelera_es_de_un_clic(self):
        a, b = self.put("a.txt"), self.put("b.txt")
        w = self.panel(self.tp.ReceivedPanel)
        w.show()
        self.spin()
        with mock.patch.object(files, "trash_available", return_value=True), \
                mock.patch.object(files, "delete_received", side_effect=lambda p: Path(p).unlink() or "papelera") as d:
            w.delete_one(str(a))
        d.assert_called_once()
        self.assertFalse(a.exists())
        self.assertTrue(b.exists())
        self.assertIn("Enviado a la papelera: a.txt", self.said[-1])
        self.assertEqual(w.pill.text, "1 archivo")                    # la lista se actualiza sola

    def test_borrar_sin_papelera_pide_confirmar(self):
        a = self.put("a.txt")
        w = self.panel(self.tp.ReceivedPanel)
        w.show()
        self.spin()
        with mock.patch.object(files, "trash_available", return_value=False), mock.patch.object(files, "trash", side_effect=lambda p, **k: Path(p).unlink() or "borrado"):
            w.delete_one(str(a))
            self.assertTrue(a.exists())                               # la primera pulsación solo avisa
            self.assertIn("para siempre", self.said[-1])
            w.delete_one(str(a))
            self.assertFalse(a.exists())
        self.assertIn("Borrado: a.txt", self.said[-1])

    def test_borrar_todo_pide_una_segunda_pulsacion(self):
        for n in ("a.txt", "b.txt", "c.txt"):
            self.put(n)
        w = self.panel(self.tp.ReceivedPanel)
        w.show()
        self.spin()
        with mock.patch.object(files, "trash_available", return_value=True), mock.patch.object(files, "trash", side_effect=lambda p, **k: Path(p).unlink() or "papelera"):
            w.clear_all()
            self.assertEqual(len(files.received()), 3)                # aún no
            self.assertEqual(w.clear_btn.label, "¿Seguro?")             # pide la segunda pulsación
            w.clear_all()
        self.assertEqual(files.received(), [])
        self.assertIn("Quité 3 archivos", self.said[-1])
        self.assertEqual(w.clear_btn.label, "Borrar todo")
        self.assertFalse(w.clear_btn.isVisible())

    def test_la_confirmacion_caduca(self):
        self.put("a.txt")
        w = self.panel(self.tp.ReceivedPanel)
        w.show()
        self.spin()
        w.clear_all()
        self.assertEqual(w._armed, "todo")
        w._disarm()
        self.assertEqual((w._armed, w.clear_btn.label), (None, "Borrar todo"))
        w.clear_all()
        w.hide()
        self.assertIsNone(w._armed)                                   # al salir de la página tampoco queda nada armado

    # ---------------- Enviar
    def test_enviar_manda_y_avisa(self):
        a = Path(tempfile.mkdtemp()) / "foto.png"
        a.write_bytes(b"png")
        w = self.panel(self.tp.SendPanel, lambda: True)
        w.show()
        self.spin()
        with mock.patch("nova.notify.phone.notify"):
            w.send([str(a)])
        self.assertEqual([f["name"] for f in files.listing()], ["foto.png"])
        self.assertIn("📱 Enviado al celular: foto.png", self.said[-1])
        self.assertEqual(w.pill.text, "1 esperando")
        self.assertTrue(any("foto.png" == t for t in self.texts(w)))

    def test_enviar_con_el_servidor_apagado_avisa(self):
        a = Path(tempfile.mkdtemp()) / "x.txt"
        a.write_text("1")
        w = self.panel(self.tp.SendPanel, lambda: False)
        w.show()
        with mock.patch("nova.notify.phone.notify"):
            w.send([str(a)])
        self.assertIn("apagado", self.said[-1])
        self.assertFalse(w.warn.isHidden())

    def test_enviar_algo_que_no_es_un_archivo_se_explica(self):
        w = self.panel(self.tp.SendPanel)
        w.send([tempfile.mkdtemp()])                                  # una carpeta
        self.assertIn("✘", self.said[-1])
        self.assertEqual(files.listing(), [])

    def test_quitar_de_lo_que_espera(self):
        (files.outbox() / "a.txt").write_text("1")
        (files.outbox() / "b.txt").write_text("1")
        w = self.panel(self.tp.SendPanel)
        w.show()
        self.spin()
        self.assertEqual(w.pill.text, "2 esperando")
        w.remove("a.txt")
        self.assertEqual([f["name"] for f in files.listing()], ["b.txt"])
        self.assertIn("Quité «a.txt»", self.said[-1])
        self.assertEqual(w.pill.text, "1 esperando")

    def test_elegir_archivos_y_cancelar(self):
        w = self.panel(self.tp.SendPanel)
        with mock.patch.object(self.tp.QFileDialog, "getOpenFileNames", return_value=([], "")), mock.patch.object(w, "send") as send:
            w.pick()
        send.assert_not_called()
        with mock.patch.object(self.tp.QFileDialog, "getOpenFileNames", return_value=(["/tmp/a.png"], "")), mock.patch.object(w, "send") as send:
            w.pick()
        send.assert_called_once_with(["/tmp/a.png"])

    def test_arrastrar_sobre_la_zona_manda_solo_archivos_locales(self):
        from PySide6.QtCore import QMimeData, QPoint, QPointF, QUrl, Qt
        from PySide6.QtGui import QDragEnterEvent, QDropEvent
        w = self.panel(self.tp.SendPanel)
        got = []
        w.drop.dropped.connect(got.append)

        def drop(urls):
            mime = QMimeData()
            mime.setUrls(urls)
            enter = QDragEnterEvent(QPoint(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            w.drop.dragEnterEvent(enter)
            w.drop.dropEvent(QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
            return enter.isAccepted()
        self.assertTrue(drop([QUrl.fromLocalFile("/tmp/a.png"), QUrl.fromLocalFile("/tmp/b.pdf")]))
        self.assertEqual(got, [["/tmp/a.png", "/tmp/b.pdf"]])
        self.assertFalse(drop([QUrl("https://ejemplo.com/a.png")]))
        self.assertEqual(len(got), 1)

    def test_las_dos_paginas_caben_en_la_ventana_estrecha(self):
        """La ventana de Nova mide 440 px: ninguna página puede pedir más (fallo real: un botón de confirmación largo la ensanchaba)."""
        for cls, args in ((self.tp.SendPanel, (lambda: True,)), (self.tp.ReceivedPanel, ())):
            for n in range(3):
                self.put(f"documento con un nombre bastante largo número {n}.pdf") if cls is self.tp.ReceivedPanel else None
            w = self.panel(cls, *args)
            w.show()
            self.spin()
            self.assertLessEqual(w.minimumSizeHint().width(), 412, cls.__name__)

    # ---------------- utilidades
    def test_tamanos_y_tiempos(self):
        s, a = self.tp.size_text, self.tp.ago
        self.assertEqual((s(0), s(1023), s(1024), s(1536), s(5 * 1024 * 1024), s(3 * 1024 ** 3)), ("0 B", "1023 B", "1 KB", "1.5 KB", "5 MB", "3 GB"))
        now = 10_000
        self.assertEqual((a(now - 5, now), a(now - 120, now), a(now - 7300, now), a(now - 200000, now)), ("ahora mismo", "hace 2 min", "hace 2 h", "hace 2 d"))

    def test_cada_tipo_tiene_su_color_y_siempre_algo_que_poner(self):
        k = self.tp.kind_of
        self.assertEqual(k("foto.JPG"), ("JPG", "pink"))
        self.assertEqual(k("informe.pdf"), ("PDF", "blue"))
        self.assertEqual(k("a.mp3"), ("MP3", "green"))
        self.assertEqual(k("a.zip"), ("ZIP", "peach"))
        self.assertEqual(k("sinextension"), ("ARCH", "mauve"))
        self.assertEqual(k("a.extensionlarguisima")[0], "EXTE")

    def test_el_texto_de_enviado(self):
        P = Path
        t = self.tp.sent_text
        self.assertEqual(t([P("a.png")], []), "📱 Enviado al celular: a.png")
        self.assertIn("(3 archivos)", t([P("a"), P("b"), P("c")], []))
        self.assertIn("apagado", t([P("a")], [], companion_up=False))
        self.assertIn("✘ x", t([P("a")], ["x"]))
        self.assertTrue(t([], []).startswith("✘ No pude"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
