#!/usr/bin/env python3
"""Pruebas del convertidor de archivos (nova/system/convert.py), la herramienta de voz y la ventana:  python -m tests.test_convert

Todo con archivos de mentira en una carpeta temporal. Lo que necesita LibreOffice, poppler, pypdf o msoffcrypto se salta si no está instalado."""
import ast
import io
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image

from nova.system import convert
from nova.ui.convert_style import PHONE

ROOT = Path(__file__).resolve().parent.parent
NET_MODULES = {"requests", "urllib", "urllib3", "http", "httpx", "aiohttp", "socket", "ftplib", "smtplib", "websocket", "websockets", "openai"}


def imports_of(path):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    return names


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self._cache = os.environ.get("XDG_CACHE_HOME")
        os.environ["XDG_CACHE_HOME"] = str(self.dir / "cache")  # el perfil de LibreOffice de las pruebas no mezcla el tuyo
        self.work = self.dir / "w"
        self.work.mkdir()

    def tearDown(self):
        if self._cache is None:
            os.environ.pop("XDG_CACHE_HOME", None)
        else:
            os.environ["XDG_CACHE_HOME"] = self._cache
        shutil.rmtree(self.dir, ignore_errors=True)

    def img(self, name, mode="RGB", color=(0, 0, 255), size=(40, 30)):
        p = self.work / name
        Image.new(mode, size, color).save(p)
        return p

    def pdf(self, name="doc.pdf", pages=2, password=None):
        from pypdf import PdfWriter
        w = PdfWriter()
        for _ in range(pages):
            w.add_blank_page(200, 200)
        if password:
            w.encrypt(password, algorithm="AES-256")
        p = self.work / name
        with open(p, "wb") as f:
            w.write(f)
        return p

    def leftovers(self):
        base = Path(convert._private_tmp())
        return [p for p in base.glob("nova-convertir-*")]


class Privacidad(unittest.TestCase):
    def test_no_usa_red(self):
        for f in ("nova/system/convert.py", "nova/ui/convert_dialog.py"):
            self.assertFalse(imports_of(ROOT / f) & NET_MODULES, f"{f} no debe importar nada de red")

    def test_no_escribe_la_contrasena_en_ningun_sitio(self):
        for f in ("nova/system/convert.py", "nova/ui/convert_dialog.py"):
            text = (ROOT / f).read_text(encoding="utf-8")
            self.assertNotIn("print(", text)
            self.assertNotIn("logging", text)
            self.assertNotIn("eventlog", text)


class Formatos(Base):
    def test_destinos_por_tipo(self):
        png = self.img("a.png")
        self.assertNotIn("png", convert.targets_for(png))
        self.assertIn("pdf", convert.targets_for(png))
        self.assertNotIn("jpg", convert.targets_for(self.img("b.jpg")))
        self.assertNotIn("jpg", convert.targets_for(self.work / "c.jpeg"))
        self.assertEqual(convert.targets_for(self.work / "x.py"), [])
        self.assertIn("pptx", convert.targets_for(self.work / "x.pdf", protected=False))
        self.assertNotIn(convert.UNLOCK, convert.targets_for(self.work / "x.docx", protected=False))
        self.assertIn(convert.UNLOCK, convert.targets_for(self.work / "x.docx", protected=True))

    def test_nombres_de_formato(self):
        self.assertEqual([convert.norm_format(x) for x in ("Word", ".JPEG", "texto", "Sin contraseña", "sin-contrasena")], ["docx", "jpg", "txt", convert.UNLOCK, convert.UNLOCK])

    def test_formatos_en_comun(self):
        a, b = self.img("a.png"), self.work / "b.docx"
        self.assertEqual(convert.common_targets([a, b]), ["pdf"])
        self.assertEqual(convert.common_targets([]), [])

    def test_no_pisa_archivos(self):
        (self.work / "a.pdf").write_bytes(b"x")
        self.assertEqual(convert.free_name(self.work, "a", "pdf").name, "a (1).pdf")
        (self.work / "a (1).pdf").write_bytes(b"x")
        self.assertEqual(convert.free_name(self.work, "a", "pdf").name, "a (2).pdf")
        self.assertEqual(convert.free_name(self.work, "../a", "pdf").parent, self.work)


class Imagenes(Base):
    def test_png_a_jpg_aplana_la_transparencia(self):
        src = self.img("t.png", "RGBA", (255, 0, 0, 0))
        out = convert.convert(src, "jpg")
        self.assertEqual(out, self.work / "t.jpg")
        im = Image.open(out)
        self.assertEqual(im.mode, "RGB")
        self.assertGreater(min(im.getpixel((2, 2))), 240)  # transparente → blanco
        self.assertTrue(src.exists())

    def test_jpg_a_png_webp_y_pdf(self):
        src = self.img("a.jpg")
        for to in ("png", "webp", "bmp", "gif", "tiff", "pdf"):
            self.assertTrue(convert.convert(src, to).is_file(), to)
        self.assertEqual(convert.convert(src, "png").name, "a (1).png")  # no pisa el anterior

    def test_unir_imagenes_en_un_pdf(self):
        from pypdf import PdfReader
        out = convert.images_to_pdf([self.img("1.png"), self.img("2.jpg"), self.img("3.png", "RGBA", (0, 255, 0, 90))])
        self.assertEqual(len(PdfReader(str(out)).pages), 3)
        with self.assertRaises(convert.ConvertError):
            convert.images_to_pdf([self.pdf()])

    def test_formato_no_valido(self):
        with self.assertRaises(convert.ConvertError):
            convert.convert(self.img("a.png"), "docx")
        with self.assertRaises(convert.ConvertError):
            convert.convert(self.work / "no-existe.png", "jpg")
        (self.work / "x.py").write_text("print(1)")
        with self.assertRaises(convert.ConvertError):
            convert.convert(self.work / "x.py", "pdf")

    def test_carpeta_de_salida(self):
        out = convert.convert(self.img("a.png"), "jpg", out_dir=self.dir)
        self.assertEqual(out.parent, self.dir)
        with self.assertRaises(convert.ConvertError):
            convert.convert(self.img("b.png"), "jpg", out_dir=self.dir / "no-existe")


