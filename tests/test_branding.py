"""El logo: archivos, ícono instalado en el menú, .desktop con Icon= y pantalla de inicio."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.core import config, services
from nova.system import hyprwin
from nova.ui import branding

ROOT = Path(__file__).resolve().parent.parent


class Home(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.old = os.environ.get("HOME")
        os.environ["HOME"] = self.tmp.name
        self.addCleanup(lambda: os.environ.__setitem__("HOME", self.old) if self.old else os.environ.pop("HOME", None))


class Assets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_svgs_are_valid_and_use_the_app_palette(self):
        from PySide6.QtSvg import QSvgRenderer
        for f in (branding.LOGO, branding.MARK):
            self.assertTrue(QSvgRenderer(str(f)).isValid(), f)
        text = branding.LOGO.read_text()
        for color in ("#1e1e2e", "#89b4fa", "#cba6f7"):                              # el fondo, el azul del personaje y el malva de las manos
            self.assertIn(color, text)
        self.assertNotIn("<rect", branding.MARK.read_text())                           # el «mark» no lleva fondo

    def test_every_png_size_exists_with_the_right_dimensions(self):
        from PySide6.QtGui import QImage
        for n in branding.SIZES:
            img = QImage(str(branding.ICONS / f"{n}.png"))
            self.assertEqual((img.width(), img.height()), (n, n), n)
            self.assertTrue(img.hasAlphaChannel())

    def test_png_corners_are_transparent_so_the_rounded_tile_shows(self):
        from PySide6.QtGui import QImage
        img = QImage(str(branding.ICONS / "256.png"))
        self.assertEqual(img.pixelColor(0, 0).alpha(), 0)
        self.assertGreater(img.pixelColor(128, 8).alpha(), 200)

    def test_app_icon_has_the_sizes_the_desktop_asks_for(self):
        from PySide6.QtCore import QSize
        icon = branding.app_icon()
        self.assertFalse(icon.isNull())
        self.assertFalse(icon.pixmap(QSize(64, 64)).isNull())

    def test_make_icons_script_regenerates_the_same_sizes(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("make_icons", ROOT / "scripts/make_icons.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        img = mod.render(branding.LOGO, 48)
        self.assertEqual((img.width(), img.height()), (48, 48))


class Installing(Home):
    def test_icons_are_copied_into_the_user_theme_and_the_second_run_does_nothing(self):
        n = branding.install_icons()
        self.assertEqual(n, len(branding.SIZES) + 2)                                   # el SVG, un PNG por tamaño y la copia suelta
        base = self.home / ".local/share/icons/hicolor"
        self.assertTrue((base / "scalable/apps/asistente.svg").exists())
        self.assertTrue((base / "64x64/apps/asistente.png").exists())
        self.assertEqual(branding.install_icons(), 0)                                  # idempotente
        (base / "64x64/apps/asistente.png").write_bytes(b"roto")
        self.assertEqual(branding.install_icons(), 1)                                  # repara lo que cambió

    def test_desktop_entry_has_the_icon_and_is_created_once(self):
        services.ensure_desktop_entry()
        desk = self.home / ".local/share/applications/asistente.desktop"
        text = desk.read_text()
        self.assertIn("Icon=asistente", text)
        self.assertIn("StartupWMClass=asistente", text)
        services.ensure_desktop_entry()
        self.assertEqual(desk.read_text().count("Icon="), 1)
        self.assertTrue((self.home / ".local/share/icons/hicolor/scalable/apps/asistente.svg").exists())

    def test_an_old_desktop_entry_gets_only_the_icon_line(self):
        desk = self.home / ".local/share/applications/asistente.desktop"
        desk.parent.mkdir(parents=True)
        old = "[Desktop Entry]\nType=Application\nName=Nova\nExec=/mi/ruta/run.sh\nTerminal=false\nStartupWMClass=asistente\n"
        desk.write_text(old)
        services.ensure_desktop_entry()
        self.assertEqual(desk.read_text(), old + "Icon=asistente\n")                    # lo demás (tu Exec, por ejemplo) no se toca

    def test_install_script_shows_the_logo_and_installs_the_icon(self):
        text = (ROOT / "install.sh").read_text()
        self.assertIn("banner()", text)
        self.assertIn("ensure_desktop_entry", text)
        self.assertEqual(subprocess.run(["bash", "-n", str(ROOT / "install.sh")]).returncode, 0)
        out = subprocess.run(["bash", "-c", f'source <(sed -n "/^banner() {{/,/^}}/p" {ROOT / "install.sh"}); banner'], capture_output=True, text=True).stdout
        self.assertIn("N O V A", out)
        self.assertNotIn("\x1b", out)                                                  # sin colores si no es una terminal


class TaskbarAndLauncher(Home):
    """Que el ícono salga de verdad en la barra de tareas y en el buscador (Super): nombre correcto, caché de GTK, reparación."""

    def test_icon_name_matches_the_window_app_id_and_the_desktop_file(self):
        self.assertEqual(branding.ICON_NAME, "asistente")
        text = (ROOT / "main.py").read_text()
        self.assertIn('setDesktopFileName("asistente")', text)                         # app_id = nombre del .desktop = nombre del ícono

    def test_stale_gtk_cache_is_removed_when_it_cannot_be_updated(self):
        cache = self.home / ".local/share/icons/hicolor/icon-theme.cache"
        cache.parent.mkdir(parents=True)
        cache.write_text("vieja")
        saved = branding.shutil.which
        branding.shutil.which = lambda c: None                                          # sin gtk-update-icon-cache
        self.addCleanup(setattr, branding.shutil, "which", saved)
        branding.install_icons()
        self.assertFalse(cache.exists())                                               # con la caché vieja, GTK ignoraría el ícono nuevo
        self.assertIn("borrada", branding._state["cache"])

    def test_stale_gtk_cache_is_updated_when_the_tool_exists(self):
        cache = self.home / ".local/share/icons/hicolor/icon-theme.cache"
        cache.parent.mkdir(parents=True)
        cache.write_text("vieja")
        calls = []
        saved = (branding.shutil.which, branding.subprocess.run)
        branding.shutil.which = lambda c: "/usr/bin/" + c
        branding.subprocess.run = lambda cmd, **k: (calls.append(cmd), subprocess.CompletedProcess(cmd, 0))[1]
        self.addCleanup(lambda: (setattr(branding.shutil, "which", saved[0]), setattr(branding.subprocess, "run", saved[1])))
        branding.install_icons()
        self.assertTrue(cache.exists())
        self.assertIn(["gtk-update-icon-cache", "-q", "-f", "-i", str(cache.parent)], calls)   # -i: sin index.theme propio

    def test_a_stale_cache_is_fixed_even_when_the_icons_were_already_installed(self):
        branding.install_icons()                                                       # una versión anterior ya los había copiado
        cache = self.home / ".local/share/icons/hicolor/icon-theme.cache"
        cache.write_text("vieja")
        old = time.time() - 3600
        os.utime(cache, (old, old))                                                    # y la caché es anterior a ellos
        saved = branding.shutil.which
        branding.shutil.which = lambda c: None
        self.addCleanup(setattr, branding.shutil, "which", saved)
        self.assertEqual(branding.install_icons(), 0)                                  # nada que copiar…
        self.assertFalse(cache.exists())                                               # …pero la caché vieja ya no estorba

    def test_a_fresh_cache_is_left_alone(self):
        branding.install_icons()
        cache = self.home / ".local/share/icons/hicolor/icon-theme.cache"
        cache.write_text("al día")
        branding.install_icons()
        self.assertTrue(cache.exists())

    def test_a_loose_copy_is_installed_for_launchers_that_do_not_read_the_theme(self):
        branding.install_icons()
        loose = self.home / ".local/share/icons/asistente.png"                         # Qt y GTK lo usan como último recurso
        self.assertTrue(loose.is_file())
        from PySide6.QtGui import QImage
        self.assertEqual(QImage(str(loose)).width(), 256)

    def test_it_finds_the_running_shell_and_gives_the_exact_restart_command(self):
        proc = self.home / "proc"
        for pid, comm, argv in (("101", "qs", ["qs", "-c", "ii"]), ("102", "bash", ["bash"]), ("103", "waybar", ["waybar", "-c", "/home/a b/conf"])):
            (proc / pid).mkdir(parents=True)
            (proc / pid / "comm").write_text(comm)
            (proc / pid / "cmdline").write_bytes(("\0".join(argv) + "\0").encode())
        (proc / "self").mkdir()
        hints = branding.shell_restart_hints(str(proc))
        self.assertEqual(hints, ["pkill -x qs; qs -c ii & disown", "pkill -x waybar; waybar -c '/home/a b/conf' & disown"])   # solo barras/shells; con comillas si hace falta
        self.assertEqual(branding.shell_restart_hints(str(self.home / "no-existe")), [])

    def test_repair_tells_you_to_restart_your_shell_when_it_is_running(self):
        saved = branding.shell_restart_hints
        branding.shell_restart_hints = lambda proc="/proc": ["pkill -x qs; qs -c ii & disown"]
        self.addCleanup(setattr, branding, "shell_restart_hints", saved)
        text = "\n".join(branding.repair())
        self.assertIn("pkill -x qs; qs -c ii & disown", text)
        self.assertIn("guarda la lista de íconos al arrancar", text)

    def test_force_copies_everything_again(self):
        branding.install_icons()
        self.assertEqual(branding.install_icons(), 0)
        self.assertEqual(branding.install_icons(force=True), len(branding.SIZES) + 2)

    def test_status_reports_missing_then_complete(self):
        st = branding.status()
        self.assertEqual((len(st["have"]), st["desktop"], st["icon_line"]), (0, None, None))
        self.assertTrue(st["missing"])
        services.ensure_desktop_entry()
        st = branding.status()
        self.assertEqual((st["missing"], st["icon_line"]), ([], "Icon=asistente"))

    def test_new_desktop_file_is_searchable_by_name_and_keywords(self):
        services.ensure_desktop_entry()
        text = (self.home / ".local/share/applications/asistente.desktop").read_text()
        for line in ("Name=Nova", "GenericName=Asistente de voz", "Keywords=asistente;voz;ia;nova;", "Terminal=false"):
            self.assertIn(line, text)

    def test_repair_rewrites_the_icon_line_but_normal_start_respects_a_custom_one(self):
        desk = self.home / ".local/share/applications/asistente.desktop"
        desk.parent.mkdir(parents=True)
        desk.write_text("[Desktop Entry]\nType=Application\nName=Nova\nExec=/x/run.sh\nIcon=mi-icono\n")
        services.ensure_desktop_entry()
        self.assertIn("Icon=mi-icono", desk.read_text())                                # arrancar normal no pisa lo tuyo
        services.ensure_desktop_entry(force=True)
        self.assertIn("Icon=asistente", desk.read_text())                               # --icon sí lo repara
        self.assertNotIn("mi-icono", desk.read_text())
        self.assertIn("Exec=/x/run.sh", desk.read_text())

    def test_absolute_icon_points_to_the_png_inside_the_project(self):
        services.ensure_desktop_entry(force=True, absolute=True)
        line = branding.status()["icon_line"]
        self.assertEqual(line, f"Icon={branding.ICONS / '256.png'}")
        self.assertTrue(Path(line[5:]).is_file())

    def test_repair_report_is_idempotent_and_gives_next_steps(self):
        first = branding.repair()
        again = branding.repair()
        self.assertTrue(first[1].startswith("  ✔"))
        self.assertTrue(again[2].startswith("  ✔"))
        text = "\n".join(first)
        for hint in ("hyprctl clients", "-show-icons", "wlr/taskbar", "--icon --absolute"):
            self.assertIn(hint, text)

    def test_main_has_the_icon_flags_and_doctor_checks_the_icon(self):
        text = (ROOT / "main.py").read_text()
        self.assertIn('"--icon"', text)
        self.assertIn('"--absolute"', text)
        from nova.core import doctor
        d = doctor.Doc()
        doctor.icono(d)
        self.assertGreaterEqual(d.n[doctor.WARN], 1)                                    # recién empezado: nada instalado todavía
        services.ensure_desktop_entry()
        d2 = doctor.Doc()
        doctor.icono(d2)
        self.assertEqual(d2.n[doctor.WARN], 0)


class Splash(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def spin(self, until, secs=3):
        end = time.time() + secs
        while time.time() < end and not until():
            self.app.processEvents()
            time.sleep(0.01)
        return until()

    def setUp(self):
        self.saved = config.SPLASH
        self.addCleanup(setattr, config, "SPLASH", self.saved)

    def test_disabled_with_splash_zero(self):
        config.SPLASH = "0"
        self.assertIsNone(branding.show_splash(self.app))

    def test_shows_a_titled_card_paints_and_fades_out_after_the_minimum_time(self):
        config.SPLASH = "1"
        s = branding.show_splash(self.app)
        self.addCleanup(s.close)
        self.assertTrue(s.isVisible())
        self.assertTrue(s.windowTitle().endswith(branding.SPLASH_SUFFIX))
        self.assertEqual((s.width(), s.height()), (s.W, s.H))                          # tamaño fijo: los escritorios la dejan flotando
        s.set_status("Preparando la voz…")
        img = s.grab().toImage()
        self.assertFalse(img.isNull())
        s.finish(min_seconds=0.4)
        self.assertTrue(self.spin(lambda: s.done))
        self.assertGreaterEqual(time.time() - s.t0, 0.4)                               # no se fue antes del mínimo
        self.assertFalse(s.isVisible())

    def test_a_failing_splash_never_blocks_startup(self):
        config.SPLASH = "1"
        saved = branding._splash_class
        branding._splash_class = lambda: (_ for _ in ()).throw(RuntimeError("sin pantalla"))
        self.addCleanup(setattr, branding, "_splash_class", saved)
        self.assertIsNone(branding.show_splash(self.app))


class MiniModeIgnoresTheSplash(unittest.TestCase):
    def test_match_picks_the_main_window_even_if_the_splash_shares_pid_and_class(self):
        pid = os.getpid()
        splash = {"pid": pid, "class": "asistente", "title": config.NAME + branding.SPLASH_SUFFIX, "address": "0x1"}
        main = {"pid": pid, "class": "asistente", "title": config.NAME, "address": "0x2"}
        self.assertEqual(hyprwin._match([splash, main])["address"], "0x2")
        self.assertIsNone(hyprwin._match([splash]))


class Startup(unittest.TestCase):
    def test_main_sets_the_icon_and_shows_the_splash_before_building_the_engine(self):
        text = (ROOT / "main.py").read_text()
        self.assertLess(text.index("show_splash"), text.index("Engine(assistant"))
        self.assertIn("setWindowIcon", text)
        self.assertIn("splash.finish()", text)


if __name__ == "__main__":
    unittest.main()
