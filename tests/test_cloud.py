#!/usr/bin/env python3
"""Nube opcional (buzón cifrado):  python -m tests.test_cloud"""
import base64
import http.server
import json
import os
import threading
import time
import unittest

from nova.companion import api, cloud, store
from nova.features import notes
from tests.test_companion import Entorno, Servidor

KEY_VECTOR = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="  # bytes 0..31 (el MISMO vector que comprueba la app en tool/cloud_crypto_test.dart)
BLOB_VECTOR = "ZGVmZ2hpamtsbW5vMzm2CRWIdKQcDyqGvgpI0WCsJDDQXd9Ai+LxZNlgFGquy4Nhj7tYqd+OPDNh0NrzldwTyjkLOSHxXA=="
PLAIN_VECTOR = {"hola": "mundo", "n": [1, 2, 3], "ñ": "áéí"}
CMD_BLOB_VECTOR = "eHl6e3x9fn+AgYKDanSZ/KYX2bJAlGuKl3JNMurmRg35kf/YDh02ZaiGEG+6WNxGSBbpLIwCiX7f4CRcXCRTWJIQ5DP+2iCUAA90HnMBUH+dPpdkZP54F2p7EwKFEx7G+mpGt6o9iibWWCl9u7YqRUdw1schBqQdJ13R4XvQNDaRGQs76pqCNytRRQ=="
CMD_VECTOR = {"v": 1, "id": "cmd-ejemplo-0001", "op": "reminder_add", "text": "llamar al banco ñ", "repeat": "once", "at": 1798000000}


class FakeBuzon:
    """Imita al Worker de nova-cloud (mismas rutas, mismo token, mismas respuestas) en 127.0.0.1."""

    def __init__(self, token):
        self.token, self.row, self.puts, self.seen = token, None, 0, []
        self.cmds, self.commands_supported, self.fail_ack = [], True, False
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self):
                outer.seen.append((self.command, self.headers.get("User-Agent"), self.headers.get("Authorization")))
                if self.headers.get("Authorization") != f"Bearer {outer.token}":
                    return self._send(401, {"error": "token no válido"})
                if self.path.startswith("/v1/commands"):
                    return self._commands()
                if not self.path.startswith("/v1/snapshot"):
                    return self._send(404, {"error": "no existe"})
                if self.command == "PUT":
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                    outer.row, outer.puts = {"rev": body["rev"], "blob": body["blob"], "updated_at": int(time.time())}, outer.puts + 1
                    return self._send(200, {"ok": True, "rev": body["rev"]})
                if outer.row is None:
                    return self._send(404, {"error": "todavía no hay nada"})
                return self._send(200, outer.row)

            def _commands(self):
                if not outer.commands_supported:
                    return self._send(404, {"error": "no existe"})
                if self.command == "GET":
                    return self._send(200, {"commands": list(outer.cmds)})
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                if self.path.endswith("/ack"):
                    if outer.fail_ack:
                        return self._send(500, {"error": "error interno del buzón"})
                    outer.cmds = [c for c in outer.cmds if c["id"] not in body["ids"]]
                    return self._send(200, {"ok": True})
                outer.cmds.append({"id": body["id"], "blob": body["blob"], "created_at": int(time.time())})
                return self._send(200, {"ok": True})

            do_GET = do_PUT = do_POST = _handle

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Cifrado(Entorno):
    def test_ida_y_vuelta(self):
        key = cloud.init()["key"]
        data = {"timers": [], "reminders": [{"text": "llamar al banco ñandú ✔"}], "n": 3}
        self.assertEqual(cloud.decrypt(key, cloud.encrypt(key, data)), data)

    def test_cada_subida_usa_un_nonce_distinto_y_no_se_ve_el_texto(self):
        key = cloud.init()["key"]
        a, b = cloud.encrypt(key, {"x": "secreto"}), cloud.encrypt(key, {"x": "secreto"})
        self.assertNotEqual(a, b)
        self.assertNotIn(b"secreto", base64.b64decode(a))

    def test_con_otra_clave_o_manipulado_no_se_abre(self):
        k1, k2 = cloud._new_secrets()["key"], cloud._new_secrets()["key"]
        blob = cloud.encrypt(k1, {"a": 1})
        with self.assertRaises(Exception):
            cloud.decrypt(k2, blob)
        raw = bytearray(base64.b64decode(blob))
        raw[-1] ^= 1
        with self.assertRaises(Exception):
            cloud.decrypt(k1, base64.b64encode(bytes(raw)).decode())
        with self.assertRaises(ValueError):
            cloud.decrypt(k1, base64.b64encode(b"corto").decode())

    def test_vector_conocido_que_tambien_comprueba_la_app(self):
        self.assertEqual(cloud.decrypt(KEY_VECTOR, BLOB_VECTOR), PLAIN_VECTOR)

    def test_vector_de_ordenes_y_las_dos_etiquetas_no_se_mezclan(self):
        self.assertEqual(cloud.decrypt(KEY_VECTOR, CMD_BLOB_VECTOR, aad=cloud.CMD_AAD), CMD_VECTOR)
        with self.assertRaises(Exception):
            cloud.decrypt(KEY_VECTOR, CMD_BLOB_VECTOR)                       # una orden no se hace pasar por agenda
        with self.assertRaises(Exception):
            cloud.decrypt(KEY_VECTOR, BLOB_VECTOR, aad=cloud.CMD_AAD)        # ni la agenda por una orden

    def test_clave_de_tamano_incorrecto(self):
        with self.assertRaises(ValueError):
            cloud.encrypt(base64.urlsafe_b64encode(b"corta").decode(), {})