@unittest.skipUnless(convert.capabilities()["pypdf"], "falta pypdf")
class ContrasenasPDF(Base):
    def test_sin_contrasena_pide_la_contrasena(self):
        src = self.pdf("p.pdf", password="secreta")
        self.assertTrue(convert.is_protected(src))
        self.assertFalse(convert.is_protected(self.pdf("q.pdf")))
        with self.assertRaises(convert.NeedsPassword):
            convert.convert(src, convert.UNLOCK)
        with self.assertRaises(convert.NeedsPassword):
            convert.convert(src, "txt", password="")

    def test_contrasena_incorrecta_no_crea_nada(self):
        src = self.pdf("p.pdf", password="secreta")
        before = set(os.listdir(self.work))
        for bad in ("Secreta", "secreta ", "1234", "x"):
            with self.assertRaises(convert.WrongPassword):
                convert.convert(src, convert.UNLOCK, password=bad)
        self.assertEqual(set(os.listdir(self.work)), before)
        self.assertEqual(self.leftovers(), [])

    def test_contrasena_correcta_quita_la_proteccion_en_una_copia(self):
        from pypdf import PdfReader
        src = self.pdf("p.pdf", pages=3, password="secreta")
        original = src.read_bytes()
        out = convert.convert(src, convert.UNLOCK, password="secreta")
        self.assertEqual(out.name, "p (sin contraseña).pdf")
        reader = PdfReader(str(out))
        self.assertFalse(reader.is_encrypted)
        self.assertEqual(len(reader.pages), 3)
        self.assertEqual(src.read_bytes(), original)  # el original no se toca
        self.assertEqual(self.leftovers(), [])        # y no queda ninguna copia abierta en temporales

    def test_archivo_sin_contrasena_no_se_desbloquea(self):
        with self.assertRaises(convert.ConvertError):
            convert.convert(self.pdf("q.pdf"), convert.UNLOCK)

    @unittest.skipUnless(convert.capabilities()["poppler"], "falta poppler")
    def test_convertir_un_pdf_protegido_exige_la_contrasena(self):
        src = self.pdf("p.pdf", pages=1, password="secreta")
        with self.assertRaises(convert.NeedsPassword):
            convert.convert(src, "png")
        with self.assertRaises(convert.WrongPassword):
            convert.convert(src, "png", password="mal")
        out = convert.convert(src, "png", password="secreta")
        self.assertTrue(out.is_file() and out.suffix == ".png")
        self.assertEqual(self.leftovers(), [])


@unittest.skipUnless(convert.capabilities()["poppler"] and convert.capabilities()["pypdf"], "falta poppler o pypdf")
class PdfAImagenes(Base):
    def test_varias_paginas_van_a_una_carpeta(self):
        out = convert.convert(self.pdf("v.pdf", pages=3), "png")
        self.assertTrue(out.is_dir())
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["v-1.png", "v-2.png", "v-3.png"])

    def test_una_pagina_va_a_un_archivo(self):
        self.assertEqual(convert.convert(self.pdf("u.pdf", pages=1), "jpg").name, "u.jpg")

    def test_pdf_sin_texto_avisa(self):
        if not shutil.which("pdftotext"):
            self.skipTest("falta pdftotext")
        with self.assertRaises(convert.ConvertError) as cm:
            convert.convert(self.pdf("v.pdf", pages=1), "txt")
        self.assertIn("texto", str(cm.exception))


@unittest.skipUnless(convert.capabilities()["msoffcrypto"], "falta msoffcrypto-tool")
class ContrasenasOffice(Base):
    def docx(self, password):
        import msoffcrypto
        from msoffcrypto.format.ooxml import OOXMLFile
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as z:
            z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
            z.writestr("word/document.xml", "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'/>")
            z.writestr("word/relleno.bin", os.urandom(8000))  # msoffcrypto falla al cifrar paquetes diminutos: con algo de contenido funciona como un .docx real
        raw.seek(0)
        p = self.work / "c.docx"
        with open(p, "wb") as out:
            OOXMLFile(raw).encrypt(password, out)
        self.assertTrue(msoffcrypto.OfficeFile(open(p, "rb")).is_encrypted())
        return p

    def test_word_con_contrasena(self):
        import msoffcrypto
        src = self.docx("clave123")
        self.assertTrue(convert.is_protected(src))
        with self.assertRaises(convert.NeedsPassword):
            convert.convert(src, convert.UNLOCK)
        with self.assertRaises(convert.WrongPassword):
            convert.convert(src, convert.UNLOCK, password="clave124")
        out = convert.convert(src, convert.UNLOCK, password="clave123")
        self.assertEqual(out.name, "c (sin contraseña).docx")
        self.assertFalse(msoffcrypto.OfficeFile(open(out, "rb")).is_encrypted())
        self.assertEqual(self.leftovers(), [])

    def test_libreoffice_protegido_se_explica(self):
        p = self.work / "x.odt"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("META-INF/manifest.xml", "<manifest><encryption-data/></manifest>")
        self.assertTrue(convert.is_protected(p))
        with self.assertRaises(convert.ConvertError) as cm:
            convert.convert(p, "pdf", password="lo-que-sea")
        self.assertIn("LibreOffice", str(cm.exception))


@unittest.skipUnless(convert.soffice(), "falta LibreOffice")
class ConLibreOffice(Base):
    def test_texto_a_pdf_y_a_word(self):
        from pypdf import PdfReader
        src = self.work / "nota.txt"
        src.write_text("Hola mundo, canción y año.\n", encoding="utf-8")
        pdf = convert.convert(src, "pdf")
        self.assertIn("Hola mundo", PdfReader(str(pdf)).pages[0].extract_text())
        docx = convert.convert(src, "docx")
        self.assertTrue(zipfile.is_zipfile(docx))
        back = convert.convert(pdf, "docx")
        self.assertIn(b"Hola mundo", zipfile.ZipFile(back).read("word/document.xml"))

    def test_hoja_a_csv(self):
        src = self.work / "d.csv"
        src.write_text("a,b\n1,2\n", encoding="utf-8")
        self.assertTrue(convert.convert(src, "xlsx").is_file())
        self.assertTrue(convert.convert(src, "pdf").is_file())


class Herramienta(Base):
    def test_registrada_y_sin_contrasena_por_voz(self):
        from nova.ai import tools
        self.assertIn("convert_file", tools.FUNCS)
        self.assertIn("convert_file", tools.DIRECT)
        self.assertIn("convert_file", tools.SENSITIVE)  # una web leída no puede pedir que se conviertan tus archivos
        props = next(t for t in tools.TOOLS if t["function"]["name"] == "convert_file")["function"]["parameters"]["properties"]
        self.assertFalse([k for k in props if "pass" in k.lower() or "contra" in k.lower() or "clave" in k.lower()])
        sel = tools.select("convierte el informe a pdf")
        self.assertTrue(sel is None or "convert_file" in [t["function"]["name"] for t in sel])

    @unittest.skipUnless(convert.capabilities()["pypdf"], "falta pypdf")
    def test_protegido_manda_a_la_ventana(self):
        from nova.ai import tools
        from nova.system import files
        old = list(files.LAST)
        try:
            files.LAST[:] = [str(self.pdf("p.pdf", password="secreta"))]
            msg = tools.convert_file(to="docx", number=1)
        finally:
            files.LAST[:] = old
        self.assertTrue(msg.startswith("No pude"))  # el motor lo cuenta como fallo
        self.assertIn("Control → Convertir", msg)
        self.assertEqual(os.listdir(self.work), ["p.pdf"])

    def test_numero_fuera_de_la_lista(self):
        from nova.ai import tools
        from nova.system import files
        old = list(files.LAST)
        try:
            files.LAST[:] = []
            self.assertTrue(tools.convert_file(to="pdf", number=2).startswith("No encontré"))
        finally:
            files.LAST[:] = old

    def test_convierte_por_numero(self):
        from nova.ai import tools
        from nova.system import files
        old = list(files.LAST)
        try:
            files.LAST[:] = [str(self.img("foto.png"))]
            msg = tools.convert_file(to="jpg", number=1)
        finally:
            files.LAST[:] = old
        self.assertTrue(msg.startswith("Listo"), msg)
        self.assertTrue((self.work / "foto.jpg").is_file())


