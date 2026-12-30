#!/usr/bin/env python3
"""Conexión con el celular (API HTTPS + vinculación por QR):  python -m tests.test_companion"""
import hashlib
import http.client
import json
import os
import ssl
import tempfile
import time
import unittest
from pathlib import Path

from nova.ai import tools
from nova.companion import api, files, server, store, tlscert
from nova.core import config, private
from nova.features import notes
from nova.system import clip, cliphist
from tests.test_reminders import Aislado


class Entorno(Aislado):
    """Todo en carpetas temporales: nunca toca tus dispositivos, tu certificado ni tus carpetas reales."""

    def setUp(self):
        super().setUp()
        d = self.tmp / "companion"
        self._csaved = (store.DIR, store.DEVICES, store.PAIRING, tlscert.CERT, tlscert.KEY, config.COMPANION_INBOX, config.COMPANION_OUTBOX, config.COMPANION_MAX_MB, config.COMPANION_ON_RECEIVE)
        config.COMPANION_ON_RECEIVE = "nada"  # las pruebas nunca lanzan avisos ni abren archivos de verdad en tu escritorio
        store.DIR, store.DEVICES, store.PAIRING = d, d / "devices.json", d / "pairing.json"
        tlscert.CERT, tlscert.KEY = d / "cert.pem", d / "key.pem"
        config.COMPANION_INBOX, config.COMPANION_OUTBOX = str(self.tmp / "inbox"), str(self.tmp / "outbox")
        store.EVENTS.clear()

    def tearDown(self):
        (store.DIR, store.DEVICES, store.PAIRING, tlscert.CERT, tlscert.KEY, config.COMPANION_INBOX, config.COMPANION_OUTBOX, config.COMPANION_MAX_MB, config.COMPANION_ON_RECEIVE) = self._csaved
        super().tearDown()


class Almacen(Entorno):
    def test_el_codigo_es_de_un_solo_uso_y_nunca_se_repite(self):
        codes = {store.new_pairing()[0] for _ in range(3)}
        self.assertEqual(len(codes), 3)
        code = store.new_pairing()[0]
        self.assertGreaterEqual(len(code), 20)
        self.assertTrue(store.consume_code(code))
        self.assertFalse(store.consume_code(code))                              # ya gastado
        for junk in ("", "x" * 8, None, 12345678, "a" * 200):
            self.assertFalse(store.consume_code(junk))

    def test_el_codigo_caduca(self):
        code, _ = store.new_pairing(minutes=1)
        data = json.loads(store.PAIRING.read_text())
        data["codes"][-1]["expires"] = time.time() - 1
        store.PAIRING.write_text(json.dumps(data))
        self.assertFalse(store.consume_code(code))

    def test_solo_unos_pocos_codigos_vivos(self):
        for _ in range(6):
            store.new_pairing()
        self.assertEqual(len(store.pending_codes()), store.MAX_ACTIVE_CODES)

    def test_la_clave_no_se_guarda_en_claro_y_se_puede_revocar(self):
        did, token = store.add_device("Mi Pixel", "192.168.1.50")
        raw = store.DEVICES.read_text()
        self.assertNotIn(token, raw)                                             # solo su huella
        self.assertEqual(oct(os.stat(store.DEVICES).st_mode & 0o777), "0o600")
        self.assertEqual(store.find_device(token)["id"], did)
        self.assertIsNone(store.find_device(token + "x"))
        self.assertIsNone(store.find_device(""))
        self.assertEqual(store.devices()[0]["name"], "Mi Pixel")
        self.assertNotIn("hash", store.devices()[0])
        _, token2 = store.add_device("otro")
        self.assertNotEqual(token, token2)
        self.assertTrue(store.revoke(did))
        self.assertIsNone(store.find_device(token))
        self.assertFalse(store.revoke(did))

    def test_hay_un_maximo_de_celulares(self):
        for i in range(store.MAX_DEVICES):
            store.add_device(f"c{i}")
        with self.assertRaises(ValueError):
            store.add_device("uno más")

    def test_limite_de_intentos(self):
        lim = store.RateLimiter()
        self.assertEqual([lim.allow("ip", 3, 60) for _ in range(5)], [True, True, True, False, False])
        self.assertTrue(lim.allow("otra", 3, 60))

    def test_nombres_raros(self):
        _, t = store.add_device("\x00\x1b[31m" + "x" * 100)
        self.assertEqual(len(store.find_device(t)["name"]), 40)
        self.assertNotIn("\x00", store.find_device(t)["name"])