class Configuracion(Entorno):
    def test_init_es_idempotente_y_rotate_lo_cambia(self):
        a = cloud.init()
        self.assertEqual(cloud.init(), a)
        self.assertGreaterEqual(len(a["token"]), 32)
        self.assertEqual(len(base64.urlsafe_b64decode(a["key"])), 32)
        b = cloud.init(force=True)
        self.assertNotEqual((a["token"], a["key"]), (b["token"], b["key"]))

    def test_el_archivo_es_solo_tuyo(self):
        cloud.init()
        self.assertEqual(os.stat(cloud._path()).st_mode & 0o777, 0o600)

    def test_no_esta_configurada_hasta_tener_direccion(self):
        self.assertFalse(cloud.configured())
        cfg = cloud.init()
        self.assertFalse(cloud.configured(cfg))
        cfg["url"] = "https://x.workers.dev"
        self.assertTrue(cloud.configured(cfg))

    def test_direcciones(self):
        self.assertEqual(cloud.clean_url(" https://nova-cloud.ana.workers.dev/ "), "https://nova-cloud.ana.workers.dev")
        self.assertEqual(cloud.clean_url("https://a.b.dev/v1/snapshot"), "https://a.b.dev")
        self.assertEqual(cloud.clean_url("http://127.0.0.1:8787"), "http://127.0.0.1:8787")
        for bad in ("", "nova.workers.dev", "http://nova.workers.dev", "ftp://x.dev", "https://", "https://user:pw@x.dev"):
            with self.assertRaises(ValueError, msg=bad):
                cloud.clean_url(bad)


