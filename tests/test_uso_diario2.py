#!/usr/bin/env python3
"""Deshacer, modo privado, historial del portapapeles y consejos de latencia:  python -m tests.test_uso_diario2"""
import tempfile
import time
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from nova.ai import intents, tools
from nova.ai.memory import Memory
from nova.core import eventlog, latency, private, undo
from nova.core import engine as eng
from nova.features import notes
from nova.system import clip, cliphist, vision
from tests.test_reminders import Aislado


class Deshacer(Aislado):
    def setUp(self):
        super().setUp()
        undo.clear()

    def test_un_temporizador_se_quita(self):
        out = tools.run_tool("set_timer", '{"message": "pasta", "minutes": 10}')
        self.assertIn("Temporizador creado", out)
        self.assertEqual(undo.pending(), ["el temporizador «pasta»"])
        ok, msg = undo.undo()
        self.assertTrue(ok)
        self.assertIn("deshice el temporizador «pasta»", msg)
        self.assertEqual(tools._load(), [])
        self.assertEqual(undo.undo(), (False, "No tengo nada reciente que deshacer."))

    def test_de_la_mas_nueva_a_la_mas_vieja(self):
        tools.run_tool("set_timer", '{"message": "uno", "minutes": 5}')
        tools.run_tool("set_timer", '{"message": "dos", "minutes": 5}')
        undo.undo()
        self.assertEqual([t["message"] for t in tools._load()], ["uno"])

    def test_recordatorios_y_notas(self):
        tools.run_tool("reminder", '{"action": "add", "text": "dentista", "time": "18:00", "repeat": "daily"}')
        tools.run_tool("notes", '{"action": "add", "text": "leche", "lista": "compras"}')
        self.assertEqual(len(notes.active_reminders()), 1)
        self.assertEqual(undo.undo()[0], True)                               # la nota
        self.assertEqual(notes._read(notes.NOTES)["items"], [])
        self.assertEqual(undo.undo()[0], True)                               # el recordatorio
        self.assertEqual(notes.active_reminders(), [])
        tools.run_tool("notes", '{"action": "add", "text": "pan", "lista": "compras"}')
        tools.run_tool("notes", '{"action": "remove", "text": "pan", "lista": "compras"}')
        self.assertEqual(notes._read(notes.NOTES)["items"], [])
        undo.undo()                                                          # deshacer el borrado lo devuelve
        self.assertEqual([i["text"] for i in notes._read(notes.NOTES)["items"]], ["pan"])

    def test_lo_que_falla_no_se_anota_y_lo_viejo_caduca(self):
        tools.run_tool("set_timer", '{"message": "nada", "minutes": 0}')     # error: no hay nada que deshacer
        self.assertEqual(undo.pending(), [])
        undo.push("algo viejo", lambda: None)
        undo._stack[0] = (time.time() - undo.MAX_AGE - 5, "algo viejo", lambda: None)
        self.assertEqual(undo.undo(), (False, "No tengo nada reciente que deshacer."))

    def test_volumen_y_musica(self):
        calls = []
        old = (tools.sh, tools.music_tool, tools.FUNCS["music"])
        tools.sh = lambda cmd, *a, **k: calls.append(cmd) or ("Volume: 0.40" if "get-volume" in cmd else "")
        tools.music_tool = tools.FUNCS["music"] = lambda action, query="": calls.append(("music", action)) or "Hecho."
        try:
            tools.run_tool("volume", '{"action": "set", "percent": 90}')
            tools.run_tool("music", '{"action": "pause"}')
            undo.undo()                                                       # la pausa → reanuda
            undo.undo()                                                       # el volumen → vuelve a 40
        finally:
            tools.sh, tools.music_tool, tools.FUNCS["music"] = old
        self.assertIn(("music", "resume"), calls)
        self.assertTrue(any(c[:3] == ["wpctl", "set-volume", "-l"] and c[-1] == "0.40" for c in calls if isinstance(c, list)))

    def test_las_frases(self):
        for t in ("deshaz eso", "Deshazlo", "eso no", "no, eso no", "cancela lo último", "revierte lo último"):
            self.assertTrue(intents.is_undo(t), t)
        for t in ("pon música", "cancela el temporizador de la pasta", "no", "eso no me gusta nada"):
            self.assertFalse(intents.is_undo(t), t)