class Certificado(Entorno):
    def test_se_crea_una_vez_y_la_huella_es_la_del_certificado(self):
        cert, key, fp = tlscert.ensure(["192.168.1.20"])
        self.assertEqual(oct(os.stat(key).st_mode & 0o777), "0o600")
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        der = x509.load_pem_x509_certificate(cert.read_bytes()).public_bytes(serialization.Encoding.DER)
        self.assertEqual(fp, hashlib.sha256(der).hexdigest())
        self.assertEqual(tlscert.ensure()[2], fp)                                 # la segunda vez reutiliza el mismo
        self.assertEqual(tlscert.fingerprint(), fp)


class Red(unittest.TestCase):
    def test_solo_redes_locales(self):
        for ip in ("192.168.1.5", "10.0.0.2", "172.16.4.4", "127.0.0.1", "::1", "169.254.1.1", "::ffff:192.168.0.9", "fe80::1%wlan0", "100.101.102.103"):
            self.assertTrue(server.allowed(ip, tailscale=True), ip)
        for ip in ("8.8.8.8", "203.0.113.9", "172.32.0.1", "2001:4860:4860::8888", "no-es-ip", ""):
            self.assertFalse(server.allowed(ip, tailscale=True), ip)
        self.assertFalse(server.allowed("100.101.102.103", tailscale=False))     # Tailscale se puede apagar

    def test_el_enlace_del_qr_lleva_codigo_y_huella(self):
        url = server.link("CODIGO123", "192.168.1.20", 8731, "ab" * 32)
        self.assertTrue(url.startswith("https://192.168.1.20:8731/#pair=CODIGO123&fp=" + "ab" * 32))


