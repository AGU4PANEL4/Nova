#!/usr/bin/env python3
"""Pruebas de buscar y abrir archivos por voz (files.py + frases en intents.py), con una carpeta de mentira:  python -m tests.test_files"""
import os
import subprocess
import tempfile
import types
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from nova.system import files
from nova.ai import intents

NOW = datetime(2026, 11, 18, 15, 0, 0).timestamp()          # miércoles
DAY = 86400


class Base(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        for d in ("Downloads", "Documents", "Pictures", "Music", "Documents/Contratos", ".cache/x", "node_modules/y", "Projects/app/node_modules"):
            (self.home / d).mkdir(parents=True)
        self._old = (Path.home, files.roots, files.download_dirs, files.subprocess, files.shutil.which)
        Path.home = classmethod(lambda cls: self.home)
        files.roots = lambda: [str(self.home / "Downloads"), str(self.home / "Documents"), str(self.home / "Pictures"), str(self.home / "Music"), str(self.home)]
        files.download_dirs = lambda: [str(self.home / "Downloads")]
        self.opened = []
        files.subprocess = types.SimpleNamespace(Popen=lambda cmd, **kw: self.opened.append(cmd), DEVNULL=subprocess.DEVNULL)  # solo para files.py
        files.shutil.which = lambda name: "/usr/bin/xdg-open"
        files.LAST.clear()
        self._now = time.time
        time.time = lambda: NOW + 1                          # el reloj que usan search/_walk coincide con NOW

    def tearDown(self):
        time.time = self._now
        Path.home, files.roots, files.download_dirs, files.subprocess, files.shutil.which = self._old

    def mk(self, rel, days_ago=0.0, content="x"):
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        t = NOW - days_ago * DAY
        os.utime(p, (t, t))
        return str(p)


class Parsing(unittest.TestCase):
    def test_request_pieces(self):
        r = files.parse_request("el pdf que descargué ayer", NOW)
        self.assertEqual((r.kind, r.downloads, r.marked, files.stems(r.query)), ("pdf", True, True, []))
        self.assertLess(r.when[0], NOW)
        r = files.parse_request("mi contrato de arriendo en mis archivos")
        self.assertEqual((files.stems(r.query), r.marked, r.kind), (["contr", "arrie"], True, ""))
        r = files.parse_request("el último archivo que descargué")
        self.assertEqual((r.latest, r.downloads, r.marked), (True, True, True))
        self.assertFalse(files.parse_request("firefox").marked)                    # «abre firefox» es un programa, no un archivo
        self.assertFalse(files.parse_request("la carpeta de descargas").marked)

    def test_dates(self):
        s, e = files.parse_when("ayer", NOW)
        self.assertEqual(datetime.fromtimestamp(s).day, 17)
        self.assertEqual(e - s, DAY)
        s, e = files.parse_when("hoy", NOW)
        self.assertTrue(s <= NOW < e)
        s, e = files.parse_when("esta semana", NOW)
        self.assertEqual(datetime.fromtimestamp(s).weekday(), 0)                  # desde el lunes
        s, e = files.parse_when("la semana pasada", NOW)
        self.assertEqual((datetime.fromtimestamp(s).weekday(), e - s), (0, 7 * DAY))
        s, e = files.parse_when("antes de ayer", NOW)
        self.assertEqual(datetime.fromtimestamp(s).day, 16)
        s, e = files.parse_when("el mes pasado", NOW)
        self.assertEqual(datetime.fromtimestamp(s).month, 10)
        self.assertIsNone(files.parse_when("el contrato", NOW))


class Searching(Base):
    def test_by_name_is_accent_and_case_insensitive_and_all_words_must_match(self):
        a = self.mk("Documents/Contratos/Contrato_Arriendo_2026.pdf")
        self.mk("Documents/Contrato de trabajo.pdf")
        r = files.search(files.parse_request("mi contrato de arriendo"), now=NOW)
        self.assertEqual([f.path for f in r], [a])
        self.assertEqual(len(files.search(files.parse_request("contrato"), now=NOW)), 2)

    def test_by_kind_and_date(self):
        old = self.mk("Downloads/vieja.pdf", 10)
        yesterday = self.mk("Downloads/factura.pdf", 1)
        self.mk("Downloads/foto.jpg", 1)
        r = files.search(files.parse_request("el pdf que descargué ayer"), now=NOW)
        self.assertEqual([f.path for f in r], [yesterday])
        self.assertIn(old, [f.path for f in files.search(files.parse_request("los pdf"), now=NOW)])

    def test_downloaded_means_only_the_downloads_folder(self):
        a = self.mk("Downloads/a.pdf", 1)
        self.mk("Documents/b.pdf", 1)
        r = files.search(files.parse_request("el pdf que descargué ayer"), now=NOW)
        self.assertEqual([f.path for f in r], [a])

    def test_latest_sorts_by_time_and_partial_downloads_are_ignored(self):
        self.mk("Downloads/viejo.zip", 5)
        new = self.mk("Downloads/nuevo.zip", 0.1)
        self.mk("Downloads/en_curso.mp4.part", 0.0)
        self.mk("Downloads/otro.crdownload", 0.0)
        r = files.search(files.parse_request("el último archivo que descargué"), now=NOW)
        self.assertEqual(r[0].path, new)
        self.assertFalse(any(f.path.endswith((".part", ".crdownload")) for f in r))

    def test_hidden_and_programming_folders_are_skipped(self):
        self.mk(".cache/x/secreto.pdf")
        self.mk("node_modules/y/lib.pdf")
        self.mk("Projects/app/node_modules/z.pdf")
        ok = self.mk("Projects/app/manual.pdf")
        r = files.search(files.parse_request("los pdf"), now=NOW)
        self.assertEqual([f.path for f in r], [ok])

    def test_depth_limit(self):
        self.mk("Documents/a/b/c/d/profundo.pdf")
        self.assertEqual(files.search(files.parse_request("profundo"), now=NOW), [])

    def test_name_match_beats_folder_match(self):
        folder = self.mk("Documents/Contratos/escaneo_1.pdf")
        name = self.mk("Documents/Otros/contrato_luz.pdf")
        r = files.search(files.parse_request("contrato"), now=NOW)
        self.assertEqual(r[0].path, name)
        self.assertIn(folder, [f.path for f in r])

    def test_confident(self):
        self.mk("Documents/contrato_luz.pdf")
        self.mk("Documents/Contratos/escaneo.pdf")
        req = files.parse_request("contrato")
        self.assertTrue(files.confident(files.search(req, now=NOW), req))          # uno claramente mejor
        self.mk("Documents/contrato_agua.pdf")
        self.assertFalse(files.confident(files.search(req, now=NOW), req))         # dos empatados: se pregunta


class Opening(Base):
    def test_opens_with_xdg_open(self):
        p = self.mk("Documents/nota.txt")
        files.open_path(p)
        self.assertEqual(self.opened, [["xdg-open", p]])

    def test_refuses_programs_scripts_outside_home_and_missing(self):
        sh = self.mk("Downloads/instalar.sh")
        exe = self.mk("Downloads/algo.AppImage")
        bin_ = self.mk("Downloads/herramienta")
        os.chmod(bin_, 0o755)
        for p in (sh, exe, bin_):
            with self.assertRaisesRegex(files.FilesError, "programa o un guion"):
                files.open_path(p)
        with self.assertRaisesRegex(files.FilesError, "carpeta personal"):
            files.open_path("/etc/passwd")
        with self.assertRaisesRegex(files.FilesError, "ya no está"):
            files.open_path(str(self.home / "no_existe.pdf"))
        self.assertEqual(self.opened, [])

    def test_symlink_pointing_outside_home_is_refused(self):
        link = self.home / "Documents" / "atajo.txt"
        link.symlink_to("/etc/hostname")
        with self.assertRaisesRegex(files.FilesError, "carpeta personal"):
            files.open_path(str(link))

    def test_ordinals_refer_to_the_last_list(self):
        a, b = self.mk("Documents/a_informe.pdf", 2), self.mk("Documents/b_informe.pdf", 1)
        with self.assertRaisesRegex(files.FilesError, "ningún archivo"):
            files.open_nth("primero")
        spoken, chat = files.run("informe", open_it=True, now=NOW)
        self.assertIn("Dime cuál abro", spoken)                                   # empatados: pregunta
        self.assertEqual(self.opened, [])
        files.open_nth("segundo")
        self.assertEqual(len(self.opened), 1)
        with self.assertRaisesRegex(files.FilesError, "no está en la lista"):
            files.open_nth("sexto")


class Phrases(Base):
    def run_phrase(self, text):
        job = intents.resolve(text)
        if job is None:
            return None, []
        said = []
        return job(said.append), said

    def test_open_the_pdf_i_downloaded_yesterday(self):
        p = self.mk("Downloads/factura_luz.pdf", 1)
        time.time = lambda: NOW
        reply, said = self.run_phrase("abre el pdf que descargué ayer")
        self.assertEqual(said, ["Abriendo factura luz."])
        self.assertEqual(self.opened, [["xdg-open", p]])
        self.assertIn("factura_luz.pdf", reply)

    def test_open_the_latest_download(self):
        self.mk("Downloads/viejo.zip", 5)
        new = self.mk("Downloads/nuevo.zip", 0.2)
        self.run_phrase("abre el último archivo que descargué")
        self.assertEqual(self.opened, [["xdg-open", new]])

    def test_ambiguous_asks_then_ordinal_opens(self):
        a, b = self.mk("Documents/informe_a.pdf", 3), self.mk("Documents/informe_b.pdf", 2)
        reply, said = self.run_phrase("abre el pdf informe")
        self.assertIn("Encontré 2", said[0])
        self.assertEqual(self.opened, [])
        reply, said = self.run_phrase("abre el segundo")
        self.assertEqual(len(self.opened), 1)

    def test_find_without_opening(self):
        self.mk("Documents/Contratos/contrato_arriendo.pdf")
        reply, said = self.run_phrase("busca mi contrato de arriendo en mis archivos")
        self.assertTrue(said[0].startswith("Encontré uno"))
        self.assertEqual(self.opened, [])
        reply, said = self.run_phrase("dónde dejé el contrato de arriendo")
        self.assertTrue(said[0].startswith("Encontré uno"))

    def test_nothing_found(self):
        reply, said = self.run_phrase("abre el pdf que descargué ayer")
        self.assertEqual(said, ["No encontré ningún pdf así."])

    def test_refusal_is_spoken(self):
        self.mk("Downloads/instalar.sh", 0.1)
        os.chmod(self.home / "Downloads/instalar.sh", 0o755)
        reply, said = self.run_phrase("abre el último archivo que descargué")
        self.assertIn("programa o un guion", said[0])

    def test_phrases_about_apps_web_or_other_things_are_left_alone(self):
        self.mk("Downloads/a.pdf", 1)
        for t in ("abre firefox", "abre la carpeta de descargas", "busca recetas de arroz", "busca noticias de hoy", "abre spotify",
                  "abre el segundo", "pon el pdf"):
            files.LAST.clear()
            self.assertIsNone(self.run_phrase(t)[0], t)


class Tools(Base):
    def test_find_files_tool(self):
        from nova.ai import tools
        self.mk("Documents/plano_casa.pdf")
        out = tools.find_files("el plano de la casa")
        self.assertIn("plano casa", out)
        self.assertEqual(self.opened, [])
        out = tools.find_files("el plano de la casa", open=True)
        self.assertEqual(len(self.opened), 1)
        self.assertIn("Abriendo", out)
        self.assertIn("No encontré", tools.find_files("algo que no existe xyz"))
        self.assertEqual(tools.open_file(1)[:9], "Abriendo ") if files.LAST else None

    def test_find_files_result_is_untrusted_and_open_file_is_sensitive(self):
        from nova.ai import tools
        self.assertIn("find_files", tools.UNTRUSTED)
        self.assertIn("open_file", tools.SENSITIVE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
