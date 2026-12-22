"""Órdenes cotidianas que se resuelven sin pasar por el modelo principal (0 tokens y respuesta inmediata):
resumen «buenos días», clima, música y notas rápidas. Todo lo demás lo decide el modelo con sus herramientas."""
import re
import unicodedata

from nova.features import briefing
from nova.core import config
from nova.features import agenda
from nova.system import clip
from nova.system import files
from nova.features import focus
from nova.system import music
from nova.system import playback
from nova.features import notes
from nova.system import hyprwin
from nova.notify import phone
from nova.system import sysmon
from nova.features import triggers
from nova.system import vision
from nova.system import winctl
from nova.ai.memory import MEMORY


def norm(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn").strip(" ¿?¡!.,;:")


_BRIEF = re.compile(r"^(buenos dias|buen dia|buenos dias nova|dame el resumen( del dia)?|resumen del dia|mi resumen|que tengo hoy|que hay para hoy|"
                    r"como (va|esta) (mi|el) dia|empieza el dia|resumen de hoy)$")
_WEATHER = re.compile(r"\b(que tiempo hace|que tiempo va a hacer|va a llover|llovera|como esta el clima|el clima|el tiempo|"
                      r"la temperatura(?!\s+(?:de|del)\s+(?!hoy\b|manana\b|ahora\b))|"
                      r"cuantos grados(?!\s+(?:tiene|tienen|mide|miden|equivale|equivalen|hay en|son en))|hace (frio|calor)|pronostico)\b")
# «el tiempo» / «la temperatura» no siempre es el clima: «¿cuál es la temperatura de la CPU?», «dime el tiempo que queda», «hace calor, enciende el ventilador»
_WEATHER_NOT = re.compile(r"\b(cpu|gpu|procesador|disco|ssd|nvme|bateria|ram|memoria|equipo|computadora|compu|pc|portatil|laptop|sistema|ventilador|"
                          r"temporizador|timer|cronometro|alarma|recordatorio|queda|quedan|falta|faltan|restante|restan|duracion|"
                          r"politic\w*|economic\w*|laboral|social|emocional|escolar|familiar|ebullicion|fusion|circulo|angulo|equivale\w*|"
                          r"aqui|aca|adentro|dentro|casa|cuarto|oficina|habitacion|"
                          r"enciende|prende|apaga|sube|baja|cambia|pon|activa|desactiva|abre|cierra|pasa|mueve)\w*\b")


def _is_weather(n):
    return bool(_WEATHER.search(n)) and len(n.split()) <= 9 and not _WEATHER_NOT.search(n)


_PLAY = re.compile(r"^(?:pon(?:me|le)?|reproduce|toca|quiero (?:escuchar|oir)|escucha(?:r)?)\s+"
                   r"(?:(?:la |las |una |unas |algo de |el |un )?(?:cancion(?:es)?|musica|album|disco|playlist|temas?)(?: de| del| de la)? )(.+)$")
_NOT_MUSIC = re.compile(r"^(?:(?:el|la|un|una|este|esta|ese|esa|mi)\s+)?(?:video|videos|pelicula|peliculas|serie|series|capitulo|episodio|archivo|clip)\b"
                        r"|^(?:esto|eso|lo anterior|lo ultimo|lo que)\b")  # eso lo resuelve el modelo (reproductor/multimedia), no una búsqueda de audio en YouTube
_PLAY2 = re.compile(r"^(?:reproduce|quiero (?:escuchar|oir))\s+(.+)$")
_MUSIC_CTL = (
    ("stop", re.compile(r"^(?:para|deten|apaga|quita|cierra)\s+(?:la\s+)?(?:musica|cancion|reproductor)$")),
    ("pause", re.compile(r"^(?:pausa|pon en pausa)\s+(?:la\s+)?(?:musica|cancion)$|^(?:pausa|en pausa)$")),
    ("resume", re.compile(r"^(?:sigue|continua|reanuda|quita la pausa)(?:\s+(?:con\s+)?(?:la\s+)?(?:musica|cancion))?$")),
    ("next", re.compile(r"^(?:siguiente|salta|pasa|otra)(?:\s+(?:de\s+)?(?:la\s+)?(?:cancion|musica|tema))?$|^cambia(?:\s+(?:de\s+)?(?:la\s+)?(?:cancion|musica))?$|"
                          r"^(?:cancion|tema) siguiente$")),  # «cambia de tema» es cambiar de conversación: no se trata como cambiar de canción
    ("previous", re.compile(r"^(?:cancion|tema) anterior$|^(?:anterior|vuelve a la anterior|la anterior)$")),
    ("now", re.compile(r"^(?:que (?:suena|esta sonando|cancion es esta|musica es esta|estoy escuchando)|como se llama esta cancion)$")),
)
_MUSIC_WORD = re.compile(r"\b(?:cancion|canciones|musica|tema|temas|reproductor)\b")


def is_music_control(text):
    """¿La frase es una orden de transporte de música («pausa la canción», «siguiente», «reanuda»)? Sirve para que una rutina con una frase
    parecida (p. ej. «pausa») no se la quite: «pausa la canción» pausa la música, no lanza el «Descanso» entero."""
    n = norm(text).strip(" ¿?¡!.,;:")
    n = re.sub(r"^nova,? ", "", n)
    return any(rx.match(n) for _, rx in _MUSIC_CTL)


def mentions_music(text):
    return bool(_MUSIC_WORD.search(norm(text)))


_CITY = re.compile(r"^(?:mi ciudad es|cambia mi ciudad a|mi ciudad ahora es|vivo en la ciudad de|mi ciudad para el clima es)\s+(.+)$")
_CLIP_SHOW = re.compile(r"^(?:que (?:hay en el portapapeles|copie|tengo copiado|llevo copiado)|lee(?:me)? (?:lo que copie|el portapapeles)|dime lo que copie)$")
_CLIP_PREV = re.compile(r"^(?:nova,? )?(?:por favor )?(?:pega|pegame|copia|copiame|recupera|recuperame|ponme|vuelve a copiar)(?: de nuevo| otra vez)? (?:lo|el|el texto) (?:anterior|penultimo|que copie antes)(?: del portapapeles)?(?: por favor)?$")
_CLIP_NTH = re.compile(r"^(?:nova,? )?(?:por favor )?(?:copia|copiame|recupera|recuperame|ponme|pon|pega|pegame)(?: de nuevo| otra vez)? (?:el|la|lo) (?:numero )?(primero|segundo|tercero|cuarto|quinto|sexto|\d+) "
                       r"(?:del|de el|en el) (?:historial|portapapeles)(?: por favor)?$")
_CLIP_LIST = re.compile(r"^(?:nova,? )?(?:por favor )?(?:(?:muestrame|ensename|dime|lista|leeme|lee) (?:el )?historial del portapapeles|que (?:he|e) copiado(?: hoy| hace un rato| ultimamente| antes)?|"
                        r"que copie (?:hace un rato|antes|ultimamente)|que (?:cosas )?copie)$")
_ORD = {"primero": 1, "segundo": 2, "tercero": 3, "cuarto": 4, "quinto": 5, "sexto": 6}


def _clip_prev(n):
    from nova.system import clip, cliphist
    try:
        item = cliphist.copy_back(n)
    except clip.ClipError as e:
        return f"No pude: {e}."
    return f"Listo, volví a copiar «{cliphist.preview(item['text'], 60)}». Pégalo con Control V."


def _clip_list():
    from nova.system import cliphist
    items = cliphist.entries()
    if not items:
        return "No tengo textos copiados todavía."
    top = items[:5]
    return "Lo último que copiaste: " + "; ".join(f"{i}, {cliphist.preview(it['text'], 45)} ({cliphist.age(it['at'])})" for i, it in enumerate(top, 1)) + ". Dime «copia el segundo del historial» para recuperar uno."


_COPY_LAST = re.compile(r"^(?:copia(?:lo|la)?(?: al portapapeles)?|copia eso|copia (?:la|tu) respuesta|copia lo que (?:dijiste|acabas de decir))$")
_READ_SCREEN = re.compile(r"^(?:nova,? )?(?:por favor )?(?:lee|leeme|lee en voz alta|leeme en voz alta)(?: el texto de| lo que (?:dice|hay en|hay de))? "
                          r"(?:esta |la |mi )?(ventana|pantalla)(?: en voz alta)?$")
_COPY_SCREEN = re.compile(r"^copia (?:el )?texto de (?:(?:esta|la) ventana|(?:mi|la) pantalla)$|^copia lo que dice (?:esta ventana|la ventana|la pantalla|mi pantalla)$")
_PH = r"(?:al|a mi) (?:celular|telefono|movil)"
_SEND = r"(?:mandame|enviame|pasame|manda|envia)"
_PH_LAST = re.compile(rf"^{_SEND} (?:eso|esto|la respuesta|lo que dijiste|lo ultimo) {_PH}$|^{_SEND} {_PH} (?:eso|esto|la respuesta|lo que dijiste)$")
_PH_CLIP = re.compile(rf"^{_SEND} {_PH} lo que copie$|^{_SEND} lo que copie {_PH}$")
_PH_TEXT = re.compile(rf"^{_SEND} {_PH}[:,]? (.+)$")
_NOTE = re.compile(r"^(?:anota|apunta|toma nota|apuntame|anotame)(?: que| de| esto| lo siguiente)?[:,]?\s+(.+)$")
_NOTE_LIST = re.compile(r"^(?:anade|agrega|apunta|incluye|anota)\s+(.+?)\s+(?:a|en)\s+(?:la lista de |mi lista de |la lista |mi lista |mis |la )(\w+)$")
_NOTE_LIST2 = re.compile(r"^(?:anade|agrega|apunta|incluye)\s+(.+?)\s+(?:a|en)\s+(?:la |mi )?lista (?:de )?(?:la |las |los )?(\w+)$")


def _orig(text, n, start):
    """Texto original desde la posición `start` de su versión normalizada (mismo largo si no hay combinaciones raras)."""
    t = text.strip(" ¿?¡!.,;:")
    return t[start:].strip(" .") if len(t) == len(n) else n[start:].strip(" .")


_BYE_CORE = (r"eso es todo|es todo|nada mas|ya esta|ya no necesito nada(?: mas)?|no necesito nada(?: mas)?|por ahora es todo|es todo por ahora|"
             r"hasta luego|hasta pronto|hasta manana|adios|chao|chau|nos vemos|que descanses|buenas noches|ya terminamos|terminamos|"
             r"(?:termina|cierra|finaliza|acaba)\w* (?:la |esta )?conversacion|fin de (?:la )?conversacion|ya puedes (?:descansar|callarte|irte)|"
             r"puedes descansar|silencio hasta que te llame")
_PRE = r"(?:(?:ok|oka|vale|listo|bueno|bien|perfecto|genial|entonces|y|pues|muy bien|gracias|muchas gracias|muchisimas gracias)[ ,]+)*"
_POST = r"(?:[ ,]+(?:gracias|muchas gracias|nova|por favor|por ahora|hasta luego|que estes bien|igualmente))*"
_BYE = re.compile(rf"^{_PRE}(?:{_BYE_CORE}){_POST}$")
# Ojo: lo que Nova dice al despedirse NO lleva su nombre: el detector de la palabra de activación podría oírlo (eco, parlantes) y reabrir la conversación.
# El aviso escrito en pantalla sí dice «Di Nova».
BYE_REPLIES = ("Hasta luego. Cuando me necesites, llámame.", "Aquí estaré cuando quieras.", "Perfecto. Me quedo callada hasta que me llames.")

_END_VERB = (r"(?:terminar|terminemos|termina|finalizar|finaliza|cerrar|cierra|acabar|acaba|concluir|concluye|cortar|corta|dejar|dejemos|deja)"
             r"(?: ya)?(?: con)? (?:la |esta |nuestra |toda la )?(?:conversacion|charla|sesion|platica)")
_END_PASSIVE = r"(?:dar|da|damos|demos) por (?:terminad[ao]|finalizad[ao]|cerrad[ao]|concluid[ao]|acabad[ao]) (?:la |esta |nuestra )?(?:conversacion|charla|sesion|platica)"
_END_LISTEN = (r"(?:dejar de|deja de|no|ya no|para de|parar de) (?:me |nos )?(?:escuchar(?:me|nos)?|escuches|responder(?:me|nos)?|respondas|detectar(?:me|nos)?|detectes|"
               r"contestar(?:me|nos)?|contestes|hablar)(?: mas)?")
_END_TALK = r"(?:ya )?no (?:quiero|voy a|vamos a|necesito) (?:hablar|seguir hablando|conversar|seguir conversando|seguir)(?: mas)?(?: contigo)?"
_END_SLEEP = r"duermete|a dormir|ya puedes dormir|descansa|ya termine|ya terminamos|ya acabe|ya acabamos"
_END_LEAD = r"(?:quiero|queremos|vamos a|podemos|podrias|puedes|puedo|ya puedes|ya podemos|necesito|deseo|me gustaria|hay que|por favor|ahora)"
_FILLER = r"(?:(?:ok|oka|vale|listo|bueno|bien|perfecto|entonces|pues|ya|nova|por favor|gracias|muchas gracias)[ ,]+)*"
_END_CONV = re.compile(rf"^{_FILLER}(?:{_END_LEAD}[ ,]+)*(?:{_END_VERB}|{_END_PASSIVE}|{_END_LISTEN}|{_END_TALK}|{_END_SLEEP})"
                       r"(?:[ ,]+(?:ya|por favor|por ahora|gracias|muchas gracias|nova|conmigo|de escuchar|hasta que te llame))*$")


def is_farewell(text):
    """«eso es todo», «gracias, nada más», «hasta luego»…: cierra la conversación; no escucha nada hasta que digas «Nova»."""
    n = norm(text)
    return bool(n) and len(n.split()) <= 10 and bool(_BYE.match(n) or _END_CONV.match(n))


# Despedidas «sueltas»: no deciden qué se hace con la orden (eso lo decide `is_farewell`, exacto), solo si después se deja abierta la conversación.
# «bueno nova, muchas gracias por todo, hasta luego» no pasa por `is_farewell` (es larga) y el modelo contesta con otra despedida: la ventana de
# seguimiento no debe reabrirse, o Nova se despide y sigue atendiendo lo que oiga. Se omiten las frases ambiguas («ya está», «terminamos»).
_BYE_LOOSE = (r"hasta luego|hasta pronto|hasta manana|adios|chao|chau|nos vemos|que descanses|buenas noches|eso es todo|es todo|nada mas|"
              r"ya no necesito nada(?: mas)?|por ahora es todo|es todo por ahora")
_BYE_LOOSE_END = re.compile(rf"(?:^|[ ,])(?:{_BYE_LOOSE})(?:[ ,]+(?:gracias|muchas gracias|por hoy|por ahora|nova|por favor|que estes bien|igualmente|a todos|cuidate|manana|luego|pronto|despues))*$")
# lo que dice ella al despedirse (la última frase de su respuesta)
_REPLY_BYE = re.compile(r"\b(?:hasta luego|hasta pronto|nos vemos|adios|que descanses|buenas noches|me quedo callada|"
                        r"que tengas (?:un |una )?(?:muy )?(?:buen|buena|excelente|lindo|linda)\w*(?: dia| tarde| noche)?|"
                        r"aqui estare cuando (?:me )?(?:necesites|quieras|llames))\b")


def ends_with_farewell(text, max_words=14):
    """¿La frase termina despidiéndose («gracias por todo, hasta luego»)? No sirve para decidir qué hacer con la orden, solo para cerrar la charla."""
    n = norm(text)
    return bool(n) and len(n.split()) <= max_words and "?" not in text and bool(_BYE_LOOSE_END.search(n))


_UNDO = re.compile(r"^(?:nova,? )?(?:por favor )?(?:(?:no,? )?deshaz(?:lo|la)?(?: eso| esto| lo ultimo| lo que hiciste| lo que acabas de hacer)?|deshacer(?: eso| lo ultimo)?|"
                   r"revierte(?:lo)?(?: eso| lo ultimo)?|cancela (?:lo ultimo|eso que acabas de hacer|lo que acabas de hacer)|quita lo ultimo que hiciste|"
                   r"eso no(?:,? deshazlo)?|no,? eso no|no queria eso|me equivoque|ese no)(?: por favor)?$")


def is_undo(text):
    """«Deshaz eso», «eso no», «cancela lo último»: revierte la última acción de Nova (temporizador, nota, volumen…)."""
    return bool(_UNDO.match(norm(text).strip(" ,.!?¡¿")))


_PRIV_ON = re.compile(r"^(?:nova,? )?(?:por favor )?(?:(?:activa|activame|entra en|entremos en|ponte en|pon(?:me)? en|empieza|inicia|pasa a|vamos a)(?: el)? modo privado|modo privado|"
                      r"no guardes (?:esto|nada|lo siguiente|lo que (?:te )?(?:diga|digo))|esto es privado)"
                      r"(?: (?:(?:por|durante|unos) )?((?:media hora|(?:\d+|un|una|dos|tres|cuatro|cinco|diez|quince|veinte|treinta)(?: y media)? (?:horas?|minutos?|mins?)(?: y media)?)))?(?: por favor)?$")
_PRIV_OFF = re.compile(r"^(?:nova,? )?(?:por favor )?(?:(?:sal|salgamos|salte|salir|desactiva|quita|termina|apaga|deja|cancela)(?: del| el| de)? modo privado|"
                       r"ya no (?:hace falta|quiero|necesito) (?:el )?modo privado|ya puedes guardar(?: de nuevo| otra vez)?)(?: por favor)?$")
_FORGET_CONV = re.compile(r"^(?:nova,? )?(?:por favor )?(?:olvida|borra|olvidate de)(?: toda)? (?:esta conversacion|la conversacion|lo que hablamos|lo que acabamos de hablar|lo de ahora)(?: por favor)?$")
_DUR = re.compile(r"(media|una|un|dos|tres|cuatro|cinco|diez|quince|veinte|treinta|\d+)\s*(?:y media )?(horas?|minutos?|mins?|hora|min)?")
_NUMW = {"un": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "diez": 10, "quince": 15, "veinte": 20, "treinta": 30}


def _minutes(phrase):
    """«30 minutos», «media hora», «una hora», «2 horas y media» → minutos (None si no se entiende)."""
    p = norm(phrase or "").strip()
    if not p:
        return None
    if p.startswith("media hora"):
        return 30
    m = _DUR.match(p)
    if not m:
        return None
    word, unit = m.group(1), m.group(2) or ""
    n = int(word) if word.isdigit() else _NUMW.get(word)
    if n is None:
        return None
    mins = n * 60 if unit.startswith("hora") else n
    return mins + (30 if "y media" in p and unit.startswith("hora") else 0)


def private_request(text):
    """«Modo privado» / «no guardes esto» → ("on", minutos o None); «sal del modo privado» → ("off", None);
    «olvida esta conversación» → ("forget", None); otra cosa → None."""
    n = norm(text).strip(" ,.!?¡¿")
    m = _PRIV_ON.match(n)
    if m:
        return "on", _minutes(m.group(1)) if m.group(1) else None
    if _PRIV_OFF.match(n):
        return "off", None
    if _FORGET_CONV.match(n):
        return "forget", None
    return None


_DECLINE = re.compile(r"^(?:(?:ok|oka|vale|bueno|bien|pues|nova|gracias|muchas gracias|por ahora|por el momento|asi|ya)[ ,]+)*"
                      r"(?:no(?:[ ,]+(?:gracias|nada|nada mas|por ahora|por el momento|por ahora no|por el momento no|es todo|eso es todo|necesito nada|muchas gracias))?|nada(?: mas| por ahora)?|"
                      r"asi esta bien|ya esta bien|con eso basta|con eso esta bien|estamos bien|todo bien|gracias|muchas gracias|listo|ok|vale|perfecto|eso es todo|es todo)"
                      r"(?:[ ,]+(?:gracias|muchas gracias|nova|por ahora|por el momento|eso es todo|es todo|por favor))*$")


def is_followup_decline(text):
    """La respuesta corta a «¿algo más?»: «no», «no gracias», «nada más», «así está bien»… Solo se mira justo después de que Nova lo preguntó."""
    n = norm(text)
    return bool(n) and len(n.split()) <= 6 and bool(_DECLINE.match(n))


_ASKS_MORE = re.compile(r"(?:algo mas|otra cosa|necesitas algo|te ayudo con algo|puedo ayudarte con algo)")


def asks_for_more(reply):
    """¿La última frase de Nova ofrece más ayuda («¿Algo más?», «¿Necesitas algo más?»)?"""
    parts = [p for p in re.split(r"(?<=[.!?¡¿])\s+|\n+", (reply or "").strip()) if norm(p)]
    last = norm(parts[-1]) if parts else ""
    return bool(last) and len(last.split()) <= 12 and bool(_ASKS_MORE.search(last))


def reply_says_goodbye(reply):
    """¿La última frase de la respuesta de Nova es una despedida («Hasta luego, que tengas un buen día»)?"""
    parts = [p for p in re.split(r"(?<=[.!?¡¿])\s+|\n+", (reply or "").strip()) if norm(p)]
    last = norm(parts[-1]) if parts else ""
    return bool(last) and len(last.split()) <= 14 and bool(_REPLY_BYE.search(last))


# ── «avísame cuando…» sobre el propio equipo: se resuelve aquí, sin modelo (las vigilancias web las sigue creando el modelo) ──
_SW = re.compile(r"^(?:nova,? )?(?:por favor )?(?:avisame|dime|notificame|hazme saber|avisa)(?: por favor)? (?:cuando|si|en cuanto|apenas) (.+?)(?: por favor)?$")
_SW_DOWNLOAD = re.compile(r"^(?:ya )?(?:termine|acabe|finalice|se complete|se termine|haya terminado|se haya completado)(?: de)? "
                          r"(?:(?:la|las|mi|mis|esa|esta|el) )?(?:descarga|descargas|bajada|descargar|bajar)\b.*$")
_SW_FULL = re.compile(r"^(?:la )?bateria (?:este |se |ya este )?(?:llena|cargada|completa|al 100|cargue|complete)\b.*$|^(?:se )?(?:cargue|termine de cargar)\b.*$")
_SW_BAT = re.compile(r"^(?:la )?bateria (baje|este|quede|llegue|suba|se ponga|cargue)(?: por debajo)?(?: a| al| de| del| en| hasta)? (\d{1,3})\s*(?:%|por ciento)?(?: o menos)?$")
_SW_BAT_LEFT = re.compile(r"^(?:me )?quede (\d{1,3})\s*(?:%|por ciento)? de bateria$")
_SW_NET_UP = re.compile(r"^(?:vuelva|regrese|haya|vuelve) (?:el )?(?:internet|wifi|la conexion|la red|conexion)(?: otra vez)?$")
_SW_NET_DOWN = re.compile(r"^(?:se )?(?:caiga|cae|corte|pierda|vaya|desconecte) (?:el |la )?(?:internet|wifi|conexion|red)$")
_SW_TEMP = re.compile(r"^(?:el |la )?(?:equipo|pc|computadora|computador|procesador|cpu|temperatura)(?: pase| suba| llegue| supere| este)?(?: de| del| a| por encima de)? (\d{2,3}) ?(?:grados|c)$")
_SW_DISK = re.compile(r"^el disco (?:este|pase|llegue|supere|se llene)(?: de| del| a| al| por encima de| por encima del)? (\d{1,2})\s*(?:%|por ciento)?$")
_SW_RAM = re.compile(r"^la (?:ram|memoria)(?: pase| suba| llegue| supere| este)?(?: de| del| a| al| por encima de| por encima del)? (\d{1,2})\s*(?:%|por ciento)?$")
_SW_PROC = re.compile(r"^(?:termine|acabe|finalice)(?: de)? (?:(?:el|la|ese|esa|este|esta) )?(?:(?:proceso|programa|comando|script) )?([a-z0-9._+-]{2,30}(?: [a-z0-9._+-]{2,30})?)$")


def _sys_watch(n):
    """«Avísame cuando termine la descarga / baje la batería / vuelva el internet…» → job, o None si no es del equipo (lo decide el modelo)."""
    m = _SW.match(n)
    if not m or not config.SYSMON:
        return None
    rest, spec = m.group(1), None
    if _SW_DOWNLOAD.match(rest):
        spec = ("download_done", None, None)
    elif _SW_FULL.match(rest):
        spec = ("battery_full", None, None)
    elif _SW_NET_UP.match(rest):
        spec = ("net_up", None, None)
    elif _SW_NET_DOWN.match(rest):
        spec = ("net_down", None, None)
    elif _SW_BAT_LEFT.match(rest):
        spec = ("battery_below", int(_SW_BAT_LEFT.match(rest).group(1)), None)
    elif _SW_BAT.match(rest):
        verb, val = _SW_BAT.match(rest).groups()
        val = int(val)
        if verb in ("baje", "quede", "se ponga") or "por debajo" in rest or rest.endswith("o menos"):
            kind = "battery_below"
        elif verb in ("suba", "cargue"):
            kind = "battery_above"
        else:  # «llegue a 80» / «esté en 80»: sube o baja según dónde esté ahora
            b = sysmon.Probe().battery()
            kind = "battery_above" if b is None or val > b[0] else "battery_below"
        spec = (kind, val, None)
    elif _SW_TEMP.match(rest):
        spec = ("temp_above", int(_SW_TEMP.match(rest).group(1)), None)
    elif _SW_DISK.match(rest):
        spec = ("disk_above", int(_SW_DISK.match(rest).group(1)), "/")
    elif _SW_RAM.match(rest):
        spec = ("mem_above", int(_SW_RAM.match(rest).group(1)), None)
    else:
        pm = _SW_PROC.match(rest)
        if pm:  # solo si de verdad hay un programa con ese nombre en marcha; si no, «termine el capítulo…» es cosa del modelo
            name = pm.group(1)
            for cand in (name, name.split()[0]):
                if sysmon.find_process(cand):
                    spec = ("process_exit", None, cand)
                    break
    if spec is None:
        return None

    def job(say):
        try:
            w, new = sysmon.create(*spec)
            reply = sysmon.created_text(w) if new else f"Ya estaba vigilando eso: {w['label']}."
        except sysmon.SysmonError as e:
            reply = str(e)
        return _say(say, reply)
    return job


# ── consultar la memoria sin gastar nada de cupo: «¿qué sabes de mí?», «¿qué te dije sobre mi perro?», «¿te acuerdas de…?» ──
_MEM_ALL = re.compile(r"^(?:nova,? )?(?:que|cuanto) (?:sabes|recuerdas|conoces|tienes guardado|tienes anotado|has guardado|has anotado|te he dicho|te he contado)"
                      r"(?: de| sobre| acerca de) mi(?: mismo)?$|^(?:nova,? )?que (?:tienes|hay)(?: guardado| anotado)? en (?:tu )?memoria$")
_MEM_ASK = re.compile(r"^(?:nova,? )?(?:que|lo que) te (?:dije|conte|he dicho|he contado|comente)(?: sobre| de| acerca de) (.+)$")
_MEM_REC = re.compile(r"^(?:nova,? )?(?:te )?(?:acuerdas|recuerdas)(?: de| que| lo de| lo que te dije de| lo que te dije sobre)? (.+)$")


def _mem_sentences(facts):
    return " ".join(f["text"].rstrip(".") + "." for f in facts)


def _memory_job(n):
    """Preguntas sobre lo que Nova guarda. → job o None. «¿Te acuerdas de X?» solo se contesta aquí si hay algo guardado; si no, lo decide el modelo."""
    if _MEM_ALL.match(n):
        def job(say):
            facts = MEMORY.facts()
            if not facts:
                return _say(say, "Todavía no tengo nada guardado sobre ti.")
            recent = list(reversed(facts[-3:]))
            say(f"Tengo {len(facts)} cosas guardadas. Las más recientes: " + _mem_sentences(recent))
            return MEMORY.listing()
        return job
    m = _MEM_ASK.match(n)
    if m:
        q = m.group(1)

        def job(say):
            hits = MEMORY.search(q, 4)
            if not hits:
                return _say(say, "No tengo nada guardado sobre eso.")
            say("Sobre eso tengo: " + _mem_sentences(hits[:3]))
            return "\n".join(f"- {f['text']}" for f in hits)
        return job
    m = _MEM_REC.match(n)
    if m:
        hits = MEMORY.search(m.group(1), 4)
        if hits:
            def job(say):
                say("Sí. " + _mem_sentences(hits[:3]))
                return "\n".join(f"- {f['text']}" for f in hits)
            return job
    return None


# ── ventanas de Hyprland por voz (winctl.py), sin modelo: «pon la ventana a la izquierda», «centra esto», «fija la ventana», «ve al espacio 3» ──
_NUMS = {"un": 1, "una": 1, "uno": 1, "primer": 1, "primero": 1, "dos": 2, "segundo": 2, "tres": 3, "tercero": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
         "ocho": 8, "nueve": 9, "diez": 10}
_WIN_VERB = (r"(?:pon|poner|ponme|ponla|manda|mandala|mueve|muevela|coloca|colocala|acomoda|acomodala|ajusta|ajustala|pega|pegala|lleva|llevala|"
             r"centra|centrala|maximiza|maximizala|haz|hazla|deja|dejala)")
_WIN_FILL = {"a", "la", "el", "en", "al", "de", "hacia", "mitad", "lado", "parte", "esquina", "pantalla", "por", "favor", "ventana", "esto", "ahora",
             "mismo", "otra", "vez", "como", "una", "un", "mi", "esta", "esa", "app", "aplicacion", "programa"}
_WIN_START = re.compile(rf"^(?:nova,? )?(?:por favor )?({_WIN_VERB})(?: (.+))?$")
_WIN_PIN = re.compile(r"^(?:nova,? )?(?:por favor )?(fija|ancla|fijar|anclar|desfija|desancla|desfijar|desanclar)(?: la| esta| esa)?(?: ventana)?$")
_WIN_SCRATCH_SEND = re.compile(r"^(?:nova,? )?(?:por favor )?(?:manda|mueve|lleva|envia|guarda|pasa)(?:la)?(?: esta| la| esa)?(?: ventana| esto)? "
                               r"(?:al|a el|en el) (?:scratchpad|bloc de notas rapido|cajon)$")
_WIN_SCRATCH_TOGGLE = re.compile(r"^(?:nova,? )?(?:por favor )?(?:muestra|oculta|abre|cierra|esconde|saca|alterna|enseña|ensena)(?: el)? (?:scratchpad|cajon)$")
_WIN_MONITOR = re.compile(r"^(?:nova,? )?(?:por favor )?(?:manda|mueve|lleva|pasa|envia)(?:la)?(?: esta| la| esa)?(?: ventana| esto)? "
                          r"(?:al|a el|a la|a) (otro|siguiente|segundo|anterior|primer) (?:monitor|pantalla)$")
_WIN_CYCLE = re.compile(r"^(?:nova,? )?(?:por favor )?(?:cambia|pasa|salta|ve) a la (siguiente|anterior) ventana$")
_WS_GO = re.compile(r"^(?:nova,? )?(?:por favor )?(?:ve|vamos|cambia|salta|ir|llevame)(?: ahora)? (?:al|a el|a la|a) "
                    r"(?:espacio|escritorio|workspace|area)(?: de trabajo)? (\w+)$")
_WS_MOVE = re.compile(r"^(?:nova,? )?(?:por favor )?(?:manda|mueve|lleva|pasa|envia)(?:la)?(?: esta| la| esa)?(?: ventana| esto)? "
                      r"(?:al|a el|a la|a) (?:espacio|escritorio|workspace)(?: de trabajo)? (\w+)$")


def _win_position(rest):
    """De «a la esquina superior izquierda», «centro», «mitad derecha»… → posición de winctl, o None si hay palabras de más (no es de ventanas)."""
    words = rest.split()
    if not words or len(words) > 8:
        return None
    content = [w for w in words if w not in _WIN_FILL]
    has = lambda *ws: any(w in content for w in ws)
    known = {"izquierda", "izquierdo", "derecha", "derecho", "arriba", "superior", "abajo", "inferior", "centro", "centra", "centrar", "centrada",
             "centrala", "maximiza", "maximizar", "maximizada", "maximizala", "mosaico", "tileada", "tiled", "normal", "flotante", "flota"}
    if any(w not in known for w in content):
        return None
    top, bottom, left, right = has("arriba", "superior"), has("abajo", "inferior"), has("izquierda", "izquierdo"), has("derecha", "derecho")
    if top and left:
        return "top_left"
    if top and right:
        return "top_right"
    if bottom and left:
        return "bottom_left"
    if bottom and right:
        return "bottom_right"
    if left:
        return "left"
    if right:
        return "right"
    if top:
        return "top"
    if bottom:
        return "bottom"
    if has("centro", "centra", "centrar", "centrada", "centrala"):
        return "center"
    if has("maximiza", "maximizar", "maximizada", "maximizala"):
        return "maximize"
    if has("mosaico", "tileada", "tiled", "normal"):
        return "tile"
    return None


def _ws_number(word):
    return word if word.isdigit() else str(_NUMS[word]) if word in _NUMS else None


def _window_job(n):
    """Órdenes de ventanas de Hyprland → job, o None si no lo son (o no hay Hyprland: lo decide el modelo)."""
    if len(n.split()) > 12 or not hyprwin.available():
        return None
    call = None
    if (m := _WIN_START.match(n)):
        verb, rest = m.group(1), m.group(2) or ""
        pos = _win_position(rest)
        if pos is None and verb.startswith(("centr", "maximiz")) and all(w in _WIN_FILL for w in rest.split()):
            pos = "center" if verb.startswith("centr") else "maximize"   # «centra la ventana», «maximiza esto»: el verbo ya lo dice
        if pos:
            call = lambda: winctl.place(pos)
    if call is None and (m := _WIN_PIN.match(n)):
        act = "unpin" if m.group(1).startswith("desf") or m.group(1).startswith("desa") else "pin"
        call = lambda: winctl.misc(act)
    elif call is None and _WIN_SCRATCH_SEND.match(n):
        call = lambda: winctl.misc("scratchpad_send")
    elif call is None and _WIN_SCRATCH_TOGGLE.match(n):
        call = lambda: winctl.misc("scratchpad_toggle")
    elif call is None and (m := _WIN_MONITOR.match(n)):
        act = "prev_monitor" if m.group(1) == "anterior" else "next_monitor"
        call = lambda: winctl.misc(act)
    elif call is None and (m := _WIN_CYCLE.match(n)):
        act = "prev_window" if m.group(1) == "anterior" else "next_window"
        call = lambda: winctl.misc(act)
    elif call is None and (m := _WS_MOVE.match(n)) and _ws_number(m.group(1)):
        num = _ws_number(m.group(1))
        call = lambda: winctl.workspace(num, move_window=True)
    elif call is None and (m := _WS_GO.match(n)) and _ws_number(m.group(1)):
        num = _ws_number(m.group(1))
        call = lambda: winctl.workspace(num)
    if call is None:
        return None

    def job(say):
        try:
            reply = call()
        except winctl.WinError as e:
            reply = str(e)
        return _say(say, reply)
    return job


# ── buscar y abrir archivos (files.py), sin modelo: «abre el PDF que descargué ayer», «busca mi contrato en mis archivos», «abre el segundo» ──
_FILE_ORD = re.compile(r"^(?:nova,? )?(?:por favor )?(?:abre|abreme|abrelo)(?: el| la)? (primero|primer|segundo|tercero|tercer|cuarto|quinto|sexto|ultimo|ultima|"
                       r"1|2|3|4|5|6|numero [1-6])$")
_FILE_OPEN = re.compile(r"^(?:nova,? )?(?:por favor )?(?:abre|abreme|abrir|muestrame|ensename|ponme|busca y abre|buscame y abre)(?: me)? (.+)$")
_FILE_FIND = re.compile(r"^(?:nova,? )?(?:por favor )?(busca|buscame|encuentra|encuentrame|localiza|localizame|donde esta|donde deje|donde guarde|donde quedo|"
                        r"donde tengo|dime donde esta|dime donde deje|dime donde guarde)(?: me)? (.+)$")


def _files_job(n):
    """Archivos por voz. → job o None. «Abre X» solo es de archivos si lo dice claro (tipo, fecha, «que descargué»…); si no, puede ser un programa."""
    if len(n.split()) > 16:
        return None
    rest, open_it = None, True
    m = _FILE_ORD.match(n)
    if m and files.LAST:
        word = m.group(1).replace("numero ", "")

        def ordinal(say):
            try:
                return _say(say, f"Abriendo {files.open_nth(word)}.")
            except files.FilesError as e:
                return _say(say, str(e))
        return ordinal
    m = _FILE_OPEN.match(n)
    if m:
        rest = m.group(1)
        if re.match(r"^(?:nova,? )?(?:por favor )?ponme\b", n) and re.search(r"\b(cancion|canciones|musica|tema|temas|disco|album|playlist)\b", rest):
            return None  # «ponme una canción» pide música, no abrir un archivo de audio
        if not files.parse_request(rest).marked:
            return None
    else:
        m = _FILE_FIND.match(n)
        if not m:
            return None
        rest, open_it = m.group(2), False
        if not (m.group(1).startswith(("donde", "dime donde")) or files.parse_request(rest).marked):
            return None

    def job(say):
        try:
            spoken, chat = files.run(rest, open_it)
        except files.FilesError as e:
            return _say(say, str(e))
        say(spoken)
        return chat or spoken
    return job


# ── modo concentración / pomodoro (focus.py), sin modelo: «activa el modo concentración 45 minutos», «pomodoro con música», «cuánto falta de la concentración» ──
_FOCUS_WORD = r"(?:concentracion|concentrarme|enfoque|foco|pomodoro|estudio)"
_FOCUS_START_A = re.compile(rf"^(?:nova,? )?(?:por favor )?(?:activa|activame|inicia|iniciar|empieza|empezar|comienza|pon|ponme|arranca|enciende|dame|quiero|"
                            rf"voy a|vamos a|necesito|hazme|haz)(?: el| un| una| mi)?(?: modo| sesion| ronda)?(?: de)? ({_FOCUS_WORD})\b(.*)$")
_FOCUS_START_B = re.compile(r"^(?:nova,? )?(?:por favor )?(?:modo (?:de )?(concentracion|enfoque|foco|estudio)|(pomodoro))\b(.*)$")
_FOCUS_STOP = re.compile(rf"^(?:nova,? )?(?:por favor )?(?:termina|terminar|deten|detener|para|parar|cancela|cancelar|desactiva|desactivar|apaga|apagar|sal del|salir del|"
                         rf"quita|quitar|finaliza|finalizar)(?: el| la| mi)?(?: modo| sesion)?(?: de)? {_FOCUS_WORD}$")
_FOCUS_STATUS = re.compile(rf"^(?:nova,? )?(?:cuanto (?:falta|queda|me queda)|que tiempo (?:falta|queda|me queda)|en que ronda voy)(?: de| para| del| en)?(?: la| el| mi)?"
                           rf"(?: modo)?(?: de)? ?(?:{_FOCUS_WORD}|descanso|sesion|ronda)$")
_FOCUS_SKIP = re.compile(r"^(?:nova,? )?(?:salta|saltar|acaba|termina|terminar)(?: ya)?(?: el)? (?:descanso|tramo)$")


def _focus_args(rest, pomodoro=False):
    """«45 minutos con descanso de 10, cuatro rondas, con música» → dict para focus.start()."""
    n = rest
    out = {"minutes": 25, "break_min": 5, "cycles": 4 if pomodoro else 1, "music": False}
    num = lambda w: int(w) if w.isdigit() else _NUMS.get(w)
    m = re.search(r"descanso(?: de)? (\w+)(?: min\w*)?", n)
    if m and num(m.group(1)) is not None:
        out["break_min"] = num(m.group(1))
        n = n.replace(m.group(0), " ")
    m = re.search(r"(\w+) (?:rondas|ciclos|sesiones|pomodoros|veces)", n)
    if m and num(m.group(1)) is not None:
        out["cycles"] = num(m.group(1))
        n = n.replace(m.group(0), " ")
    if re.search(r"\bmedia hora\b", n):
        out["minutes"] = 30
    elif (m := re.search(r"\b(\w+) horas?\b", n)) and num(m.group(1)) is not None:
        out["minutes"] = num(m.group(1)) * 60
    elif (m := re.search(r"\b(\d+)(?: ?min\w*)?\b", n)):
        out["minutes"] = int(m.group(1))
    if re.search(r"\bsin musica\b", n):
        out["music"] = False
    elif re.search(r"\bcon (?:algo de )?musica\b|\bmusica de fondo\b", n):
        out["music"] = True
    return out


def _focus_job(n):
    if len(n.split()) > 14:
        return None
    m = _FOCUS_START_A.match(n)
    if m:
        args = _focus_args(m.group(2), pomodoro=m.group(1) == "pomodoro")
    elif (m := _FOCUS_START_B.match(n)):
        args = _focus_args(m.group(3), pomodoro=bool(m.group(2)))
    else:
        args = None
    if args is not None:
        def start(say):
            try:
                return _say(say, focus.get().start(**args))
            except focus.FocusError as e:
                return _say(say, str(e))
        return start
    if _FOCUS_STOP.match(n):
        return lambda say: _say(say, focus.get().stop())
    if _FOCUS_STATUS.match(n):
        return lambda say: _say(say, focus.get().status())
    if _FOCUS_SKIP.match(n) and focus.get().active:
        return lambda say: _say(say, focus.get().skip())
    return None


# ── agenda (.ics, agenda.py), sin modelo: «qué tengo mañana», «cuál es mi próxima reunión», «mi agenda de la semana» ──
_AG_DAY = r"(hoy|manana|pasado manana|esta semana|la semana|los proximos dias)"
_AG_LIST = re.compile(rf"^(?:nova,? )?(?:por favor )?(?:que|cuales) (?:eventos|citas|reuniones|compromisos|actividades) (?:tengo|hay)(?: para| en| el| de)? {_AG_DAY}$")
_AG_AGENDA = re.compile(rf"^(?:nova,? )?(?:por favor )?(?:dime )?(?:mi )?agenda(?: de| para| del)? {_AG_DAY}$|^(?:nova,? )?que (?:tengo|hay) en (?:mi )?(?:agenda|calendario)"
                        rf"(?:(?: de| para| del)? {_AG_DAY})?$")
_AG_SHORT = re.compile(r"^(?:nova,? )?que tengo (manana|pasado manana|esta semana)$")
_AG_HAVE = re.compile(r"^(?:nova,? )?tengo (?:algo|alguna reunion|algun evento|alguna cita|reuniones|eventos|citas|compromisos)(?: para| el| en)? (hoy|manana|pasado manana)$")
_AG_NEXT = re.compile(r"^(?:nova,? )?(?:cual es |cuando es |dime )?(?:mi )?(?:proximo|siguiente|proxima) (?:evento|reunion|cita|compromiso)$")


def _agenda_job(n):
    """→ job o None. Sin calendario configurado, solo responde (explicando cómo ponerlo) si la frase habla claramente de agenda/eventos."""
    when = None
    for rx in (_AG_LIST, _AG_AGENDA, _AG_SHORT, _AG_HAVE):
        m = rx.match(n)
        if m:
            word = next((g for g in m.groups() if g), "hoy")
            when = {"hoy": "today", "manana": "tomorrow", "pasado manana": "after"}.get(word, "week")
            break
    if when is None and _AG_NEXT.match(n):
        when = "next"
    if when is None:
        return None
    if _AG_SHORT.match(n) and not agenda.configured():
        return None  # «qué tengo mañana» sin calendario: puede ser un recordatorio o una nota; lo decide el modelo
    return lambda say: _say(say, agenda.answer(when))


# ── disparadores (triggers.py), sin modelo: «cuando me conecte al wifi Casa ejecuta la rutina trabajo», «todos los días a las 7:30 ejecuta mañana» ──
_TR_VERB = r"(?:ejecuta|ejecutar|lanza|lanzar|inicia|iniciar|activa|activar|arranca|arrancar|corre)"
_TR_LEAD = r"^(?:nova,? )?(?:por favor )?"
_TR_RTN = r"(?: la| el| mi| las| los)?(?: rutina| modo)?"
_TR_DAYS = "lunes|martes|miercoles|jueves|viernes|sabados?|domingos?"
_TR_WHEN = rf"(todos los dias|cada dia|diario|de lunes a viernes|entre semana|los fines de semana|todos los fines de semana|(?:cada|los) (?:{_TR_DAYS})(?: y (?:{_TR_DAYS}))*)"
_TR_A = re.compile(rf"{_TR_LEAD}(?:cuando|cada vez que|en cuanto|apenas|al) (.+?),? {_TR_VERB}{_TR_RTN} (.+)$")
_TR_B = re.compile(rf"{_TR_LEAD}{_TR_VERB}{_TR_RTN} (.+?),? (?:cuando|cada vez que|en cuanto|apenas) (.+)$")
_TR_TIME_A = re.compile(rf"{_TR_LEAD}{_TR_WHEN} a las (.+?),? {_TR_VERB}{_TR_RTN} (.+)$")
_TR_TIME_B = re.compile(rf"{_TR_LEAD}{_TR_VERB}{_TR_RTN} (.+?),? {_TR_WHEN} a las (.+)$")
_TR_LIST = re.compile(r"^(?:nova,? )?(?:que|cuales) (?:disparadores|automatizaciones) tengo$|^(?:nova,? )?(?:lista|dime|muestrame)(?: mis| los| las)? (?:disparadores|automatizaciones)$|"
                      r"^(?:nova,? )?mis (?:disparadores|automatizaciones)$")
_TR_DEL = re.compile(r"^(?:nova,? )?(?:borra|elimina|quita|cancela|borrame)(?: (todos|todas))?(?: el| la| los| las| mi| mis)? "
                     r"(?:disparador|automatizacion|disparadores|automatizaciones)(?: (?:numero |n |#)?(\w+))?$")
_TR_PAUSE = re.compile(r"^(?:nova,? )?(pausa|desactiva|apaga|activa|reactiva|enciende)(?: el| la) (?:disparador|automatizacion) (?:numero |n |#)?(\w+)$")
_BT_NOUN = r"(audifonos|auriculares|airpods|buds|parlante|bocina|altavoz|manos libres|bluetooth|dispositivo bluetooth)"
_TR_CONDS = (
    ("wifi_connect", re.compile(r"^(?:me )?(?:conecte|conecto|conectes)(?: al| a la| a mi| a una| a)?(?: red)? (?:wifi|wi fi|red)(?: de| llamada)? (.+)$")),
    ("wifi_disconnect", re.compile(r"^(?:me )?(?:desconecte|desconecto|salga|me salga)(?: del| de la| de)?(?: red)? (?:wifi|wi fi|red)(?: de| llamada)? (.+)$")),
    ("monitor_connect", re.compile(r"^(?:conecte|conecto|conectes|enchufe|enchufo)(?: un| el| otro| mi| mis)? (?:monitor|pantalla)(?: externo| externa| extra| adicional| secundario)?$")),
    ("monitor_disconnect", re.compile(r"^(?:desconecte|desconecto|desenchufe|desenchufo|quite|quito|saque)(?: el| un| mi)? (?:monitor|pantalla)"
                                      r"(?: externo| externa| extra| adicional| secundario)?$")),
    ("charger_plug", re.compile(r"^(?:enchufe|enchufo|conecte|conecto|ponga|pongo)(?: el| mi)? (?:cargador|cable de carga)$")),
    ("charger_unplug", re.compile(r"^(?:desenchufe|desenchufo|desconecte|desconecto|quite|quito|saque)(?: el| mi)? (?:cargador|cable de carga)$")),
    ("bluetooth_connect", re.compile(rf"^(?:se )?(?:conecte|conecten|conecto|conectes)(?: mis| los| las| el| la| un| mi| unos)? {_BT_NOUN}(?: (.+))?$")),
    ("bluetooth_disconnect", re.compile(rf"^(?:se )?(?:desconecte|desconecten|desconecto)(?: mis| los| las| el| la| un| mi| unos)? {_BT_NOUN}(?: (.+))?$")),
    ("battery_below", re.compile(r"^(?:la )?bateria (?:baje|este|quede)(?: por debajo)?(?: de| del| a| al)? (\d{1,3})\s*(?:%|por ciento)?$")),
    ("net_up", re.compile(r"^(?:vuelva|regrese|haya) (?:el )?(?:internet|wifi|la conexion|la red)(?: otra vez)?$")),
    ("net_down", re.compile(r"^(?:se )?(?:caiga|cae|corte|pierda|vaya|desconecte) (?:el |la )?(?:internet|wifi|conexion|red)$")),
)


def _trigger_condition(cond):
    """«me conecte al wifi Casa» → ("wifi_connect", "casa"); None si no es un evento que sepa vigilar."""
    for kind, rx in _TR_CONDS:
        m = rx.match(cond)
        if not m:
            continue
        if kind.startswith("bluetooth"):
            noun, name = m.group(1), (m.group(2) or "").strip()
            specific = noun in ("airpods", "buds")
            return kind, (noun if specific else name if name not in ("", "bluetooth") else "")
        return kind, (m.group(1).strip() if m.groups() and m.group(1) else "")
    return None


def _trigger_reply(kind, value, routine, days=None):
    from nova.features import routines as _routines
    try:
        t, new = triggers.create(kind, routine, value, days=days)
    except triggers.TriggerError as e:
        msg = str(e)
        if "ninguna rutina" in msg:
            names = ", ".join(r.name for r in _routines.load()[0]) or "ninguna todavía"
            msg += f" Tus rutinas: {names}."
        return msg
    return ("Listo. " if new else "Ya estaba así. ") + triggers.spoken(t) + (" Di «qué disparadores tengo» para verlos." if new else "")


def _trigger_job(n):
    """Disparadores por voz. → job o None."""
    if len(n.split()) > 24:
        return None
    if _TR_LIST.match(n):
        return lambda say: _say(say, triggers.listing())
    m = _TR_DEL.match(n)
    if m:
        ref = "todos" if m.group(1) else (m.group(2) or "")
        ref = str(_NUMS.get(ref, ref))
        if not ref:
            return lambda say: _say(say, "¿Cuál borro? Dime su número: «borra el disparador 2» (o «todos»). Di «qué disparadores tengo» para ver la lista.")

        def delete(say):
            gone = triggers.delete(ref)
            if not gone:
                return _say(say, "No encontré ese disparador. Di «qué disparadores tengo» para ver los números.")
            return _say(say, f"Borrado: {gone[0]}." if len(gone) == 1 else f"Borré {len(gone)} disparadores.")
        return delete
    m = _TR_PAUSE.match(n)
    if m:
        on = m.group(1) in ("activa", "reactiva", "enciende")
        ref = str(_NUMS.get(m.group(2), m.group(2)))
        return lambda say: _say(say, (("Activado: " if on else "En pausa: ") + d) if (d := triggers.set_enabled(ref, on)) else "No encontré ese disparador.")
    for rx, order in ((_TR_TIME_A, "wr"), (_TR_TIME_B, "rw")):
        m = rx.match(n)
        if m:
            if order == "wr":
                when, at, routine = m.group(1), m.group(2), m.group(3)
            else:
                routine, when, at = m.group(1), m.group(2), m.group(3)
            days = triggers.parse_days(when)
            if days is None:
                continue
            return lambda say: _say(say, _trigger_reply("time", at, routine, days))
    for rx, order in ((_TR_A, "cr"), (_TR_B, "rc")):
        m = rx.match(n)
        if m:
            cond, routine = (m.group(1), m.group(2)) if order == "cr" else (m.group(2), m.group(1))
            parsed = _trigger_condition(cond)
            if parsed:
                return lambda say: _say(say, _trigger_reply(parsed[0], parsed[1], routine))
    return None


def _hit(why, job):
    """Anota en la orden por qué se eligió (se muestra como «⚡ orden local · …» en el chat y en el log): así se ve de dónde sale cada acción."""
    try:
        job.why = why
    except AttributeError:
        pass
    return job


def resolve(text, last_reply=None):
    """→ función job(say) → texto del chat, o None si esto lo decide el modelo. `last_reply()` da lo último que dijo Nova."""
    n = norm(text)
    if not n or len(n.split()) > 14:
        return None
    if _BRIEF.match(n):
        return _hit("resumen del día", lambda say: _say(say, briefing.briefing()))
    tr = _trigger_job(n)
    if tr:
        return _hit("disparador", tr)
    ag = _agenda_job(n)
    if ag:
        return _hit("agenda", ag)
    fj = _focus_job(n)
    if fj:
        return _hit("modo concentración", fj)
    sw = _sys_watch(n)
    if sw:
        return _hit("vigilancia del sistema", sw)
    mem = _memory_job(n)
    if mem:
        return _hit("memoria", mem)
    win = _window_job(n)
    if win:
        return _hit("ventanas", win)
    fl = _files_job(n)
    if fl:
        return _hit("archivos", fl)
    if _CLIP_SHOW.match(n):
        return _hit("portapapeles", _clip_show)
    if _CLIP_PREV.match(n):
        return _hit("recuperar lo anterior del portapapeles", lambda say: _say(say, _clip_prev(2)))
    m = _CLIP_NTH.match(n)
    if m:
        k = _ORD.get(m.group(1)) or int(m.group(1))
        return _hit(f"recuperar el {k} del historial del portapapeles", lambda say: _say(say, _clip_prev(k)))
    if _CLIP_LIST.match(n):
        return _hit("historial del portapapeles", lambda say: _say(say, _clip_list()))
    m = _READ_SCREEN.match(n)
    if m:
        area = "window" if m.group(1) == "ventana" else "screen"
        return _hit("leer la pantalla", lambda say: _read_screen(say, area))
    if _COPY_SCREEN.match(n):
        area = "window" if "ventana" in n else "screen"
        return _hit("copiar la pantalla", lambda say: _say(say, _copy_screen(area)))
    if _COPY_LAST.match(n):
        return _hit("copiar lo último que dije", lambda say: _say(say, _copy_last(last_reply)))
    if _PH_CLIP.match(n):
        return _hit("mandar el portapapeles al celular", lambda say: _say(say, _phone_clip()))
    if _PH_LAST.match(n):
        return _hit("mandar lo último al celular", lambda say: _say(say, _phone_send(last_reply() if last_reply else "", "No tengo nada reciente que mandar.")))
    m = _PH_TEXT.match(n)
    if m:
        body = _orig(text, n, m.start(1))
        return _hit("mandar un texto al celular", lambda say: _say(say, _phone_send(body, "No me dijiste qué mandar.")))
    m = _CITY.match(n)
    if m:
        city = _orig(text, n, m.start(1))
        return _hit("cambiar de ciudad", lambda say: _say(say, _city(city)))
    if _is_weather(n):
        day = "tomorrow" if "manana" in n else "today"
        return _hit("clima", lambda say: _say(say, _weather(day)))
    for action, rx in _MUSIC_CTL:
        if rx.match(n) and playback.active():  # la de Nova o la de tu reproductor; si no suena nada, lo decide el modelo
            return _hit("música: " + action, lambda say, a=action: _say(say, playback.control(a)))
    m = _PLAY.match(n) or _PLAY2.match(n)
    if m and not _NOT_MUSIC.match(m.group(m.lastindex)):
        q = _orig(text, n, m.start(1))
        return _hit("música: poner", lambda say: _say(say, _play(q), pre="Voy a buscarlo."))
    m = _NOTE_LIST.match(n) or _NOTE_LIST2.match(n)
    if m:
        item, lst = _orig(text, n, m.start(1))[:m.end(1) - m.start(1)], m.group(2)
        return _hit("notas", lambda say: _say(say, _note(item, lst)))
    m = _NOTE.match(n)
    if m:
        t = _orig(text, n, m.start(1))
        return _hit("notas", lambda say: _say(say, _note(t, None)))
    return None


def _say(say, reply, pre=None):
    if pre:
        say(pre)
    say(reply)
    return reply


def _weather(day):
    try:
        return briefing.weather_text(day)
    except ValueError as e:
        return str(e).capitalize() + "."
    except Exception:
        return "No pude consultar el clima ahora."


def _clip_show(say):
    try:
        text = clip.read(1200)
    except clip.ClipError as e:
        reply = f"No pude leer el portapapeles: {e}."
        say(reply)
        return reply
    say("En el portapapeles hay: " + (text if len(text) <= 280 else text[:280].rsplit(" ", 1)[0] + "…"))
    return "📋 " + text


def _copy_last(last_reply):
    text = last_reply() if last_reply else ""
    if not text:
        return "No tengo nada reciente que copiar."
    try:
        n = clip.write(text)
    except clip.ClipError as e:
        return f"No pude copiarlo: {e}."
    return f"Copiado al portapapeles ({n} caracteres)."


SPEAK_SCREEN_MAX = 450  # caracteres que se dicen en voz alta; el texto completo queda en el chat (y «copia el texto de la pantalla» lo copia)


def _read_screen(say, area):
    """OCR local (tesseract): la imagen no sale de tu equipo. Se lee en voz alta el principio y el chat lleva todo."""
    r = vision.see("", area, "text")
    if not r.ok:
        return _say(say, r.text)
    text = " ".join(r.text.split())
    if len(text) > SPEAK_SCREEN_MAX:
        cut = text[:SPEAK_SCREEN_MAX]
        spoken = (cut.rsplit(". ", 1)[0] + "." if ". " in cut[SPEAK_SCREEN_MAX // 2:] else cut.rsplit(" ", 1)[0]) + " … Hay más; está en el chat."
    else:
        spoken = text
    say(spoken)
    return "📖 " + r.text


def _copy_screen(area):
    r = vision.see("", area, "text")  # OCR local: la imagen no sale de tu equipo
    if not r.ok:
        return r.text
    try:
        n = clip.write(r.text)
    except clip.ClipError as e:
        return f"No pude copiarlo: {e}."
    return f"Copié el texto {'de la ventana' if area == 'window' else 'de la pantalla'} ({n} caracteres)."


def _phone_send(text, empty_msg):
    if not text:
        return empty_msg
    if not phone.configured():
        return "Aún no configuraste los avisos al celular: ⚙ Ajustes → Celular."
    try:
        phone.send("Nova", text, tags=["speech_balloon"])
    except phone.PhoneError as e:
        return f"No pude mandarlo al celular: {e}."
    return "Enviado al celular."


def _phone_clip():
    try:
        text = clip.read(900)  # con las mismas protecciones: nada de contraseñas ni claves
    except clip.ClipError as e:
        return f"No pude leer el portapapeles: {e}."
    return _phone_send(text, "")


def _city(city):
    try:
        p = briefing.set_city(city)
    except ValueError as e:
        return f"No pude guardar la ciudad: {e}."
    except Exception:
        return "No pude buscar esa ciudad ahora (¿sin conexión?)."
    return f"Listo, tu ciudad es {p['name']}."


def _play(q):
    try:
        return playback.play(q)
    except music.MusicError as e:
        return f"No pude poner eso: {e}."


def _note(text, lst):
    try:
        item, new = notes.add_note(text, lst)
    except ValueError as e:
        return f"No pude anotarlo: {e}."
    where = f" en {item['label']}" if lst else ""
    return f"Anotado: {item['text']}{where}." if new else f"Ya estaba anotado: {item['text']}."
