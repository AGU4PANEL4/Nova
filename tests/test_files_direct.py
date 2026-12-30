#!/usr/bin/env python3
"""Archivos directos entre PC y celular: avisar/abrir al recibir, enviar varios, menú «Abrir con»:  python -m unittest tests.test_files_direct"""
import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.companion import cli, files
from tests.test_companion import Entorno, Servidor


class TTY(io.StringIO):
    def isatty(self):
        return True


class FakeProc:
    def __init__(self, out="", rc=None):
        self.stdout = io.StringIO(out)
        self._rc = rc

    def wait(self, timeout=None):
        if self._rc is None:
            raise subprocess.TimeoutExpired("notify-send", timeout)
        return self._rc


class Recorder:
    """Un «Popen» de mentira que apunta qué se habría ejecutado."""

    def __init__(self, procs=None):
        self.calls, self.procs = [], list(procs or [])

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        return self.procs.pop(0) if self.procs else FakeProc("", 0)


def which_all(name):
    return f"/usr/bin/{name}"


def which_none(name):
    return None


class Avisar(unittest.TestCase):
    P = Path("/tmp/Nova-del-celular/foto.jpg")

    def test_nada_no_hace_nada(self):
        rec = Recorder()
        self.assertEqual(files.announce(self.P, mode="nada", spawn=rec, which=which_all), "nada")
        self.assertEqual(rec.calls, [])

    def test_abrir_abre_el_archivo_y_avisa(self):
        rec = Recorder()
        self.assertEqual(files.announce(self.P, "Pixel", mode="abrir", spawn=rec, which=which_all), "abrir")
        self.assertEqual(rec.calls[0], ["xdg-open", str(self.P)])
        self.assertEqual(rec.calls[1][0], "notify-send")
        self.assertIn("Pixel te envió «foto.jpg»", rec.calls[1][-1])

    def test_carpeta_selecciona_el_archivo_si_el_gestor_lo_permite(self):
        rec, runs = Recorder(), []
        run = lambda cmd, **kw: runs.append(cmd) or subprocess.CompletedProcess(cmd, 0)  # noqa: E731
        self.assertEqual(files.announce(self.P, mode="carpeta", spawn=rec, run=run, which=which_all), "carpeta")
        self.assertIn("org.freedesktop.FileManager1.ShowItems", runs[0])
        self.assertTrue(any("foto.jpg" in a for a in runs[0]))
        self.assertNotIn(["xdg-open", str(self.P.parent)], rec.calls)                   # con ShowItems no hace falta abrir la carpeta a secas

    def test_carpeta_sin_dbus_abre_solo_la_carpeta(self):
        rec = Recorder()
        files.announce(self.P, mode="carpeta", spawn=rec, run=lambda *a, **k: subprocess.CompletedProcess(a, 1), which=which_all)
        self.assertIn(["xdg-open", str(self.P.parent)], rec.calls)

    def test_aviso_con_botones_abrir_y_ver_carpeta(self):
        rec = Recorder([FakeProc("", None)])
        out = files.announce(self.P, "Pixel", mode="aviso", spawn=rec, which=which_all, background=False)
        self.assertEqual(out, "aviso")
        cmd = rec.calls[0]
        self.assertEqual(cmd[0], "notify-send")
        self.assertIn("open=Abrir", cmd)
        self.assertIn("dir=Ver carpeta", cmd)
        self.assertIn("Pixel te envió «foto.jpg»", cmd[-1])

    def test_notify_send_antiguo_sin_botones_avisa_igual(self):
        rec = Recorder([FakeProc("", 1)])                                               # sale con error: no entiende -A
        self.assertEqual(files.announce(self.P, mode="aviso", spawn=rec, which=which_all), "aviso-simple")
        self.assertEqual(len(rec.calls), 2)
        self.assertNotIn("-A", rec.calls[1])

    def test_sin_notify_send_no_falla(self):
        self.assertEqual(files.announce(self.P, mode="aviso", spawn=Recorder(), which=which_none), "sin-notificador")

    def test_el_boton_que_se_pulsa_hace_lo_suyo(self):
        for action, expect in (("open", ["xdg-open", str(self.P)]), ("dir", ["xdg-open", str(self.P.parent)])):
            rec = Recorder()
            files._wait_action(FakeProc(action + "\n"), self.P, spawn=rec, run=lambda *a, **k: subprocess.CompletedProcess(a, 1), which=which_all)
            self.assertEqual(rec.calls, [expect])
        rec = Recorder()
        self.assertIsNone(files._wait_action(FakeProc(""), self.P, spawn=rec, which=which_all))   # cerró la notificación sin pulsar nada
        self.assertEqual(rec.calls, [])

    def test_nunca_lanza(self):
        def boom(*a, **k):
            raise OSError("no hay nada")
        self.assertEqual(files.announce(self.P, mode="abrir", spawn=boom, which=which_all), "error")

    def test_modo_raro_cae_en_aviso(self):
        rec = Recorder([FakeProc("", None)])
        self.assertEqual(files.announce(self.P, mode="explotar", spawn=rec, which=which_all, background=False), "aviso")

    def test_el_modo_sale_de_la_configuracion(self):
        from nova.core import config
        old = config.COMPANION_ON_RECEIVE
        self.addCleanup(setattr, config, "COMPANION_ON_RECEIVE", old)
        config.COMPANION_ON_RECEIVE = "nada"
        self.assertEqual(files.announce(self.P, spawn=Recorder(), which=which_all), "nada")


