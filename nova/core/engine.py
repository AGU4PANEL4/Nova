"""Motor del asistente: escucha continua, turnos, interrupciones (barge-in), confirmaciones y estados para la UI."""
import collections
import difflib
from datetime import date, datetime
import os
import queue
import random
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from pathlib import Path

from nova.core import config
from nova.voice import chime
from nova.voice import wakecal
from nova.voice import wakeword
from nova.voice import dictation
from nova.voice import ducking
from nova.ai import intents
from nova.ai.memory import MEMORY
from nova.system import music
from nova.system import playback
from nova.features import notes
from nova.features import agenda
from nova.features import focus
from nova.system import sysmon
from nova.features import triggers
from nova.core import latency
from nova.core import private
from nova.core import undo
from nova.core import usage
from nova.notify import ntfylocal
from nova.companion import cloud as companion_cloud
from nova.companion import server as companion_server
from nova.notify import phone
from nova.notify import phonesched
from nova.features import reminders
from nova.features import routines
from nova.ai import tools
from nova.ui import uiprefs
from nova.system import clip
from nova.system import cliphist
from nova.system import vision
from nova.features import watches
from nova.core.events import NullUI
from nova.ai.llm import QuotaError
from nova.voice.tts import SentenceBuffer

SLOW_TOOLS = {"web_research": "Déjame buscarlo.", "look_at_screen": "Déjame mirar."}
STOP_RE = re.compile(r"^(para|basta|calla|callate|silencio|detente|alto|espera|ya|ya esta|ok para)\b\W*$")
BAD_RESULT = tools.BAD_RESULT
THANKS_RE = re.compile(r"\b(gracias|te quiero|buen trabajo|eres genial|eres el mejor)\b")
HELLO_RE = re.compile(r"^(hola|buenas|buenos dias|buenas tardes|buenas noches|hey)\b")
YES_RE = re.compile(r"\b(si|dale|confirmo|claro|adelante|ok|s)\b")
PIDFILE = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "asistente.pid"


