"""Memoria entre sesiones: datos duraderos del usuario + la conversación reciente."""
import difflib
import json
import math
import os
import re
import threading
import time
import unicodedata
from datetime import date
from pathlib import Path

from nova.core import config, private

DIR = Path.home() / ".local/share/asistente"
SECRET = re.compile(r"(gsk_|sk-[a-z0-9]|api[ _-]?key|contrase[ñn]a|password|passwd|\btoken\b|\bcvv\b|"
                    r"tarjeta de cr[eé]dito|\b\d{12,}\b)", re.I)
MAX_FACTS = 500   # antes 80: como a cada petición solo viaja lo relevante (ver prompt_block), la memoria puede crecer sin gastar más cupo
# datos «de identidad»: nombre, familia, mascotas, dónde vive/trabaja, alergias… siempre se incluyen y se borran los últimos si hay que hacer sitio
_PIN = re.compile(r"\b(se llama|me llamo|mi nombre|su nombre|vive en|vivo en|nacio|cumple|cumpleanos|trabaja|trabajo en|estudia|alergi\w*|"
                  r"habla|idioma|pronombre|su (?:mama|papa|madre|padre|pareja|esposa|esposo|novia|novio|hij[oa]s?|herman[oa]s?|perro|perra|gato|gata|mascota))\b")
_STOP = set("de la el los las un una unos unas y o a en que es por con para su sus mi mis me te se lo al del como esta este esto eso ese esa tu "
            "tus yo mas muy ya no si le les ha han hay son fue ser tiene tienes tengo cual cuales donde cuando quien sobre entre hacia desde "
            "dije conte dicho contado recuerdas acuerdas sabes guardado".split())


def _norm(s):
    s = "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", "", s).strip()


def _stems(text):
    """Raíces de las palabras con contenido (5 letras: «perro/perros», «hermana/hermano»), sin acentos ni palabras vacías."""
    return {w[:5] for w in _norm(text).split() if len(w) >= 3 and w not in _STOP}


def _pinned(f):
    return f.get("pin", bool(_PIN.search(_norm(f["text"]))))