class ConfigModo(unittest.TestCase):
    def test_valores_validos_y_por_defecto(self):
        import importlib
        from nova.core import config
        for raw, want in (("abrir", "abrir"), (" CARPETA ", "carpeta"), ("nada", "nada"), ("loquesea", "aviso"), ("", "aviso")):
            with mock.patch.dict(os.environ, {"COMPANION_ON_RECEIVE": raw}):
                importlib.reload(config)
                self.assertEqual(config.COMPANION_ON_RECEIVE, want, raw)
        importlib.reload(config)


class RecibirDelCelular(Servidor):
    def test_al_subir_un_archivo_se_avisa_en_el_escritorio_despues_de_contestar(self):
        seen = []
        with mock.patch.object(files, "announce", side_effect=lambda p, device="": seen.append((Path(p).name, device))):
            status, data, _ = self.call("POST", "/api/files?name=foto.jpg", raw=b"datos", token=self.token,
                                        headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(status, 201)
        self.assertEqual(data["name"], "foto.jpg")
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], "foto.jpg")
        self.assertTrue(seen[0][1])                                                     # con el nombre del celular


class EnviarVarios(Entorno):
    def run_send(self, paths, tty=False):
        out = TTY() if tty else io.StringIO()
        toasts = []
        with mock.patch.object(cli, "_toast", side_effect=toasts.append), mock.patch("nova.notify.phone.notify") as push, contextlib.redirect_stdout(out):
            code = cli.run_send(paths)
        return code, out.getvalue(), toasts, push

    def make(self, name, data=b"x"):
        p = Path(tempfile.mkdtemp()) / name
        p.write_bytes(data)
        self.addCleanup(lambda: p.exists() and p.unlink())
        return p

    def test_varios_archivos(self):
        a, b = self.make("a.txt"), self.make("b.pdf")
        code, out, toasts, push = self.run_send([a, b], tty=True)
        self.assertEqual(code, 0)
        self.assertIn("a.txt", out)
        self.assertIn("b.pdf", out)
        self.assertEqual(sorted(f["name"] for f in files.listing()), ["a.txt", "b.pdf"])
        self.assertEqual(toasts, [])                                                    # en una terminal no hace falta aviso de escritorio
        push.assert_called_once()
        self.assertEqual(push.call_args.args[0], "manual")

    def test_uno_falla_y_el_otro_se_manda(self):
        good = self.make("ok.txt")
        code, out, _, _ = self.run_send([good, "/no/existe.bin"])
        self.assertEqual(code, 1)
        self.assertIn("✔ Enviado al celular: ok.txt", out)
        self.assertIn("✘", out)

    def test_desde_el_gestor_de_archivos_el_resultado_sale_como_aviso(self):
        code, _, toasts, _ = self.run_send([self.make("foto.png")], tty=False)
        self.assertEqual(code, 0)
        self.assertEqual(len(toasts), 1)
        self.assertIn("foto.png", toasts[0])
        _, _, toasts, _ = self.run_send(["/no/existe.png"], tty=False)
        self.assertIn("No pude enviar", toasts[0])

    def test_acepta_un_solo_texto(self):
        code, out, _, _ = self.run_send(str(self.make("solo.txt")))
        self.assertEqual(code, 0)
        self.assertIn("solo.txt", out)

    def test_si_el_aviso_por_ntfy_falla_el_envio_sigue_bien(self):
        with mock.patch("nova.notify.phone.notify", side_effect=RuntimeError("sin red")), contextlib.redirect_stdout(TTY()):
            self.assertEqual(cli.run_send([self.make("a.txt")]), 0)