def norm(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def strip_wake(text):
    """(encontrado, orden_sin_el_nombre). El nombre cuenta al empezar o terminar la frase (ver voice/wakeword.py)."""
    found, rest, _how = wakeword.find(text, list(config.WAKE_WORDS) + wakecal.load(), config.WAKE_POSITION, config.WAKE_FUZZY, config.WAKE_FUZZY_MIN)
    return found, rest


_DONE = r"(?:termines\b|acabes\b|est[eé]s\s+list[oa]|tengas\s+list[oa]|hayas\s+(?:terminado|acabado))"  # solo 2ª persona: «cuando termine la descarga» es una vigilancia
_VERB_AVISO = r"(?:av[ií]same|notif[ií]came|m[aá]ndame\s+un\s+aviso|dame\s+un\s+aviso)"
_PHONE_AFTER = re.compile(rf"[,;]?\s*(?:y\s+)?{_VERB_AVISO}\b[^.?!]*?\b(?:celular|tel[eé]fono|m[oó]vil)\b[^.?!]*?\b(?:cuando|al)\s+{_DONE}(?:\s+de\b)?", re.I)
_PHONE_BEFORE = re.compile(rf"[,;]?\s*(?:y\s+)?(?:cuando|al)\s+{_DONE}[^.?!,;]*?\b{_VERB_AVISO}\b[^.?!,;]*?\b(?:celular|tel[eé]fono|m[oó]vil)\b", re.I)


def split_notify_request(text):
    """«investiga X y avísame al celular cuando termines» → («investiga X», True). Se quita esa parte para que el modelo no mande un aviso
    él mismo antes de tiempo; si no queda nada que hacer, no se toca la frase."""
    for rx in (_PHONE_AFTER, _PHONE_BEFORE):
        m = rx.search(text)
        if m:
            rest = (text[:m.start()] + " " + text[m.end():]).strip(" ,;.¿?¡!")
            rest = re.sub(r"\s{2,}", " ", rest)
            if len(rest) >= 3:
                return rest, True
    return text, False


class Engine:
    def __init__(self, assistant, speaker, ui=None, speak=True, debug=False):
        self.assistant, self.speaker, self.ui = assistant, speaker, ui or NullUI()
        self._provider_notice = {}  # nombre → cuándo se avisó por última vez (para no repetirlo en cada petición)
        try:
            self.assistant.on_provider_event = self.on_provider_event
        except Exception:
            pass
        self.speak, self.debug, self.mode = speak, debug, "voice"
        self.listener = None
        self.state = "idle"
        self.muted = False
        self.turn_thread, self.turn_token = None, threading.Event()
        self._notify_next = False  # «…y avísame al celular cuando termines»: se aplica al próximo turno con modelo
        self.conv_until = self.quiet_until = 0.0
        self.deaf_until = 0.0  # tras una despedida: el audio que EMPIEZA antes de este instante se descarta (su propia voz, su eco)
        self.interrupt = threading.Event()  # tecla de activación o texto escrito
        self.wake_req = False
        self.typed = queue.Queue()
        self.confirming = False
        self._confirm_q = queue.Queue()
        self.spoken = []  # frases dichas en el turno actual (para descartar eco)
        self.pending_voice = []  # avisos de vigilancias que esperan a que dejes de hablar
        self.watcher = None
        self.sysmon = None
        self.agenda = agenda.Alerts(self.on_agenda_event)
        self.triggers = triggers.Monitor(self.on_trigger, busy=lambda: self.state not in ("idle", "muted"))
        self.focus = focus.Focus(self.on_focus_event, music=music)
        focus.set_instance(self.focus)
        self.reminders = None
        self.phone_sync = None
        self.cloud_sync = None
        self.companion = None  # el servidor para el celular (misma Wi-Fi), si está activado
        self.dictating, self.dictate_until, self.dsession = False, 0.0, None
        self.ducker = ducking.Ducker(idle=lambda: not self.busy()) if config.DUCK_MUSIC else None
        self._phone_check = 0.0
        self.closing = False  # una despedida está en curso: al acabar no se deja abierta la ventana de conversación
        self._private_keep, self._private_timer = None, None  # los mensajes de antes del modo privado / el aviso de que termina
        self.wake_log = collections.deque(maxlen=20)  # (hora, frase, motivo) de lo que se ignoró: SOLO en memoria, para Ajustes → Nombre y detector
        self.listening_started = False
        self._cal = None  # calibración del nombre en curso: {"left", "texts", "cb"}
        self._awaiting_more = 0.0  # cuándo preguntó «¿algo más?»: un «no, gracias» justo después cierra la conversación
        self._stt = None  # (cuándo, segundos que tardó en transcribir lo último que dijiste): para medir la latencia
        if speaker is not None:
            speaker.on_level = self.ui.level
            speaker.on_state = lambda s: (self._duck(), self.set_state("speaking")) if not self.muted else None

    # ---------- estado ----------
    def _duck(self):
        """Baja la música (en un hilo: hablar con mpv/playerctl no debe frenar el audio ni la interfaz)."""
        if self.ducker:
            threading.Thread(target=self.ducker.duck, daemon=True).start()

    def set_state(self, s):
        if s != self.state:
            self.state = s
            self.ui.state(s)

    def _rest_state(self):
        self.set_state("muted" if self.muted else "listening" if time.time() < self.conv_until else "idle")

    def busy(self):
        if self.confirming:
            return False
        t = self.turn_thread
        return (t is not None and t.is_alive()) or bool(self.speaker and self.speaker.busy) or time.time() < self.quiet_until

    # ---------- controles externos (hilo seguro) ----------
    def new_conversation(self):
        """Borra el hilo de la charla (lo que recuerda de ti se conserva)."""
        from nova.ai.memory import MEMORY
        self.cancel_turn()
        self.assistant.history = []
        MEMORY.save_session([])
        self.ui.clear_chat()
        self.ui.toast("Conversación nueva")

    def request_wake(self):
        self.ui.emotion("perk")
        self._duck()
        self.wake_req = True
        self.interrupt.set()

    def submit_text(self, text):
        self.typed.put(text)
        self.interrupt.set()

    def submit_look(self, question, mode="visual"):
        """Botones «Pantalla» / «Leer»: siempre eligiendo un área con el ratón (si no, Nova solo vería su propia ventana)."""
        self.typed.put(("look", question, mode))
        self.interrupt.set()

    def set_muted(self, muted):
        self.muted = muted
        if self.listener:
            self.listener.muted = muted
        if muted:
            self.cancel_turn()
        self._rest_state()

    def answer_confirm(self, yes):
        self._confirm_q.put("sí" if yes else "no")

    # ---------- turnos ----------
    def cancel_turn(self):
        self.turn_token.set()
        if self.speaker:
            self.speaker.stop()

    def _local_job(self, text):
        """Órdenes que se resuelven sin el modelo principal (0 tokens): rutinas, mirar la pantalla, resumen, clima, música, notas."""
        self._why = ""
        awaiting, self._awaiting_more = self._awaiting_more, 0.0
        if awaiting and time.time() - awaiting < config.CONVERSATION_WINDOW + 5 and intents.is_followup_decline(text):
            self._why = "despedida (cierra la conversación)"  # contestó «no, gracias» a «¿algo más?»
            return self._farewell
        priv = intents.private_request(text)
        if priv:  # «modo privado», «sal del modo privado», «olvida esta conversación»
            self._why = {"on": "modo privado: activar", "off": "modo privado: salir", "forget": "olvidar la conversación"}[priv[0]]
            return lambda token, say: self._private_job(priv[0], priv[1], say)
        if intents.is_undo(text):  # «deshaz eso»: revierte la última acción reciente
            self._why = "deshacer lo último"
            return self._undo_last
        if intents.is_farewell(text):  # «eso es todo»: cierra la conversación hasta que digas «Nova»
            self._why = "despedida (cierra la conversación)"
            return self._farewell
        routine = routines.match(text)
        if routine and intents.is_music_control(text) and (intents.mentions_music(text) or playback.active()):
            routine = None  # «pausa la canción» es música aunque una rutina tenga «pausa» como frase
        if routine and not routines.says_exactly(routine, text) and self._builtin_claims(text):
            routine = None  # la frase de la rutina solo aparece DENTRO de otra orden que Nova ya sabe hacer: gana esa orden
        if routine:  # «modo estudio»
            self._why = f"rutina «{routine.name}»" + (" · dijiste justo su frase" if routines.says_exactly(routine, text) else " · su frase aparece en lo que dijiste")
            return lambda token, say: self._run_routine(routine, token, say)
        grab = vision.match_grab(text)
        if grab:  # «traduce esta zona», «copia el texto de esta región»: eliges el área con el ratón
            self._why = f"pantalla: {grab[0]} un área"
            return lambda token, say: self._grab(grab[0], grab[1], token, say)
        reply = vision.match_reply(text)
        if reply:  # «respóndele que sí, pero el jueves»: eliges el mensaje con el ratón y te deja un borrador en el portapapeles
            self._why = "pantalla: redactar una respuesta"
            return lambda token, say: self._reply(reply, token, say)
        glance = vision.match(text)
        if glance:  # «¿qué hay en mi pantalla?»: una sola llamada al modelo de visión
            self._why = f"pantalla: {glance[0]}"
            return lambda token, say: self._look(glance[0], glance[1], token, say)
        follow = vision.match_follow(text)
        if follow:  # «¿y qué dice abajo?»: se reutiliza la última captura
            self._why = "pantalla: pregunta sobre la última captura"
            return lambda token, say: self._look(follow, "last", token, say)
        listing = routines.list_query(text)
        if listing:
            self._why = "lista de rutinas"
            return lambda token, say: (say(listing), listing)[1]
        job = intents.resolve(text, last_reply=self._last_reply)
        if job:
            self._why = getattr(job, "why", "orden integrada")
        return (lambda token, say: job(say)) if job else None

    def _announce_why(self, text):
        """«⚡ orden local · …»: qué orden se activó y con qué frase, sin modelo de por medio. Va al log siempre y al chat si TRACE_LOCAL=1."""
        why = getattr(self, "_why", "")
        if not why:
            return
        print(f"  ⚡ orden local · {why}  ←  «{text[:60]}»", flush=True)
        if config.TRACE_LOCAL:
            self.ui.notice(f"⚡ orden local · {why}")

    def _builtin_claims(self, text):
        """¿Alguna orden integrada (pantalla, clima, música, notas, ventanas…) reconoce esta frase? Solo mira, no ejecuta nada."""
        return bool(vision.match_grab(text) or vision.match_reply(text) or vision.match(text) or vision.match_follow(text)
                    or routines.list_query(text) or intents.resolve(text, last_reply=self._last_reply))

    def _last_reply(self):
        """Lo último que dijo Nova (para «cópialo»)."""
        for m in reversed(getattr(self.assistant, "history", [])):
            if m.get("role") == "assistant" and m.get("content") and not m.get("tool_calls"):
                return str(m["content"]).rstrip("… ").strip()
        return ""

    def start_turn(self, text):
        shown, notify = text, False
        text, notify = split_notify_request(text)
        if notify and not phone.configured():
            self.ui.toast("Aún no tienes los avisos al celular configurados (⚙ Ajustes → Celular). Hago lo que pides sin el aviso.")
            notify = False
        job = self._local_job(text)
        if job:
            return self._start_local(text, job)
        self.cancel_turn()
        token = self.turn_token = threading.Event()
        self._notify_next = notify
        self.ui.user(shown)
        n = norm(text)
        if THANKS_RE.search(n):
            self.ui.emotion("love")
        elif HELLO_RE.match(n):
            self.ui.emotion("happy")
        self.spoken = []
        self.turn_thread = threading.Thread(target=self._turn_main, args=(text, token, self.spoken), daemon=True)
        self.turn_thread.start()

    # ---------- rutinas y respuestas locales (sin modelo) ----------
    def start_routine(self, routine, text=None):
        """Lanza una rutina desde la voz, el texto o un botón."""
        self._why = f"rutina «{routine.name}» · la lanzaste tú (botón)" if not text else f"rutina «{routine.name}»"
        return self._start_local(text or f"▶ {routine.name}", lambda token, say: self._run_routine(routine, token, say))

    def _start_local(self, text, job):
        self.cancel_turn()
        token = self.turn_token = threading.Event()
        self.ui.user(text)
        self._announce_why(text)
        self.spoken = []
        self.turn_thread = threading.Thread(target=self._local_main, args=(text, job, token, self.spoken), daemon=True)
        self.turn_thread.start()

    def _local_main(self, text, job, token, spoken):
        try:
            self.local_turn(text, job, token, spoken)
        finally:
            self.quiet_until = time.time() + 0.35
            if self.deaf_until == float("inf"):  # la despedida acabó (o la cortaron): un margen para que muera el eco y se reanuda
                self.deaf_until = time.time() + 1.5
            if not token.is_set():
                if self.closing:  # despedida: sin ventana de seguimiento; solo vuelve a escuchar tras la palabra de activación
                    self.conv_until, self.closing = 0.0, False
                else:
                    self.conv_until = self.dictate_until if self.dictating else time.time() + config.CONVERSATION_WINDOW
                self._rest_state()

    FOLLOWUPS = ("¿Algo más?", "¿Necesitas algo más?", "Dime si necesitas algo más.", "Aquí sigo por si hace falta algo más.", "¿Te ayudo con algo más?")

    def _after_action(self, spoken, say, had_output=True):
        """Tras una acción hecha, deja claro que terminó y que sigue atenta (FOLLOWUP_MODE: «voice» la frase, «sound» un ding, «off» nada).
        Si no dijo nada, dice «Listo.». No lo añade si ya preguntó algo, si se despidió o si dictas. Marca que espera respuesta: «no, gracias» cierra."""
        mode = config.FOLLOWUP_MODE
        if mode == "off" or self.dictating or self.closing or not had_output or not (self.speak and self.speaker):
            return
        if not spoken:
            say("Listo.")
        last = " ".join(spoken[-2:]).strip()
        if intents.reply_says_goodbye(last):
            return
        if intents.asks_for_more(last) or last.endswith("?"):
            self._awaiting_more = time.time()  # ya preguntó ella (o el modelo): solo se queda esperando la respuesta
            return
        self._awaiting_more = time.time()
        if mode == "sound":
            chime.play()
        else:
            self._fu_i = (getattr(self, "_fu_i", -1) + 1) % len(self.FOLLOWUPS)
            say(self.FOLLOWUPS[self._fu_i])

    def _record_latency(self, kind, t_start, marks, tools=0):
        """Guarda cuánto tardó cada etapa de este turno (solo tiempos, nunca lo que dijiste): se ve con --latency y en --report."""
        try:
            stt = self._stt[1] if self._stt and 0 <= t_start - self._stt[0] < 30 else None
            self._stt = None
            first = getattr(self.speaker, "t_first_play", None) if self.speaker else None
            latency.record(kind, stt=stt, token=(marks["token"] - t_start) if "token" in marks else None,
                           sentence=(marks["sentence"] - t_start) if "sentence" in marks else None,
                           audio=(first - t_start) if first and first >= t_start else None,
                           total=time.time() - t_start, tools=tools or None)
        except Exception as e:  # noqa: BLE001 - medir nunca debe romper un turno
            print(f"[latencia] {type(e).__name__}: {e}")

    def _mark_awaiting(self, spoken):
        """Si el modelo mismo terminó ofreciendo más ayuda («¿Algo más?»), un «no, gracias» también cierra la conversación."""
        if spoken and intents.asks_for_more(" ".join(spoken[-2:])):
            self._awaiting_more = time.time()

    def local_turn(self, text, job, token, spoken):
        """Turno síncrono sin LLM: job(token, say) → texto para el chat. Sirve a rutinas y a preguntas simples."""
        t_start = time.time()
        if self.speaker:
            self.speaker.reset_marks()
        self.set_state("thinking")

        def say(s):
            if self.speak and self.speaker and not token.is_set():
                spoken.append(s)
                self.speaker.say(s)

        failed = False
        try:
            reply = job(token, say) or ""
        except Exception as e:
            print(f"\n[rutina] {e}")
            reply = f"Error: {e}"
            failed = True
            self.ui.emotion("sad")
            say("Tuve un problema con eso.")
        if not token.is_set() and not failed and getattr(self, "_why", "") != "despedida (cierra la conversación)":
            self._after_action(spoken, say, bool(reply))
        print(f"{config.NAME}> {reply}")
        self.ui.token(reply)
        if self.speak and self.speaker:
            self.speaker.wait()
        if not token.is_set():
            self._record_latency("local", t_start, {})
        self.ui.reply_done()
        try:
            self.assistant.note_exchange(text, reply)
        except Exception:
            pass

    def _look(self, question, area, token, say, mode="visual"):
        self.ui.tool("look_at_screen", area)
        say({"region": "Elige el área que quieres que mire.", "last": "Déjame revisarlo."}.get(area, "Déjame mirar."))
        r = vision.see(question, area, mode)
        self.ui.tool_done("look_at_screen", r.ok)
        if r.via == "cancelled":
            return "Selección cancelada."
        if token.is_set():
            return ""
        self.ui.emotion("happy" if r.ok else "sad")
        say(vision.spoken(r))
        return r.text if len(r.text) <= 1200 else r.text[:1200] + " …"

    def _grab(self, kind, lang, token, say):
        """Elegir un área con el ratón → leer su texto (OCR local) → copiarlo («copy») o traducirlo y copiar la traducción («translate»)."""
        self.ui.tool("look_at_screen", "region")
        say("Elige el área con el texto.")
        r = vision.see("", "region", "text")
        ok = r.ok
        try:
            if r.via == "cancelled":
                return "Selección cancelada."
            if not r.ok:
                self.ui.emotion("sad")
                say(r.text)
                return r.text
            if token.is_set():
                return ""
            if kind == "copy":
                try:
                    n = clip.write(r.text)
                except clip.ClipError as e:
                    ok = False
                    say(f"No pude copiarlo: {e}.")
                    return f"No pude copiarlo: {e}."
                self.ui.emotion("happy")
                say(f"Copié el texto del área ({n} caracteres).")
                return f"📋 {r.text}"
            if not config.VISION_CLOUD:  # el texto saldría a un modelo en la nube
                ok = False
                reply = "Tienes VISION_CLOUD=0, así que no mando el texto a ningún modelo para traducirlo. Puedo copiarlo sin traducir."
                say(reply)
                return reply
            say("Traduciendo.")
            try:
                out = vision.translate(r.text, lambda sysmsg, user: self.assistant.judge(sysmsg, user, cancel=token), lang)
            except Exception as e:
                ok = False
                if token.is_set():
                    return ""
                reply = "No pude traducirlo: se acabó el cupo de los modelos por ahora." if isinstance(e, QuotaError) else f"No pude traducirlo ({type(e).__name__})."
                say(reply)
                return reply
            if not out:
                ok = False
                say("No pude traducirlo.")
                return "No pude traducirlo."
            if vision.injected(r.text, out):  # el texto de la pantalla intentó colar un comando en el portapapeles
                ok = False
                reply = "La traducción trae comandos que no estaban en el texto original, así que no la copié. Revisa ese texto con cuidado."
                say(reply)
                return f"{reply}\n\n{out}"
            try:
                clip.write(out)
                tail = "Ya la copié al portapapeles."
            except clip.ClipError as e:
                tail = f"No pude copiarla: {e}."
            self.ui.emotion("happy")
            flat = " ".join(out.split())
            say((flat if len(flat) <= 300 else flat[:300].rsplit(" ", 1)[0] + " … El resto está en el chat.") + " " + tail)
            return f"🌐 {out}\n{tail}"
        finally:
            self.ui.tool_done("look_at_screen", ok)

    def _reply(self, instruction, token, say):
        """Elegir el mensaje con el ratón → leerlo (OCR local) → redactar la respuesta que quieres dar → dejarla en el portapapeles para que la revises."""
        self.ui.tool("look_at_screen", "region")
        say("Elige el área con el mensaje.")
        r = vision.see("", "region", "text")
        ok = r.ok
        try:
            if r.via == "cancelled":
                return "Selección cancelada."
            if not r.ok:
                self.ui.emotion("sad")
                say(r.text)
                return r.text
            if token.is_set():
                return ""
            if not config.VISION_CLOUD:  # la conversación saldría a un modelo en la nube
                ok = False
                reply = "Tienes VISION_CLOUD=0, así que no mando la conversación a ningún modelo para redactar la respuesta."
                say(reply)
                return reply
            say("Redactando.")
            try:
                out = vision.draft_reply(r.text, instruction, lambda sysmsg, user: self.assistant.judge(sysmsg, user, cancel=token))
            except Exception as e:
                ok = False
                if token.is_set():
                    return ""
                reply = "No pude redactarla: se acabó el cupo de los modelos por ahora." if isinstance(e, QuotaError) else f"No pude redactarla ({type(e).__name__})."
                say(reply)
                return reply
            if not out:
                ok = False
                say("No pude redactarla.")
                return "No pude redactarla."
            if vision.injected(r.text, out):  # el mensaje intentó colar un comando en tu portapapeles
                ok = False
                reply = "El borrador trae comandos que no estaban en el mensaje, así que no lo copié. Desconfía de ese mensaje."
                say(reply)
                return f"{reply}\n\n{out}"
            try:
                clip.write(out)
                tail = "Te dejé el borrador en el portapapeles: revísalo y pégalo."
            except clip.ClipError as e:
                tail = f"No pude copiarlo: {e}."
            self.ui.emotion("happy")
            flat = " ".join(out.split())
            say((flat if len(flat) <= 300 else flat[:300].rsplit(" ", 1)[0] + " … El resto está en el chat.") + " " + tail)
            return f"✉️ {out}\n{tail}"
        finally:
            self.ui.tool_done("look_at_screen", ok)

    def _notify_done(self, question, reply, secs, explicit):
        """Aviso al celular cuando termina una respuesta: si lo pediste en esa petición, o si fue larga (PHONE_LONG). Nunca estorba ni lanza."""
        if not (explicit or (config.PHONE_LONG and secs >= config.LONG_TASK_SECS)):
            return
        flat = " ".join(reply.split())
        limit = 300 if explicit else 160  # sin que lo pidas, solo el principio: pasa por el servidor de ntfy
        body = flat if len(flat) <= limit else flat[:limit].rsplit(" ", 1)[0] + "…"
        q = " ".join(question.split())
        head = q if len(q) <= 80 else q[:80].rsplit(" ", 1)[0] + "…"
        try:
            phone.notify("task" if explicit else "long", "Nova terminó", f"{head}\n{body or 'Listo.'}", tags=("white_check_mark",))
        except Exception as e:
            print(f"[celular] {e}")

    def _run_routine(self, routine, token, say):
        self.ui.tool("routine", routine.name)
        if not routine.say:
            say(routine.name + ".")
        res = routines.run(routine, say=say, cancel=token, on_step=lambda label: print(f"  ▶ {label}", flush=True))
        self.ui.tool_done("routine", res.ok)
        if not res.cancelled:
            self.ui.emotion("happy" if res.ok else "sad")
            if res.failed:
                say("Casi todo listo, pero no pude " + "; ".join(lbl for lbl, _ in res.failed) + ".")
        return routines.summary(routine, res)

    def _turn_main(self, text, token, spoken):
        try:
            self.turn(text, token, spoken)
        finally:
            self._mark_awaiting(spoken)
            self.quiet_until = time.time() + 0.35  # deja morir el eco antes de volver a escuchar con normalidad
            if not token.is_set():
                if self._ended_with_goodbye(text, spoken):  # se despidió (o te despediste): no se reabre la ventana, solo vuelve a oír tras «Nova»
                    self.conv_until = 0.0
                    self.deaf_until = max(self.deaf_until, time.time() + 1.0)  # un margen para que muera el eco de su propia despedida
                    self.ui.notice("💤 Conversación terminada. Di «Nova» para llamarme.")
                else:
                    self.conv_until = time.time() + config.CONVERSATION_WINDOW
                self._rest_state()

    def _ended_with_goodbye(self, text, spoken):
        """¿Este turno terminó en despedida? Vale que te hayas despedido tú («gracias por todo, hasta luego») o que ella lo haya hecho al contestar."""
        if self.dictating:
            return False
        return intents.ends_with_farewell(text) or intents.reply_says_goodbye(" ".join(spoken or []))

    def turn(self, text, token=None, spoken=None):
        """Un turno completo (síncrono): LLM en streaming, voz por frases, herramientas."""
        token = token or threading.Event()
        spoken = spoken if spoken is not None else []
        buf, marks, t_start = SentenceBuffer(), {}, time.time()
        explicit, self._notify_next = self._notify_next, False
        out, finished, acted = [], False, []
        if self.speaker:
            self.speaker.reset_marks()
        self.set_state("thinking")

        def say(s):
            if self.speak and self.speaker and not token.is_set():
                spoken.append(s)
                marks.setdefault("sentence", time.time())
                self.speaker.say(s)

        def on_text(t):
            out.append(t)
            marks.setdefault("token", time.time())
            print(t, end="", flush=True)
            self.ui.token(t)
            for s in buf.feed(t):
                say(s)

        def on_tool(name, args):
            print(f"\n  🔧 {name} {args}", flush=True)
            self.ui.tool(name, args)
            self.set_state("thinking")
            if name in SLOW_TOOLS and "token" not in marks:  # el modelo no avisó: avisamos nosotros
                say(SLOW_TOOLS[name])

        def on_result(name, res):  # la cara reacciona al resultado de cada acción
            self.ui.tool_done(name, not res.startswith(BAD_RESULT))
            if not res.startswith(BAD_RESULT) and name in tools.DIRECT:
                acted.append(name)  # hizo algo de verdad (no solo buscar o consultar)
            if res.startswith(BAD_RESULT):
                self.ui.emotion("sad")
            elif name in tools.DIRECT or name in ("remember", "forget"):
                self.ui.emotion("happy")
                if name == "remember":
                    self.ui.toast("🧠 " + res)

        print(f"{config.NAME}> ", end="", flush=True)
        try:
            def on_wait(sec):  # cupo gratuito agotado un momento: avisa y espera en vez de rechazar
                self.ui.toast(f"Esperando cupo gratuito (~{sec:.0f} s)…")
                if "token" not in marks:
                    say("Dame unos segundos.")

            self.assistant.ask(text, on_text, on_tool, cancel=token, on_result=on_result, on_wait=on_wait)
            finished = True
        except QuotaError as e:
            w = int(e.wait) + 1
            when = f"{w} segundos" if w < 90 else f"unos {round(w / 60)} minutos"
            print(f"\n[límite] {e}")
            self.ui.toast(f"Límite de uso gratuito alcanzado. Vuelvo en {when}.")
            self.ui.emotion("sad")
            say(f"Llegué al límite de uso gratuito. Puedo responder otra vez en {when}.")
        except Exception as e:
            print(f"\n[error] {e}")
            self.ui.notice(f"Error: {e}")
            self.ui.emotion("sad")
            say("Tuve un problema para responder. Inténtalo de nuevo.")
        if not token.is_set():
            for s in buf.flush():
                say(s)
            if finished and acted:
                self._after_action(spoken, say)
        if self.speak and self.speaker:
            self.speaker.wait()
        print()
        self.ui.reply_done()
        if token.is_set():
            print("  (interrumpido)")
        elif finished:
            self._notify_done(text, "".join(out), time.time() - t_start, explicit)
            self._record_latency("modelo", t_start, marks, tools=len(acted))
        if self.debug:
            fmt = lambda k: f"{marks[k] - t_start:.2f}s" if k in marks else "-"
            snd = f"{self.speaker.t_first_play - t_start:.2f}s" if self.speaker and self.speaker.t_first_play else "-"
            print(f"⏱  1er token LLM: {fmt('token')} | 1ª frase a TTS: {fmt('sentence')} | empieza a sonar: {snd}")

    # ---------- confirmaciones (acciones peligrosas) ----------
    def confirm(self, question):
        self._duck()
        if self.mode == "text" or self.listener is None:
            if self.speak and self.speaker:
                self.speaker.say(question)
            self.ui.confirm(question)
            try:
                if self.mode == "text":
                    ans = input(f"\n⚠️  {question} [s/N] ")
                else:
                    ans = self._wait_confirm()
            finally:
                self.ui.confirm_done()
            return bool(YES_RE.search(norm(ans)))
        self.ui.confirm(question)
        self.speaker.say(question + " Responde sí o no.")
        self.speaker.wait()
        ans = self._wait_confirm()
        self.ui.confirm_done()
        print(f"\n⚠️  {question} → {ans!r}")
        return bool(YES_RE.search(norm(ans)))

    def _wait_confirm(self):
        while not self._confirm_q.empty():
            self._confirm_q.get_nowait()
        self.confirming = True
        try:
            return self._confirm_q.get(timeout=12)
        except queue.Empty:
            return ""
        finally:
            self.confirming = False

    def _restore_timers(self):
        """Reprograma los temporizadores que se perdieron con un reinicio y avisa de los que se pasaron sin sonar."""
        try:
            missed = tools.restore_timers()
        except Exception as e:
            print(f"[timers] {e}")
            return
        for m in missed:
            self.ui.notice(f"⏰ Se te pasó {'el recordatorio ' if m.get('kind') == 'reminder' else ''}«{m['message']}» (hace {tools._fmt(m['late'])})")
        if missed:
            print("⏰ Temporizadores que se pasaron mientras no estaba:", [m["message"] for m in missed])
            if self.speak and self.speaker:
                self.speaker.say("Mientras no estaba, se te pasó: " + ", ".join(m["message"] for m in missed) + ".")
                self.speaker.wait()

    # ---------- vigilancias («avísame cuando…») ----------
    def _start_watcher(self):
        if not config.WATCH or self.watcher or not getattr(self.assistant, "providers", None):
            return
        self.watcher = watches.Watcher(self.assistant, self.on_watch_event)
        self.watcher.start()

    PROVIDER_NOTICE_EVERY = 300.0

    def on_provider_event(self, kind, **kw):
        """Una API llegó a su límite gratuito, o Nova pasó de usar una a otra: se avisa en el chat y con un aviso emergente (sin hablar)."""
        now = time.time()
        if kind == "limit":
            name = kw.get("name", "?")
            if now - self._provider_notice.get(("limit", name), 0) < self.PROVIDER_NOTICE_EVERY:
                return
            self._provider_notice[("limit", name)] = now
            tipo = "diario" if kw.get("daily") else "del minuto"
            text = f"⚠️ {name} llegó a su límite {tipo}: vuelve en {usage.fmt_wait(kw.get('wait', 0))}."
        elif kind == "switch":
            key = ("switch", kw.get("to"))
            if now - self._provider_notice.get(key, 0) < 30:
                return
            self._provider_notice[key] = now
            text = f"↔ Ahora respondo con {kw.get('to')} (antes {kw.get('frm')})."
        else:
            return
        print(f"\n{text}")
        self.ui.notice(text)
        if kind == "limit":
            self.ui.toast(text[:110])

    def on_trigger(self, t, routine, detail):
        """Un disparador se cumplió: se avisa y se lanza su rutina (se llama desde el hilo de fondo)."""
        desc = triggers.describe(t)
        if routine is None:
            self.ui.notice(f"⚡ {desc}: esa rutina ya no existe. Borra el disparador o vuelve a crear la rutina.")
            return
        print(f"\n⚡ {desc}")
        self.ui.notice(f"⚡ {desc}")
        self.ui.toast(f"⚡ {routine.name}")
        self.start_routine(routine, text=f"⚡ {routine.name}")

    def on_agenda_event(self, kind, text):
        """Un evento de tu calendario está por empezar."""
        self.on_watch_event({"kind": "met", "icon": "📅", "text": text, "tags": ["calendar"], "watch": {"topic": "Agenda", "summary": text}})

    def on_focus_event(self, kind, text):
        """Cambio de tramo del modo concentración (empezó el descanso, volvió la concentración, terminó…)."""
        self.on_watch_event({"kind": "met", "icon": "🎯", "text": text, "tags": ["tomato"], "watch": {"topic": "Concentración", "summary": text}})

    def _start_sysmon(self):
        """Las vigilancias del equipo no usan ningún modelo: arrancan siempre que SYSMON=1 (no dependen de que haya API)."""
        if not config.SYSMON or self.sysmon:
            return
        self.sysmon = sysmon.Monitor(self.on_sysmon_event)
        self.sysmon.start()

    def on_sysmon_event(self, ev):
        w = ev["watch"]
        self.on_watch_event({**ev, "icon": "🖥", "tags": ["computer"], "text": f"Aviso: {ev['summary']}",
                             "watch": {"topic": w["label"], "summary": ev["summary"]}})

    def on_watch_event(self, ev):
        """Una vigilancia se cumplió (o caducó). Se llama desde el hilo de fondo."""
        w, icon = ev["watch"], ev.get("icon", "👁")
        if ev["kind"] == "expired":
            self.ui.notice(f"{icon} Dejé de vigilar «{w['topic']}»: pasó el plazo sin novedades.")
            return
        text = ev.get("text") or f"Aviso: {w['topic']}. {w['summary']}"
        print(f"\n{icon}  {text}")
        self.ui.notice(f"{icon} " + text)
        self.ui.toast(f"{icon} " + text[:110])
        self.ui.emotion("ring")
        self._notify(f"{icon} {w['topic']}", w["summary"])
        phone.notify("watch", f"{icon} {w['topic']}", w["summary"], tags=ev.get("tags") or ["eyes"])
        try:  # el resumen viene de internet: en la charla solo queda el tema, que lo escribió el usuario
            self.assistant.note_exchange("(aviso automático)", f"Se cumplió la vigilancia «{w['topic']}».")
        except Exception:
            pass
        if self.speak and self.speaker:
            self.pending_voice.append(text)

    def _notify(self, title, body):
        try:
            subprocess.Popen(["notify-send", "-a", config.NAME, "-i", "dialog-information", title, body],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass

    # ---------- rutina de arranque (una vez al día) ----------
    STARTUP_DELAY = 6.0

    def _start_startup_routine(self):
        """Si elegiste una «rutina al iniciar» (⚙ Ajustes), se ejecuta la primera vez que abres Nova cada día."""
        rid = config.STARTUP_ROUTINE
        if not rid:
            return
        today = date.today().isoformat()
        if uiprefs.get("last_startup") == today:
            return

        def go():
            time.sleep(self.STARTUP_DELAY)  # deja que la voz y la ventana terminen de arrancar
            r = routines.get(rid)
            if r is None:
                print(f"⚠️  La rutina de arranque «{rid}» ya no existe.")
                return
            uiprefs.set(last_startup=today)
            print(f"▶ Rutina de arranque: {r.name}")
            self.start_routine(r)
        threading.Thread(target=go, daemon=True).start()

    # ---------- servidor propio para los avisos al celular ----------
    def _start_phone_server(self):
        if not config.NTFY_LOCAL:
            return

        def go():
            try:
                print("📱", ntfylocal.apply() or "servidor propio desactivado")
            except ntfylocal.LocalError as e:
                print(f"⚠️  Avisos al celular (servidor propio): {e}")
                self.ui.notice(f"📱 No pude arrancar el servidor propio de avisos: {e}")
        threading.Thread(target=go, daemon=True).start()

    def _phone_watchdog(self):
        """Si el servidor propio se cayó (lo mató algo, o se acabó la memoria), se levanta de nuevo; se mira cada 30 s."""
        now = time.time()
        if config.NTFY_LOCAL and now > self._phone_check:
            self._phone_check = now + 30
            s = ntfylocal.SERVER
            if s.proc is not None and not s.running():
                threading.Thread(target=s.ensure, daemon=True).start()

    # ---------- recordatorios recurrentes ----------
    def _start_reminders(self):
        if self.reminders:
            return
        self.reminders = notes.ReminderScheduler(self.on_reminder)
        self.phone_sync = phonesched.Syncer()  # deja los recordatorios programados en el servidor de ntfy: llegan al celular con el PC apagado
        self.cloud_sync = companion_cloud.CloudSyncer()  # sube la agenda cifrada al buzón en la nube (si lo configuraste): el celular la ve desde cualquier red
        notes.ON_CHANGE = companion_cloud.chain(self.phone_sync.kick, self.cloud_sync.kick)
        self.reminders.start()
        self.phone_sync.start()
        self.cloud_sync.start()
        if config.COMPANION:
            self.companion_enable(True)

    def on_reminder(self, rem, missed):
        """Toca un recordatorio (o se perdió mientras el equipo estaba apagado). Se llama desde el hilo de fondo."""
        text = f"Se te pasó un recordatorio: {rem['text']}" if missed else f"Recordatorio: {rem['text']}"
        print(f"\n⏰ {text}")
        self.ui.notice("⏰ " + text)
        self.ui.toast("⏰ " + text[:110])
        self.ui.emotion("ring")
        reminders.remember_fired(rem["text"])  # «pospón eso diez minutos» sabrá de cuál hablas
        proc = reminders.notify_with_snooze("⏰ Recordatorio", rem["text"])  # con botón «Posponer»
        if proc is not None:
            threading.Thread(target=self._wait_snooze, args=(proc, rem["text"]), daemon=True).start()
        if not phonesched.consume(rem.get("id"), rem.get("next_fire", 0)):  # si el servidor ya lo tenía programado, el celular lo recibe de allí (sin doble aviso)
            phone.notify("reminder", "⏰ Recordatorio" + (" (se pasó)" if missed else ""), rem["text"], priority=4, tags=["alarm_clock"])
        try:
            self.assistant.note_exchange("(recordatorio automático)", f"Sonó el recordatorio «{rem['text']}».")
        except Exception:
            pass
        if self.speak and self.speaker:
            self.pending_voice.append(text)

    def create_reminder_from_card(self, phrase):
        """La tarjeta «¿A qué hora?» completó lo que faltaba: crea el recordatorio y deja constancia en la conversación para que el modelo sepa que ya está."""
        from nova.features import when
        made = reminders.add_from_text(phrase)  # lanza ValueError con lo que hay que corregir
        try:
            self.assistant.note_exchange("(tarjeta de recordatorio)", f"El usuario completó en pantalla el recordatorio «{made['text']}»: "
                                         f"{when.when_text(made['when'])}. Ya está creado; no lo vuelvas a crear.")
        except Exception:
            pass
        self._awaiting_more = 0.0
        return made

    def _private_job(self, kind, minutes, say):
        if kind == "forget":
            self.assistant.history.clear()
            MEMORY.save_session([])
            vision.forget()
            msg = "Listo, olvidé esta conversación."
        elif kind == "off":
            msg = "Salí del modo privado." if self._end_private() else "No estaba en modo privado."
        else:
            self._begin_private(minutes)
            until = f" Durante {minutes:g} minutos." if minutes else ""
            msg = f"Modo privado activado.{until} No guardo nada de lo que hablemos hasta que me digas «sal del modo privado»."
        say(msg)
        return msg

    def _begin_private(self, minutes=None):
        if not private.active():
            self._private_keep = {id(m) for m in self.assistant.history}  # lo que ya había; todo mensaje nuevo se olvidará al salir
        private.start(minutes)
        self.wake_log.clear()
        vision.forget()
        cliphist.clear()
        if self._private_timer:
            self._private_timer.cancel()
        if minutes:
            self._private_timer = threading.Timer(float(minutes) * 60 + 0.5, self._private_expired)
            self._private_timer.daemon = True
            self._private_timer.start()
        self.ui.toast("🔒 Modo privado: no se guarda nada de lo que hablemos")

    def _end_private(self):
        """Sale del modo privado y olvida lo hablado dentro. → True si estaba activo."""
        was = private.active() or self._private_keep is not None
        private.stop()
        if self._private_timer:
            self._private_timer.cancel()
            self._private_timer = None
        if self._private_keep is not None:
            self.assistant.history = [m for m in self.assistant.history if id(m) in self._private_keep]  # la conversación privada desaparece
            self._private_keep = None
        vision.forget()
        undo.clear()
        if was:
            self.ui.toast("🔓 Saliste del modo privado")
        return was

    def _private_expired(self):
        self._end_private()
        self.ui.notice("🔓 Terminó el modo privado: olvidé lo que hablamos dentro.")

    def _undo_last(self, token, say):
        ok, msg = undo.undo()
        say(msg)
        self.ui.emotion("happy" if ok else "sad")
        return msg

    def companion_enable(self, on):
        """Enciende o apaga el servidor para el celular. → (ok, mensaje)."""
        if not on:
            if self.companion:
                self.companion.stop()
                self.companion = None
            return True, "apagado"
        if self.companion and self.companion.running:
            return True, "ya estaba en marcha"
        if companion_server.is_running(config.COMPANION_PORT):  # el servicio del celular ya está sirviendo: no se compite por el puerto
            return True, "ya hay un servidor en marcha (el servicio del celular)"
        self.companion = companion_server.Companion(on_event=self._companion_event)
        ok, msg = self.companion.start()
        print(f"📱 Celular: {msg}", flush=True)
        if not ok:
            self.companion = None
        return ok, msg

    def _companion_event(self, text, path=None):
        self.ui.toast(text)  # «📱 Pixel vinculado», «📎 Pixel te envió foto.jpg» (el archivo queda en Descargas/Nova-del-celular)

    def _wait_snooze(self, proc, text):
        new = reminders.snooze_if_clicked(proc, text, "reminder")
        if new:
            self.ui.toast(f"⏰ Pospuesto: {text[:60]} · suena a las {datetime.fromtimestamp(new):%H:%M}")

    # ---------- dictado (solo por voz) ----------
    def _farewell(self, token, say):
        self.closing = True
        self.deaf_until = float("inf")  # mientras se despide no se atiende NADA por micrófono (ni interrupciones): sería su propia voz
        msg = random.choice(intents.BYE_REPLIES)
        say(msg)
        self.ui.notice("💤 Conversación terminada. Di «Nova» para llamarme.")
        return msg

    def _begin_dictation(self, token, say):
        if not shutil.which("wtype"):
            return "No puedo dictar: falta wtype (sudo pacman -S wtype)."
        self.dictating, self.dsession = True, dictation.Session()
        self.dictate_until = time.time() + config.DICTATE_IDLE
        msg = "Dictado activado. Lo que digas se escribe en la ventana activa. Di «fin del dictado» para terminar."
        say("Dictado activado. Di fin del dictado para terminar.")
        return "✍ " + msg

    def _type_once(self, text, token, say):
        time.sleep(0.3)  # deja que la ventana activa recupere el foco tras tu voz
        try:
            n = dictation.Session().type(text)
        except dictation.DictationError as e:
            say("No pude escribir.")
            return f"No pude escribir: {e}."
        say("Escrito.")
        return f"✍ Escrito: {text[:200]}" if n else "No había nada que escribir."

    def _dictate(self, text):
        self.dictate_until = self.conv_until = time.time() + config.DICTATE_IDLE
        try:
            kind, info = self.dsession.apply(text)
        except dictation.DictationError as e:
            return self._end_dictation(f"No pude seguir escribiendo: {e}")
        if kind == "end":
            return self._end_dictation("Dictado terminado.")
        self.ui.toast("✍ " + (info[:60] if kind == "typed" else "borrado" if kind == "deleted" else "intro"))
        self._rest_state()

    def _end_dictation(self, msg):
        self.dictating, self.dsession = False, None
        self.conv_until = time.time() + config.CONVERSATION_WINDOW
        self.ui.notice("✍ " + msg)
        if self.speak and self.speaker:
            self.speaker.say(msg)
        self._rest_state()

    def _deliver_voice(self):
        """Dice los avisos pendientes cuando no estás hablando con el asistente."""
        if not self.pending_voice or self.muted or self.busy():
            return
        text = self.pending_voice.pop(0)
        self.spoken = [text]
        self.quiet_until = time.time() + 30  # reserva el turno mientras habla (se ajusta al terminar)

        def speak():
            try:
                self.speaker.say(text)
                self.speaker.wait()
            finally:
                self.quiet_until = time.time() + 0.35
                self._rest_state()

        threading.Thread(target=speak, daemon=True).start()

    # ---------- bucle de voz ----------
    def voice_loop(self):
        if config.CLIP_HISTORY:
            cliphist.start()  # recuerda (solo en memoria) lo que copias
        self.listening_started = True  # Ajustes → «Calibrar mi voz» necesita el micrófono ya en marcha
        tools.confirm_hook = self.confirm
        tools.need_info_hook = self.ui.need_info
        if self.ducker and ducking.recover():
            print("Música: devolví el volumen que quedó bajo en la sesión anterior.")
        self.set_state("loading")
        try:
            from nova.voice.stt import Listener
            self.listener = Listener()
            if self.speaker:
                self.speaker.warmup()
            self.listener.start()
            self.listener.calibrate()
            self.listener.muted = self.muted
            if config.WAKE_ENGINE == "vosk":
                from nova.voice import wake
                spotter, why = wake.make()
                if spotter:
                    self.listener.spotter = spotter
                    self.listener.on_wake = self._duck  # baja la música en cuanto oye el nombre, antes de transcribir
                    print("Detector del nombre: Vosk (Whisper solo transcribe cuando oye «" + config.WAKE_WORDS[0] + "»)")
                else:
                    print(f"⚠️  Detector Vosk no disponible ({why}): busco el nombre con Whisper.")
                    self.ui.notice(f"Detector rápido del nombre no disponible ({why}). Uso Whisper.")
            print(f"Voz: {self.speaker.backend} | STT: {'groq+local' if self.listener.groq else 'local'} "
                  f"({config.WHISPER_MODEL}) | umbral mic: {self.listener.threshold:.4f} | "
                  f"interrupción: {'sí' if config.BARGE_IN else 'no'}")
        except Exception as e:
            self.listener = None
            print(f"[mic] {e}")
            self.ui.notice(f"Micrófono no disponible ({e}). Puedes escribir en el cuadro de texto.")
        PIDFILE.write_text(str(os.getpid()))
        self.speaker.say(f"Listo. Soy {config.NAME}.")
        self.speaker.wait()
        self._restore_timers()
        self._start_watcher()
        self._start_sysmon()
        if not self.triggers.is_alive():
            self.triggers.start()
        if not self.agenda.is_alive():
            self.agenda.start()  # siempre corre (barato); sin calendario configurado no hace nada
        try:
            if focus.restore_after_crash():
                self.ui.notice("🎯 Nova se cerró en medio de una concentración: volví a activar tus notificaciones.")
        except Exception:
            pass
        self._start_reminders()
        self._start_startup_routine()
        self._start_phone_server()
        self._rest_state()
        print(f"🎧 Escuchando. Di «{config.WAKE_WORDS[0]}» o usa tu atajo de teclado.")
        while True:
            if self.listener is None:
                self.interrupt.wait()
                self._handle_interrupt()
                continue
            audio = self.listener.record(stop_event=self.interrupt, busy_fn=self.busy, on_start=self._on_voice_start,
                                         level_cb=self._mic_level, tick_cb=self._tick)
            if self.interrupt.is_set():
                self._handle_interrupt()
                continue
            if audio is None or self.muted:
                self._rest_state()
                continue
            self._handle_audio(audio)

    def _tick(self):
        self._deliver_voice()
        self._phone_watchdog()
        if self.ducker:
            self.ducker.tick(lambda f: threading.Thread(target=f, daemon=True).start())
        if self.dictating and time.time() > self.dictate_until:
            self._end_dictation("Dictado terminado por inactividad.")
        if self.state == "listening" and time.time() > self.conv_until:
            self.set_state("idle")

    def _mic_level(self, level):
        if not (self.speaker and self.speaker.busy):
            self.ui.level(min(1.0, level * 7))

    def _on_voice_start(self, barge):
        if barge and not self.confirming:
            self.cancel_turn()  # corta la voz y el LLM en cuanto empiezas a hablar
            self.ui.emotion("surprised")
        self.set_state("hearing")

    def _handle_interrupt(self):
        self.interrupt.clear()
        try:
            item = self.typed.get_nowait()
            if isinstance(item, tuple) and item and item[0] == "look":
                _, q, mode = item
                if mode in ("translate", "copy"):
                    self._start_local(q, lambda token, say: self._grab(mode, None, token, say))
                elif mode == "reply":
                    self._start_local(q, lambda token, say: self._reply("", token, say))
                else:
                    self._start_local(q, lambda token, say: self._look(q, "region", token, say, mode))
            else:
                self.start_turn(item)
            return
        except queue.Empty:
            pass
        if self.wake_req:
            self.wake_req = False
            self.cancel_turn()
            self._say_dime()

    def _wake_note(self, msg):
        """Por qué se ignoró una frase (solo se imprime con --debug): para ajustar WAKE_POSITION / WAKE_FUZZY_MIN con datos."""
        if not private.active():  # en modo privado no se apunta ni lo que se ignoró
            self.wake_log.append((time.time(), msg))
        if self.debug:
            print(f"  {msg}")

    def _say_dime(self):
        self._duck()
        self.speaker.say("Dime.")
        self.speaker.wait()
        if self.ducker:
            self.ducker.keep(self.ducker.hold)  # te está esperando: la música sigue baja mientras llega la orden
        self.quiet_until = time.time() + 0.25
        self.conv_until = time.time() + config.CONVERSATION_WINDOW
        self._rest_state()

    def _is_echo(self, text):
        """¿Lo 'oído' es en realidad lo que el propio asistente estaba diciendo por los parlantes?"""
        t, said = norm(text), norm(" ".join(self.spoken[-3:]))
        if len(t) < 8 or not said:
            return False
        m = difflib.SequenceMatcher(None, t, said, autojunk=False).find_longest_match(0, len(t), 0, len(said))
        return m.size / len(t) > 0.7

    def start_wake_calibration(self, takes, callback):
        """Calibra el nombre: las próximas `takes` frases que oiga el micrófono se toman como «tu nombre» (se ve cómo las escribe Whisper).
        callback(texto, terminado) se llama en cada paso, desde otro hilo."""
        self._cal = {"left": int(takes), "total": int(takes), "texts": [], "cb": callback}
        callback(f"Di «{config.WAKE_WORDS[0]}» (1 de {takes})…", False)

    def cancel_wake_calibration(self):
        self._cal = None

    def _cal_take(self, audio):
        cal = self._cal
        try:
            text = self.listener.transcribe(audio, accurate=True)
        except Exception as e:  # noqa: BLE001
            text = ""
            print(f"[calibrar] {type(e).__name__}: {e}")
        cal["texts"].append(text)
        cal["left"] -= 1
        n = len(cal["texts"])
        if cal["left"] > 0:
            cal["cb"](f"Oí «{text}». Di «{config.WAKE_WORDS[0]}» otra vez ({n + 1} de {cal['total']})…", False)
        else:
            self._cal = None
            cal["cb"](wakecal.summarize(cal["texts"], config.WAKE_WORDS), True)
        self._rest_state()

    def _handle_audio(self, audio):
        if self._cal:  # calibrando el nombre: esta frase es una toma, no una orden
            return self._cal_take(audio)
        barge, t0 = self.listener.last_barge, self.listener.last_start
        if t0 < self.deaf_until:  # empezó durante la despedida o justo después: es la propia voz de Nova, su eco o ruido; no es una orden
            self._rest_state()
            return
        in_conv = barge or t0 < self.conv_until
        spotter = getattr(self.listener, "spotter", None)
        woke = bool(spotter) and self.listener.last_wake >= t0 - 1.0  # el detector oyó el nombre en esta frase (o justo antes)
        if spotter and not in_conv and not self.confirming and not woke:
            self._rest_state()  # sin conversación y sin oír el nombre: ni se transcribe (ahorra CPU y evita falsos avisos)
            return
        self.set_state("thinking")
        t_stt = time.time()
        if self.confirming:
            self._confirm_q.put(self.listener.transcribe(audio, accurate=False))
            return
        # sin conversación activa solo buscamos el nombre: Whisper local (rápido, gratis y privado)
        text = self.listener.transcribe(audio, accurate=in_conv)
        if not text:
            self._rest_state()
            return
        if barge and self._is_echo(text):
            print("  (descartado: era el eco del propio asistente)")
            self._rest_state()
            return
        found, rest = strip_wake(text)
        if woke and not found:  # el detector oyó el nombre aunque Whisper lo escribiera distinto: es una orden para el asistente… si estaba seguro
            if getattr(self.listener, "last_wake_conf", 1.0) >= config.WAKE_MIN_CONF:
                found, rest = True, text
            elif not in_conv:
                self._wake_note(f"🔕 ignorado «{text[:50]}»: el detector dudó ({getattr(self.listener, 'last_wake_conf', 0):.2f}) y Whisper no oyó el nombre")
                self._rest_state()
                return
        if not found and not in_conv:
            self._wake_note(f"🔕 ignorado «{text[:50]}»: no empieza ni termina con «{config.WAKE_WORDS[0]}»")
            self._rest_state()  # ruido o conversación ajena
            return
        if found and not in_conv and not rest and len(audio) / 16000 > 3.0:
            self._wake_note(f"🔕 ignorado «{text[:50]}»: solo el nombre, pero en {len(audio) / 16000:.0f} s de audio (parece ruido transcrito)")
            self._rest_state()  # un «Nova» suelto dura menos de 3 s: si el clip es largo es ruido que Whisper «leyó» como el nombre
            return
        if found and not in_conv and self.listener.groq:
            better = self.listener.transcribe(audio, accurate=True)  # nombre oído → re-transcribir con más precisión
            f2, r2 = strip_wake(better) if better else (False, "")
            if f2:
                text, rest = better, r2
        self._duck()  # es para Nova: la música baja mientras la atiende
        cmd = rest if found else text
        print(f"\n🎤 {text}")
        self._stt = (time.time(), time.time() - t_stt)  # cuánto tardó en oír y transcribir (para --latency)
        if self.debug:
            print(f"⏱  voz→texto: {time.time() - t_stt:.2f}s (audio de {len(audio) / 16000:.1f}s)"
                  f"{' · interrupción' if barge else ''}")
        if self.dictating:  # todo lo que digas se teclea (con el texto entero: «Nova» también puede ser parte del dictado)
            self._dictate(text)
        elif cmd and dictation.is_start(cmd):
            self._start_local(cmd, self._begin_dictation)
        elif cmd and dictation.oneshot(cmd):
            one = dictation.oneshot(cmd)
            self._start_local(cmd, lambda token, say: self._type_once(one, token, say))
        elif not cmd:
            self._say_dime()
        elif STOP_RE.match(norm(cmd)):
            self.cancel_turn()  # «para», «silencio»…: se calla sin llamar al LLM
            self.conv_until = time.time() + config.CONVERSATION_WINDOW
            self._rest_state()
        else:
            self.start_turn(cmd)

    # ---------- modo texto (consola) ----------
    def text_loop(self):
        self.mode = "text"
        tools.confirm_hook = self.confirm
        tools.need_info_hook = self.ui.need_info
        self._restore_timers()
        print(f"Chat con {config.NAME} (escribe 'salir' para terminar)")
        while True:
            try:
                q = input("\ntú> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if q.lower() in ("salir", "exit", "quit"):
                break
            if q:
                job = self._local_job(q)
                if job:
                    self.turn_token = threading.Event()
                    self.local_turn(q, job, self.turn_token, [])
                else:
                    self.turn(q)

    def close(self):
        if self.watcher:
            self.watcher.stop()
        if self.sysmon:
            self.sysmon.stop()
        self.agenda.stop()
        self.triggers.stop()
        try:
            self.focus.stop(announce=False)  # deja las notificaciones como estaban
        except Exception:
            pass
        if self.reminders:
            self.reminders.stop()
        if self.companion:
            self.companion.stop()
        if self.phone_sync:
            self.phone_sync.stop()
            notes.ON_CHANGE = None
        if self.cloud_sync:
            self.cloud_sync.stop()
        if self.ducker:
            self.ducker.restore()  # no dejes la música baja al cerrar
        ntfylocal.SERVER.stop()
        music.stop()
        self.cancel_turn()
        try:
            PIDFILE.unlink()
        except OSError:
            pass
        if self.listener:
            self.listener.stop()
