#!/usr/bin/env python3
"""Prueba las herramientas de Android (firma y preparación) con las plantillas de Flutter. Ejecútalo con:  python3 tool/test_tools.py"""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import prepare_android as prep  # noqa: E402
import setup_signing as sig  # noqa: E402

KTS = '''plugins {
    id("com.android.application")
    id("kotlin-android")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

android {
    namespace = "com.example.nova_phone"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_11
        targetCompatibility = JavaVersion.VERSION_11
    }

    defaultConfig {
        applicationId = "com.example.nova_phone"
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    buildTypes {
        release {
            // TODO: Add your own signing config for the release build.
            // Signing with the debug keys for now, so `flutter run --release` works.
            signingConfig = signingConfigs.getByName("debug")
        }
    }
}

flutter {
    source = "../.."
}
'''

GROOVY = '''plugins {
    id "com.android.application"
    id "kotlin-android"
    id "dev.flutter.flutter-gradle-plugin"
}

android {
    namespace "com.example.nova_phone"
    compileSdk flutter.compileSdkVersion

    defaultConfig {
        applicationId "com.example.nova_phone"
        versionCode flutter.versionCode
        versionName flutter.versionName
    }

    buildTypes {
        release {
            // TODO: Add your own signing config for the release build.
            signingConfig signingConfigs.debug
        }
    }
}

flutter {
    source "../.."
}
'''


def balanced(text):
    return text.count("{") == text.count("}")


class Gradle(unittest.TestCase):
    def test_kotlin(self):
        out = sig.patch_gradle(KTS, True)
        self.assertTrue(out.startswith("import java.io.FileInputStream\nimport java.util.Properties\n"))
        self.assertIn('rootProject.file("key.properties")', out)
        self.assertIn('create("release")', out)
        self.assertIn('storeFile = file(keystoreProperties["storeFile"] as String)', out)
        self.assertIn(sig.KTS_LINE, out)
        self.assertNotIn('signingConfig = signingConfigs.getByName("debug")\n', out.replace(sig.KTS_LINE, ""))
        self.assertTrue(balanced(out))
        # el orden importa: las propiedades antes de android, y los signingConfigs antes de buildTypes
        self.assertLess(out.index("val keystoreProperties"), out.index("\nandroid {"))
        self.assertLess(out.index("signingConfigs {"), out.index("buildTypes {"))
        self.assertIn("// TODO: Add your own signing config", out)                  # no se lleva por delante lo demás

    def test_groovy(self):
        out = sig.patch_gradle(GROOVY, False)
        self.assertNotIn("import java", out)
        self.assertIn("def keystoreProperties = new Properties()", out)
        self.assertIn("storeFile file(keystoreProperties['storeFile'])", out)
        self.assertIn(sig.GROOVY_LINE, out)
        self.assertNotIn("signingConfig signingConfigs.debug", out)
        self.assertTrue(balanced(out))
        self.assertLess(out.index("signingConfigs {"), out.index("buildTypes {"))

    def test_es_idempotente(self):
        for src, kts in ((KTS, True), (GROOVY, False)):
            once = sig.patch_gradle(src, kts)
            self.assertEqual(sig.patch_gradle(once, kts), once)

    def test_release_sin_linea_de_firma(self):
        src = KTS.replace('''            // TODO: Add your own signing config for the release build.
            // Signing with the debug keys for now, so `flutter run --release` works.
            signingConfig = signingConfigs.getByName("debug")
''', "            isMinifyEnabled = false\n")
        out = sig.patch_gradle(src, True)
        self.assertIn(sig.KTS_LINE, out)
        self.assertIn("isMinifyEnabled = false", out)
        self.assertTrue(balanced(out))

    def test_sin_bloques_esperados(self):
        with self.assertRaises(SystemExit):
            sig.patch_gradle("plugins { }\n", True)
        with self.assertRaises(SystemExit):
            sig.patch_gradle("android {\n}\n", True)

    def test_convive_con_prepare_android_en_cualquier_orden(self):
        a = prep.patch_gradle(sig.patch_gradle(KTS, True), True)
        b = sig.patch_gradle(prep.patch_gradle(KTS, True), True)
        for out in (a, b):
            self.assertIn("isCoreLibraryDesugaringEnabled = true", out)
            self.assertIn("compileSdk = 37", out)
            self.assertIn(sig.KTS_LINE, out)
            self.assertTrue(balanced(out))
        self.assertEqual(prep.patch_gradle(a, True), a)


