#!/usr/bin/env python3
"""Pruebas de los avisos al celular (ntfy) sin red:  python -m tests.test_phone"""
import hashlib
import io
import json
import os
import socket
import stat
import sys
import tarfile
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from nova.system import clip
from nova.core import config
from nova.ai import intents
from nova.notify import ntfylocal
from nova.notify import phone
from nova.ai import tools

TOPIC = "nova-abcdefghijklmnopqrst"


class Resp:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return b"{}"


class Net:
    """Sustituye urlopen: guarda las peticiones y puede fallar a propósito."""
    def __init__(self): self.reqs, self.fail = [], None
    def __call__(self, req, timeout=0):
        self.reqs.append((req, timeout))
        if self.fail:
            raise self.fail
        return Resp()

    @property
    def body(self): return json.loads(self.reqs[-1][0].data.decode("utf-8"))


class Isolated(unittest.TestCase):
    NAMES = ("NTFY_TOPIC", "NTFY_SERVER", "NTFY_TOKEN", "PHONE_WATCH", "PHONE_REMINDERS", "PHONE_TIMERS", "NTFY_LOCAL", "NTFY_LOCAL_PORT", "NTFY_LOCAL_HOST")

    def setUp(self):
        self._cfg = {n: getattr(config, n) for n in self.NAMES}
        self._urlopen, self._sleep, self._delay = phone.urllib.request.urlopen, phone.time.sleep, phone.RETRY_DELAY
        self._clip = clip._run
        self.net = Net()
        phone.urllib.request.urlopen = self.net
        phone.time.sleep = lambda s: None
        phone._sent.clear()
        config.NTFY_TOPIC, config.NTFY_SERVER, config.NTFY_TOKEN = TOPIC, "https://ntfy.sh", ""
        config.PHONE_WATCH, config.PHONE_REMINDERS, config.PHONE_TIMERS = True, True, False

    def tearDown(self):
        for n, v in self._cfg.items():
            setattr(config, n, v)
        phone.urllib.request.urlopen, phone.time.sleep, phone.RETRY_DELAY, clip._run = self._urlopen, self._sleep, self._delay, self._clip
        phone._sent.clear()


class Sending(Isolated):
    def test_publishes_json_to_the_server_root_with_utf8(self):
        phone.send("⏰ Recordatorio", "Llamar a mamá: ñandú 👋", priority=4, tags=["alarm_clock"])
        req, timeout = self.net.reqs[-1]
        self.assertEqual((req.full_url, req.get_method(), timeout), ("https://ntfy.sh", "POST", 8))
        self.assertEqual(self.net.body, {"topic": TOPIC, "title": "⏰ Recordatorio", "message": "Llamar a mamá: ñandú 👋", "priority": 4, "tags": ["alarm_clock"]})
        self.assertIn("utf-8", req.get_header("Content-type"))
        self.assertIsNone(req.get_header("Authorization"))             # sin token no se manda cabecera

    def test_token_and_custom_server(self):
        phone.send("t", "m", server="https://ntfy.miservidor.com/", token="tk_123")
        req = self.net.reqs[-1][0]
        self.assertEqual((req.full_url, req.get_header("Authorization")), ("https://ntfy.miservidor.com", "Bearer tk_123"))

    def test_sanitizes_and_truncates(self):
        phone.send("línea 1\nlínea 2\x07" + "x" * 300, "uno\n\n  dos\t" + "palabra " * 400, priority=99, tags=["Mala Etiqueta!", "", "ok_1"])
        b = self.net.body
        self.assertNotIn("\n", b["title"] + b["message"])
        self.assertLessEqual(len(b["title"]), 101)
        self.assertLessEqual(len(b["message"]), 901)
        self.assertTrue(b["message"].endswith("…"))
        self.assertEqual((b["priority"], b["tags"]), (5, ["malaetiqueta", "ok_1"]))
        phone.send("t", "", priority=0)
        self.assertEqual((self.net.body["message"], self.net.body["priority"]), ("(vacío)", 1))

    def test_validation_before_any_request(self):
        for topic in ("", "corto", "con espacios 12345", "a" * 65, "tema/raro-1234"):
            with self.assertRaises(phone.PhoneError, msg=topic):
                phone.send("t", "m", topic=topic)
        for server in ("http://ntfy.sh", "ftp://x.com", "ntfy.sh", "http://8.8.8.8"):
            with self.assertRaises(phone.PhoneError, msg=server):
                phone.send("t", "m", server=server)
        self.assertEqual(self.net.reqs, [])                            # ninguna llegó a salir
        for ok in ("https://ntfy.sh", "http://localhost:8080", "http://192.168.1.20", "http://nas.local:2586", "http://10.0.0.5"):
            self.assertTrue(phone.server_ok(ok), ok)

    def test_http_and_network_errors_are_explained(self):
        for code, frag in ((401, "token"), (403, "permiso"), (404, "no existe"), (429, "demasiados"), (500, "falló"), (418, "error 418")):
            self.net.fail = urllib.error.HTTPError("https://ntfy.sh", code, "x", {}, io.BytesIO(b""))
            with self.assertRaises(phone.PhoneError) as cm:
                phone.send("t", "m")
            self.assertIn(frag, str(cm.exception), code)
        self.net.fail = urllib.error.URLError("sin red")
        with self.assertRaises(phone.PhoneError) as cm:
            phone.send("t", "m")
        self.assertIn("conexión", str(cm.exception))

    def test_new_topics_are_valid_long_and_unique(self):
        topics = {phone.new_topic() for _ in range(200)}
        self.assertEqual(len(topics), 200)
        self.assertTrue(all(phone.valid_topic(t) and len(t) >= 20 for t in topics))