class Ventana(Base):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            raise unittest.SkipTest("falta PySide6")
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, dlg, secs=30):
        import time
        t0 = time.time()
        while dlg.busy and time.time() - t0 < secs:
            self.app.processEvents()
            time.sleep(0.02)
        self.app.processEvents()

    def test_pide_contrasena_solo_si_hace_falta_y_la_vacia(self):
        from nova.ui.convert_dialog import ConvertDialog
        a = ConvertDialog(paths=[str(self.img("a.png"))])
        a.show()
        self.assertFalse(a.pw.isVisible())
        self.assertTrue(a.b_go.isEnabled())
        if not convert.capabilities()["pypdf"]:
            return
        b = ConvertDialog(paths=[str(self.pdf("p.pdf", pages=1, password="secreta"))])
        b.show()
        self.assertTrue(b.pw.isVisible())
        self.assertIn(convert.UNLOCK, [b.to.itemData(i) for i in range(b.to.count())])
        b.to.setCurrentIndex(b.to.findData(convert.UNLOCK))
        b.start()  # sin contraseña: no hace nada y avisa
        self.assertIn("contraseña", b.out.text())
        self.assertFalse(b.busy)
        b.pw.setText("mala")
        b.start()
        self.assertEqual(b.pw.text(), "")  # el campo se vacía al empezar
        self.wait(b)
        self.assertIn("no es correcta", b.out.text())
        b.pw.setText("secreta")
        b.start()
        self.wait(b)
        self.assertTrue((self.work / "p (sin contraseña).pdf").is_file())

    def test_se_cierra_sola_al_convertir_y_avisa_el_resultado(self):
        import time
        from nova.ui.convert_dialog import ConvertDialog
        d = ConvertDialog(paths=[str(self.img("a.png"))])
        d.show()
        avisos = []
        d.converted.connect(avisos.append)
        d.to.setCurrentIndex(d.to.findData("jpg"))
        self.assertEqual(d.name.text(), "a")
        d.name.setText("foto elegida")
        d.start()
        t0 = time.time()
        while d.isVisible() and time.time() - t0 < 15:
            self.app.processEvents()
            time.sleep(0.02)
        self.assertFalse(d.isVisible())            # se cerró sola
        self.assertEqual(d.paths, [])              # y lo convertido salió de la lista
        self.assertEqual([Path(x).name for x in avisos[0]], ["foto elegida.jpg"])
        self.assertTrue((self.work / "foto elegida.jpg").is_file())

    def test_si_algo_falla_no_se_cierra_y_se_queda_en_la_lista(self):
        from nova.ui.convert_dialog import ConvertDialog
        good, bad = self.img("a.png"), self.work / "b.png"
        bad.write_bytes(b"no soy una imagen")
        d = ConvertDialog(paths=[str(good), str(bad)])
        d.show()
        d.to.setCurrentIndex(d.to.findData("jpg"))
        d.start()
        self.wait(d)
        self.app.processEvents()
        self.assertTrue(d.isVisible())
        self.assertEqual([Path(p).name for p in d.paths], ["b.png"])
        self.assertIn("b.png", d.out.text())

    def test_une_imagenes_y_no_acepta_lo_desconocido(self):
        from nova.ui.convert_dialog import ConvertDialog
        (self.work / "x.py").write_text("1")
        d = ConvertDialog(paths=[str(self.img("1.png")), str(self.img("2.jpg")), str(self.work / "x.py")])
        d.show()
        self.assertEqual(len(d.paths), 2)
        d.to.setCurrentIndex(d.to.findData("pdf"))
        self.assertTrue(d.merge.isVisible())
        d.start()
        self.wait(d)
        self.assertTrue((self.work / "1 y otras.pdf").is_file())

    # ---- «Guardar como…» y las opciones de carpeta / celular
    def prefs(self):
        """Las preferencias de la interfaz de mentira (para que las pruebas no toquen las tuyas)."""
        from unittest import mock
        store = {}
        patcher = mock.patch.multiple("nova.ui.uiprefs", get=lambda k, d=None: store.get(k, d), set=lambda **kw: store.update(kw))
        patcher.start()
        self.addCleanup(patcher.stop)
        return store

    def test_guardar_como_propone_el_nombre_y_la_carpeta_del_original(self):
        from nova.ui.output_options import pretty
        from nova.ui.saveas_dialog import SaveAsDialog
        self.prefs()
        src = self.img("foto.png")
        d = SaveAsDialog([str(src)], "jpg")
        self.addCleanup(d.deleteLater)
        self.assertEqual(d.name.text(), "foto")
        self.assertEqual(d.ext.text(), ".jpg")
        self.assertEqual(d.options.folder.text(), pretty(self.work))
        self.assertIsNone(d.options.out_dir())                       # sin tocar nada = junto al original
        self.assertFalse(d.options.send_phone())
        self.assertEqual(d.result_options(), {"name": "foto", "out_dir": None, "send_phone": False})

    def test_guardar_como_permite_cambiar_nombre_carpeta_y_mandar_al_celular(self):
        from unittest import mock
        from nova.ui.saveas_dialog import SaveAsDialog
        self.prefs()
        src = self.img("foto.png")
        otra = self.dir / "elegida"
        otra.mkdir()
        d = SaveAsDialog([str(src)], "jpg")
        self.addCleanup(d.deleteLater)
        d.name.setText("mi foto.jpg/..")                              # lo que se escriba se limpia: sin rutas ni extensión repetida
        with mock.patch("nova.ui.output_options.QFileDialog.getExistingDirectory", return_value=str(otra)):
            d.options.change_btn.click()
        d.options.phone.setChecked(True)
        r = d.result_options()
        self.assertEqual(r["out_dir"], otra)
        self.assertTrue(r["send_phone"])
        self.assertEqual(r["name"], convert.clean_name("mi foto.jpg/..", "jpg"))
        self.assertNotIn("/", r["name"])
        d.options.reset_btn.click()                                   # «Junto al original» vuelve a lo de siempre
        self.assertIsNone(d.options.out_dir())

    def test_guardar_como_con_varios_archivos_y_al_unir(self):
        from nova.ui.saveas_dialog import SaveAsDialog
        self.prefs()
        a, b = self.img("a.png"), self.img("b.png")
        multi = SaveAsDialog([str(a), str(b)], "jpg")
        self.addCleanup(multi.deleteLater)
        self.assertFalse(multi.single)
        self.assertIsNone(multi.result_options()["name"])             # cada uno conserva su nombre
        otra_carpeta = self.dir / "otra"
        otra_carpeta.mkdir()
        (otra_carpeta / "c.png").write_bytes(a.read_bytes())
        mixed = SaveAsDialog([str(a), str(otra_carpeta / "c.png")], "jpg")
        self.addCleanup(mixed.deleteLater)
        self.assertEqual(mixed.options.folder.text(), "Junto a cada archivo original")
        merged = SaveAsDialog([str(a), str(b)], "pdf", merge=True)
        self.addCleanup(merged.deleteLater)
        self.assertEqual(merged.name.text(), "a y otras")
        self.assertEqual(merged.ext.text(), ".pdf")
        self.assertTrue(merged.single)

    def test_guardar_como_al_quitar_contrasena_conserva_la_extension_original(self):
        from nova.ui.saveas_dialog import SaveAsDialog
        self.prefs()
        d = SaveAsDialog([str(self.work / "secreto.pdf")], convert.UNLOCK)
        self.addCleanup(d.deleteLater)
        self.assertEqual(d.ext.text(), ".pdf")

    def test_la_casilla_del_celular_se_recuerda(self):
        from nova.ui.output_options import OutputOptions
        store = self.prefs()
        o = OutputOptions()
        self.addCleanup(o.deleteLater)
        self.assertFalse(o.send_phone())
        o.phone.setChecked(True)
        self.assertTrue(store["convert_send_phone"])
        o2 = OutputOptions()
        self.addCleanup(o2.deleteLater)
        self.assertTrue(o2.send_phone())

    def test_cancelar_la_carpeta_no_cambia_nada(self):
        from unittest import mock
        from nova.ui.output_options import OutputOptions
        self.prefs()
        o = OutputOptions()
        self.addCleanup(o.deleteLater)
        o.set_sources([str(self.work / "x.png")])
        with mock.patch("nova.ui.output_options.QFileDialog.getExistingDirectory", return_value=""):
            o.pick()
        self.assertIsNone(o.out_dir())

    def test_la_ventana_de_convertir_guarda_en_la_carpeta_elegida_y_manda_al_celular(self):
        import time
        from unittest import mock
        from nova.ui.convert_dialog import ConvertDialog
        self.prefs()
        dest = self.dir / "destino"
        dest.mkdir()
        d = ConvertDialog(paths=[str(self.img("a.png"))])
        d.show()
        self.addCleanup(d.close)
        self.assertIsNone(d.outopts.out_dir())
        d.outopts._dir = dest
        d.outopts.phone.setChecked(True)
        sent = []
        with mock.patch("nova.companion.cli.send_outputs", side_effect=lambda x: sent.append(list(x)) or ([Path(x[0])], [])):
            d.start()
            self.wait(d)
            t0 = time.time()
            while not sent and time.time() - t0 < 5:
                self.app.processEvents()
                time.sleep(0.02)
        self.assertEqual(len([p for p in dest.iterdir()]), 1)
        self.assertEqual([p for p in self.work.iterdir() if p.name != "a.png"], [])     # junto al original no se guardó nada
        self.assertEqual([Path(x).parent for x in sent[0]], [dest])

    def test_la_ventana_de_convertir_avisa_si_no_pudo_mandarlo_al_celular(self):
        import time
        from unittest import mock
        from nova.ui.convert_dialog import ConvertDialog
        self.prefs()
        d = ConvertDialog(paths=[str(self.img("a.png"))])
        d.show()
        self.addCleanup(d.close)
        d.outopts.phone.setChecked(True)
        with mock.patch("nova.companion.cli.send_outputs", return_value=([], ["a.jpg: no existe"])):
            d.start()
            self.wait(d)
            t0 = time.time()
            while "celular" not in d.out.text() and time.time() - t0 < 5:
                self.app.processEvents()
                time.sleep(0.02)
        self.assertIn("no pude mandarlo al celular", d.out.text())
        self.app.processEvents()
        self.assertTrue(d.isVisible())                                # no se cierra sola: se ve el motivo



