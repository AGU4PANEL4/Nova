"""Encontrar el nombre de Nova en lo que Whisper escribió, sin activarse por cualquier cosa.

Antes se buscaba «nova» en CUALQUIER parte de la frase y de forma literal. Eso fallaba por los dos lados:
  · no funcionaba cuando Whisper escribía «Noa», «Nueva» o «Nuova» (lo oye bien y lo transcribe distinto);
  · se activaba sola con una conversación ajena o la tele que nombraba «Nova» a mitad de frase.

Ahora (WAKE_POSITION=edges, por defecto) el nombre cuenta si está AL EMPEZAR la frase (con un «oye», «hola»… delante) o AL TERMINARLA
(«enciende la luz, Nova»). Al empezar también vale algo MUY parecido («Noa, qué hora es»), pero nunca solo: tiene que traer una orden detrás.
Al final y en el medio solo vale el nombre exacto. WAKE_POSITION=anywhere devuelve el comportamiento anterior (exacto, en cualquier parte).
"""
import difflib
import re
import unicodedata

FILLERS = {"oye", "oiga", "hey", "ey", "ok", "okay", "hola", "eh", "ah", "buenas", "buenos", "dias", "tardes", "noches", "perdon", "perdona", "disculpa",
           "bueno", "pues", "venga"}
# palabras corrientes que se parecen al nombre pero NO lo son (nunca se aceptan como «casi el nombre»)
NOT_THE_NAME = {"novia", "novio", "novios", "novias", "nuevo", "nuevos", "nuevas", "nube", "nubes", "nada", "nota", "notas", "nave", "nombre", "noche"}
MAX_LEADING_FILLERS = 3
TRAILING_TOKENS = 2
TOKEN = re.compile(r"[\wáéíóúüñÁÉÍÓÚÜÑ]+")


def norm(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def fold(word):
    """Cómo SUENA la palabra en español: v=b, h muda, «ue»≈«o», sin letras dobles. «Nueva», «Noba» y «Nova» quedan casi iguales."""
    w = norm(word)
    w = w.replace("v", "b").replace("w", "b").replace("h", "").replace("ll", "y").replace("ue", "o").replace("ou", "o")
    return re.sub(r"(.)\1+", r"\1", w)


def similar(token, word, minimum=0.8):
    """¿`token` suena casi como `word`?  (ratio de SequenceMatcher sobre la forma sonora; descarta palabras corrientes parecidas)."""
    t, w = norm(token), norm(word)
    if len(t) < 3 or t in NOT_THE_NAME or abs(len(t) - len(w)) > 2:
        return False
    return difflib.SequenceMatcher(None, fold(t), fold(w)).ratio() >= minimum


def _tokens(text):
    return [(m.start(), m.end(), norm(m.group())) for m in TOKEN.finditer(text)]


def _clean(s):
    return s.strip(" ,.:;¡!¿?…-—\"'«»")


def find(text, words, position="edges", fuzzy=True, minimum=0.8):
    """(encontrado, resto, cómo). `resto` es la orden sin el nombre; `cómo`: «inicio», «inicio~» (casi el nombre), «final», «medio» o «».
    La frase solo es del asistente si el nombre está donde `position` lo permite."""
    names = [norm(w) for w in words if norm(w).strip()]
    toks = _tokens(text)
    if not names or not toks:
        return False, text, ""
    # 1) al empezar: [hasta 3 muletillas] + nombre
    for i, (s, e, t) in enumerate(toks[:MAX_LEADING_FILLERS + 1]):
        if i and toks[i - 1][2] not in FILLERS:
            break
        if t in names:
            return True, _clean(text[e:]), "inicio"
        if fuzzy and len(toks) > i + 1 and any(similar(t, n, minimum) for n in names):
            if t == "nueva" and text[e:e + 1] not in ",;:.!?":
                break  # «nueva» es una palabra corriente («Nueva York», «nueva versión»): solo vale si la dices como llamada, con pausa: «Nueva, …»
            return True, _clean(text[e:]), "inicio~"  # «Noa, qué hora es»: casi el nombre, y trae una orden detrás
        if t not in FILLERS:
            break
    # 2) al terminar: «…, Nova»
    for s, e, t in toks[-TRAILING_TOKENS:]:
        if t in names and not _clean(text[e:]):
            return True, _clean(text[:s]), "final"
    # 3) en cualquier parte (solo si lo pides): el comportamiento de antes
    if position == "anywhere":
        for s, e, t in toks:
            if t in names:
                return True, _clean(text[e:]), "medio"
    return False, text, ""


_PROMPT_NORM = ""


def is_prompt_echo(text, prompt):
    """Whisper a veces «transcribe» las instrucciones que le damos (la frase con el nombre) cuando solo oye ruido o silencio.
    Esa frase NO la dijiste tú: si el texto es un trozo de la instrucción, se descarta. Una sola palabra (el nombre solo) no cuenta."""
    n = _clean(norm(text))
    n = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", n)).strip()
    if len(n.split()) < 3 or len(n) < 12:
        return False
    p = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", norm(prompt))).strip()
    return n in p or difflib.SequenceMatcher(None, n, p[:len(n) + 8], autojunk=False).ratio() > 0.85