class Notifying(Isolated):
    def test_respects_configuration_and_per_kind_switches(self):
        config.NTFY_TOPIC = ""
        self.assertFalse(phone.notify("watch", "t", "m", wait=True))
        config.NTFY_TOPIC = TOPIC
        self.assertTrue(phone.notify("watch", "t", "m", wait=True))
        self.assertTrue(phone.notify("reminder", "t", "m", wait=True))
        self.assertFalse(phone.notify("timer", "t", "m", wait=True))    # los temporizadores vienen desactivados
        config.PHONE_TIMERS, config.PHONE_WATCH = True, False
        self.assertTrue(phone.notify("timer", "t", "m", wait=True))
        self.assertFalse(phone.notify("watch", "t", "m", wait=True))
        self.assertTrue(phone.notify("manual", "t", "m", wait=True))
        self.assertEqual(len(self.net.reqs), 4)

    def test_never_raises_and_retries_only_network_failures_once(self):
        self.net.fail = urllib.error.URLError("sin red")
        self.assertTrue(phone.notify("reminder", "t", "m", wait=True))  # no lanza
        self.assertEqual(len(self.net.reqs), 2)                         # un reintento, no más
        self.net.reqs.clear()
        self.net.fail = urllib.error.HTTPError("u", 401, "x", {}, io.BytesIO(b""))
        phone.notify("reminder", "t", "m", wait=True)
        self.assertEqual(len(self.net.reqs), 1)                         # un error del servidor no se reintenta

    def test_hourly_cap_protects_the_phone(self):
        for _ in range(phone.MAX_PER_HOUR):
            self.assertTrue(phone.notify("watch", "t", "m", wait=True))
        self.assertFalse(phone.notify("watch", "t", "m", wait=True))
        phone._sent.clear()
        phone._sent.extend([time.time() - 4000] * phone.MAX_PER_HOUR)   # los de hace más de una hora ya no cuentan
        self.assertTrue(phone.notify("watch", "t", "m", wait=True))

    def test_default_is_asynchronous(self):
        done = []

        def slow(req, timeout=0):
            time.sleep(0.15)
            done.append(1)
            return Resp()
        phone.urllib.request.urlopen = slow
        t0 = time.time()
        phone.notify("watch", "t", "m")
        self.assertLess(time.time() - t0, 0.1)                          # no frena a quien llama
        for _ in range(100):
            if done:
                break
            time.sleep(0.01)
        self.assertEqual(done, [1])


