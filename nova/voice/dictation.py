"""Dictado: lo que dices se teclea en la ventana activa con `wtype` (Wayland). Solo por voz y nunca desde el modelo:
un texto de internet no puede hacer que Nova escriba en tu terminal. «Intro» solo se pulsa si TÚ lo pides."""
import re
import shutil
import subprocess
import unicodedata

MAX_TYPE = 1500
MAX_BACKSPACE = 400


class DictationError(RuntimeError):
    pass


def _run(cmd):
    r = subprocess.run(cmd, capture_output=True, timeout=10)
    if r.returncode != 0:
        raise DictationError((r.stderr or b"").decode(errors="replace").strip()[:120] or f"wtype falló ({r.returncode})")


def norm(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn").strip(" ¿?¡!.,;:")


_START = re.compile(r"\b(modo dictado|(empieza|empezar|inicia|iniciar|comienza|comenzar|activa|activar)\w* (a |el |con el )?(dictar|dictado)|"
                    r"quiero dictar|vamos a dictar)\b")
_END = re.compile(r"\b(fin del dictado|fin de dictado|(termina|terminar|terminemos|detener|deten|detenga|cierra|cerrar|cancela|cancelar|"
                  r"salir|sal) (el |del |de )?(dictado|dictar)|(deja|dejar|para|parar) de dictar)\b")
_ONESHOT = re.compile(r"^(teclea|dicta|escribe (esto|lo siguiente|textualmente|literalmente|aqui))\b[:,]?\s*(.+)$")
_NEWLINE = {"nueva linea", "salto de linea", "siguiente linea", "linea nueva"}
_PARA = {"nuevo parrafo", "parrafo nuevo", "punto y aparte"}
_ENTER = {"intro", "enter", "pulsa intro", "pulsa enter", "dale a intro", "dale a enter"}
_DELETE = {"borra eso", "borra lo ultimo", "borra lo que acabas de escribir", "deshaz eso", "borralo"}


def is_start(text):
    n = norm(text)
    return len(n.split()) <= 7 and bool(_START.search(n))


def is_end(text):
    n = norm(text)
    return len(n.split()) <= 7 and bool(_END.search(n))


def oneshot(text):
    """«teclea hola mundo» → «hola mundo». «escribe un poema…» NO coincide: eso es una petición para el modelo."""
    t = text.strip()
    plain = "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")
    m = _ONESHOT.match(plain) if len(plain) == len(t) else None  # si la longitud cambió no se puede cortar el original con seguridad
    return t[m.start(3):].strip() if m else None


def parse(text):
    """Dentro del dictado: → ('end',) | ('enter', n) | ('delete',) | ('type', texto)."""
    n = norm(text)
    if is_end(text):
        return ("end",)
    if n in _NEWLINE or n in _ENTER:
        return ("enter", 1)
    if n in _PARA:
        return ("enter", 2) if n != "punto y aparte" else ("type_enter", ".", 2)
    if n in _DELETE:
        return ("delete",)
    return ("type", text.strip())


def sanitize(text):
    t = "".join(c if (ord(c) >= 32 and ord(c) != 127) else " " for c in text)  # saltos de línea y control → espacio: nunca llegan a la ventana
    return " ".join(t.split())[:MAX_TYPE]


class Session:
    """Recuerda cuánto se tecleó por última vez para poder borrarlo con «borra eso»."""

    def __init__(self):
        self.last = 0

    def type(self, text):
        s = sanitize(text)
        if not s:
            return 0
        if not shutil.which("wtype"):
            raise DictationError("falta wtype (sudo pacman -S wtype)")
        _run(["wtype", "--", s + " "])
        self.last = len(s) + 1
        return self.last

    def enter(self, n=1):
        if not shutil.which("wtype"):
            raise DictationError("falta wtype (sudo pacman -S wtype)")
        cmd = ["wtype"]
        for _ in range(max(1, min(n, 3))):
            cmd += ["-k", "Return"]
        _run(cmd)
        self.last = 0

    def delete(self):
        n = min(self.last, MAX_BACKSPACE)
        if not n:
            return 0
        _run(["wtype"] + ["-k", "BackSpace"] * n)
        self.last = 0
        return n

    def apply(self, text):
        """Ejecuta una frase dictada. → ('end'|'typed'|'enter'|'deleted'|'empty', detalle)"""
        c = parse(text)
        if c[0] == "end":
            return "end", ""
        if c[0] == "enter":
            self.enter(c[1])
            return "enter", ""
        if c[0] == "type_enter":
            self.type(c[1])
            self.enter(c[2])
            return "enter", ""
        if c[0] == "delete":
            return ("deleted", str(self.delete())) if self.last else ("empty", "")
        n = self.type(c[1])
        return ("typed", sanitize(c[1])) if n else ("empty", "")