class Buzon(Entorno):
    def setUp(self):
        super().setUp()
        self.cfg = cloud.init()
        self.box = FakeBuzon(self.cfg["token"])
        self.addCleanup(self.box.close)
        self.cfg["url"] = self.box.url
        cloud.save(self.cfg)

    def test_subir_y_bajar_de_punta_a_punta(self):
        notes.add_reminder("vitaminas", "08:00", "daily")
        rev, size = cloud.upload(self.cfg)
        data, at = cloud.fetch(self.cfg)
        self.assertEqual(data["rev"], rev)
        self.assertEqual([r["text"] for r in data["reminders"]], ["vitaminas"])
        self.assertGreater(size, 100)
        self.assertNotIn("vitaminas", self.box.row["blob"])                     # el buzón no ve nada en claro
        self.assertTrue(all(ua == cloud.UA for _, ua, _ in self.box.seen))      # (Cloudflare bloquea el user-agent de Python)

    def test_token_equivocado_se_explica(self):
        with self.assertRaises(cloud.CloudError) as cm:
            cloud.upload({**self.cfg, "token": "x" * 43})
        self.assertIn("token", str(cm.exception))

    def test_buzon_inalcanzable(self):
        with self.assertRaises(cloud.CloudError):
            cloud.upload({**self.cfg, "url": "http://127.0.0.1:1"})

    def test_buzon_vacio(self):
        with self.assertRaises(cloud.CloudError):
            cloud.fetch(self.cfg)

    def test_libreta_enorme_no_impide_los_avisos(self):
        for i in range(30):
            notes.add_note(f"nota {i} " + "x" * 3000, "larga")
        notes.add_reminder("vitaminas", "08:00", "daily")
        old = cloud.MAX_BLOB
        cloud.MAX_BLOB = 4_000
        try:
            cloud.upload(self.cfg)
        finally:
            cloud.MAX_BLOB = old
        data, _ = cloud.fetch(self.cfg)
        self.assertEqual(data["notes"]["items"], [])
        self.assertTrue(data["notes"]["truncated"])
        self.assertEqual(len(data["reminders"]), 1)


class Hilo(Entorno):
    def setUp(self):
        super().setUp()
        cfg = cloud.init()
        cfg["url"] = "https://buzon.example"
        cloud.save(cfg)
        self.ups = []
        self.fail = None

        def up(cfg, snap):
            if self.fail:
                raise cloud.CloudError(self.fail)
            self.ups.append(snap["rev"])
        self.s = cloud.CloudSyncer(uploader=up, commander=lambda cfg: 0)

    def test_sube_una_vez_y_solo_vuelve_a_subir_si_cambia(self):
        self.assertTrue(self.s.once())
        self.assertFalse(self.s.once())
        self.assertFalse(self.s.once())
        self.assertEqual(len(self.ups), 1)
        notes.add_reminder("vitaminas", "08:00", "daily")
        self.assertTrue(self.s.once())
        self.assertEqual(len(self.ups), 2)
        self.assertNotEqual(self.ups[0], self.ups[1])

    def test_latido_cada_pocas_horas_aunque_no_cambie(self):
        t0 = time.time()
        self.assertTrue(self.s.once(now=t0))
        self.assertFalse(self.s.once(now=t0 + 3600))
        self.assertTrue(self.s.once(now=t0 + cloud.CloudSyncer.HEARTBEAT + 1))

    def test_sin_internet_reintenta_y_se_recupera(self):
        self.fail = "no pude llegar al buzón"
        self.assertFalse(self.s.once())
        self.assertEqual(self.s.error, "no pude llegar al buzón")
        self.fail = None
        self.assertTrue(self.s.once())
        self.assertEqual(self.s.error, "")

    def test_sin_configurar_no_hace_nada(self):
        cloud._path().unlink()
        self.assertFalse(self.s.once())
        self.assertEqual(self.ups, [])

    def test_kick_y_chain(self):
        calls = []
        cloud.chain(lambda: calls.append(1), lambda: 1 / 0, lambda: calls.append(2))()   # uno que falla no calla a los demás
        self.assertEqual(calls, [1, 2])