class WiredIn(Isolated):
    def make_engine(self):
        from nova.core import engine as eng

        class UI:
            def __getattr__(self, n): return lambda *a: None

        class A:
            history, providers = [], []
            def note_exchange(self, *a): pass
        return eng.Engine(A(), None, UI(), speak=False)

    def test_engine_sends_watch_and_reminder_events(self):
        got = []
        from nova.core import engine as eng
        orig = eng.phone.notify
        eng.phone.notify = lambda kind, title, msg, **k: got.append((kind, title, msg, k.get("tags")))
        try:
            e = self.make_engine()
            e._notify = lambda *a: None
            e.on_watch_event({"kind": "fired", "watch": {"topic": "Silver Palace", "summary": "Salió el capítulo 8"}})
            e.on_reminder({"text": "llamar al banco"}, False)
            e.on_reminder({"text": "tomar agua"}, True)
            e.on_watch_event({"kind": "expired", "watch": {"topic": "X"}})
        finally:
            eng.phone.notify = orig
        self.assertEqual([g[:3] for g in got], [("watch", "👁 Silver Palace", "Salió el capítulo 8"), ("reminder", "⏰ Recordatorio", "llamar al banco"),
                                                 ("reminder", "⏰ Recordatorio (se pasó)", "tomar agua")])   # lo caducado no se manda

    def test_timer_script_pushes_to_the_phone(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("alert_script", config.BASE / "scripts" / "alert.py")   # es un script suelto, no parte del paquete
        alert = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(alert)
        calls, spoken = [], []
        self.addCleanup(setattr, alert.subprocess, "run", alert.subprocess.run)            # lo que se sustituye se restaura (es global)
        self.addCleanup(setattr, alert.tools, "mark_fired", alert.tools.mark_fired)
        had_tts = sys.modules.get("nova.voice.tts")
        self.addCleanup(lambda: sys.modules.__setitem__("nova.voice.tts", had_tts) if had_tts else sys.modules.pop("nova.voice.tts", None))
        alert.subprocess.run = lambda cmd, **k: calls.append(cmd)
        alert.tools.mark_fired = lambda unit: calls.append(("fired", unit))
        sys.modules["nova.voice.tts"] = types.SimpleNamespace(Speaker=lambda: types.SimpleNamespace(say=spoken.append, wait=lambda: None))
        config.PHONE_TIMERS = True
        alert.main(["asistente-t123", "sacar", "la", "pasta"])
        self.assertEqual(self.net.body["title"], "⏱ Temporizador")
        self.assertEqual(self.net.body["message"], "sacar la pasta")
        self.assertIn(("fired", "asistente-t123"), calls)
        self.assertEqual(spoken, ["Recordatorio: sacar la pasta"])
        self.net.reqs.clear()
        config.PHONE_TIMERS = False
        alert.main(["asistente-t124", "otro"])
        self.assertEqual(self.net.reqs, [])                              # desactivado: solo suena en el PC

    def test_voice_commands(self):
        said = []
        r = intents.resolve("mándame al celular: comprar leche")(said.append)
        self.assertEqual((r, self.net.body["message"], self.net.body["title"]), ("Enviado al celular.", "comprar leche", "Nova"))
        r = intents.resolve("mándame eso al celular", last_reply=lambda: "Mañana: nublado, 22 grados.")(said.append)
        self.assertEqual((r, self.net.body["message"]), ("Enviado al celular.", "Mañana: nublado, 22 grados."))
        self.assertIn("nada reciente", intents.resolve("manda esto a mi teléfono", last_reply=lambda: "")(said.append))
        config.NTFY_TOPIC = ""
        self.assertIn("Ajustes → Celular", intents.resolve("mándame al celular: hola")(said.append))
        config.NTFY_TOPIC = TOPIC
        self.net.fail = urllib.error.URLError("x")
        self.assertIn("No pude mandarlo", intents.resolve("mándame al celular: hola")(said.append))
        self.assertIsNone(intents.resolve("mándame al celular"))        # sin nada que mandar: lo decide el modelo

    def test_clipboard_to_phone_keeps_the_secret_guards(self):
        clip.shutil.which = lambda p: "/usr/bin/" + p
        state = {"types": "text/plain\n", "text": "dirección: Calle 10 #20-30"}
        clip._run = lambda cmd, data=None, timeout=3: (state["types"].encode() if "--list-types" in cmd else state["text"].encode())
        said = []
        self.assertEqual(intents.resolve("envíame al celular lo que copié")(said.append), "Enviado al celular.")
        self.assertEqual(self.net.body["message"], "dirección: Calle 10 #20-30")
        self.net.reqs.clear()
        state["types"] = "text/plain\nx-kde-passwordManagerHint\n"
        self.assertIn("gestor de contraseñas", intents.resolve("envíame al celular lo que copié")(said.append))
        state["types"], state["text"] = "text/plain\n", "gsk_" + "a1B2c3D4e5F6g7H8i9J0k1L2"
        self.assertIn("No pude leer", intents.resolve("envíame al celular lo que copié")(said.append))
        self.assertEqual(self.net.reqs, [])                              # nada de eso salió hacia el servidor

    def test_model_tool_is_guarded_and_only_offered_when_relevant(self):
        self.assertIn("phone_send", tools.SENSITIVE)                     # una web no puede hacerte mandar cosas al exterior
        self.assertEqual(tools.run_tool("phone_send", json.dumps({"text": "hola"}), tainted=True), tools.BLOCKED)
        self.assertEqual(self.net.reqs, [])
        self.assertEqual(tools.run_tool("phone_send", json.dumps({"text": "hola"})), "Enviado al celular.")
        config.NTFY_TOPIC = ""
        self.assertTrue(tools.run_tool("phone_send", json.dumps({"text": "hola"})).startswith("Error"))
        names = lambda s: {t["function"]["name"] for t in tools.select(s)}
        self.assertIn("phone_send", names("avísame también en el celular cuando salga la serie"))
        self.assertNotIn("phone_send", names("sube el volumen al máximo por favor ahora"))


# ───────────────────────── modo directo: servidor propio de ntfy ─────────────────────────
def fake_script(listen=True):
    """Un «ntfy» de mentira (script) que dice si es el servidor o no."""
    return "#!/bin/sh\n" + ('[ "$1" = serve ] && echo "      --listen-http value"\n' if listen else 'echo "usage: ntfy send"; exit 2\n') + "exit 0\n"


def make_release(member="ntfy_9.9.9_linux_amd64/ntfy", content=None):
    buf = io.BytesIO()
    data = (content or fake_script()).encode()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo(member)
        info.size, info.mode = len(data), 0o755
        tar.addfile(info, io.BytesIO(data))
    blob = buf.getvalue()
    return blob, f"{hashlib.sha256(blob).hexdigest()}  ntfy_9.9.9_linux_amd64.tar.gz\n".encode()


class LocalIsolated(unittest.TestCase):
    def setUp(self):
        self._saved = {n: getattr(ntfylocal, n) for n in ("BIN", "DATA", "_get", "latest_tag", "binary", "port_free", "SERVER", "lan_ip")}
        self._cfg = {n: getattr(config, n) for n in Isolated.NAMES}
        self._machine = ntfylocal.platform.machine
        self.tmp = Path(tempfile.mkdtemp())
        ntfylocal.BIN, ntfylocal.DATA = self.tmp / "bin" / "ntfy", self.tmp / "data"

    def tearDown(self):
        for n, v in self._saved.items():
            setattr(ntfylocal, n, v)
        for n, v in self._cfg.items():
            setattr(config, n, v)
        ntfylocal.platform.machine = self._machine


class Downloading(LocalIsolated):
    def serve(self, blob, sums):
        ntfylocal.latest_tag = lambda timeout=10: "v9.9.9"
        files = {"checksums.txt": sums, "ntfy_9.9.9_linux_amd64.tar.gz": blob}
        ntfylocal._get = lambda url, timeout=30, limit=0: files[url.rsplit("/", 1)[-1]]
        ntfylocal.platform.machine = lambda: "x86_64"

    def test_downloads_verifies_and_installs_only_the_program(self):
        self.serve(*make_release())
        progress = []
        path = ntfylocal.download(progress.append)
        self.assertEqual(path, ntfylocal.BIN)
        self.assertTrue(os.access(path, os.X_OK))
        self.assertTrue(ntfylocal.is_server(path))
        self.assertTrue(any("Verificado" in p for p in progress))
        self.assertEqual([p.name for p in path.parent.iterdir()], ["ntfy"])        # sin restos (.part, tar…)

    def test_wrong_checksum_is_discarded(self):
        blob, sums = make_release()
        self.serve(blob + b"x", sums)                                              # el paquete no es el que dice el checksum
        with self.assertRaises(ntfylocal.LocalError) as cm:
            ntfylocal.download()
        self.assertIn("NO coincide", str(cm.exception))
        self.assertFalse(ntfylocal.BIN.exists())                                   # nada se instala

    def test_missing_or_malformed_checksum_and_unknown_arch(self):
        blob, _ = make_release()
        self.serve(blob, b"deadbeef  otro_archivo.tar.gz\n")
        with self.assertRaises(ntfylocal.LocalError):
            ntfylocal.download()
        self.serve(blob, b"zzzz  ntfy_9.9.9_linux_amd64.tar.gz\n")
        with self.assertRaises(ntfylocal.LocalError):
            ntfylocal.download()
        ntfylocal.platform.machine = lambda: "riscv64"
        with self.assertRaises(ntfylocal.LocalError) as cm:
            ntfylocal.download()
        self.assertIn("arquitectura", str(cm.exception))

    def test_a_package_that_is_not_the_server_is_rejected(self):
        self.serve(*make_release(content=fake_script(listen=False)))
        with self.assertRaises(ntfylocal.LocalError) as cm:
            ntfylocal.download()
        self.assertIn("no arranca como servidor", str(cm.exception))

    def test_tar_paths_cannot_escape_the_install_folder(self):
        self.serve(*make_release(member="../../../evil/ntfy"))
        path = ntfylocal.download()
        self.assertEqual(path, ntfylocal.BIN)                                      # se escribe SIEMPRE en nuestra ruta, no en la del paquete
        self.assertFalse((self.tmp.parent / "evil").exists())

    def test_arch_mapping(self):
        self.assertEqual({k: ntfylocal.ARCH[k] for k in ("x86_64", "aarch64", "armv7l")}, {"x86_64": "amd64", "aarch64": "arm64", "armv7l": "armv7"})

    def test_latest_tag_reads_the_redirect_without_the_rate_limited_api(self):
        class Resp:
            def __init__(self, loc): self.loc = loc
            def getheader(self, name): return self.loc

        class Conn:
            loc = "https://github.com/binwiederhier/ntfy/releases/tag/v2.38.0"
            def __init__(self, host, timeout=0): self.host = host
            def request(self, method, path, headers=None): self.req = (method, path)
            def getresponse(self): return Resp(Conn.loc)
            def close(self): pass
        saved = ntfylocal.http.client.HTTPSConnection
        ntfylocal.http.client.HTTPSConnection = Conn
        self.addCleanup(setattr, ntfylocal.http.client, "HTTPSConnection", saved)
        ntfylocal.latest_tag = self._saved["latest_tag"]
        self.assertEqual(ntfylocal.latest_tag(), "v2.38.0")
        Conn.loc = "https://github.com/login"
        with self.assertRaises(ntfylocal.LocalError):
            ntfylocal.latest_tag()
        ntfylocal.http.client.HTTPSConnection = lambda *a, **k: (_ for _ in ()).throw(OSError("sin red"))
        with self.assertRaises(ntfylocal.LocalError):
            ntfylocal.latest_tag()

    def test_binary_detection_tells_the_server_from_the_python_tool_with_the_same_name(self):
        ntfylocal.BIN.parent.mkdir(parents=True)
        ntfylocal.BIN.write_text(fake_script(listen=False))                         # como el paquete «ntfy» del AUR (herramienta de Python)
        ntfylocal.BIN.chmod(0o755)
        old_which = ntfylocal.shutil.which
        ntfylocal.shutil.which = lambda p: None
        try:
            self.assertFalse(ntfylocal.is_server(ntfylocal.BIN))
            self.assertIsNone(ntfylocal.binary())
            ntfylocal.BIN.write_text(fake_script())
            self.assertEqual(ntfylocal.binary(), ntfylocal.BIN)
            self.assertFalse(ntfylocal.is_server(self.tmp / "no-existe"))
        finally:
            ntfylocal.shutil.which = old_which


class LinkAndQR(LocalIsolated):
    def test_deep_link_format_from_the_official_docs(self):
        self.assertEqual(ntfylocal.deep_link("192.168.1.20", 2586, "nova-AbCdEf123456"),
                         "ntfy://192.168.1.20:2586/nova-AbCdEf123456?secure=false&display=Nova")
        self.assertIn("display=Mi+Nova+%F0%9F%91%8B", ntfylocal.deep_link("h", 1, "t", "Mi Nova 👋"))
        self.assertEqual(ntfylocal.cloud_link("nova-xyz12345"), "ntfy://ntfy.sh/nova-xyz12345?display=Nova")

    def test_phone_host_prefers_the_vpn_address_over_the_lan_one(self):
        ntfylocal.lan_ip = lambda: "192.168.1.20"
        config.NTFY_LOCAL_HOST = ""
        self.assertEqual(ntfylocal.phone_host(), "192.168.1.20")
        config.NTFY_LOCAL_HOST = " 100.64.0.7 "
        self.assertEqual(ntfylocal.phone_host(), "100.64.0.7")

    def test_lan_ip_ignores_loopback(self):
        class Sock:
            ip = "192.168.1.20"
            def __init__(self, *a): pass
            def connect(self, target): self.target = target
            def getsockname(self): return (Sock.ip, 0)
            def close(self): pass
        saved = ntfylocal.socket.socket
        ntfylocal.socket.socket = Sock
        try:
            self.assertEqual(ntfylocal.lan_ip(), "192.168.1.20")
            Sock.ip = "127.0.0.1"
            ntfylocal.socket.gethostbyname = lambda h: "127.0.1.1"
            self.assertIsNone(ntfylocal.lan_ip())
        finally:
            ntfylocal.socket.socket = saved
            del ntfylocal.socket.gethostbyname

    def test_qr_matrix_is_a_valid_qr_structure(self):
        m = ntfylocal.qr_matrix(ntfylocal.deep_link("192.168.1.20", 2586, "nova-AbCdEfGhIjKlMnOpQrSt"))
        n = len(m)
        self.assertTrue(all(len(row) == n for row in m))
        self.assertEqual((n - 17) % 4, 0)                                          # tamaños QR válidos: 21, 25, 29, 33, 37…
        for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):                           # los tres cuadrados de posición
            ring = [m[r0 + i][c0 + j] for i in range(7) for j in range(7) if i in (0, 6) or j in (0, 6)]
            core = [m[r0 + i][c0 + j] for i in range(2, 5) for j in range(2, 5)]
            self.assertTrue(all(ring) and all(core))
            self.assertFalse(any(m[r0 + i][c0 + j] for i in range(1, 6) for j in range(1, 6) if i in (1, 5) or j in (1, 5)))   # y su anillo blanco
        self.assertEqual(m, ntfylocal.qr_matrix(ntfylocal.deep_link("192.168.1.20", 2586, "nova-AbCdEfGhIjKlMnOpQrSt")))   # determinista

    def test_qr_ascii_for_the_terminal(self):
        art = ntfylocal.qr_ascii("ntfy://x")
        lines = art.split("\n")
        n = len(ntfylocal.qr_matrix("ntfy://x"))
        self.assertEqual(len(lines), (n + 4 + 1) // 2)
        self.assertTrue(set(art) <= set(" ▀▄█\n"))
        self.assertTrue(all(len(l) == n + 4 for l in lines))


class ServerLifecycle(LocalIsolated):
    class Proc:
        def __init__(self, alive=True): self.alive, self.terminated = alive, False
        def poll(self): return None if self.alive else 1
        def terminate(self): self.alive, self.terminated = False, True
        def wait(self, t=None): pass
        def kill(self): self.alive = False

    def setUp(self):
        super().setUp()
        self.cmds = []
        self._popen = ntfylocal.subprocess.Popen
        ntfylocal.subprocess.Popen = lambda cmd, **k: (self.cmds.append(cmd), self.Proc())[1]
        ntfylocal.binary = lambda: Path("/opt/ntfy")
        ntfylocal.port_free = lambda port, host="0.0.0.0": True
        self.srv = ntfylocal.Server(port=2586, data_dir=self.tmp / "d")
        self.srv.healthy = lambda timeout=1.5: True

    def tearDown(self):
        ntfylocal.subprocess.Popen = self._popen
        super().tearDown()

    def test_start_builds_the_official_command_line(self):
        self.assertTrue(self.srv.start())
        cmd = self.cmds[0]
        self.assertEqual(cmd[:2], ["/opt/ntfy", "serve"])
        self.assertEqual(cmd[cmd.index("--listen-http") + 1], "0.0.0.0:2586")
        self.assertEqual(cmd[cmd.index("--cache-file") + 1], str(self.tmp / "d" / "cache.db"))      # los avisos perdidos se guardan
        self.assertEqual(cmd[cmd.index("--cache-duration") + 1], "24h")
        self.assertTrue(self.srv.running())
        self.srv.start()
        self.assertEqual(len(self.cmds), 1)                                        # si ya funciona, no se lanza otro

    def test_clear_errors_when_it_cannot_start(self):
        ntfylocal.binary = lambda: None
        with self.assertRaises(ntfylocal.LocalError) as cm:
            self.srv.start()
        self.assertIn("Instalar servidor", str(cm.exception))
        ntfylocal.binary = lambda: Path("/opt/ntfy")
        ntfylocal.port_free = lambda port, host="0.0.0.0": False
        with self.assertRaises(ntfylocal.LocalError) as cm:
            self.srv.start()
        self.assertIn("puerto 2586 ya está en uso", str(cm.exception))
        self.assertEqual(self.cmds, [])                                            # ni se intentó

    def test_process_that_dies_at_startup_reports_its_last_log_line(self):
        ntfylocal.port_free = lambda port, host="0.0.0.0": True
        ntfylocal.subprocess.Popen = lambda cmd, **k: (
            (self.tmp / "d").mkdir(parents=True, exist_ok=True),
            (self.tmp / "d" / "server.log").write_text("cache-file: permission denied\n"), self.Proc(alive=False))[2]
        self.srv.healthy = lambda timeout=1.5: False
        with self.assertRaises(ntfylocal.LocalError) as cm:
            self.srv.start(wait=1)
        self.assertIn("permission denied", str(cm.exception))
        self.assertFalse(self.srv.running())

    def test_stop_and_ensure_restart_after_a_crash(self):
        self.srv.start()
        proc = self.srv.proc
        self.srv.stop()
        self.assertTrue(proc.terminated)
        self.assertFalse(self.srv.running())
        self.srv.start()
        self.srv.proc.alive = False                                                # «se cayó»
        self.assertFalse(self.srv.running())
        self.assertTrue(self.srv.ensure())
        self.assertEqual(len(self.cmds), 3)                                        # lo levantó otra vez
        ntfylocal.binary = lambda: None
        self.srv.proc.alive = False
        self.assertFalse(self.srv.ensure())                                        # sin binario: no lanza ni rompe

    def test_changing_the_port_restarts_it(self):
        self.srv.start()
        self.srv.start(port=2590)
        self.assertEqual(self.cmds[-1][self.cmds[-1].index("--listen-http") + 1], "0.0.0.0:2590")
        self.assertEqual(len(self.cmds), 2)

    def test_apply_follows_the_configuration(self):
        ntfylocal.SERVER = self.srv
        config.NTFY_TOPIC, config.NTFY_LOCAL, config.NTFY_LOCAL_PORT = TOPIC, True, 2586
        self.assertIn("2586", ntfylocal.apply())
        self.assertTrue(self.srv.running())
        config.NTFY_LOCAL = False
        self.assertIsNone(ntfylocal.apply())
        self.assertFalse(self.srv.running())

    def test_port_free_really_detects_a_busy_port(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        real = self._saved["port_free"]                                            # la de verdad, no la sustituida por el setUp
        try:
            self.assertFalse(real(port, "127.0.0.1"))
        finally:
            s.close()
        self.assertTrue(real(port, "127.0.0.1"))


class PhoneUsesTheLocalServer(Isolated):
    def test_local_mode_publishes_to_this_pc_without_the_cloud_token(self):
        config.NTFY_LOCAL, config.NTFY_LOCAL_PORT, config.NTFY_TOKEN = True, 2586, "tk_de_la_nube"
        self.assertEqual(phone.default_server(), "http://127.0.0.1:2586")
        phone.send("t", "m")
        req = self.net.reqs[-1][0]
        self.assertEqual(req.full_url, "http://127.0.0.1:2586")
        self.assertIsNone(req.get_header("Authorization"))                          # el token de la nube no se filtra al servidor local
        phone.send("t", "m", server="https://otro.com")                             # un servidor explícito manda
        self.assertEqual(self.net.reqs[-1][0].full_url, "https://otro.com")
        self.assertEqual(self.net.reqs[-1][0].get_header("Authorization"), "Bearer tk_de_la_nube")
        config.NTFY_LOCAL = False
        phone.send("t", "m")
        self.assertEqual(self.net.reqs[-1][0].full_url, "https://ntfy.sh")


def real_binary():
    for cand in (os.environ.get("NTFY_TEST_BINARY"), "/tmp/ntfybin/ntfy", str(config.BASE / "bin" / "ntfy")):
        if cand and os.access(cand, os.X_OK) and ntfylocal.is_server(cand):
            return Path(cand)
    return None


@unittest.skipUnless(real_binary(), "no hay un servidor ntfy real para la prueba de integración (NTFY_TEST_BINARY)")
class WithTheRealNtfyServer(LocalIsolated):
    """Contra el servidor ntfy de verdad: lo que Nova publica llega por una suscripción en vivo, como en la app del celular."""

    def setUp(self):
        super().setUp()
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        self.exe = real_binary()
        ntfylocal.binary = lambda: self.exe
        self.srv = ntfylocal.Server(port=self.port, host="127.0.0.1", data_dir=self.tmp / "d")
        ntfylocal.SERVER = self.srv
        config.NTFY_LOCAL, config.NTFY_LOCAL_PORT, config.NTFY_TOPIC, config.NTFY_TOKEN = True, self.port, TOPIC, ""
        self._urlopen = phone.urllib.request.urlopen

    def tearDown(self):
        self.srv.stop()
        phone.urllib.request.urlopen = self._urlopen
        super().tearDown()

    def poll(self):
        with urllib.request.urlopen(f"{self.srv.url}/{TOPIC}/json?poll=1&since=all", timeout=5) as r:
            return [json.loads(l) for l in r.read().decode("utf-8").splitlines() if l.strip()]

    def test_start_health_publish_and_receive_in_real_time(self):
        self.assertTrue(self.srv.start(wait=15))
        self.assertTrue(self.srv.healthy())
        events, ready = [], threading.Event()

        def subscribe():                                                            # lo mismo que hace la app: una conexión que no se cierra
            with urllib.request.urlopen(f"{self.srv.url}/{TOPIC}/json", timeout=20) as r:
                for line in r:
                    ev = json.loads(line)
                    events.append(ev)
                    if ev.get("event") == "open":
                        ready.set()
                    if ev.get("event") == "message":
                        return
        th = threading.Thread(target=subscribe, daemon=True)
        th.start()
        self.assertTrue(ready.wait(10))
        phone.send("⏰ Recordatorio", "Llamar a mamá: ñandú 👋", priority=4, tags=["alarm_clock"])      # con el código REAL de Nova
        th.join(10)
        msg = next(e for e in events if e["event"] == "message")
        self.assertEqual((msg["title"], msg["message"], msg["priority"], msg["tags"], msg["topic"]),
                         ("⏰ Recordatorio", "Llamar a mamá: ñandú 👋", 4, ["alarm_clock"], TOPIC))

    def test_notify_goes_through_the_same_path_the_app_uses(self):
        self.srv.start(wait=15)
        config.PHONE_REMINDERS = True
        self.assertTrue(phone.notify("reminder", "⏰ Recordatorio", "tomar agua", priority=4, wait=True))
        self.assertEqual([e["message"] for e in self.poll() if e["event"] == "message"], ["tomar agua"])

    def test_missed_messages_survive_a_restart_for_the_phone_to_catch_up(self):
        self.srv.start(wait=15)
        phone.send("t", "se perdió mientras el celular estaba apagado")
        self.srv.stop()
        self.assertFalse(self.srv.healthy())
        self.srv.start(wait=15)
        self.assertIn("se perdió mientras el celular estaba apagado", [e.get("message") for e in self.poll()])

    def test_a_dead_server_is_brought_back_and_a_busy_port_is_reported(self):
        self.srv.start(wait=15)
        self.srv.proc.kill()
        self.srv.proc.wait()
        self.assertFalse(self.srv.running())
        self.assertTrue(self.srv.ensure())
        self.assertTrue(self.srv.healthy())
        other = ntfylocal.Server(port=self.port, host="127.0.0.1", data_dir=self.tmp / "d2")
        with self.assertRaises(ntfylocal.LocalError) as cm:
            other.start()
        self.assertIn("ya está en uso", str(cm.exception))


if __name__ == "__main__":
    unittest.main(verbosity=1)