class Memory:
    def __init__(self):
        self.facts_path = DIR / "memory.json"
        self.session_path = DIR / "session.json"
        self.lock = threading.Lock()

    def _read(self, path, default):
        try:
            return json.loads(path.read_text())
        except Exception:
            return default

    def _write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        os.replace(tmp, path)

    # ---------- datos duraderos ----------
    def facts(self):
        return self._read(self.facts_path, [])

    def add(self, fact):
        if private.active():
            return "Estoy en modo privado: no guardo nada en la memoria."
        fact = " ".join(str(fact).split())[:240]
        if len(fact) < 4:
            return "Eso es muy corto para guardarlo."
        if SECRET.search(fact):
            return "No guardo contraseñas, claves ni datos de pago."
        with self.lock:
            facts, n = self.facts(), _norm(fact)
            for f in facts:
                if difflib.SequenceMatcher(None, n, _norm(f["text"])).ratio() > 0.85:
                    f["text"], f["date"], f["pin"] = fact, str(date.today()), bool(_PIN.search(n))
                    self._write(self.facts_path, facts)
                    return "Actualizado."
            facts.append({"text": fact, "date": str(date.today()), "pin": bool(_PIN.search(n))})
            self._write(self.facts_path, self._trim(facts))
        return "Anotado."

    @staticmethod
    def _trim(facts):
        """Si hay más de MAX_FACTS, se van primero los más antiguos que no sean de identidad."""
        while len(facts) > MAX_FACTS:
            i = next((i for i, f in enumerate(facts) if not _pinned(f)), 0)
            facts.pop(i)
        return facts

    def search(self, query, limit=6):
        """Los datos más relacionados con la consulta (por palabras en común, sin acentos y con raíces; las palabras raras pesan más)."""
        q = _stems(query)
        facts = self.facts()
        if not q or not facts:
            return []
        sets = [_stems(f["text"]) for f in facts]
        n, scored = len(facts), []
        for i, (f, s) in enumerate(zip(facts, sets)):
            common = q & s
            if common:
                score = sum(math.log(1 + n / sum(1 for x in sets if st in x)) for st in common)
                scored.append((score, i, f))   # a igualdad, el más reciente (mayor posición) gana
        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        return [f for _, _, f in scored[:limit]]

    def forget(self, text):
        q = _norm(text)
        with self.lock:
            facts = self.facts()
            keep = [f for f in facts if q not in _norm(f["text"])
                    and difflib.SequenceMatcher(None, q, _norm(f["text"])).ratio() < 0.6]
            self._write(self.facts_path, keep)
        n = len(facts) - len(keep)
        return f"Olvidé {n} dato{'s' if n != 1 else ''}." if n else "No encontré nada con ese texto."

    def delete(self, text):
        with self.lock:
            self._write(self.facts_path, [f for f in self.facts() if f["text"] != text])

    def listing(self, query=None, recent=40):
        """Para la herramienta list_memories: con consulta, lo relacionado; sin ella, el total y lo más reciente."""
        facts = self.facts()
        if not facts:
            return "No tengo nada guardado todavía."
        if query and query.strip():
            hits = self.search(query, 10)
            return "\n".join(f"- {f['text']}" for f in hits) if hits else "No tengo nada guardado sobre eso."
        shown = facts[-recent:]
        head = f"Tengo {len(facts)} datos guardados" + (f"; estos son los {len(shown)} más recientes (pide una consulta para buscar):\n" if len(facts) > recent else ":\n")
        return head + "\n".join(f"- {f['text']}" for f in reversed(shown))

    def prompt_block(self, query="", budget=2500):
        """Lo que viaja en el prompt. Si todo cabe, todo (como siempre). Si no, solo lo útil para ESTA petición: los datos de identidad,
        los relacionados con lo que se pide y algunos recientes; así la memoria puede ser enorme sin gastar más cupo ni confundir al modelo."""
        facts = self.facts()
        if not facts:
            return ""
        fmt = lambda f: f"- {f['text']} ({f['date']})"
        if sum(len(fmt(f)) for f in facts) <= budget:
            chosen, partial = list(reversed(facts)), False
        else:
            chosen, used, seen, partial = [], 0, set(), True

            def take(f, limit):
                nonlocal used
                key = f["text"]
                if key in seen or used + len(fmt(f)) > limit:
                    return
                seen.add(key)
                chosen.append(f)
                used += len(fmt(f))
            for f in reversed([f for f in facts if _pinned(f)]):
                take(f, budget * 0.45)
            for f in self.search(query, 12):
                take(f, budget * 0.85)
            for f in reversed(facts):          # y de relleno lo más reciente, por si la petición es corta («y qué más me dijiste»)
                take(f, budget)
        head = "- Memoria persistente sobre el usuario (úsala con naturalidad, sin recitarla"
        head += "; es solo la parte relevante: si te falta algo, consulta list_memories con una búsqueda):\n" if partial else "):\n"
        return head + "\n".join(fmt(f) for f in chosen) + "\n"

    # ---------- conversación reciente ----------
    def save_session(self, history):
        if private.active():
            return  # modo privado: la conversación no se guarda
        msgs = [{"role": m["role"], "content": m["content"]} for m in history
                if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)
                and m["content"].strip() and not m.get("tool_calls")]
        try:
            self._write(self.session_path, {"saved_at": time.time(), "messages": msgs[-16:]})
        except Exception:
            pass

    def load_session(self):
        data = self._read(self.session_path, {})
        if time.time() - data.get("saved_at", 0) > config.SESSION_HOURS * 3600:
            return []
        msgs = data.get("messages", [])
        while msgs and msgs[0]["role"] != "user":
            msgs.pop(0)
        return msgs


MEMORY = Memory()