if __name__ == "__main__":
    unittest.main()


def raw_pdf(path, pages):
    """PDF de verdad con texto, hecho a mano: pages = [[(x, y, tamaño, negrita, texto), …], …]. Sin dependencias."""
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"}
    kids = []
    for k, items in enumerate(pages):
        pid, cid = 5 + 2 * k, 6 + 2 * k
        kids.append(f"{pid} 0 R")
        body = "".join(f"BT /{'F2' if bold else 'F1'} {size} Tf {x} {y} Td ({text.encode('cp1252').decode('latin-1')}) Tj ET\n" for x, y, size, bold, text in items).encode("latin-1")
        objs[cid] = b"<< /Length %d >>\nstream\n" % len(body) + body + b"endstream"
        objs[pid] = f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {cid} 0 R /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>".encode()
    objs[2] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()
    out, offs = bytearray(b"%PDF-1.4\n"), {}
    for n in sorted(objs):
        offs[n] = len(out)
        out += b"%d 0 obj\n" % n + objs[n] + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for n in sorted(objs):
        out += b"%010d 00000 n \n" % offs[n]
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    Path(path).write_bytes(bytes(out))


PAGE1 = [(72, 700, 22, True, "Informe de ventas"),
         (72, 660, 11, False, "Este es el primer parrafo del informe y sigue en la"), (72, 646, 11, False, "segunda linea del mismo parrafo con mas texto."),
         (72, 610, 11, False, "Segundo parrafo, separado del primero por un hueco."),
         (72, 570, 11, False, "•"), (90, 570, 11, False, "Primer elemento de la lista"), (72, 555, 11, False, "•"), (90, 555, 11, False, "Segundo elemento"),
         (72, 500, 11, False, "Mes"), (250, 500, 11, False, "Ventas"), (420, 500, 11, False, "Total"),
         (72, 484, 11, False, "Enero"), (250, 484, 11, False, "120"), (420, 484, 11, False, "120"),
         (300, 30, 9, False, "Pie de pagina 1")]
PAGE2 = [(72, 700, 11, False, "Texto de la pagina dos."), (300, 30, 9, False, "Pie de pagina 2")]