class Llave(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, self.old)
        Path("android/app").mkdir(parents=True)
        Path("android/app/build.gradle.kts").write_text(KTS)

    def test_crea_la_llave_y_key_properties(self):
        pw = sig.make_keystore()
        self.assertTrue(sig.KEYSTORE.exists())
        self.assertEqual(oct(os.stat(sig.KEYSTORE).st_mode & 0o777), "0o600")
        self.assertEqual(oct(os.stat(sig.PROPS).st_mode & 0o777), "0o600")
        props = sig.read_props()
        self.assertEqual((props["storePassword"], props["keyPassword"], props["keyAlias"], props["storeFile"]), (pw, pw, "nova", "nova-release.jks"))
        self.assertGreaterEqual(len(pw), 20)
        # keytool la abre con esa contraseña y el alias
        r = subprocess.run(["keytool", "-list", "-keystore", str(sig.KEYSTORE), "-storepass", pw, "-alias", "nova"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_nunca_pisa_una_llave_existente(self):
        sig.make_keystore()
        before = sig.KEYSTORE.read_bytes()
        with self.assertRaises(SystemExit) as cm:
            sig.make_keystore()
        self.assertIn("no la toco", str(cm.exception))
        self.assertEqual(sig.KEYSTORE.read_bytes(), before)

    def test_sin_java_lo_explica(self):
        with self.assertRaises(SystemExit) as cm:
            sig.make_keystore(keytool="keytool-que-no-existe")
        self.assertIn("JDK", str(cm.exception))
        self.assertFalse(sig.KEYSTORE.exists())

    def test_gitignore(self):
        Path(".gitignore").write_text("build/\n*.jks\n")
        added = sig.ensure_ignored()
        self.assertEqual(added, ["android/key.properties", "*.keystore"])
        text = Path(".gitignore").read_text()
        self.assertEqual(text.count("*.jks"), 1)
        self.assertEqual(sig.ensure_ignored(), [])                                  # a la segunda no añade nada

    def test_dentro_de_otro_repositorio_tambien_se_protege_la_raiz(self):
        import contextlib
        import io
        import shutil
        if not shutil.which("git"):
            self.skipTest("git no disponible")
        sub = Path(self.tmp.name)
        # el proyecto está en «nova_phone/» dentro de un repositorio mayor (como Nova)
        repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, repo, True)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        proj = repo / "nova_phone"
        shutil.copytree(sub / "android", proj / "android")
        os.chdir(proj)
        with contextlib.redirect_stdout(io.StringIO()):
            sig.main([])
        root_ignore = (repo / ".gitignore").read_text()
        for line in sig.ROOT_IGNORE:
            self.assertIn(line, root_ignore)
        # y git de verdad se niega a añadirlos
        r = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--ignored"], capture_output=True, text=True)
        self.assertIn("!! nova_phone/android/key.properties", r.stdout)
        self.assertIn("!! nova_phone/android/app/nova-release.jks", r.stdout)

    def test_secretos_para_github(self):
        with self.assertRaises(SystemExit):
            sig.secrets_for_github()
        pw = sig.make_keystore()
        s = sig.secrets_for_github()
        self.assertEqual(set(s), {"ANDROID_KEYSTORE_BASE64", "ANDROID_KEYSTORE_PASSWORD", "ANDROID_KEY_ALIAS"})
        import base64
        self.assertEqual(base64.b64decode(s["ANDROID_KEYSTORE_BASE64"]), sig.KEYSTORE.read_bytes())
        self.assertEqual(s["ANDROID_KEYSTORE_PASSWORD"], pw)

    def test_el_flujo_completo_y_repetirlo(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sig.main([])
        self.assertIn("COPIA DE SEGURIDAD", out.getvalue())
        self.assertIn("ANDROID_KEYSTORE_BASE64", out.getvalue())
        gradle = Path("android/app/build.gradle.kts").read_text()
        self.assertIn("keystoreProperties", gradle)
        key = sig.KEYSTORE.read_bytes()
        with contextlib.redirect_stdout(io.StringIO()) as again:
            sig.main([])
        self.assertEqual(sig.KEYSTORE.read_bytes(), key)                            # repetirlo no cambia la llave
        self.assertEqual(Path("android/app/build.gradle.kts").read_text(), gradle)  # ni el gradle
        self.assertIn("Ya tenías la llave", again.getvalue())

    def test_la_llave_firma_de_verdad(self):
        """Con la llave de verdad: un jar firmado con ella verifica con la misma huella que `keytool -list`."""
        import shutil
        if not (shutil.which("jar") and shutil.which("jarsigner")):
            self.skipTest("jar/jarsigner no disponibles (solo hay JRE)")
        pw = sig.make_keystore()
        Path("x.txt").write_text("hola")
        subprocess.run(["jar", "cf", "x.jar", "x.txt"], check=True)
        r = subprocess.run(["jarsigner", "-keystore", str(sig.KEYSTORE), "-storepass", pw, "x.jar", "nova"], capture_output=True, text=True)
        if r.returncode == 127 or "not found" in (r.stderr or ""):
            self.skipTest("jarsigner no disponible")
        self.assertEqual(r.returncode, 0, r.stderr)
        v = subprocess.run(["jarsigner", "-verify", "x.jar"], capture_output=True, text=True)
        self.assertIn("jar verified", v.stdout)


class Version(unittest.TestCase):
    def test_codigo_de_version_del_workflow(self):
        """El workflow calcula versionCode = mayor*10000 + menor*100 + parche: crece siempre que crece la versión."""
        def code(tag):
            ver = re.sub(r"^v", "", tag).split("-")[0].split("+")[0]
            a, b, c = (ver.split(".") + ["0", "0"])[:3]
            return int(a) * 10000 + int(b) * 100 + int(c)
        self.assertEqual(code("v1.2.3"), 10203)
        self.assertEqual(code("v1.2.3-beta.1"), 10203)
        self.assertLess(code("v1.9.9"), code("v1.10.0"))
        self.assertLess(code("v1.0.99"), code("v1.1.0"))


class Workflow(unittest.TestCase):
    def test_solo_las_versiones_beta_son_pre_version(self):
        """Fallo real: con `contains(github.ref_name, '-')` TODAS las etiquetas app-vX.Y.Z salían como pre-versión (por el guion de «app-v») y la app las ignora."""
        wf = Path(__file__).resolve().parent.parent.parent / ".github" / "workflows" / "app-release.yml"
        if not wf.exists():
            self.skipTest("el flujo de GitHub no está en esta ubicación")
        lines = [ln for ln in wf.read_text(encoding="utf-8").splitlines() if ln.strip().startswith("prerelease:")]
        self.assertEqual(len(lines), 1)
        self.assertIn("steps.ver.outputs.version", lines[0])
        self.assertNotIn("ref_name", lines[0])
        # y con esa condición (contiene guion la VERSIÓN, no la etiqueta): 1.0.1 → final, 1.1.0-beta.1 → pre-versión
        def pre(tag):
            return "-" in tag.removeprefix("app-v")
        self.assertFalse(pre("app-v1.0.1"))
        self.assertTrue(pre("app-v1.1.0-beta.1"))
        self.assertTrue("-" in "app-v1.0.1")  # (lo que fallaba: la etiqueta entera sí lleva guion)


if __name__ == "__main__":
    unittest.main(verbosity=2)