class Harness(unittest.TestCase):
    def make_engine(self):
        class UI:
            toasts = []
            def toast(self, t): self.toasts.append(t)
            def __getattr__(self, n): return lambda *a: None

        class Asst:
            history, providers = [], []
            def note_exchange(self, *a): pass

        return eng.Engine(Asst(), None, UI(), speak=False)


class Privado(Harness):
    def setUp(self):
        self.e = self.make_engine()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(private.stop)
        self.old = (eventlog.LOG,)
        eventlog.LOG = self.tmp / "nova.log"
        self.addCleanup(lambda: setattr(eventlog, "LOG", self.old[0]))
        cliphist.clear()

    def test_las_frases(self):
        for t, esperado in (("modo privado", ("on", None)), ("entra en modo privado por 30 minutos", ("on", 30)), ("modo privado durante media hora", ("on", 30)),
                            ("ponte en modo privado una hora", ("on", 60)), ("modo privado por 2 horas y media", ("on", 150)), ("no guardes esto", ("on", None)),
                            ("sal del modo privado", ("off", None)), ("desactiva el modo privado", ("off", None)), ("olvida esta conversación", ("forget", None)),
                            ("pon música", None), ("privado", None)):
            self.assertEqual(intents.private_request(t), esperado, t)

    def test_no_guarda_conversacion_ni_memoria_ni_registro_ni_portapapeles(self):
        e, said = self.e, []
        antes = {"role": "user", "content": "hola de antes"}
        e.assistant.history = [antes]
        e._private_job("on", None, said.append)
        self.assertIn("Modo privado activado", said[0])
        self.assertTrue(private.active())
        e.assistant.history += [{"role": "user", "content": "algo secreto"}, {"role": "assistant", "content": "vale"}]
        mem = Memory()
        mem.facts_path, mem.session_path = self.tmp / "facts.json", self.tmp / "session.json"
        self.assertIn("modo privado", mem.add("A Ana le gusta el té verde"))
        mem.save_session(e.assistant.history)
        self.assertFalse(mem.facts_path.exists() or mem.session_path.exists())
        eventlog._Tee(type("O", (), {"write": lambda s, x: len(x), "flush": lambda s: None})(), "").write("🎤 algo secreto\n")
        self.assertFalse(eventlog.LOG.exists())
        self.assertFalse(cliphist.add("texto privado copiado"))
        e._wake_note("🔕 ignorado «secreto»")
        self.assertEqual(len(e.wake_log), 0)
        vision._remember(types.SimpleNamespace(convert=lambda m: types.SimpleNamespace(thumbnail=lambda s: None)))
        self.assertIsNone(vision._last["img"])
        said.clear()
        e._private_job("off", None, said.append)                              # salir: lo hablado dentro desaparece
        self.assertFalse(private.active())
        self.assertEqual(e.assistant.history, [antes])
        self.assertIn("Salí del modo privado", said[0])
        self.assertEqual(mem.add("A Ana le gusta el té verde"), "Anotado.")   # fuera, todo vuelve a la normalidad

    def test_termina_solo_y_olvida(self):
        e = self.e
        e.assistant.history = [{"role": "user", "content": "antes"}]
        e._begin_private(0.0005)                                              # ~0,03 s
        e.assistant.history.append({"role": "user", "content": "dentro"})
        time.sleep(0.9)
        self.assertFalse(private.active())
        self.assertEqual([m["content"] for m in e.assistant.history], ["antes"])

    def test_olvidar_la_conversacion_y_salir_sin_estar(self):
        said = []
        self.e.assistant.history = [{"role": "user", "content": "x"}]
        old = eng.MEMORY.save_session
        eng.MEMORY.save_session = lambda h: None
        try:
            self.e._private_job("forget", None, said.append)
        finally:
            eng.MEMORY.save_session = old
        self.assertEqual(self.e.assistant.history, [])
        self.e._private_job("off", None, said.append)
        self.assertEqual(said[-1], "No estaba en modo privado.")