class Celular(Servidor):
    """Lo que ve el celular por la conexión local: la configuración de la nube."""

    def test_sin_nube_dice_que_esta_apagada(self):
        self.assertEqual(self.get("cloud")[:2], (200, {"enabled": False}))
        cloud.init()                                                             # con token pero sin dirección sigue apagada
        self.assertEqual(self.get("cloud")[1], {"enabled": False})

    def test_con_nube_entrega_direccion_token_y_clave_solo_con_clave_de_dispositivo(self):
        cfg = cloud.init()
        cfg["url"] = "https://nova-cloud.ana.workers.dev"
        cloud.save(cfg)
        status, data, _ = self.get("cloud")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"enabled": True, "url": cfg["url"], "token": cfg["token"], "key": cfg["key"]})
        self.assertEqual(self.call("GET", "/api/cloud")[0], 401)                 # sin vincular no se entrega nada
        self.assertEqual(self.call("GET", "/api/cloud", token="mala")[0], 401)

    def test_apagar_la_nube_se_nota_en_el_celular(self):
        cfg = cloud.init()
        cfg["url"] = "https://nova-cloud.ana.workers.dev"
        cloud.save(cfg)
        self.assertTrue(self.get("cloud")[1]["enabled"])
        cloud._cli_off()
        self.assertEqual(self.get("cloud")[1], {"enabled": False})

    def test_sync_sigue_igual(self):
        status, snap, _ = self.get("sync?days=30")
        self.assertEqual(status, 200)
        self.assertEqual(self.get("sync?days=30&since=" + snap["rev"])[1]["unchanged"], True)
        self.assertEqual(snap["rev"], api.build_snapshot(30)["rev"])


class Terminal(Entorno):
    def setUp(self):
        super().setUp()
        import contextlib
        import io
        self._io, self._cl = io, contextlib

    def run_cli(self, *args):
        buf = self._io.StringIO()
        with self._cl.redirect_stdout(buf):
            code = cloud.run_cli(list(args))
        return code, buf.getvalue()

    def test_flujo_completo(self):
        code, out = self.run_cli("connect", "http://127.0.0.1:1")
        self.assertEqual(code, 1)
        self.assertIn("--cloud init", out)
        code, out = self.run_cli("init")
        token = cloud.load()["token"]
        self.assertEqual(code, 0)
        self.assertIn(token, out)
        box = FakeBuzon(token)
        self.addCleanup(box.close)
        self.assertEqual(self.run_cli("connect", "nova.workers.dev")[0], 1)       # sin https
        code, out = self.run_cli("connect", box.url)
        self.assertEqual(code, 0, out)
        self.assertEqual(box.puts, 1)                                            # subió la primera copia
        self.assertTrue(cloud.configured())
        self.assertEqual(self.run_cli("test")[0], 0)
        code, out = self.run_cli("status")
        self.assertEqual(code, 0)
        self.assertIn(box.url, out)
        self.assertEqual(self.run_cli("off")[0], 0)
        self.assertFalse(cloud.configured())
        self.assertIn("apagada", self.run_cli("status")[1])

    def test_token_distinto_en_el_buzon(self):
        cloud.init()
        box = FakeBuzon("otro-token-" + "z" * 40)
        self.addCleanup(box.close)
        code, out = self.run_cli("connect", box.url)
        self.assertEqual(code, 1)
        self.assertIn("token", out)
        self.assertFalse(cloud.configured())                                     # no se guarda una conexión que no funciona

    def test_rotate_cambia_token_y_clave(self):
        before = cloud.init()
        self.assertEqual(self.run_cli("rotate")[0], 0)
        after = cloud.load()
        self.assertNotEqual(before["token"], after["token"])
        self.assertNotEqual(before["key"], after["key"])

    def test_accion_desconocida(self):
        self.assertEqual(self.run_cli("nada")[0], 1)