@unittest.skipUnless(shutil.which("pdftohtml") and convert.capabilities()["docx"] and convert.capabilities()["pptx"], "falta poppler, python-docx o python-pptx")
class PdfAWordYPowerPoint(Base):
    def setUp(self):
        super().setUp()
        self.src = self.work / "informe.pdf"
        raw_pdf(self.src, [PAGE1, PAGE2])

    def test_word_normal_con_titulo_lista_tabla_y_parrafos(self):
        import docx
        out = convert.convert(self.src, "docx")
        self.assertEqual(out.name, "informe.docx")
        d = docx.Document(str(out))
        paras = [(p.style.name, p.text) for p in d.paragraphs if p.text.strip()]
        self.assertTrue(paras[0][0].startswith("Heading") and paras[0][1] == "Informe de ventas", paras[:2])
        joined = [t for s, t in paras if t.startswith("Este es el primer")]
        self.assertEqual(len(joined), 1)
        self.assertIn("segunda linea", joined[0])  # las dos líneas son un solo párrafo
        self.assertEqual([t for s, t in paras if s == "List Bullet"], ["Primer elemento de la lista", "Segundo elemento"])
        self.assertEqual(len(d.tables), 1)
        self.assertEqual([c.text for c in d.tables[0].rows[1].cells], ["Enero", "120", "120"])
        self.assertTrue(any("pagina dos" in t for _, t in paras))
        self.assertFalse(any("Pie de pagina" in t for _, t in paras))  # pies de página repetidos fuera

    def test_word_no_usa_marcos_ni_cuadros_de_texto_sueltos(self):
        """Lo que hacía fallar a LibreOffice al abrirlo eran los marcos del importador de PDF."""
        xml = zipfile.ZipFile(convert.convert(self.src, "docx")).read("word/document.xml").decode()
        for bad in ("<w:framePr", "<wps:", "<v:textbox", "<w:txbxContent"):
            self.assertNotIn(bad, xml)

    def test_powerpoint_una_diapositiva_por_pagina_con_el_texto_en_su_sitio(self):
        from pptx import Presentation
        out = convert.convert(self.src, "pptx")
        prs = Presentation(str(out))
        self.assertEqual(len(prs.slides), 2)
        boxes = {sh.text_frame.text.strip(): sh for sh in prs.slides[0].shapes if sh.has_text_frame}
        self.assertIn("Informe de ventas", boxes)
        self.assertLess(boxes["Informe de ventas"].top, boxes["Segundo parrafo, separado del primero por un hueco."].top)
        self.assertEqual(prs.slide_width, 612 * 12700)

    def test_nombre_elegido(self):
        self.assertEqual(convert.convert(self.src, "docx", name="Mi informe.docx").name, "Mi informe.docx")
        self.assertEqual(convert.convert(self.src, "txt" if shutil.which("pdftotext") else "docx", name="../../raro/x").parent, self.work)
        self.assertEqual(convert.clean_name("  a/b\\c.PDF ", "pdf"), "a b c")
        self.assertEqual(convert.clean_name("", "pdf"), "")

    def test_pagina_escaneada_va_como_imagen(self):
        import docx
        scan = self.work / "escaneo.pdf"
        self.img("pagina.png", size=(300, 400))
        Image.open(self.work / "pagina.png").convert("RGB").save(scan, "PDF")
        d = docx.Document(str(convert.convert(scan, "docx")))
        self.assertEqual(len(d.inline_shapes), 1)

    @unittest.skipUnless(convert.soffice(), "falta LibreOffice")
    def test_odt_pasa_por_un_word_normal(self):
        out = convert.convert(self.src, "odt")
        self.assertIn(b"Informe de ventas", zipfile.ZipFile(out).read("content.xml"))


class Vision(unittest.TestCase):
    """pdfvision: tablas con bordes, celdas combinadas y colores, a partir de una página dibujada a mano (sin PDF)."""

    def page(self, w=612, h=792, k=2):
        import numpy as np
        return np.full((h * k, w * k, 3), 255, dtype=np.uint8), k

    def grid(self, rgb, k, xs, ys, width=1):
        for y in ys:
            rgb[int(y * k):int(y * k) + width * k, int(xs[0] * k):int(xs[-1] * k) + width * k] = 0
        for x in xs:
            rgb[int(ys[0] * k):int(ys[-1] * k) + width * k, int(x * k):int(x * k) + width * k] = 0

    def test_tabla_simple(self):
        from nova.system import pdfvision as pv
        rgb, k = self.page()
        self.grid(rgb, k, [100, 220, 340, 460], [100, 130, 160, 190])
        tables = pv.find_tables(rgb, k, k)
        self.assertEqual(len(tables), 1)
        t = tables[0]
        self.assertEqual((t.rows, t.cols), (3, 3))
        self.assertEqual(t.merges, [])
        self.assertEqual(t.locate(150, 145), (1, 0))

    def test_celda_combinada_y_color(self):
        from nova.system import pdfvision as pv
        rgb, k = self.page()
        self.grid(rgb, k, [100, 220, 340, 460], [100, 130, 160, 190])
        rgb[int(100 * k) + 2:int(130 * k) - 1, int(100 * k) + 2:int(220 * k) - 1] = (68, 114, 196)  # cabecera azul lisa
        # se borra la línea vertical entre las dos primeras columnas de la última fila: celdas combinadas
        rgb[int(160 * k) + 2:int(190 * k), int(220 * k):int(220 * k) + k] = 255
        t = pv.find_tables(rgb, k, k)[0]
        self.assertIn((2, 0, 2, 1), t.merges)
        self.assertEqual(t.fills.get((0, 0)), "4472C4")
        self.assertEqual(t.locate(250, 175), (2, 0))  # un punto de la parte combinada pertenece a la celda de origen

    def test_el_color_de_una_foto_no_es_una_tabla(self):
        import numpy as np
        from nova.system import pdfvision as pv
        rgb, k = self.page()
        # degradado oscuro y saturado, como una foto: tiene bordes largos pero no son líneas de tabla
        for y in range(100 * k, 250 * k):
            rgb[y, 100 * k:400 * k] = (20, 20 + (y % 90), 110 + (y % 60))
        self.assertEqual(pv.find_tables(rgb, k, k), [])

    def test_una_linea_sola_no_es_una_tabla(self):
        from nova.system import pdfvision as pv
        rgb, k = self.page()
        rgb[300 * k:301 * k, 80 * k:500 * k] = 0
        self.assertEqual(pv.find_tables(rgb, k, k), [])

    def test_dibujos_fuera_del_texto(self):
        from nova.system import pdfvision as pv
        rgb, k = self.page()
        rgb[200 * k:260 * k, 100 * k:180 * k] = (220, 40, 40)        # un logo
        rgb[400 * k:402 * k, 80 * k:500 * k] = 0                     # una raya fina: no cuenta
        rgb[500 * k:520 * k, 100 * k:300 * k] = (255, 255, 120)       # un resaltado detrás de un texto
        found = pv.find_graphics(rgb, k, k, 612, 792, text_boxes=[(100, 500, 300, 520)], image_boxes=[], table_boxes=[])
        boxes = [tuple(round(v) for v in g["box"]) for g in found]
        self.assertEqual(len(boxes), 1)
        self.assertTrue(abs(boxes[0][0] - 100) <= 5 and abs(boxes[0][3] - 260) <= 5, boxes)