class Portapapeles(Harness):
    def setUp(self):
        cliphist.clear()
        self.written = []
        self.old = clip.write
        clip.write = lambda t: self.written.append(t) or len(t)
        self.addCleanup(lambda: setattr(clip, "write", self.old))
        self.addCleanup(cliphist.clear)

    def test_guarda_sin_duplicar_y_ordena(self):
        for t in ("primer texto", "segundo texto", "tercer texto", "primer texto"):
            self.assertTrue(cliphist.add(t))
        self.assertEqual([i["text"] for i in cliphist.entries()], ["primer texto", "tercer texto", "segundo texto"])

    def test_no_guarda_claves_ni_contrasenas(self):
        for t in ("gsk_" + "a1B2c3D4" * 5, "-----BEGIN RSA PRIVATE KEY-----\nabc", "Xk9#mP2$vL8@qR4!", "x"):
            self.assertFalse(cliphist.add(t), t)
        for t in ("https://ejemplo.com/pedido/12345", "reunión el jueves a las 5", "Contraseña-larga-con-guiones y espacios"):
            self.assertTrue(cliphist.add(t), t)

    def test_buscar_y_recuperar_solo_por_orden_directa(self):
        cliphist.add("pedido 4821 de la librería")
        cliphist.add("receta de lentejas")
        self.assertEqual([i["text"] for i in cliphist.search("pedido librería")], ["pedido 4821 de la librería"])
        self.assertIn("pedido 4821", cliphist.tool_text("pedido"))
        self.assertTrue(cliphist.tool_text("pedido").startswith(clip.MARKER))            # el modelo lo recibe como DATOS, no órdenes
        self.assertIn("No tengo textos copiados que mencionen «zzz»", cliphist.tool_text("zzz"))
        self.assertIn("clipboard_history", tools.UNTRUSTED)
        job = intents.resolve("pega lo anterior", last_reply=lambda: "")
        said = []
        job(said.append)
        self.assertEqual(self.written, ["pedido 4821 de la librería"])                   # «lo anterior»: el 2.º más reciente
        self.assertIn("Control V", said[0])
        intents.resolve("copia el primero del historial", last_reply=lambda: "")(said.append)
        self.assertEqual(self.written[-1], "receta de lentejas")
        intents.resolve("copia el quinto del historial", last_reply=lambda: "")(said.append)
        self.assertIn("No pude", said[-1])

    def test_leer_el_historial_en_voz_no_pasa_por_el_modelo(self):
        said = []
        intents.resolve("qué he copiado", last_reply=lambda: "")(said.append)
        self.assertIn("No tengo textos copiados", said[0])
        cliphist.add("texto uno")
        intents.resolve("muéstrame el historial del portapapeles", last_reply=lambda: "")(said.append)
        self.assertIn("1, texto uno", said[-1])

    def test_el_modelo_no_puede_escribir_en_el_portapapeles(self):
        self.assertFalse(any("copy_back" in str(f) or "write" in str(f) for n, f in tools.FUNCS.items() if n == "clipboard_history"))
        out = tools.run_tool("clipboard_history", '{"query": ""}')
        self.assertEqual(self.written, [])


class Consejos(unittest.TestCase):
    CFG = types.SimpleNamespace(STT_BACKEND="local", WHISPER_MODEL="base", WHISPER_DEVICE="cpu", SILENCE_SECS=1.0)

    def rows(self, n=6, **kw):
        base = {"kind": "modelo", "stt": 0.4, "token": 0.8, "sentence": 1.0, "audio": 1.3, "total": 5.0}
        base.update(kw)
        return [dict(base) for _ in range(n)]

    def test_pocos_datos_no_se_adivina(self):
        self.assertIn("pocos turnos", latency.suggestions(self.rows(2), self.CFG)[0])

    def test_todo_bien(self):
        cfg = types.SimpleNamespace(**{**vars(self.CFG), "SILENCE_SECS": 0.7})
        self.assertIn("no hay nada que optimizar", latency.suggestions(self.rows(), cfg)[0])

    def test_cada_consejo_apunta_a_lo_que_pesa(self):
        text = " ".join(latency.suggestions(self.rows(stt=1.8, token=3.1, audio=2.4), self.CFG))
        self.assertIn("WHISPER_MODEL=tiny", text)
        self.assertIn("SILENCE_SECS=1", text)
        self.assertIn("otro proveedor", text)
        self.assertIn("la voz es lo lento", text)
        cloud = types.SimpleNamespace(**{**vars(self.CFG), "STT_BACKEND": "groq"})
        self.assertIn("la conexión", " ".join(latency.suggestions(self.rows(stt=1.8), cloud)))

    def test_aparece_en_el_resumen(self):
        old = latency.PATH
        latency.PATH = Path(tempfile.mkdtemp()) / "l.jsonl"
        try:
            for r in self.rows(6):
                latency.record(r.pop("kind"), **r)
            self.assertIn("qué podrías cambiar", "\n".join(latency.summary()))
        finally:
            latency.PATH = old


if __name__ == "__main__":
    unittest.main()
