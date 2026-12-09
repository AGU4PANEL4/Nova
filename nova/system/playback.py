"""Dónde suena la música que pides y cómo se controla, sin que importe quién la reproduce.

· Si elegiste tu reproductor (⚙ Ajustes → Música), «pon música» y «pon <canción>» suenan AHÍ: se abre si estaba cerrado. Sin nombrar una canción
  se le da al play de lo tuyo; con una canción se intenta pasarle la canción por MPRIS (enlace de YouTube Music, y si no el audio directo). Si tu
  reproductor no puede, se usa el reproductor interno de Nova (yt-dlp + mpv) y se DICE, para que no suene «en ningún sitio».
· Pausa, siguiente, anterior, parar y «qué suena» actúan sobre lo que esté SONANDO. Un mpv interno que quedó en pausa o abandonado ya no le
  quita la orden a tu reproductor: si nada suena, manda el tuyo y el mpv huérfano se cierra.
"""
import shutil
import subprocess
import time

from nova.system import music, players


def _pc(args, timeout=5.0):
    """playerctl → texto, o None si falla (sin reproductores, no responde…)."""
    try:
        r = subprocess.run(["playerctl", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return (r.stdout or "").strip() if r.returncode == 0 else None


def active():
    """¿Hay algo que controlar? La música de Nova o algún reproductor abierto."""
    return music.is_running() or (bool(shutil.which("playerctl")) and bool(_pc(["-l"])))


def drop_orphan():
    """Cierra el mpv interno (p. ej. uno en pausa que quedó de antes) cuando manda tu reproductor, para que no haya dos «músicas»."""
    if music.is_running():
        music.stop()


def route():
    """A quién le toca la orden: «nova» (mpv interno), «mpris» (tu reproductor / el que suene) o «both» (suenan los dos)."""
    if not music.is_running():
        return "mpris"
    if not shutil.which("playerctl"):
        return "nova"
    args = players.mpris_args()                      # solo si el que elegiste está abierto
    st = _pc([*args, "status"])                      # sin elegido: el reproductor que haya
    other = st == "Playing"
    mpv = music.status_line().startswith("Playing")
    if mpv and other:
        return "both"
    if mpv:
        return "nova"
    if other:
        return "mpris"
    return "mpris" if args else "nova"               # nada suena: manda tu reproductor elegido (si está abierto); si no, el interno como siempre


def _now(target):
    st = _pc([*target, "status"])
    if not st or st == "Stopped":
        return "No está sonando nada."
    meta = _pc([*target, "metadata", "--format", "{{artist}} - {{title}}"]) or ""
    meta = meta.strip(" -")
    return f"{'Suena' if st == 'Playing' else 'En pausa'}: {meta}." if meta else ("Suena." if st == "Playing" else "En pausa.")


def control(action):
    """pause | resume | stop | next | previous | now → texto para decir."""
    r = route()
    if r == "nova":
        return music.control(action)
    if r == "both":  # suenan los dos: pausar o parar silencia ambos; lo demás va al que Nova puso en marcha
        if action in ("pause", "stop"):
            _pc([*players.mpris_args(), "pause" if action == "pause" else "stop"])
        return music.control(action)
    if not shutil.which("playerctl"):
        return "No hay música sonando."
    if not _pc(["-l"]):
        return "No hay ningún reproductor abierto."
    if action != "now":
        drop_orphan()                                # manda tu reproductor: el mpv que esté en pausa se quita de en medio
    target = players.mpris_args()  # el tuyo si está abierto; si no, el que suene
    if action == "now":
        return _now(target)
    cmd = {"pause": "pause", "resume": "play", "stop": "stop", "next": "next", "previous": "previous"}.get(action)
    if cmd is None:
        return "No entiendo esa orden de música."
    if _pc([*target, cmd]) is None:
        return "No pude controlar el reproductor."
    if action in ("next", "previous"):
        time.sleep(0.8)
        return _now(target)
    return {"pause": "En pausa.", "resume": "Sigue la música.", "stop": "Música detenida."}[action]


def _stream(query):
    """(título, id del vídeo, enlace de audio) de la mejor coincidencia en YouTube, o None."""
    if not shutil.which("yt-dlp"):
        return None
    try:
        r = subprocess.run(["yt-dlp", "--no-playlist", "-f", "bestaudio/best", "--print", "%(title)s\t%(id)s\t%(url)s", f"ytsearch1:{music.clean_query(query)}"],
                           capture_output=True, text=True, timeout=40)
    except (OSError, subprocess.SubprocessError, music.MusicError):
        return None
    for line in (r.stdout or "").splitlines():
        parts = line.split("\t")
        if r.returncode == 0 and len(parts) == 3 and parts[1] and parts[2].startswith("http"):
            return parts[0], parts[1], parts[2]
    return None


def _title(target):
    return (_pc([*target, "metadata", "--format", "{{title}}"]) or "").strip()


def _play_in_player(c, query):
    """(ok, texto) intentando que suene en el reproductor elegido."""
    label = c["label"]
    if not shutil.which("playerctl"):
        return False, f"No puedo controlar {label} sin playerctl."
    target = players.ensure_open()
    if not target:
        return False, f"No pude abrir {label}."
    if players.is_generic_query(query):
        drop_orphan()
        _pc([*target, "play"])
        return True, f"Listo, {label} está reproduciendo."
    found = _stream(query)
    if not found:
        return False, f"{label} no deja buscar canciones desde fuera."
    title, vid, url = found
    before = _title(target)
    for uri in (f"https://music.youtube.com/watch?v={vid}", url):  # primero el enlace de YouTube Music; si no, el audio directo (VLC…)
        _pc([*target, "open", uri])
        for _ in range(5):
            time.sleep(0.6)
            if _pc([*target, "status"]) == "Playing" and _title(target) not in ("", before):
                drop_orphan()
                return True, f"Reproduciendo {title} en {label}."
    return False, f"{label} no acepta que le mande canciones desde fuera."


def play(query):
    """Pone música donde corresponde → texto para decir. Lanza music.MusicError si no se pudo de ningún modo."""
    q = (query or "").strip()
    c = players.chosen()
    note = ""
    if c:
        ok, msg = _play_in_player(c, q)
        if ok:
            return msg
        note = msg + " Lo pongo en el reproductor interno de Nova. "
        if shutil.which("playerctl") and _pc([*players.mpris_args(), "status"]) == "Playing":
            _pc([*players.mpris_args(), "pause"])  # no se mezclan dos músicas
    if players.is_generic_query(q):
        raise music.MusicError("dime qué canción, artista o álbum quieres")
    return f"{note}Reproduciendo {music.play(q)}.".strip()