@unittest.skipUnless(shutil.which("pdftohtml") and convert.capabilities()["docx"] and convert.capabilities()["pptx"], "falta poppler, python-docx o python-pptx")
class PdfConImagenesYTablas(Base):
    """PDFs hechos con reportlab (si está instalado): transparencia, fotos giradas, tablas combinadas con colores, gráficas."""

    @classmethod
    def setUpClass(cls):
        try:
            import reportlab  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("falta reportlab (solo para estas pruebas)")

    def make(self):
        from reportlab.graphics.charts.barcharts import VerticalBarChart
        from reportlab.graphics.shapes import Drawing
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Image as RLImage
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
        photo = Image.new("RGB", (300, 200))
        px = photo.load()
        for y in range(200):
            for x in range(300):
                px[x, y] = (x * 255 // 300, y * 255 // 200, (x * y) % 200)
        photo.save(self.work / "foto.jpg", quality=90)
        logo = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
        from PIL import ImageDraw
        ImageDraw.Draw(logo).ellipse((5, 5, 95, 95), fill=(220, 40, 40, 255))
        logo.save(self.work / "logo.png")
        st = getSampleStyleSheet()
        data = [["Producto", "Ventas", "", "Total"], ["", "Q1", "Q2", ""], ["Manzanas", "120", "150", "270"], ["Total", "", "", "445"]]
        tb = Table(data, colWidths=[110, 70, 70, 80])
        tb.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.8, colors.black), ("BACKGROUND", (0, 0), (-1, 1), colors.HexColor("#4472C4")),
                                ("SPAN", (1, 0), (2, 0)), ("SPAN", (0, 0), (0, 1)), ("SPAN", (3, 0), (3, 1)), ("SPAN", (0, 3), (2, 3)),
                                ("ALIGN", (1, 2), (-1, -1), "RIGHT")]))
        d = Drawing(300, 140)
        ch = VerticalBarChart()
        ch.x, ch.y, ch.height, ch.width = 30, 20, 100, 240
        ch.data = [[10, 25, 17, 30]]
        ch.categoryAxis.categoryNames = ["A", "B", "C", "D"]
        d.add(ch)
        story = [Paragraph("Informe", st["Title"]), Paragraph("Texto de presentación del informe.", st["Normal"]), Spacer(1, 10), tb, Spacer(1, 14),
                 Table([[RLImage(str(self.work / "foto.jpg"), 150, 100), RLImage(str(self.work / "logo.png"), 80, 80)]], colWidths=[170, 100]),
                 Paragraph("Gráfica:", st["Normal"]), d, Paragraph("Texto final.", st["Normal"])]
        SimpleDocTemplate(str(self.work / "mix.pdf"), pagesize=A4).build(story)
        return self.work / "mix.pdf"

    def test_word_conserva_tablas_fotos_y_dibujos(self):
        import docx
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        out = convert.convert(self.make(), "docx")
        d = docx.Document(str(out))
        self.assertEqual(len(d.tables), 1)  # la gráfica no se confunde con una tabla
        t = d.tables[0]
        self.assertEqual(len(t.rows), 4)
        self.assertEqual(t.cell(0, 1)._tc.tcPr.xpath("w:gridSpan")[0].get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val"), "2")
        self.assertEqual(t.cell(2, 1).text, "120")
        self.assertEqual(t.cell(2, 1).paragraphs[0].alignment, WD_ALIGN_PARAGRAPH.RIGHT)  # los números siguen a la derecha
        self.assertIn('w:fill="4472C4"', t._tbl.xml)  # el color de la cabecera
        pics = d.element.body.xpath(".//pic:pic")
        self.assertEqual(len(pics), 3)  # foto, logo y gráfica
        rows = [p for p in d.paragraphs if len(p._element.xpath(".//pic:pic")) == 2]
        self.assertEqual(len(rows), 1)  # la foto y el logo siguen en la misma fila
        self.assertEqual("".join(p.text for p in d.paragraphs).count("Gráfica"), 1)
        self.assertNotIn("30", [p.text.strip() for p in d.paragraphs])  # los ejes de la gráfica no se repiten como texto

    def test_logo_con_transparencia_no_sale_con_fondo_negro(self):
        import docx
        out = convert.convert(self.make(), "docx")
        d = docx.Document(str(out))
        images = []
        for rel in d.part.rels.values():
            if "image" in rel.reltype:
                im = Image.open(io.BytesIO(rel.target_part.blob)).convert("RGB")
                images.append(im)
        small = [im for im in images if im.width < 300]
        self.assertTrue(small)
        for im in small:
            self.assertGreater(sum(im.getpixel((2, 2))), 600, "la esquina transparente debe verse blanca, no negra")

    def test_powerpoint_con_tablas_de_powerpoint_y_fotos_en_su_sitio(self):
        from pptx import Presentation
        out = convert.convert(self.make(), "pptx")
        prs = Presentation(str(out))
        shapes = list(prs.slides[0].shapes)
        tables = [s for s in shapes if getattr(s, "has_table", False) and s.has_table]
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0].table.cell(2, 1).text, "120")
        self.assertIn("a:lnB", tables[0]._element.xml)  # bordes explícitos
        self.assertGreaterEqual(len([s for s in shapes if s.shape_type == 13]), 3)


class TablasVaciasNoSonTablas(unittest.TestCase):
    def test_una_cuadricula_casi_vacia_es_un_dibujo(self):
        from nova.system import pdfbuild, pdfvision
        t = pdfvision.Table([0, 50, 100, 150], [0, 30, 60, 90])
        textos = [pdfbuild.Item("text", 5, 5, 20, 10, runs=[("x", False, False)])]
        self.assertFalse(pdfbuild._is_real_table(t, textos, []))
        llenos = [pdfbuild.Item("text", 5 + 30 * r, 5 + 50 * c, 20, 10, runs=[("x", False, False)]) for r in range(3) for c in range(3)]
        self.assertTrue(pdfbuild._is_real_table(t, llenos, []))