class Servidor(Entorno):
    def setUp(self):
        super().setUp()
        self.events = []
        self.co = server.Companion(on_event=lambda t, p=None: self.events.append((t, p)), port=0, host="127.0.0.1")
        ok, msg = self.co.start()
        self.assertTrue(ok, msg)
        self.addCleanup(self.co.stop)
        self.ctx = ssl.create_default_context(cafile=str(tlscert.CERT))
        self.old_clip = (clip.available, clip.read, clip.write)
        self.clip_text, self.clip_written = "texto del PC", []
        clip.available = lambda: True
        clip.read = lambda limit=0: self.clip_text
        clip.write = lambda t: self.clip_written.append(t) or len(t)
        self.addCleanup(lambda: (setattr(clip, "available", self.old_clip[0]), setattr(clip, "read", self.old_clip[1]), setattr(clip, "write", self.old_clip[2])))
        self.token = self.pair()

    def call(self, method, path, body=None, token="", raw=None, headers=None):
        conn = http.client.HTTPSConnection("127.0.0.1", self.co.port, context=self.ctx, timeout=10)
        h = dict(headers or {})
        if token:
            h["Authorization"] = f"Bearer {token}"
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        if data is not None:
            h["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        payload = r.read()
        conn.close()
        try:
            return r.status, json.loads(payload), r
        except ValueError:
            return r.status, payload, r

    def pair(self, name="Mi Pixel"):
        code, _ = store.new_pairing()
        status, data, _ = self.call("POST", "/api/pair", {"code": code, "name": name})
        self.assertEqual(status, 200, data)
        return data["token"]

    def get(self, path):
        return self.call("GET", "/api/" + path, token=self.token)

    def post(self, path, body=None):
        return self.call("POST", "/api/" + path, body or {}, token=self.token)

    def delete(self, path):
        return self.call("DELETE", "/api/" + path, token=self.token)

    # ---- acceso ----
    def test_publico_solo_la_pagina_y_el_saludo(self):
        status, page, resp = self.call("GET", "/")
        self.assertEqual(status, 200)
        csp = resp.getheader("Content-Security-Policy")
        nonce = csp.split("nonce-")[1].split("'")[0]
        self.assertIn(f'nonce="{nonce}"', page.decode())                          # cada visita, su propia marca
        self.assertNotIn("__NONCE__", page.decode())
        self.assertNotIn("onclick=", page.decode())                               # sin manejadores en línea: la CSP los bloquearía
        status, hello, _ = self.call("GET", "/api/hello")
        self.assertEqual(hello["fingerprint"], tlscert.fingerprint())
        for path in ("/api/agenda", "/api/notes", "/api/files", "/api/clipboard", "/api/status"):
            self.assertEqual(self.call("GET", path)[0], 401, path)
        self.assertEqual(self.call("GET", "/api/agenda", token="clave-falsa-de-mas-de-veinte-caracteres")[0], 401)
        self.assertEqual(self.call("GET", "/otra-cosa")[0], 404)

    def test_vincular_con_un_codigo_de_un_solo_uso(self):
        code, _ = store.new_pairing()
        status, data, _ = self.call("POST", "/api/pair", {"code": code, "name": "Otro"})
        self.assertEqual(status, 200)
        self.assertEqual(data["fingerprint"], tlscert.fingerprint())
        self.assertEqual(self.call("GET", "/api/ping", token=data["token"])[1]["device"], "Otro")
        self.assertEqual(self.call("POST", "/api/pair", {"code": code, "name": "Copia"})[0], 403)   # el mismo QR no sirve otra vez
        self.assertTrue(any("vinculado" in t for t, _ in self.events))

    def test_adivinar_codigos_tiene_tope(self):
        codes = [self.call("POST", "/api/pair", {"code": "intento" + str(i) * 9})[0] for i in range(8)]
        self.assertEqual(codes[:5], [403] * 5)                                   # (la vinculación del setUp ya gastó 1 de los 6 intentos por minuto)
        self.assertEqual(codes[5:], [429, 429, 429])
        good, _ = store.new_pairing()
        self.assertEqual(self.call("POST", "/api/pair", {"code": good})[0], 429)  # ni siquiera el bueno, hasta que pase el minuto

    def test_una_red_no_permitida_se_rechaza(self):
        old = server.allowed
        server.allowed = lambda ip, tailscale=None: False
        try:
            self.assertEqual(self.call("GET", "/")[0], 403)
            self.assertEqual(self.get("agenda")[0], 403)
        finally:
            server.allowed = old

    def test_revocar_o_desvincular_corta_el_acceso(self):
        self.assertEqual(self.get("ping")[0], 200)
        self.assertEqual(self.post("unpair")[0], 200)
        self.assertEqual(self.get("ping")[0], 401)
        token = self.pair("Segundo")
        dev = store.find_device(token)
        store.revoke(dev["id"])
        self.assertEqual(self.call("GET", "/api/ping", token=token)[0], 401)

    def test_json_enorme_o_roto(self):
        self.assertEqual(self.call("POST", "/api/notes", token=self.token, raw=b"x" * (server.MAX_JSON + 10))[0], 400)
        self.assertEqual(self.call("POST", "/api/notes", token=self.token, raw=b"{no es json")[0], 400)

    # ---- temporizadores y recordatorios ----
    def test_temporizadores(self):
        status, data, _ = self.post("timers", {"minutes": 10, "message": "pasta"})
        self.assertEqual(status, 201)
        self.assertEqual(data["timers"][0]["text"], "pasta")
        self.assertAlmostEqual(data["timers"][0]["remaining"], 600, delta=3)
        self.assertEqual(self.post("timers", {"minutes": 0})[0], 400)
        self.assertEqual(self.post("timers", {"minutes": 99999})[0], 400)
        self.assertEqual(self.post("timers", {"minutes": "diez"})[0], 400)
        unit = self.get("agenda")[1]["timers"][0]["id"]
        status, data, _ = self.delete("timers/" + unit)
        self.assertEqual((status, data["timers"]), (200, []))
        self.assertEqual(self.delete("timers/" + unit)[0], 404)

    def test_recordatorios(self):
        status, data, _ = self.post("reminders", {"text": "mañana 9:30 llamar al banco"})
        self.assertEqual(status, 201, data)
        self.assertEqual(data["reminders"][0]["text"], "llamar al banco")
        status, data, _ = self.post("reminders", {"text": "mañana comprar pan"})   # sin hora: pregunta, no inventa
        self.assertEqual(status, 400)
        self.assertIn("a qué hora", data["error"])
        status, data, _ = self.post("reminders", {"text": "gimnasio", "time": "07:00", "repeat": "daily"})
        self.assertEqual(status, 201, data)
        self.assertEqual(len(self.get("agenda")[1]["reminders"]), 2)
        mine = lambda: [r for r in self.get("agenda")[1]["reminders"] if r["text"] == "llamar al banco"][0]
        rid, when = mine()["id"], mine()["when"]
        self.assertEqual(self.post(f"reminders/{rid}/snooze", {"minutes": 0})[0], 400)
        status, data, _ = self.post(f"reminders/{rid}/snooze", {"minutes": 15})
        self.assertEqual(status, 200)
        self.assertAlmostEqual(mine()["when"], when + 900, delta=5)
        self.assertEqual(self.post(f"reminders/{rid}/snooze", {"minutes": 5})[0], 404)   # (al posponer, el aviso recibe un id nuevo)
        rid = mine()["id"]
        self.assertEqual(self.delete("reminders/" + rid)[0], 200)
        self.assertEqual(self.delete("reminders/" + rid)[0], 404)

    def test_sync_entrega_la_agenda_con_las_proximas_veces(self):
        from datetime import datetime, timedelta
        soon = f"{datetime.now() + timedelta(minutes=30):%H:%M}"
        notes.add_reminder("vitaminas", soon, "daily")
        self.post("reminders", {"text": "mañana 9:30 llamar al banco"})
        self.post("timers", {"minutes": 10, "message": "pasta"})
        self.post("notes", {"text": "leche", "lista": "compras"})
        status, data, _ = self.get("sync?days=3")
        self.assertEqual(status, 200)
        by = {r["text"]: r for r in data["reminders"]}
        daily = by["vitaminas"]
        self.assertEqual((daily["repeat"], daily["time"]), ("daily", soon))
        self.assertEqual(len(daily["occurrences"]), 3)                            # hoy, mañana y pasado
        self.assertEqual([round(b - a) for a, b in zip(daily["occurrences"], daily["occurrences"][1:])], [86400, 86400])
        self.assertEqual(len(by["llamar al banco"]["occurrences"]), 1)             # uno único: su hora
        self.assertEqual(data["timers"][0]["text"], "pasta")
        self.assertEqual(data["notes"]["items"][0]["text"], "leche")
        rev = data["rev"]
        self.assertEqual(self.get("sync?days=3")[1]["rev"], rev)                   # sin cambios, la misma revisión
        same = self.get(f"sync?days=3&since={rev}")[1]
        self.assertEqual((same["unchanged"], same["rev"]), (True, rev))
        self.assertNotIn("reminders", same)                                        # solo la revisión: barato de preguntar a menudo
        self.post("notes", {"text": "pan", "lista": "compras"})
        status, data2, _ = self.get(f"sync?days=3&since={rev}")
        self.assertNotIn("unchanged", data2)                                       # algo cambió: vuelve todo
        self.assertNotEqual(data2["rev"], rev)
        big = self.get("sync?days=999")[1]
        self.assertEqual(big["days"], 60)                                          # (se limita a 60 días)
        self.assertGreater(len({r["text"]: r for r in big["reminders"]}["vitaminas"]["occurrences"]), 3)
        self.assertEqual(self.get("sync?days=abc")[0], 400)
        self.assertEqual(self.call("GET", "/api/sync")[0], 401)                    # como todo lo demás, con clave

    # ---- notas ----
    def test_notas(self):
        status, data, _ = self.post("notes", {"text": "leche", "lista": "compras"})
        self.assertEqual(status, 201)
        self.assertEqual(data["items"][0]["text"], "leche")
        self.assertIn("compras", [l.lower() for l in data["lists"]])
        nid = data["items"][0]["id"]
        self.assertTrue(self.post(f"notes/{nid}/toggle")[1]["items"][0]["done"])
        self.assertEqual(len(self.get("notes?lista=compras")[1]["items"]), 1)
        self.assertEqual(self.get("notes?lista=otra")[1]["items"], [])
        self.assertEqual(self.post("notes", {"text": "   "})[0], 400)
        self.assertEqual(self.delete("notes/" + nid)[1]["items"], [])
        self.assertEqual(self.delete("notes/" + nid)[0], 404)

    # ---- portapapeles ----
    def test_portapapeles(self):
        self.assertEqual(self.get("clipboard")[1]["text"], "texto del PC")
        self.assertEqual(self.post("clipboard", {"text": "desde el celular"})[0], 200)
        self.assertEqual(self.clip_written, ["desde el celular"])
        self.assertEqual(self.post("clipboard", {"text": "  "})[0], 400)
        cliphist.clear()
        cliphist.add("algo copiado en el PC")
        self.assertEqual(self.get("clipboard/history")[1]["items"][0]["text"], "algo copiado en el PC")
        self.addCleanup(private.stop)
        private.start()
        self.assertEqual(self.get("clipboard/history")[1]["items"], [])           # modo privado: nada
        self.assertTrue(self.get("status")[1]["private"])
        config.COMPANION_CLIPBOARD = False
        self.addCleanup(setattr, config, "COMPANION_CLIPBOARD", True)
        self.assertEqual(self.get("clipboard")[0], 400)
        self.assertEqual(self.post("clipboard", {"text": "x"})[0], 400)

    # ---- archivos ----
    def test_subir_un_archivo(self):
        status, data, _ = self.call("POST", "/api/files?name=foto.jpg", token=self.token, raw=b"\xff\xd8datos", headers={"Content-Type": "application/octet-stream"})
        self.assertEqual((status, data["name"], data["size"]), (201, "foto.jpg", 7))
        self.assertEqual((files.inbox() / "foto.jpg").read_bytes(), b"\xff\xd8datos")
        status, data, _ = self.call("POST", "/api/files?name=foto.jpg", token=self.token, raw=b"otra", headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(data["name"], "foto (1).jpg")                            # nunca pisa
        self.assertEqual((files.inbox() / "foto.jpg").read_bytes(), b"\xff\xd8datos")
        self.assertTrue(any("foto.jpg" in t for t, _ in self.events))

    def test_nombres_peligrosos_al_subir(self):
        for evil in ("../../.bashrc", "..%2F..%2Fetc%2Fpasswd", "/etc/shadow", "....//x", ".hidden", "a%00b.txt"):
            status, data, _ = self.call("POST", "/api/files?name=" + evil, token=self.token, raw=b"x", headers={"Content-Type": "application/octet-stream"})
            if status == 201:
                self.assertEqual(Path(files.inbox() / data["name"]).parent, files.inbox(), evil)
                self.assertFalse(data["name"].startswith("."), evil)
        self.assertFalse((self.tmp / ".bashrc").exists())
        self.assertEqual(self.call("POST", "/api/files?name=", token=self.token, raw=b"x", headers={})[0], 400)

    def test_tamano_maximo(self):
        config.COMPANION_MAX_MB = 1
        status, data, _ = self.call("POST", "/api/files?name=grande.bin", token=self.token, raw=b"0" * (1024 * 1024 + 1))
        self.assertEqual(status, 413)
        self.assertFalse((files.inbox() / "grande.bin").exists())

    def test_bajar_solo_de_la_carpeta_de_salida(self):
        (files.outbox() / "informe.pdf").write_bytes(b"%PDF-contenido")
        (self.tmp / "secreto.txt").write_text("no debe salir")
        (files.outbox() / "enlace.txt").symlink_to(self.tmp / "secreto.txt")
        (files.outbox() / ".oculto").write_text("x")
        names = [f["name"] for f in self.get("files")[1]["files"]]
        self.assertEqual(names, ["informe.pdf"])                                  # ni enlaces ni ocultos
        status, data, resp = self.get("files/informe.pdf")
        self.assertEqual((status, data), (200, b"%PDF-contenido"))
        self.assertIn("informe.pdf", resp.getheader("Content-Disposition"))
        for evil in ("enlace.txt", "..%2Fsecreto.txt", "%2E%2E%2Fsecreto.txt", ".oculto", "no-existe", "..", "informe.pdf%00"):
            self.assertEqual(self.get("files/" + evil)[0], 404, evil)
        self.assertEqual(self.delete("files/informe.pdf")[0], 200)
        self.assertFalse((files.outbox() / "informe.pdf").exists())

    def test_compartir_desde_el_pc(self):
        src = self.tmp / "convertido.docx"
        src.write_bytes(b"contenido")
        dest = files.share(src)
        self.assertEqual(dest.parent, files.outbox())
        self.assertEqual(files.share(src).name, "convertido (1).docx")
        self.assertEqual(sorted(f["name"] for f in self.get("files")[1]["files"]), ["convertido (1).docx", "convertido.docx"])
        with self.assertRaises(ValueError):
            files.share(self.tmp / "no-existe")

    # ---- búsqueda ----
    def test_busqueda(self):
        old = tools.web_research
        tools.web_research = lambda q, *a, **k: f"resultado de {q}"
        try:
            self.assertEqual(self.post("search", {"query": "clima mañana"})[1]["answer"], "resultado de clima mañana")
            self.assertEqual(self.post("search", {"query": "x"})[0], 400)
            codes = [self.post("search", {"query": f"consulta {i}"})[0] for i in range(10)]
            self.assertIn(429, codes)                                              # tope de búsquedas seguidas
        finally:
            tools.web_research = old

    def test_lo_que_el_celular_no_puede_hacer(self):
        for path in ("exec", "shell", "run", "open", "files/../../etc/passwd", "apps", "volume"):
            self.assertIn(self.call("POST", "/api/" + path, {"cmd": "id"}, token=self.token)[0], (404, 400))
        self.assertEqual(self.call("PUT", "/api/notes", {}, token=self.token)[0], 405)


class Integracion(Entorno):
    def setUp(self):
        super().setUp()
        from tests.test_uso_diario2 import Harness
        self.e = Harness.make_engine(Harness())
        self.old_port = config.COMPANION_PORT
        config.COMPANION_PORT = 0
        self.addCleanup(setattr, config, "COMPANION_PORT", self.old_port)
        self.addCleanup(lambda: self.e.companion_enable(False))

    def test_nova_lo_enciende_y_lo_apaga(self):
        self.assertEqual(self.e.companion_enable(True)[0], True)
        co = self.e.companion
        self.assertTrue(co.running)
        self.assertEqual(self.e.companion_enable(True), (True, "ya estaba en marcha"))
        code, _ = store.new_pairing()
        ctx = ssl.create_default_context(cafile=str(tlscert.CERT))
        c = http.client.HTTPSConnection("127.0.0.1", co.port, context=ctx, timeout=5)
        c.request("POST", "/api/pair", json.dumps({"code": code, "name": "Pixel"}), {"Content-Type": "application/json"})
        self.assertEqual(c.getresponse().status, 200)
        self.assertTrue(any("Pixel" in t and "vinculado" in t for t in self.e.ui.toasts))   # Nova te avisa en pantalla
        self.assertEqual(self.e.companion_enable(False), (True, "apagado"))
        self.assertIsNone(self.e.companion)

    def test_si_el_puerto_esta_ocupado_lo_dice(self):
        ok, _ = self.e.companion_enable(True)
        busy = self.e.companion.port
        config.COMPANION_PORT = busy
        other = server.Companion(port=busy, host="127.0.0.1")
        ok, msg = other.start()
        self.assertFalse(ok)
        self.assertIn("puerto", msg)

    def test_apagado_por_defecto(self):
        self.assertFalse(config.COMPANION)                                       # hasta que lo actives en Ajustes


class Comandos(Entorno):
    def run_cli(self, fn, *a):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fn(*a)
        return code, out.getvalue()

    def test_dispositivos_y_revocar(self):
        from nova.companion import cli
        self.assertIn("No hay celulares", self.run_cli(cli.run_devices)[1])
        did, token = store.add_device("Mi Pixel", "192.168.1.9")
        code, out = self.run_cli(cli.run_devices)
        self.assertIn(did, out)
        self.assertIn("Mi Pixel", out)
        self.assertNotIn(token, out)
        self.assertEqual(self.run_cli(cli.run_revoke, did)[0], 0)
        self.assertEqual(self.run_cli(cli.run_revoke, did)[0], 1)
        self.assertIsNone(store.find_device(token))

    def test_enviar_al_celular(self):
        from nova.companion import cli
        f = self.tmp / "resumen.pdf"
        f.write_bytes(b"%PDF")
        code, out = self.run_cli(cli.run_send, str(f))
        self.assertEqual(code, 0)
        self.assertIn("resumen.pdf", out)
        self.assertTrue((files.outbox() / "resumen.pdf").is_file())
        self.assertEqual(self.run_cli(cli.run_send, str(self.tmp / "no-existe"))[0], 1)

    def test_pair_sin_servidor_avisa(self):
        from nova.companion import cli
        old = config.COMPANION_PORT
        config.COMPANION_PORT = 1                                                  # nadie escucha
        try:
            code, out = self.run_cli(cli.run_pair)
        finally:
            config.COMPANION_PORT = old
        self.assertEqual(code, 1)
        self.assertIn("no está en marcha", out)


class Ajustes(Entorno):
    def test_la_casilla_guarda_y_enciende(self):
        import sys
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication(sys.argv)
        from nova.core import envfile
        from nova.ui.settings_ui import CompanionSection
        calls, written = [], {}

        class Eng:
            companion = None
            def companion_enable(self, on):
                calls.append(on)
                return True, ""

        old = envfile.set_values
        envfile.set_values = lambda d: written.update(d)
        old_flag = config.COMPANION
        try:
            sec = CompanionSection(Eng())
            self.assertFalse(sec.dirty())
            sec.toggle.setChecked(True)
            self.assertTrue(sec.dirty())
            done = []
            sec.apply(done.append)
            self.assertEqual((calls, written, done), ([True], {"COMPANION": "1"}, [True]))
            self.assertFalse(sec.dirty())
            sec.toggle.setChecked(False)
            sec.revert()
            self.assertTrue(sec.toggle.isChecked())
            sec.pair()                                                              # sin servidor en marcha no crea ningún código
            self.assertEqual(store.pending_codes(), [])
        finally:
            envfile.set_values, config.COMPANION = old, old_flag


class ModoPrivadoEntreProcesos(unittest.TestCase):
    """El servicio del celular es OTRO proceso: tiene que enterarse de que Nova está en modo privado."""

    def setUp(self):
        self.old = private.FLAG
        private.FLAG = Path(tempfile.mkdtemp()) / "private.flag"
        private._ext = (None, 0.0, 0)
        self.addCleanup(lambda: (setattr(private, "FLAG", self.old), private.stop()))

    def flag(self, pid, until):
        private.FLAG.write_text(json.dumps({"until": until, "pid": pid}))
        private._ext = (None, 0.0, 0)

    def test_otro_proceso_vivo_en_modo_privado(self):
        self.assertFalse(private.active())
        self.flag(os.getppid(), None)                                           # (el proceso que me lanzó: está vivo) sin fin
        self.assertTrue(private.active())
        self.flag(os.getppid(), time.time() + 60)
        self.assertTrue(private.active())
        self.flag(os.getppid(), time.time() - 1)                                # ya caducó
        self.assertFalse(private.active())

    def test_un_archivo_viejo_no_deja_el_modo_privado_para_siempre(self):
        import subprocess
        p = subprocess.Popen(["true"])
        p.wait()
        self.flag(p.pid, None)                                                  # quien lo activó ya no existe (se cerró o se cayó)
        self.assertFalse(private.active())
        private.FLAG.write_text("no es json")
        private._ext = (None, 0.0, 0)
        self.assertFalse(private.active())

    def test_start_y_stop_escriben_y_borran_el_archivo(self):
        private.start(30)
        data = json.loads(private.FLAG.read_text())
        self.assertEqual(data["pid"], os.getpid())
        self.assertAlmostEqual(data["until"], time.time() + 1800, delta=5)
        private.stop()
        self.assertFalse(private.FLAG.exists())
        private.start()
        self.assertIsNone(json.loads(private.FLAG.read_text())["until"])      # sin fin
        self.assertTrue(private.active())
        private.stop()
        self.assertFalse(private.active())

    def test_no_borra_el_archivo_de_otro_nova(self):
        self.flag(os.getppid(), None)
        private.stop()
        self.assertTrue(private.FLAG.exists())


class Servicio(Entorno):
    def test_la_unidad_apunta_a_este_proyecto(self):
        from nova.companion import service
        text = service.unit_text()
        self.assertIn(f"WorkingDirectory={config.BASE}", text)
        self.assertIn(f"ExecStart={config.BASE}/start-session.sh --companion-run", text)
        self.assertNotIn("__DIR__", text)
        self.assertIn("WantedBy=default.target", text)

    def test_instalar_y_quitar(self):
        from nova.companion import service
        calls = []
        saved = (service.UNIT, service._systemctl, service.available)
        service.UNIT = self.tmp / "units" / "nova-companion.service"
        service._systemctl = lambda *a, **k: calls.append(a) or (0, "")
        service.available = lambda: True
        try:
            self.assertFalse(service.is_installed())
            ok, msg = service.install()
            self.assertTrue(ok, msg)
            self.assertTrue(service.is_installed())
            self.assertIn(("enable", "--now", "nova-companion.service"), calls)
            ok, _ = service.remove()
            self.assertTrue(ok)
            self.assertFalse(service.is_installed())
            self.assertIn(("disable", "--now", "nova-companion.service"), calls)
            self.assertTrue(service.remove()[0])                                  # quitarlo dos veces no falla
            service._systemctl = lambda *a, **k: (1, "fallo")
            self.assertFalse(service.install()[0])
            service.available = lambda: False
            self.assertFalse(service.install()[0])
        finally:
            service.UNIT, service._systemctl, service.available = saved

    def test_el_servicio_sirve_sin_nova_y_se_para_limpio(self):
        import socket
        import threading
        from nova.companion import service
        from nova.features import notes as notes_mod
        from nova.system import cliphist as ch
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        old = (config.COMPANION_PORT, ch.start)
        config.COMPANION_PORT = port
        started = []
        ch.start = lambda: started.append(1)
        stop, result = threading.Event(), []
        t = threading.Thread(target=lambda: result.append(service.run_headless(stop)))
        t.start()
        try:
            for _ in range(100):
                if server.is_running(port):
                    break
                time.sleep(0.05)
            self.assertTrue(server.is_running(port))
            self.assertIsNotNone(notes_mod.ON_CHANGE)                              # los cambios del celular dejan al día los avisos programados
            self.assertEqual(started, [1])                                         # y recuerda lo que copias (sin modo privado)
            stop.set()
            t.join(10)
            self.assertEqual(result, [0])
            self.assertFalse(server.is_running(port))
            self.assertIsNone(notes_mod.ON_CHANGE)
        finally:
            stop.set()
            config.COMPANION_PORT, ch.start = old

    def test_si_ya_hay_un_servidor_no_compite(self):
        import threading
        from nova.companion import service
        co = server.Companion(port=0, host="127.0.0.1")
        self.assertTrue(co.start()[0])
        self.addCleanup(co.stop)
        old = config.COMPANION_PORT
        config.COMPANION_PORT = co.port
        try:
            self.assertEqual(service.run_headless(threading.Event()), 0)           # no falla ni se repite en bucle: sale tranquilo
        finally:
            config.COMPANION_PORT = old

    def test_nova_no_abre_el_suyo_si_hay_servicio(self):
        from tests.test_uso_diario2 import Harness
        e = Harness.make_engine(Harness())
        old = server.is_running
        server.is_running = lambda port=None: True
        try:
            ok, msg = e.companion_enable(True)
        finally:
            server.is_running = old
        self.assertTrue(ok)
        self.assertIn("servicio", msg)
        self.assertIsNone(e.companion)

    def test_los_ajustes_instalan_y_quitan_el_servicio(self):
        import sys
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication(sys.argv)
        from nova.core import envfile
        from nova.ui import settings_ui
        from nova.companion import service
        installed = []
        saved = (service.is_installed, service.install, service.remove, envfile.set_values, settings_ui.run_bg, config.COMPANION)
        service.is_installed = lambda: bool(installed)
        service.install = lambda: installed.append(1) or (True, "ok")
        service.remove = lambda: installed.clear() or (True, "ok")
        envfile.set_values = lambda d: None
        settings_ui.run_bg = lambda fn, done: done((True, fn()))
        try:
            class Eng:
                companion = None
                def companion_enable(self, on): return True, ""
            sec = settings_ui.CompanionSection(Eng())
            sec.toggle.setChecked(True)
            sec.svc.setChecked(True)                                               # con el servicio, la casilla de «mientras Nova esté abierto» queda apartada
            self.assertFalse(sec.toggle.isEnabled())
            self.assertTrue(sec.dirty())
            res = []
            sec.apply(res.append)
            self.assertEqual((installed, res), ([1], [True]))
            self.assertFalse(sec.dirty())
            sec.svc.setChecked(False)
            self.assertTrue(sec.toggle.isEnabled())
            sec.apply(res.append)
            self.assertEqual((installed, res), ([], [True, True]))
        finally:
            (service.is_installed, service.install, service.remove, envfile.set_values, settings_ui.run_bg, config.COMPANION) = saved


if __name__ == "__main__":
    unittest.main()