class MenuAbrirCon(Entorno):
    def setUp(self):
        super().setUp()
        self.home = tempfile.mkdtemp()
        patcher = mock.patch.object(Path, "home", return_value=Path(self.home))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.entry = Path(self.home) / ".local/share/applications" / cli.SEND_ENTRY

    def run_menu(self, action):
        out = io.StringIO()
        with mock.patch("shutil.which", return_value=None), contextlib.redirect_stdout(out):
            code = cli.run_send_menu(action)
        return code, out.getvalue()

    def test_activar_y_quitar(self):
        self.assertIn("desactivado", self.run_menu("status")[1])
        code, out = self.run_menu("on")
        self.assertEqual(code, 0)
        text = self.entry.read_text()
        self.assertIn("[Desktop Entry]", text)
        self.assertIn("Name=Enviar al celular (Nova)", text)
        self.assertRegex(text, r'Exec="[^"]+run\.sh" --send-to-phone %F')
        self.assertIn("NoDisplay=true", text)
        self.assertIn("application/pdf", text)
        self.assertIn("image/jpeg", text)
        self.assertIn("application/octet-stream", text)
        self.assertIn("activado", self.run_menu("status")[1])
        self.assertEqual(self.run_menu("off")[0], 0)
        self.assertFalse(self.entry.exists())
        self.assertEqual(self.run_menu("off")[0], 0)                                  # quitarlo dos veces no da error

    def test_orden_no_valida(self):
        self.assertEqual(self.run_menu("explotar")[0], 1)
        self.assertFalse(self.entry.exists())


class PantallaArchivos(Entorno):
    """Arrastrar archivos a Ajustes y elegir qué hacer al recibir (Qt «offscreen»)."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        from nova.companion import service
        from nova.core import config, envfile
        from nova.ui import settings_ui as su
        self.su, self.config = su, config
        self.written, self.said = {}, []
        saved = (service.is_installed, envfile.set_values, su.run_bg, config.COMPANION_ON_RECEIVE)
        service.is_installed = lambda: False
        envfile.set_values = lambda d: self.written.update(d)
        su.run_bg = lambda fn, done: done((True, fn()))
        self.addCleanup(lambda: (setattr(service, "is_installed", saved[0]), setattr(envfile, "set_values", saved[1]),
                                 setattr(su, "run_bg", saved[2]), setattr(config, "COMPANION_ON_RECEIVE", saved[3])))

        class Eng:
            companion = None

            def companion_enable(self, on):
                return True, ""
        self.sec = su.CompanionSection(Eng())
        self.addCleanup(self.sec.deleteLater)
        self.sec.say = lambda text, kind="": self.said.append((text, kind))
        self.sent = []
        patcher = mock.patch("nova.companion.cli.send_files", side_effect=lambda paths: self.sent.append(list(paths)) or ([Path(p) for p in paths], []))
        patcher.start()
        self.addCleanup(patcher.stop)

    def drop(self, paths):
        from PySide6.QtCore import QMimeData, QPoint, QPointF, QUrl, Qt
        from PySide6.QtGui import QDragEnterEvent, QDropEvent
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) if p.startswith("/") else QUrl(p) for p in paths])
        enter = QDragEnterEvent(QPoint(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        self.sec.drop.dragEnterEvent(enter)
        self.dropped = enter.isAccepted()
        self.sec.drop.dropEvent(QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))



    def test_avisa_si_el_servidor_del_celular_esta_apagado(self):
        with mock.patch("nova.companion.server.is_running", return_value=False):
            self.sec.send_files(["/tmp/a.jpg"])
        self.assertIn("servidor del celular está apagado", self.said[-1][0])
        with mock.patch("nova.companion.server.is_running", return_value=True):
            self.sec.send_files(["/tmp/a.jpg"])
        self.assertNotIn("apagado", self.said[-1][0])
        self.assertEqual(self.said[-1][1], "ok")

    def test_un_error_se_explica(self):
        with mock.patch("nova.companion.cli.send_files", return_value=([], ["/x/y.bin: no existe el archivo /x/y.bin"])):
            self.sec.send_files(["/x/y.bin"])
        self.assertIn("✘", self.said[-1][0])
        self.assertEqual(self.said[-1][1], "err")


    def test_selector_de_que_hacer_al_recibir(self):
        combo = self.sec.on_receive
        self.assertEqual([combo.itemData(i) for i in range(combo.count())], ["aviso", "abrir", "carpeta", "nada"])
        self.assertEqual(combo.currentData(), self.config.COMPANION_ON_RECEIVE)
        combo.setCurrentIndex(1)
        combo.activated.emit(1)
        self.assertEqual(self.written, {"COMPANION_ON_RECEIVE": "abrir"})
        self.assertEqual(self.config.COMPANION_ON_RECEIVE, "abrir")

    def test_empieza_con_el_valor_guardado(self):
        self.config.COMPANION_ON_RECEIVE = "carpeta"
        sec = self.su.CompanionSection(None)
        self.addCleanup(sec.deleteLater)
        self.assertEqual(sec.on_receive.currentData(), "carpeta")


if __name__ == "__main__":
    unittest.main(verbosity=2)
