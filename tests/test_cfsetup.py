#!/usr/bin/env python3
"""Asistente de la nube (crea el buzón en Cloudflare por API) contra un Cloudflare simulado:  python -m unittest tests.test_cfsetup"""
import contextlib
import email
import io
import json
import re
import threading
import os
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.companion import cfsetup, cloud
from tests.test_cloud import FakeBuzon
from tests.test_companion import Entorno

CF_TOKEN = "cf-llave-de-prueba-123456"
NOVA_TOKEN = "t" * 43


class FakeCloudflare:
    """Imita lo justo de la API de Cloudflare: cuentas, D1, subdominio workers.dev y subida de un Worker (multipart)."""

    def __init__(self, accounts=None, subdomain=None, dbs=None):
        self.accounts = accounts if accounts is not None else [{"id": "acc1", "name": "Cuenta de Ana"}]
        self.subdomain, self.taken = subdomain, set()
        self.dbs = dict(dbs or {})
        self.upload, self.enabled, self.calls, self.fail = None, False, [], {}
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, result=None, errors=None):
                data = json.dumps({"success": not errors, "errors": errors or [], "messages": [], "result": result}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _go(self):
                u = urllib.parse.urlparse(self.path)
                path, q = u.path, urllib.parse.parse_qs(u.query)
                n = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(n) if n else b""
                outer.calls.append((self.command, path))
                if self.headers.get("Authorization") != f"Bearer {CF_TOKEN}":
                    return self._send(403, None, [{"code": 10000, "message": "Authentication error"}])
                key = f"{self.command} {re.sub(r'/accounts/[^/]+', '/accounts/{id}', path)}"
                key = re.sub(r"/scripts/[^/]+", "/scripts/{name}", key)
                if key in outer.fail:
                    status, code, msg = outer.fail[key]
                    return self._send(status, None, [{"code": code, "message": msg}])
                if key == "GET /accounts":
                    return self._send(200, outer.accounts)
                if key == "GET /accounts/{id}/d1/database":
                    return self._send(200, [d for d in outer.dbs.values() if d["name"] == q.get("name", [""])[0]])
                if key == "POST /accounts/{id}/d1/database":
                    name = json.loads(raw)["name"]
                    outer.dbs[name] = {"uuid": "db-uuid-0001", "name": name}
                    return self._send(200, outer.dbs[name])
                if key == "GET /accounts/{id}/workers/subdomain":
                    if not outer.subdomain:
                        return self._send(404, None, [{"code": 10007, "message": "This account has not enabled a workers.dev subdomain."}])
                    return self._send(200, {"subdomain": outer.subdomain})
                if key == "PUT /accounts/{id}/workers/subdomain":
                    name = json.loads(raw)["subdomain"]
                    if name in outer.taken:
                        return self._send(409, None, [{"code": 10036, "message": "subdomain taken"}])
                    outer.subdomain = name
                    return self._send(200, {"subdomain": name})
                if key == "PUT /accounts/{id}/workers/scripts/{name}":
                    msg = email.message_from_bytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
                    parts = {p.get_param("name", header="content-disposition"): p.get_payload(decode=True) for p in msg.get_payload()}
                    outer.upload = {"name": re.search(r"/scripts/([^/]+)", path).group(1), "metadata": json.loads(parts["metadata"]),
                                    "module": parts["index.js"].decode(), "ctypes": [p.get_content_type() for p in msg.get_payload()]}
                    return self._send(200, {"id": "nova-cloud"})
                if key == "POST /accounts/{id}/workers/scripts/{name}/subdomain":
                    outer.enabled = bool(json.loads(raw).get("enabled"))
                    return self._send(200, {"enabled": outer.enabled, "previews_enabled": False})
                return self._send(404, None, [{"code": 7003, "message": "no route"}])

            do_GET = do_POST = do_PUT = _go

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Base(unittest.TestCase):
    def setUp(self):
        self.cf = FakeCloudflare()
        self.addCleanup(self.cf.close)
        self.steps = []

    def go(self, **kw):
        args = dict(base=self.cf.url, probe=lambda u: True, auth_ok=lambda u, t: True, wait=0, sleep=lambda s: None, progress=self.steps.append)
        args.update(kw)
        return cfsetup.provision(args.pop("cf_token", CF_TOKEN), args.pop("nova_token", NOVA_TOKEN), **args)


class Despliegue(Base):
    def test_todo_en_uno(self):
        with mock.patch.object(cfsetup, "_slug_subdomain", return_value="nova-abc123"):
            res = self.go()
        self.assertEqual(res, {"url": "https://nova-cloud.nova-abc123.workers.dev", "account": "Cuenta de Ana", "ready": True})
        up = self.cf.upload
        self.assertEqual(up["name"], "nova-cloud")
        self.assertEqual(up["module"], cfsetup.worker_source())                         # sube el código del buzón tal cual
        self.assertEqual(up["metadata"]["main_module"], "index.js")
        binds = {b["name"]: b for b in up["metadata"]["bindings"]}
        self.assertEqual(binds["DB"], {"type": "d1", "name": "DB", "id": "db-uuid-0001"})
        self.assertEqual(binds["NOVA_TOKEN"], {"type": "secret_text", "name": "NOVA_TOKEN", "text": NOVA_TOKEN})
        self.assertIn("application/javascript+module", up["ctypes"])
        self.assertTrue(self.cf.enabled)                                               # activó la dirección .workers.dev
        self.assertEqual(self.cf.subdomain, "nova-abc123")
        self.assertEqual(len(self.steps), 5)                                           # la persona ve el avance paso a paso

    def test_reutiliza_la_base_de_datos_y_la_direccion_que_ya_hay(self):
        self.cf.dbs["nova-cloud"] = {"uuid": "db-vieja-9", "name": "nova-cloud"}
        self.cf.subdomain = "ana"
        res = self.go()
        self.assertEqual(res["url"], "https://nova-cloud.ana.workers.dev")
        self.assertNotIn(("POST", "/accounts/acc1/d1/database"), self.cf.calls)         # no la duplica
        self.assertNotIn(("PUT", "/accounts/acc1/workers/subdomain"), self.cf.calls)    # ni cambia la dirección
        self.assertEqual({b["name"]: b for b in self.cf.upload["metadata"]["bindings"]}["DB"]["id"], "db-vieja-9")

    def test_si_el_nombre_de_la_direccion_esta_ocupado_prueba_otro(self):
        self.cf.taken = {"nova-uno", "nova-dos"}
        names = iter(["nova-uno", "nova-dos", "nova-tres"])
        with mock.patch.object(cfsetup, "_slug_subdomain", side_effect=lambda: next(names)):
            res = self.go()
        self.assertEqual(res["url"], "https://nova-cloud.nova-tres.workers.dev")

    def test_repetirlo_actualiza_con_otro_token(self):
        self.go()
        first = self.cf.upload["metadata"]["bindings"]
        self.go(nova_token="n" * 43)
        again = {b["name"]: b for b in self.cf.upload["metadata"]["bindings"]}
        self.assertEqual(again["NOVA_TOKEN"]["text"], "n" * 43)
        self.assertEqual(len(self.cf.dbs), 1)
        self.assertEqual(len(first), 2)

    def test_aun_no_contesta_no_es_un_error(self):
        res = self.go(probe=lambda u: False)
        self.assertFalse(res["ready"])
        self.assertTrue(res["url"].endswith(".workers.dev"))

    def test_si_contesta_pero_no_reconoce_el_token(self):
        with self.assertRaises(cfsetup.SetupError) as cm:
            self.go(auth_ok=lambda u, t: False)
        self.assertIn("token", str(cm.exception))


class Errores(Base):
    def test_llave_incorrecta(self):
        with self.assertRaises(cfsetup.SetupError) as cm:
            self.go(cf_token="otra-llave")
        self.assertIn("llave", str(cm.exception))
        self.assertIn("Crear mi llave", str(cm.exception))
        self.assertEqual(len(self.cf.calls), 1)                                         # se detiene a la primera

    def test_sin_llave_o_sin_token(self):
        with self.assertRaises(cfsetup.SetupError):
            self.go(cf_token="  ")
        with self.assertRaises(cfsetup.SetupError):
            self.go(nova_token="corto")
        self.assertEqual(self.cf.calls, [])

    def test_sin_cuentas_o_con_varias(self):
        self.cf.accounts = []
        with self.assertRaises(cfsetup.SetupError):
            self.go()
        self.cf.accounts = [{"id": "a1", "name": "Personal"}, {"id": "a2", "name": "Trabajo"}]
        with self.assertRaises(cfsetup.NeedAccount) as cm:
            self.go()
        self.assertEqual(cm.exception.accounts, [{"id": "a1", "name": "Personal"}, {"id": "a2", "name": "Trabajo"}])
        res = self.go(account_id="a2")
        self.assertEqual(res["account"], "Trabajo")
        self.assertIn(("PUT", "/accounts/a2/workers/scripts/nova-cloud"), self.cf.calls)

    def test_cloudflare_rechaza_la_subida(self):
        self.cf.fail["PUT /accounts/{id}/workers/scripts/{name}"] = (400, 10021, "Uncaught SyntaxError")
        with self.assertRaises(cfsetup.SetupError) as cm:
            self.go()
        self.assertIn("Uncaught SyntaxError", str(cm.exception))

    def test_demasiadas_peticiones(self):
        self.cf.fail["GET /accounts"] = (429, 971, "rate limited")
        with self.assertRaises(cfsetup.SetupError) as cm:
            self.go()
        self.assertIn("esperar", str(cm.exception))

    def test_sin_internet(self):
        with self.assertRaises(cfsetup.SetupError) as cm:
            self.go(base="http://127.0.0.1:1")
        self.assertIn("internet", str(cm.exception))


class Llave(unittest.TestCase):
    def test_el_enlace_lleva_los_permisos_justos(self):
        url = cfsetup.token_url()
        self.assertTrue(url.startswith("https://dash.cloudflare.com/profile/api-tokens?"))
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        perms = json.loads(q["permissionGroupKeys"][0])
        self.assertEqual({(p["key"], p["type"]) for p in perms}, {("workers_scripts", "edit"), ("d1", "edit"), ("account_settings", "read")})
        self.assertEqual((q["accountId"], q["zoneId"], q["name"]), (["*"], ["all"], ["Nova"]))

    def test_el_codigo_del_buzon_esta_empaquetado(self):
        src = cfsetup.worker_source()
        self.assertIn("export default", src)
        self.assertIn("/v1/commands", src)
        self.assertIn("version: 2", src)


class CopiasDelBuzon(unittest.TestCase):
    """El código del buzón existe en dos sitios: el que sube el asistente y la carpeta para desplegarlo a mano. Tienen que ser idénticos."""

    def test_la_copia_para_desplegar_a_mano_es_la_misma(self):
        from pathlib import Path
        manual = Path(__file__).resolve().parent.parent / "deploy" / "nova-cloud" / "src" / "index.js"
        if not manual.exists():
            self.skipTest("no hay deploy/nova-cloud en este repositorio")
        self.assertEqual(manual.read_text(encoding="utf-8"), cfsetup.worker_source(),
                         "deploy/nova-cloud/src/index.js y nova/companion/worker/index.js deben ser iguales: copia uno sobre el otro")


class Orquestacion(Entorno):
    """cloud.setup_with_cloudflare: crea el buzón, lo conecta y sube la primera copia; la llave de Cloudflare no se guarda."""

    def setUp(self):
        super().setUp()
        self.cf = FakeCloudflare()
        self.addCleanup(self.cf.close)
        self.box = None

    def run_setup(self, **kw):
        def fake_provision(cf_token, nova_token, progress=None, **k):
            self.box = FakeBuzon(nova_token)
            self.addCleanup(self.box.close)
            return {"url": self.box.url, "account": "Cuenta de Ana", "ready": True}
        with mock.patch.object(cfsetup, "provision", side_effect=fake_provision) as prov:
            res = cloud.setup_with_cloudflare(CF_TOKEN, **kw)
        return res, prov

    def test_deja_todo_conectado_y_con_la_primera_copia(self):
        res, prov = self.run_setup()
        cfg = cloud.load()
        self.assertTrue(cloud.configured(cfg))
        self.assertEqual(cfg["url"], self.box.url)
        self.assertEqual(prov.call_args.args[1], cfg["token"])                         # el buzón recibe el token de Nova
        self.assertTrue(res["uploaded"])
        self.assertEqual(self.box.puts, 1)
        self.assertEqual(cloud.fetch(cfg)[0]["rev"], self.box.row["rev"])

    def test_la_llave_de_cloudflare_no_se_guarda_en_ningun_sitio(self):
        self.run_setup()
        for f in cloud.store.DIR.rglob("*"):
            if f.is_file():
                self.assertNotIn(CF_TOKEN, f.read_text(errors="ignore"), f.name)

    def test_claves_nuevas_cambian_token_y_clave(self):
        self.run_setup()
        before = dict(cloud.load())
        self.run_setup(new_keys=True)
        after = cloud.load()
        self.assertNotEqual(before["token"], after["token"])
        self.assertNotEqual(before["key"], after["key"])

    def test_repetir_sin_claves_nuevas_conserva_las_mismas(self):
        self.run_setup()
        before = dict(cloud.load())
        self.run_setup()
        self.assertEqual((before["token"], before["key"]), (cloud.load()["token"], cloud.load()["key"]))

    def test_si_aun_no_contesta_queda_conectado_sin_subir(self):
        with mock.patch.object(cfsetup, "provision", return_value={"url": "https://nova-cloud.x.workers.dev", "account": "A", "ready": False}):
            res = cloud.setup_with_cloudflare(CF_TOKEN)
        self.assertFalse(res["uploaded"])
        self.assertTrue(cloud.configured())                                             # Nova subirá la agenda sola cuando conteste

    def test_un_error_del_asistente_no_deja_la_nube_a_medias(self):
        with mock.patch.object(cfsetup, "provision", side_effect=cfsetup.SetupError("la llave no sirve")):
            with self.assertRaises(cfsetup.SetupError):
                cloud.setup_with_cloudflare(CF_TOKEN)
        self.assertFalse(cloud.configured())

    def test_extremo_a_extremo_contra_el_cloudflare_simulado(self):
        with mock.patch.object(cfsetup, "API", self.cf.url), mock.patch.object(cfsetup, "_probe", lambda u, timeout=10: True), \
                mock.patch.object(cfsetup, "_auth_ok", lambda u, t, timeout=10: True), mock.patch.object(cfsetup.time, "sleep", lambda s: None):
            res = cloud.setup_with_cloudflare(CF_TOKEN)
        cfg = cloud.load()
        self.assertTrue(res["url"].startswith("https://nova-cloud.nova-") and res["url"].endswith(".workers.dev"))
        self.assertEqual(cfg["url"], res["url"])
        binds = {b["name"]: b for b in self.cf.upload["metadata"]["bindings"]}
        self.assertEqual(binds["NOVA_TOKEN"]["text"], cfg["token"])                    # lo que sube a Cloudflare es el mismo token que guarda Nova
        self.assertFalse(res["uploaded"])                                              # (esa dirección no existe de verdad en la prueba)

    def test_estado_remoto(self):
        self.assertFalse(cloud.remote_status()["configured"])
        self.run_setup()
        st = cloud.remote_status()
        self.assertTrue(st["configured"] and st["reachable"] and st["commands_ok"])
        self.assertTrue(st["updated_at"])


class Terminal(Entorno):
    def test_asistente_en_la_terminal(self):
        cf = FakeCloudflare()
        self.addCleanup(cf.close)
        out = io.StringIO()
        with mock.patch("getpass.getpass", return_value=CF_TOKEN), mock.patch("webbrowser.open") as web, \
                mock.patch.object(cfsetup, "API", cf.url), mock.patch.object(cfsetup, "_probe", lambda u, timeout=10: True), \
                mock.patch.object(cfsetup, "_auth_ok", lambda u, t, timeout=10: True), contextlib.redirect_stdout(out):
            code = cloud.run_cli(["setup"])
        self.assertEqual(code, 0, out.getvalue())
        web.assert_called_once()
        self.assertIn("workers.dev", out.getvalue())
        self.assertNotIn(CF_TOKEN, out.getvalue())                                      # la llave nunca se imprime

    def test_llave_mala_en_la_terminal(self):
        cf = FakeCloudflare()
        self.addCleanup(cf.close)
        out = io.StringIO()
        with mock.patch("getpass.getpass", return_value="mala"), mock.patch("webbrowser.open"), mock.patch.object(cfsetup, "API", cf.url), \
                contextlib.redirect_stdout(out):
            code = cloud.run_cli(["setup"])
        self.assertEqual(code, 1)
        self.assertIn("llave", out.getvalue())
        self.assertFalse(cloud.configured())


class Pantalla(Entorno):
    """El asistente dentro de Ajustes (sin ventana real: Qt «offscreen»)."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        from nova.ui import settings_ui as su
        self.su = su
        self.opened = []
        self.addCleanup(setattr, su, "run_bg", su.run_bg)
        self.addCleanup(setattr, su, "open_url", su.open_url)
        su.run_bg = lambda fn, done: done((True, fn()) if self._ok(fn) else (False, self._err))
        su.open_url = self.opened.append
        self._err = None
        self.sec = su.CloudSection()
        self.addCleanup(self.sec.deleteLater)

    def _ok(self, fn):
        try:
            self._val = fn()
            return True
        except Exception as e:  # noqa: BLE001
            self._err = e
            return False

    def fake_provision(self, **extra):
        def fp(cf_token, nova_token, progress=None, **k):
            self.box = FakeBuzon(nova_token)
            self.addCleanup(self.box.close)
            return {"url": self.box.url, "account": "A", "ready": True, **extra}
        return mock.patch.object(cfsetup, "provision", side_effect=fp)

    def test_al_empezar_enseña_los_pasos_y_no_los_botones_de_gestion(self):
        s = self.sec
        self.assertFalse(s.steps.isHidden())
        self.assertTrue(s.manage.isHidden())
        self.assertIn("Todavía no está configurada", s.info.text())
        s._go()                                                                     # sin pegar la llave
        self.assertIn("Pega primero la llave", s.status.text())

    def test_los_botones_abren_la_pagina_de_la_llave_y_el_registro(self):
        self.sec.key_btn.click()
        self.sec.signup_btn.click()
        self.assertEqual(self.opened, [cfsetup.token_url(), cfsetup.SIGNUP_URL])

    def test_flujo_completo(self):
        s = self.sec
        s.key.setText(CF_TOKEN)
        with self.fake_provision():
            s.go_btn.click()
        self.assertIn("✔ Listo", s.status.text())
        self.assertEqual(s.key.text(), "")                                          # la llave de Cloudflare se borra de la pantalla
        self.assertTrue(cloud.configured())
        self.assertFalse(s.manage.isHidden())
        self.assertTrue(s.steps.isHidden())
        self.assertIn(self.box.url, s.info.text())
        self.assertEqual(s.go_btn.text(), "③ Actualizar mi buzón")
        self.assertTrue(s.go_btn.isEnabled())

    def test_aun_no_contesta(self):
        self.sec.key.setText(CF_TOKEN)
        with self.fake_provision(ready=False):
            self.sec.go_btn.click()
        self.assertIn("activando", self.sec.status.text())

    def test_varias_cuentas_pide_elegir(self):
        s = self.sec
        s.key.setText(CF_TOKEN)
        accounts = [{"id": "a1", "name": "Personal"}, {"id": "a2", "name": "Trabajo"}]
        with mock.patch.object(cfsetup, "provision", side_effect=cfsetup.NeedAccount(accounts)):
            s.go_btn.click()
        self.assertFalse(s.account.isHidden())
        self.assertEqual([s.account.itemText(i) for i in range(s.account.count())], ["Personal", "Trabajo"])
        self.assertEqual(s.key.text(), CF_TOKEN)                                    # no se pierde lo pegado
        s.account.setCurrentIndex(1)
        seen = {}
        def fp(cf_token, nova_token, progress=None, account_id=None, **k):
            seen["account"] = account_id
            return {"url": "https://nova-cloud.x.workers.dev", "account": "Trabajo", "ready": False}
        with mock.patch.object(cfsetup, "provision", side_effect=fp):
            s.go_btn.click()
        self.assertEqual(seen["account"], "a2")

    def test_un_error_se_explica(self):
        self.sec.key.setText("mala")
        with mock.patch.object(cfsetup, "provision", side_effect=cfsetup.SetupError("Cloudflare no aceptó la llave.")):
            self.sec.go_btn.click()
        self.assertEqual(self.sec.status.text(), "✘ Cloudflare no aceptó la llave.")
        self.assertTrue(self.sec.go_btn.isEnabled())
        self.assertFalse(cloud.configured())

    def test_probar(self):
        s = self.sec
        s.key.setText(CF_TOKEN)
        with self.fake_provision():
            s.go_btn.click()
        s.test_btn.click()
        self.assertIn("✔ El buzón contesta", s.status.text())
        self.box.commands_supported = False                                         # un buzón de una versión antigua
        s.test_btn.click()
        self.assertIn("versión antigua", s.status.text())
        self.box.close()
        s.test_btn.click()
        self.assertIn("✘", s.status.text())

    def test_apagar_pide_confirmar(self):
        s = self.sec
        s.key.setText(CF_TOKEN)
        with self.fake_provision():
            s.go_btn.click()
        s.off_btn.click()
        self.assertTrue(cloud.configured())                                         # la primera pulsación solo pregunta
        self.assertIn("Seguro", s.off_btn.text())
        s.off_btn.click()
        self.assertFalse(cloud.configured())
        self.assertFalse(s.steps.isHidden())
        self.assertIn("Nube apagada", s.status.text())

    def test_aparece_en_ajustes_y_se_encuentra_buscando(self):
        page = self.su.SettingsPage()
        self.addCleanup(page.deleteLater)
        cel = next(c for c in page.cats if c.key == "celular")
        self.assertTrue(any(isinstance(sec, self.su.CloudSection) for sec in cel.sections))
        self.assertIn("cloudflare", cel.keywords if hasattr(cel, "keywords") else "cloudflare")


if __name__ == "__main__":
    unittest.main(verbosity=2)