class Ordenes(Entorno):
    """El celular deja órdenes en el buzón; el PC las aplica cuando enciende."""

    def setUp(self):
        super().setUp()
        self.cfg = cloud.init()
        self.box = FakeBuzon(self.cfg["token"])
        self.addCleanup(self.box.close)
        self.cfg["url"] = self.box.url
        cloud.save(self.cfg)
        self.n = 0

    def send(self, op, **fields):
        """Lo que haría la app: cifrar con la clave y dejar en el buzón."""
        self.n += 1
        cid = f"cmd-prueba-{self.n:04d}"
        cmd = {"v": 1, "id": cid, "op": op, **fields}
        self.box.cmds.append({"id": cid, "blob": cloud.encrypt(self.cfg["key"], cmd, aad=cloud.CMD_AAD), "created_at": int(time.time())})
        return cid

    def texts(self):
        from nova.features import reminders
        return sorted(i["text"] for i in reminders.pending())

    def result(self, cid):
        return next(a for a in cloud._load_applied() if a["id"] == cid)

    def test_crear_una_vez_y_se_borra_del_buzon(self):
        cid = self.send("reminder_add", text="llamar al banco", repeat="once", at=time.time() + 3 * 3600)
        self.assertEqual(cloud.process_commands(self.cfg), 1)
        self.assertEqual(self.texts(), ["llamar al banco"])
        self.assertTrue(self.result(cid)["ok"])
        self.assertTrue(self.result(cid)["rid"])
        self.assertEqual(self.box.cmds, [])                                       # ack: ya no está en el buzón
        self.assertIn({"id": cid, "ok": True, "err": ""}, api.build_snapshot(30)["cmds"])  # y la app lo verá en la agenda

    def test_crear_diario_y_de_lunes_a_viernes(self):
        self.send("reminder_add", text="gimnasio", repeat="daily", time="07:00")
        self.send("reminder_add", text="reunión", repeat="weekdays", time="09:30")
        self.assertEqual(cloud.process_commands(self.cfg), 2)
        snap = api.build_snapshot(30)
        reps = {r["text"]: r["repeat"] for r in snap["reminders"]}
        self.assertEqual(reps, {"gimnasio": "daily", "reunión": "weekdays"})

    def test_una_orden_repetida_no_se_aplica_dos_veces(self):
        self.send("reminder_add", text="vitaminas", repeat="daily", time="08:00")
        self.box.fail_ack = True                                                  # se aplica pero el buzón no deja borrarla
        with self.assertRaises(cloud.CloudError):
            cloud.process_commands(self.cfg)
        self.assertEqual(len(self.box.cmds), 1)
        self.box.fail_ack = False
        self.assertEqual(cloud.process_commands(self.cfg), 0)                     # la ve otra vez: no la repite, solo la borra
        self.assertEqual(self.texts(), ["vitaminas"])
        self.assertEqual(self.box.cmds, [])

    def test_quitar_por_id(self):
        self.send("reminder_add", text="vitaminas", repeat="daily", time="08:00")
        cloud.process_commands(self.cfg)
        rid = api.build_snapshot(30)["reminders"][0]["id"]
        cid = self.send("reminder_delete", rid=rid)
        cloud.process_commands(self.cfg)
        self.assertEqual(self.texts(), [])
        self.assertTrue(self.result(cid)["ok"])
        cid2 = self.send("reminder_delete", rid=rid)                              # ya no existe: no es un error
        cloud.process_commands(self.cfg)
        self.assertTrue(self.result(cid2)["ok"])
        self.assertEqual(self.result(cid2)["err"], "ya no existía")

    def test_crear_y_quitar_en_la_misma_tanda(self):
        a = self.send("reminder_add", text="vitaminas", repeat="daily", time="08:00")
        self.send("reminder_delete_cmd", cmd=a)                                   # lo quitó antes de que el PC llegara a crearlo
        cloud.process_commands(self.cfg)
        self.assertEqual(self.texts(), [])
        cid = self.send("reminder_delete_cmd", cmd="cmd-que-no-existe")           # tampoco es un error
        cloud.process_commands(self.cfg)
        self.assertTrue(self.result(cid)["ok"])

    def test_una_hora_que_ya_paso_no_se_crea_y_se_cuenta(self):
        cid = self.send("reminder_add", text="llamar", repeat="once", at=time.time() - 3600)
        cloud.process_commands(self.cfg)
        self.assertEqual(self.texts(), [])
        self.assertFalse(self.result(cid)["ok"])
        self.assertIn("ya pasó", self.result(cid)["err"])
        self.assertEqual(self.box.cmds, [])

    def test_datos_malos_se_rechazan(self):
        bad = [dict(op="reminder_add", text="", repeat="daily", time="08:00"),
               dict(op="reminder_add", text="x", repeat="monthly", time="08:00"),
               dict(op="reminder_add", text="x", repeat="daily", time="25:99"),
               dict(op="reminder_add", text="x", repeat="once"),
               dict(op="reminder_add", text="x" * 400, repeat="daily", time="08:00"),
               dict(op="borrar_todo")]
        ids = [self.send(**b) for b in bad]
        cloud.process_commands(self.cfg)
        self.assertEqual(self.texts(), [])
        self.assertTrue(all(not self.result(i)["ok"] for i in ids))

    def test_basura_o_de_otra_clave_se_descarta_sin_tocar_nada(self):
        other = cloud._new_secrets()["key"]
        cmd = {"v": 1, "id": "cmd-ajena-0001", "op": "reminder_add", "text": "intruso", "repeat": "daily", "time": "08:00"}
        self.box.cmds += [
            {"id": "cmd-ajena-0001", "blob": cloud.encrypt(other, cmd, aad=cloud.CMD_AAD), "created_at": 1},        # otra clave
            {"id": "cmd-basura-01", "blob": "no-es-base64-ni-nada", "created_at": 1},
            {"id": "cmd-agenda-01", "blob": cloud.encrypt(self.cfg["key"], {**cmd, "id": "cmd-agenda-01"}), "created_at": 1},   # cifrada como agenda
            {"id": "cmd-otro-id-01", "blob": cloud.encrypt(self.cfg["key"], {**cmd, "id": "distinto-0001"}, aad=cloud.CMD_AAD), "created_at": 1},  # id que no coincide
        ]
        self.assertEqual(cloud.process_commands(self.cfg), 0)
        self.assertEqual(self.texts(), [])
        self.assertEqual(self.box.cmds, [])                                       # se borran del buzón: no se acumulan
        self.assertEqual(cloud._load_applied(), [])

    def test_buzon_antiguo_sin_ordenes_avisa_y_la_agenda_sigue_subiendo(self):
        self.box.commands_supported = False
        with self.assertRaises(cloud.CloudError) as cm:
            cloud.process_commands(self.cfg)
        self.assertIn("wrangler deploy", str(cm.exception))
        s = cloud.CloudSyncer()
        self.assertTrue(s.once())                                                 # la agenda sube igual
        self.assertEqual(self.box.puts, 1)
        self.assertIn("wrangler deploy", s.error)

    def test_el_hilo_aplica_y_sube_la_agenda_ya_con_lo_nuevo(self):
        cid = self.send("reminder_add", text="llamar al banco", repeat="once", at=time.time() + 3 * 3600)
        s = cloud.CloudSyncer()
        self.assertTrue(s.once())
        data, _ = cloud.fetch(self.cfg)
        self.assertEqual([r["text"] for r in data["reminders"]], ["llamar al banco"])
        self.assertIn({"id": cid, "ok": True, "err": ""}, data["cmds"])           # lo que ve el celular al bajar la agenda
        self.assertEqual(s.error, "")

    def test_tope_por_tanda(self):
        old = cloud.MAX_PER_PASS
        cloud.MAX_PER_PASS = 3
        try:
            for i in range(5):
                self.send("reminder_add", text=f"r{i}", repeat="daily", time="08:00")
            self.assertEqual(cloud.process_commands(self.cfg), 3)
            self.assertEqual(len(self.box.cmds), 2)                               # el resto, en la siguiente pasada
            self.assertEqual(cloud.process_commands(self.cfg), 2)
        finally:
            cloud.MAX_PER_PASS = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