class DocumentosRaros(unittest.TestCase):
    """Cosas que salieron de un PDF real (un formulario con una copia fuera de la página y columnas con texto girado)."""

    def item(self, text, left, top, size=7.0, rot=False):
        from nova.system import pdfbuild
        return pdfbuild.Item("text", top, left, 0.8 * size if rot else 30, 4 if rot else 8, size, runs=[(text, True, False)], rot=rot)

    def test_el_texto_girado_ocupa_a_la_izquierda_de_su_posicion(self):
        from nova.system import pdfbuild
        it = self.item("ING", 156.0, 303.0, rot=True)
        cx, _ = pdfbuild._center(it)
        self.assertAlmostEqual(cx, 152.5)  # el glyph está en [149, 156], no a la derecha
        self.assertLess(it.box[0], 156 - 7)
        self.assertLessEqual(it.box[2], 157)

    def test_etiquetas_giradas_van_cada_una_a_su_columna(self):
        from nova.system import pdfbuild, pdfvision
        xs = [100.0, 126.0, 151.0] + [151.0 + 6 * k for k in range(1, 22)] + [330.0]
        t = pdfvision.Table(xs, [280.0, 293.0, 318.0, 340.0])
        nombres = ["ING", "RET", "TDE", "TAE", "TDP", "TAP", "VSP", "COR", "VST", "SLN", "IGE", "LMA", "VAC", "AVP", "VCT", "IRP", "AFP", "EPS", "ARP", "CCF", "X"]
        items = [self.item(n, 156.0 + 6 * k, 303.0, rot=True) for k, n in enumerate(nombres)]
        pos = pdfbuild._rot_positions(t, items)
        columnas = [pos[id(i)][1] for i in items]
        self.assertEqual(columnas, list(range(2, 2 + len(nombres))))  # una distinta cada una y en orden, sin saltarse la primera ni repetir
        self.assertEqual({pos[id(i)][0] for i in items}, {1})

    def test_tabla_con_texto_colocado_a_mano_es_compleja(self):
        from nova.system import pdfbuild
        titulo = self.item("PAGOSIMPLE |", 270, 30, size=17)
        lado = self.item("AUTOLIQUIDACION", 445, 36, size=6)
        simple = self.item("Razón Social", 20, 150, size=8)
        self.assertTrue(pdfbuild._complex_table({(0, 1): {"items": [titulo, lado], "images": []}}))
        self.assertFalse(pdfbuild._complex_table({(0, 0): {"items": [simple], "images": []}}))

    @unittest.skipUnless(shutil.which("pdftohtml"), "falta poppler")
    def test_lo_que_esta_fuera_de_la_pagina_no_se_copia(self):
        from nova.system import pdfbuild
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        raw_pdf(d / "f.pdf", [[(72, 700, 12, False, "Texto visible"), (72, 900, 12, False, "Texto fuera de la pagina"), (900, 400, 12, False, "Texto a la derecha")]])
        textos = [i.text.strip() for i in pdfbuild.read_pdf(d / "f.pdf", d)[0].texts()]
        self.assertEqual(textos, ["Texto visible"])


class Nombre(Base):
    def test_nombre_por_defecto_y_sin_contrasena(self):
        self.assertEqual(convert.default_name(self.work / "a.pdf", "docx"), "a")
        self.assertEqual(convert.default_name(self.work / "a.pdf", convert.UNLOCK), "a (sin contraseña)")

    def test_nombre_elegido_en_imagenes(self):
        self.assertEqual(convert.convert(self.img("a.png"), "jpg", name="foto bonita").name, "foto bonita.jpg")
        self.assertEqual(convert.images_to_pdf([self.img("1.png"), self.img("2.png")], name="álbum").name, "álbum.pdf")


