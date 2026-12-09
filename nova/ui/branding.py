"""El logo de Nova: ícono de la ventana y del menú, instalación en el tema de íconos y pantalla de inicio.

Los archivos están en assets/: logo.svg (con fondo oscuro, es el ícono de la app), mark.svg (solo el dibujo, para ponerlo sobre fondos
oscuros) y icons/<tamaño>.png (se regeneran con scripts/make_icons.py). Con SPLASH=0 en .env no se muestra la pantalla de inicio.
"""
import filecmp
import math
import shutil
import subprocess
import time
from pathlib import Path

from nova.core import config

ASSETS = config.BASE / "assets"
LOGO, MARK, ICONS = ASSETS / "logo.svg", ASSETS / "mark.svg", ASSETS / "icons"
SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
ICON_NAME = "asistente"  # coincide con asistente.desktop y con el app_id de la ventana
SPLASH_SUFFIX = " — iniciando"  # el título de la pantalla de inicio; hyprwin la ignora al buscar la ventana principal
MIN_SPLASH = 1.1  # segundos mínimos a la vista, para que no parpadee


def app_icon():
    """QIcon con el SVG y los PNG (el escritorio elige el tamaño que necesite)."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QIcon
    icon = QIcon()
    if LOGO.exists():
        icon.addFile(str(LOGO))
    for n in SIZES:
        f = ICONS / f"{n}.png"
        if f.exists():
            icon.addFile(str(f), QSize(n, n))
    return icon


def theme_dir(home=None):
    return Path(home or Path.home()) / ".local/share/icons/hicolor"


def _jobs(home=None):
    base = theme_dir(home)
    jobs = [(LOGO, base / "scalable/apps" / f"{ICON_NAME}.svg")] + [(ICONS / f"{n}.png", base / f"{n}x{n}/apps/{ICON_NAME}.png") for n in SIZES]
    # además, una copia suelta en ~/.local/share/icons: Qt (Quickshell, end-4…) y GTK la usan como último recurso aunque no reconozcan el tema
    return jobs + [(ICONS / "256.png", base.parent / f"{ICON_NAME}.png")]


def _refresh_icon_cache(base):
    """GTK se fía de icon-theme.cache sin mirar las carpetas nuevas: con una caché vieja, un ícono recién instalado NO sale en la barra ni en el
    buscador hasta actualizarla. Se actualiza; si no se puede, se borra (GTK funciona igual sin ella)."""
    cache = base / "icon-theme.cache"
    if not cache.exists():
        return "no hay caché (bien)"
    if shutil.which("gtk-update-icon-cache"):
        try:
            if subprocess.run(["gtk-update-icon-cache", "-q", "-f", "-i", str(base)], capture_output=True, timeout=10).returncode == 0:
                return "caché actualizada"
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        cache.unlink()
        return "caché vieja borrada (GTK funciona sin ella)"
    except OSError:
        return "no pude actualizar la caché de íconos"


def _cache_is_stale(base):
    """¿Hay una icon-theme.cache más vieja que nuestros íconos? (GTK la usaría y no vería el ícono de Nova.)"""
    try:
        cache = base / "icon-theme.cache"
        if not cache.exists():
            return False
        # GTK compara la caché con la fecha de las CARPETAS del tema (las de los archivos copiados conservan la fecha original, no sirven)
        mine = [d.parent.stat().st_mtime for _, d in _jobs(base.parents[3]) if d.exists()]
        return bool(mine) and cache.stat().st_mtime < max(mine)
    except OSError:
        return False


def refresh_desktop(home=None):
    """Avisa a los lanzadores de que cambió ~/.local/share/applications (algunos guardan una lista propia)."""
    apps = Path(home or Path.home()) / ".local/share/applications"
    if apps.is_dir() and shutil.which("update-desktop-database"):
        try:
            subprocess.run(["update-desktop-database", "-q", str(apps)], capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass


def install_icons(home=None, force=False):
    """Copia el logo al tema de íconos del usuario (~/.local/share/icons/hicolor): de ahí lo toman el buscador de aplicaciones (Super) y la
    barra de tareas, que lo buscan por el nombre «asistente». Idempotente (solo copia lo que falta o cambió; `force` copia todo).
    Devuelve cuántos archivos tocó."""
    changed = 0
    for src, dst in _jobs(home):
        try:
            if not src.exists() or (not force and dst.exists() and filecmp.cmp(src, dst, shallow=False)):
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            changed += 1
        except OSError:
            pass
    base = theme_dir(home)
    if changed or _cache_is_stale(base):  # también si los íconos ya estaban (instalados por una versión anterior) pero la caché de GTK no los conoce
        note = _refresh_icon_cache(base)
        if not note.startswith("no hay"):
            _state["cache"] = note
    return changed


_state = {"cache": ""}


def status(home=None):
    """Qué hay instalado ahora: archivos del ícono, asistente.desktop y su línea Icon=."""
    have = [str(d) for s, d in _jobs(home) if d.exists()]
    missing = [str(d) for s, d in _jobs(home) if s.exists() and not d.exists()]
    desk = Path(home or Path.home()) / ".local/share/applications/asistente.desktop"
    icon_line = None
    if desk.exists():
        try:
            icon_line = next((ln for ln in desk.read_text().splitlines() if ln.startswith("Icon=")), None)
        except OSError:
            pass
    cache = theme_dir(home) / "icon-theme.cache"
    return {"have": have, "missing": missing, "desktop": desk if desk.exists() else None, "icon_line": icon_line, "cache": cache.exists()}


SHELLS = ("qs", "quickshell", "waybar", "ags", "hyprpanel")


def shell_restart_hints(proc="/proc"):
    """Barras/shells en marcha (Quickshell de end-4, waybar…) con el comando exacto para reiniciarlos: guardan su lista de íconos y de aplicaciones
    al arrancar, así que un ícono recién instalado no lo ven hasta que se reinician."""
    import os
    import shlex
    out, seen = [], set()
    try:
        entries = sorted(os.listdir(proc))
    except OSError:
        return out
    for pid in entries:
        if not pid.isdigit():
            continue
        try:
            comm = Path(proc, pid, "comm").read_text().strip()
            if comm not in SHELLS:
                continue
            argv = [a for a in Path(proc, pid, "cmdline").read_bytes().decode("utf-8", "replace").split("\0") if a]
        except OSError:
            continue
        cmd = " ".join(shlex.quote(a) for a in argv) or comm
        if cmd not in seen:
            seen.add(cmd)
            out.append(f"pkill -x {comm}; {cmd} & disown")
    return out


TIPS = (
    "Cierra Nova y vuelve a abrirla (la barra y el buscador leen el ícono al abrir la ventana).",
    "La barra de tareas busca el ícono por el nombre de la ventana, que es «asistente»: con Nova abierta, `hyprctl clients | grep -i class` debe mostrarlo.",
    "Si tu buscador no muestra ningún ícono, actívalos: rofi -show drun -show-icons · wofi --show drun --allow-images · fuzzel: icons-enabled=yes.",
    "Si tu barra no los muestra: waybar → \"wlr/taskbar\": {\"format\": \"{icon}\", \"icon-theme\": \"<tu tema de íconos>\"}.",
    "Si sigue sin salir en alguno: ./run.sh --icon --absolute (usa la ruta del archivo en vez del nombre del ícono).",
)


def repair(absolute=False, home=None):
    """Reinstala el ícono y asistente.desktop desde cero y devuelve el informe (líneas) con lo que quedó y qué probar. Es lo que hace ./run.sh --icon."""
    from nova.core import services
    n = install_icons(home, force=True)
    services.ensure_desktop_entry(force=True, absolute=absolute, home=home)
    refresh_desktop(home)
    st = status(home)
    lines = ["Ícono de Nova (barra de tareas y buscador de aplicaciones)",
             f"  {'✔' if not st['missing'] else '✘'} {len(st['have'])} archivos de ícono en {theme_dir(home).parent} ({n} copiados ahora)",
             f"  {'✔' if st['icon_line'] else '✘'} {st['desktop'] or 'asistente.desktop (no existe)'}  →  {st['icon_line'] or 'sin línea Icon='}",
             f"  · Caché de íconos: {_state['cache'] or ('hay una caché' if st['cache'] else 'no hay caché (bien)')}",
             "", "Ahora:"]
    hints = shell_restart_hints()
    if hints:
        names = ", ".join(h.split(";")[0].replace("pkill -x ", "") for h in hints)
        lines += [f"  ★) Tu barra/buscador ({names}) guarda la lista de íconos al arrancar: hasta que se reinicie no verá el de Nova. Reiníciala con:"]
        lines += [f"        {h}" for h in hints]
    return lines + [f"  {i}) {t}" for i, t in enumerate(TIPS, 1)]


def _splash_class():
    from PySide6.QtCore import QRectF, Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtWidgets import QWidget

    class Splash(QWidget):
        """Tarjeta oscura con el logo flotando, el nombre y una barra de carga: el mismo estilo que la ventana de Nova."""
        W, H = 360, 330

        def __init__(self):
            super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.setWindowTitle(config.NAME + SPLASH_SUFFIX)
            self.setFixedSize(self.W, self.H)  # tamaño fijo: Hyprland y otros escritorios la dejan flotando y centrada
            self.mark = QSvgRenderer(str(MARK))
            self.status, self.t0, self.closing, self.t_close, self.done = "Despertando…", time.time(), False, 0.0, False
            self.alpha = 0.0  # el fundido se pinta dentro: Wayland no admite setWindowOpacity
            scr = QGuiApplication.primaryScreen()
            if scr:
                g = scr.availableGeometry()
                self.move(g.center().x() - self.W // 2, g.center().y() - self.H // 2)
            self.timer = QTimer(self)
            self.timer.timeout.connect(self._tick)
            self.timer.start(16)

        def set_status(self, text):
            self.status = text
            self.update()

        def finish(self, min_seconds=MIN_SPLASH):
            """Se despide con un fundido, pero no antes de `min_seconds` desde que apareció."""
            if self.closing:
                return
            self.closing = True
            self.t_close = max(time.time(), self.t0 + min_seconds)

        def _tick(self):
            now = time.time()
            if self.closing and now >= self.t_close:
                k = 1.0 - (now - self.t_close) / 0.25
                if k <= 0:
                    self.timer.stop()
                    self.done = True
                    self.close()
                    return
                self.alpha = k
            elif now - self.t0 < 0.2:
                self.alpha = min(1.0, (now - self.t0) / 0.2)
            else:
                self.alpha = 1.0
            self.update()

        def paintEvent(self, _):
            t = time.time() - self.t0
            p = QPainter(self)
            p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
            p.setOpacity(self.alpha)
            card = QRectF(6, 6, self.W - 12, self.H - 12)
            path = QPainterPath()
            path.addRoundedRect(card, 28, 28)
            p.fillPath(path, QColor("#1e1e2e"))
            p.setPen(QPen(QColor("#45475a"), 1.2))
            p.drawPath(path)
            # resplandor suave detrás del logo, que respira
            cx, cy = self.W / 2, 128
            glow = QRadialGradient(cx, cy, 120)
            a = int(46 + 16 * math.sin(t * 2.2))
            glow.setColorAt(0, QColor(137, 180, 250, a))
            glow.setColorAt(1, QColor(137, 180, 250, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QRectF(cx - 120, cy - 120, 240, 240))
            # el personaje flota un poco
            size, bob = 136, 4 * math.sin(t * 2.0)
            self.mark.render(p, QRectF(cx - size / 2, cy - size / 2 + bob, size, size))
            # nombre y estado
            p.setPen(QColor("#cdd6f4"))
            f = QFont()
            f.setPointSize(23)
            f.setWeight(QFont.DemiBold)
            f.setLetterSpacing(QFont.AbsoluteSpacing, 3)
            p.setFont(f)
            p.drawText(QRectF(0, 206, self.W, 38), Qt.AlignHCenter | Qt.AlignVCenter, config.NAME)
            p.setPen(QColor("#a6adc8"))
            f2 = QFont()
            f2.setPointSize(10)
            p.setFont(f2)
            p.drawText(QRectF(0, 244, self.W, 22), Qt.AlignHCenter | Qt.AlignVCenter, self.status)
            # barra de carga indeterminada con los colores del logo
            bar = QRectF(self.W / 2 - 70, 278, 140, 5)
            bp = QPainterPath()
            bp.addRoundedRect(bar, 2.5, 2.5)
            p.fillPath(bp, QColor("#313244"))
            p.save()
            p.setClipPath(bp)
            w = 52
            x = bar.left() - w + (bar.width() + w) * ((t * 0.9) % 1.0)
            g = QLinearGradient(x, 0, x + w, 0)
            g.setColorAt(0, QColor("#89b4fa"))
            g.setColorAt(1, QColor("#cba6f7"))
            p.fillRect(QRectF(x, bar.top(), w, bar.height()), g)
            p.restore()
            p.end()

    return Splash


def show_splash(app=None):
    """Muestra la pantalla de inicio y la devuelve (o None si SPLASH=0). Llama a splash.finish() cuando la ventana esté lista."""
    if config.SPLASH != "1":
        return None
    try:
        s = _splash_class()()
        s.show()
        if app is not None:
            app.processEvents()
        return s
    except Exception as e:  # un adorno nunca debe impedir que Nova arranque
        print(f"[logo] no pude mostrar la pantalla de inicio: {type(e).__name__}: {e}")
        return None