class Arrastrar(Base):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            raise unittest.SkipTest("falta PySide6")
        cls.app = QApplication.instance() or QApplication([])

    def spin(self, secs):
        import time
        t0 = time.time()
        while time.time() - t0 < secs:
            self.app.processEvents()
            time.sleep(0.01)

    def window(self):
        from nova.ui.gui import AssistantWindow, QtUI

        class E:
            assistant = speaker = None
            def __getattr__(self, n): return lambda *a, **k: None
        w = AssistantWindow(QtUI(), E())
        w._ask_save_as = lambda paths, fmt, merge: {"name": None, "out_dir": None, "send_phone": False}  # (la ventana «Guardar como…» se prueba aparte)
        w.resize(380, 330)
        w.show()
        self.spin(0.5)
        if w._wizard is not None:
            w._wizard.hide()  # sin claves sale el asistente inicial y la capa no actúa sobre él
        self.addCleanup(self._dispose, w)
        return w

    def _dispose(self, w):
        """Que la ventana de la prueba no siga viva (con sus temporizadores) mientras corren las demás pruebas."""
        from PySide6.QtCore import QEvent
        w.dropzone.cancel()
        conv = getattr(w, "_conv", None)
        if conv is not None:
            conv.hide()
            conv.deleteLater()
        w.hide()
        w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def send(self, w, kind, pos, *names):
        from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
        from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent
        m = QMimeData()
        m.setUrls([QUrl.fromLocalFile(str(self.work / n)) for n in names])
        self._m = m  # Qt no es dueño del QMimeData
        if kind == "leave":
            ev = QDragLeaveEvent()
        elif kind == "drop":
            ev = QDropEvent(QPointF(*pos), Qt.CopyAction, m, Qt.LeftButton, Qt.NoModifier)
        else:
            ev = (QDragEnterEvent if kind == "enter" else QDragMoveEvent)(QPoint(int(pos[0]), int(pos[1])), Qt.CopyAction, m, Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(w, ev)
        return ev

    def chip(self, w, fmt):
        return next(c for c in w.dropzone.chips if c.fmt == fmt)

    def phone_chip(self, w):
        return next(c for c in w.dropzone.chips if c.fmt == PHONE)

    def wait_for(self, cond, seconds=8):
        import time
        t0 = time.time()
        while time.time() - t0 < seconds and not cond():
            self.spin(0.03)
        return cond()

    def test_arriba_del_todo_hay_enviar_al_celular_y_debajo_los_formatos(self):
        w = self.window()
        self.img("foto.png")
        self.send(w, "enter", (100, 100), "foto.png")
        self.spin(1.2)
        chips = w.dropzone.chips
        self.assertEqual(chips[0].fmt, PHONE)
        self.assertEqual(chips[0].label, "📱 Enviar al celular")
        others = [c for c in chips[1:] if c.fmt is not None]
        self.assertTrue(others)
        self.assertLess(chips[0].rect.bottom(), min(c.rect.top() for c in others))      # arriba del todo
        self.assertGreater(chips[0].rect.width(), others[0].rect.width() * 2)           # y ancha, como «Quitar contraseña»
        self.assertEqual(chips[-1].label, "⚙ Más opciones")                              # y las conversiones siguen abajo como siempre
        self.img("otra.png")
        self.send(w, "enter", (100, 100), "foto.png", "otra.png")
        self.assertEqual(w.dropzone.chips[0].label, "📱 Enviar al celular (2 archivos)")

    def test_soltar_sobre_enviar_al_celular_manda_todo_sin_convertir(self):
        w = self.window()
        self.img("foto.png")
        (self.work / "notas.py").write_text("1")
        got = []
        w.dropzone.send_requested.connect(got.append)
        self.send(w, "enter", (100, 100), "foto.png", "notas.py")
        self.spin(1.2)
        c = self.phone_chip(w).rect.center()
        self.send(w, "drop", (c.x(), c.y()), "foto.png", "notas.py")
        self.assertEqual(got, [[str(self.work / "foto.png"), str(self.work / "notas.py")]])  # también lo que no se convierte
        self.spin(0.6)
        self.assertEqual(sorted(p.name for p in self.work.iterdir()), ["foto.png", "notas.py"])  # no se creó ningún archivo nuevo

    def test_lo_que_no_se_convierte_tambien_se_puede_mandar(self):
        w = self.window()
        (self.work / "notas.py").write_text("1")
        self.send(w, "enter", (100, 100), "notas.py")
        self.spin(1.0)
        self.assertEqual([c.fmt for c in w.dropzone.chips], [PHONE, None])

    def test_enviar_al_celular_avisa_y_manda_los_archivos(self):
        from unittest import mock
        w = self.window()
        self.img("foto.png")
        w._companion_up = lambda: True
        with mock.patch("nova.companion.cli.send_files", return_value=([self.work / "foto.png"], [])) as send:
            w._drop_send([str(self.work / "foto.png")])
            self.assertTrue(self.wait_for(lambda: "Enviado al celular" in w.toast_lbl.text()))
        send.assert_called_once_with([str(self.work / "foto.png")])
        self.assertIn("foto.png", w.toast_lbl.text())
        w._companion_up = lambda: False  # con el servidor del celular apagado se avisa de por qué no aparecerá
        with mock.patch("nova.companion.cli.send_files", return_value=([self.work / "foto.png"], [])):
            w._drop_send([str(self.work / "foto.png")])
            self.assertTrue(self.wait_for(lambda: "apagado" in w.toast_lbl.text()))

    def test_soltar_sobre_un_formato_pide_nombre_y_carpeta_antes_de_convertir(self):
        w = self.window()
        self.img("foto.png")
        asked = []
        dest_dir = self.dir / "salida"
        dest_dir.mkdir()

        def ask(paths, fmt, merge):
            asked.append((list(paths), fmt, merge))
            return {"name": "mi foto", "out_dir": dest_dir, "send_phone": False}
        w._ask_save_as = ask
        self.send(w, "enter", (100, 100), "foto.png")
        self.spin(1.2)
        c = self.chip(w, "jpg").rect.center()
        self.send(w, "drop", (c.x(), c.y()), "foto.png")
        self.assertTrue(self.wait_for(lambda: (dest_dir / "mi foto.jpg").exists()))
        self.assertEqual(asked, [([str(self.work / "foto.png")], "jpg", False)])
        self.assertFalse((self.work / "foto.jpg").exists())                              # no se guardó junto al original: se eligió otra carpeta
        self.assertTrue(self.wait_for(lambda: "mi foto.jpg" in w.toast_lbl.text()))

    def test_si_se_cancela_la_ventana_no_se_convierte(self):
        w = self.window()
        self.img("foto.png")
        w._ask_save_as = lambda *a: None
        self.send(w, "enter", (100, 100), "foto.png")
        self.spin(1.2)
        c = self.chip(w, "jpg").rect.center()
        self.send(w, "drop", (c.x(), c.y()), "foto.png")
        self.spin(1.0)
        self.assertEqual(sorted(p.name for p in self.work.iterdir()), ["foto.png"])

    def test_convertir_y_mandar_al_celular(self):
        from unittest import mock
        w = self.window()
        self.img("foto.png")
        w._companion_up = lambda: True
        sent = []
        with mock.patch("nova.companion.cli.send_outputs", side_effect=lambda d: sent.append(list(d)) or ([Path(d[0])], [])):
            w.convert_files([str(self.work / "foto.png")], "jpg", False, {"name": None, "out_dir": None, "send_phone": True})
            self.assertTrue(self.wait_for(lambda: "Enviado al celular" in w.toast_lbl.text()))
        self.assertEqual([Path(x).name for x in sent[0]], ["foto.jpg"])
        self.assertIn("✔ foto.jpg", w.toast_lbl.text())

    def test_unir_imagenes_respeta_nombre_y_carpeta(self):
        w = self.window()
        self.img("a.png")
        self.img("b.png")
        out = self.dir / "pdfs"
        out.mkdir()
        w.convert_files([str(self.work / "a.png"), str(self.work / "b.png")], "pdf", True, {"name": "juntas", "out_dir": out, "send_phone": False})
        self.assertTrue(self.wait_for(lambda: (out / "juntas.pdf").exists()))
        self.assertTrue(self.wait_for(lambda: "juntas.pdf" in w.toast_lbl.text()))

    def test_muestra_los_formatos_y_convierte_al_soltar_sobre_uno(self):
        w = self.window()
        self.img("foto.png")
        ev = self.send(w, "enter", (100, 100), "foto.png")
        self.assertTrue(ev.isAccepted() and w.dropzone.isVisible())
        labels = [c.label for c in w.dropzone.chips]
        self.assertIn("JPG", labels)
        self.assertNotIn("PNG", labels)  # el propio formato no se ofrece
        self.assertEqual(labels[-1], "⚙ Más opciones")
        self.spin(1.2)  # termina la animación
        c = self.chip(w, "jpg").rect.center()
        self.send(w, "move", (c.x(), c.y()), "foto.png")
        self.assertEqual(w.dropzone.chips[w.dropzone.hover].fmt, "jpg")
        self.send(w, "drop", (c.x(), c.y()), "foto.png")
        self.assertIsNotNone(w.dropzone.confirm)  # un destello de confirmación antes de irse
        for _ in range(60):
            self.spin(0.02)
            if not w.dropzone.isVisible():
                break
        self.assertFalse(w.dropzone.isVisible())
        for _ in range(100):
            self.spin(0.05)
            if (self.work / "foto.jpg").exists() and "foto.jpg" in w.toast_lbl.text():
                break
        self.assertTrue((self.work / "foto.jpg").is_file())
        self.assertIn("foto.jpg", w.toast_lbl.text())  # el aviso llega un instante después de que el archivo exista

    def test_salir_de_la_ventana_esconde_la_capa(self):
        w = self.window()
        self.img("foto.png")
        self.send(w, "enter", (100, 100), "foto.png")
        self.send(w, "leave", (0, 0))
        self.spin(0.4)
        self.assertFalse(w.dropzone.isVisible())

    def test_con_contrasena_no_convierte_y_abre_la_ventana(self):
        if not convert.capabilities()["pypdf"]:
            self.skipTest("falta pypdf")
        w = self.window()
        self.pdf("p.pdf", pages=1, password="secreta")
        self.send(w, "enter", (100, 100), "p.pdf")
        unlock = next(ch for ch in w.dropzone.chips if ch.fmt == convert.UNLOCK)
        c = unlock.rect.center()
        self.send(w, "drop", (c.x(), c.y()), "p.pdf")
        self.spin(0.3)
        self.assertTrue(w._conv.isVisible())
        self.assertEqual(w._conv.to.currentData(), convert.UNLOCK)
        self.assertEqual([Path(p).name for p in w._conv.paths], ["p.pdf"])
        self.assertEqual(os.listdir(self.work), ["p.pdf"])  # no se creó nada sin la contraseña

    def test_varias_imagenes_ofrecen_unirlas_y_lo_desconocido_abre_la_ventana(self):
        w = self.window()
        self.img("1.png"), self.img("2.jpg")
        (self.work / "x.py").write_text("1")
        self.send(w, "enter", (100, 100), "1.png", "2.jpg")
        self.assertIn("PDF único", [c.label for c in w.dropzone.chips])
        w.dropzone.cancel()
        self.send(w, "enter", (100, 100), "x.py")
        self.assertEqual(w.dropzone.paths, [])
        self.assertTrue(w.dropzone.isVisible())
