#!/usr/bin/env python3
"""Prepara la firma del APK de publicación (se ejecuta UNA vez, desde la carpeta del proyecto):

  · crea tu llave de firma (android/app/nova-release.jks) y android/key.properties, con contraseñas al azar;
  · hace que android/app/build.gradle(.kts) firme con ella cuando existe (y use la de depuración si no, para `flutter run`);
  · se asegura de que NADA de eso se suba a git;
  · te dice qué guardar en GitHub (los «secretos» con los que Actions firma cada versión).

IMPORTANTE: Android solo deja actualizar una app si la nueva versión está firmada con LA MISMA llave. Si pierdes el .jks, nadie podrá actualizar
(tendrían que desinstalar y volver a vincular). Guarda una copia del .jks y de las contraseñas FUERA del ordenador (gestor de contraseñas, USB).

Uso:  python3 tools/setup_signing.py            (crea y prepara todo)
      python3 tools/setup_signing.py --secrets  (vuelve a mostrar los valores para GitHub)
"""
import base64
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

GRADLE_FILES = (Path("android/app/build.gradle.kts"), Path("android/app/build.gradle"))
KEYSTORE = Path("android/app/nova-release.jks")
PROPS = Path("android/key.properties")
ALIAS = "nova"
IGNORE_LINES = ("android/key.properties", "*.jks", "*.keystore")
ROOT_IGNORE = ("key.properties", "*.jks", "*.keystore")  # para el .gitignore de la raíz del repositorio (valen en cualquier subcarpeta)

KTS_IMPORTS = "import java.io.FileInputStream\nimport java.util.Properties\n\n"
KTS_PROPS = '''val keystoreProperties = Properties().apply {
    val f = rootProject.file("key.properties")
    if (f.exists()) FileInputStream(f).use { load(it) }
}

'''
KTS_SIGNING = '''    signingConfigs {
        create("release") {
            if (keystoreProperties.containsKey("storeFile")) {
                keyAlias = keystoreProperties["keyAlias"] as String
                keyPassword = keystoreProperties["keyPassword"] as String
                storeFile = file(keystoreProperties["storeFile"] as String)
                storePassword = keystoreProperties["storePassword"] as String
            }
        }
    }

'''
KTS_LINE = 'signingConfig = if (keystoreProperties.containsKey("storeFile")) signingConfigs.getByName("release") else signingConfigs.getByName("debug")'
GROOVY_PROPS = '''def keystoreProperties = new Properties()
def keystorePropertiesFile = rootProject.file('key.properties')
if (keystorePropertiesFile.exists()) {
    keystoreProperties.load(new FileInputStream(keystorePropertiesFile))
}

'''
GROOVY_SIGNING = '''    signingConfigs {
        release {
            if (keystoreProperties['storeFile']) {
                keyAlias keystoreProperties['keyAlias']
                keyPassword keystoreProperties['keyPassword']
                storeFile file(keystoreProperties['storeFile'])
                storePassword keystoreProperties['storePassword']
            }
        }
    }

'''
GROOVY_LINE = "signingConfig keystoreProperties['storeFile'] ? signingConfigs.release : signingConfigs.debug"


SIGNING_LINE = re.compile(r"""signingConfig\s*=?\s*signingConfigs(?:\.getByName\(["']debug["']\)|\.debug)""")


def _close_of(text, open_idx):
    """Índice de la «}» que cierra la «{» de open_idx."""
    depth = 0
    for i in range(open_idx, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    raise SystemExit("el archivo de Gradle tiene llaves sin cerrar")


def patch_gradle(text, kts):
    """Hace que la versión de publicación se firme con key.properties (si existe). Idempotente."""
    if "keystoreProperties" in text:
        return text
    out = text
    m = re.search(r"^android\s*\{", out, re.M)
    if not m:
        raise SystemExit("no encuentro el bloque «android {» en el archivo de Gradle")
    out = out[:m.start()] + (KTS_PROPS if kts else GROOVY_PROPS) + out[m.start():]
    m = re.search(r"^[ \t]*buildTypes\s*\{", out, re.M)
    if not m:
        raise SystemExit("no encuentro el bloque «buildTypes {» en el archivo de Gradle")
    out = out[:m.start()] + (KTS_SIGNING if kts else GROOVY_SIGNING) + out[m.start():]
    line = KTS_LINE if kts else GROOVY_LINE
    bt = re.search(r"^[ \t]*buildTypes\s*\{", out, re.M)
    bt_open = out.index("{", bt.start())
    bt_close = _close_of(out, bt_open)
    rel = re.search(r"\brelease\s*\{", out[bt_open:bt_close])
    if not rel:
        raise SystemExit("no encuentro el bloque «release {» dentro de buildTypes")
    r_open = bt_open + rel.end() - 1
    r_close = _close_of(out, r_open)
    body = out[r_open + 1:r_close]
    new_body, n = SIGNING_LINE.subn(line, body)
    if n == 0:  # la versión de publicación no traía línea de firma: se añade al principio
        new_body = "\n            " + line + body
    out = out[:r_open + 1] + new_body + out[r_close:]
    return (KTS_IMPORTS + out) if kts else out


def git_root():
    """La raíz del repositorio git que contiene esta carpeta (si el proyecto va dentro de otro repositorio), o None."""
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    except OSError:
        return None
    return Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None


def ensure_ignored(root=Path("."), lines=IGNORE_LINES):
    gi = root / ".gitignore"
    have = gi.read_text(encoding="utf-8") if gi.exists() else ""
    missing = [ln for ln in lines if ln not in have.splitlines()]
    if missing:
        gi.write_text(have.rstrip("\n") + ("\n\n" if have else "") + "# firma del APK: NUNCA a git\n" + "\n".join(missing) + "\n", encoding="utf-8")
    return missing


def make_keystore(keytool="keytool"):
    """Crea la llave y key.properties. → la contraseña. Nunca pisa una llave que ya exista."""
    if KEYSTORE.exists():
        raise SystemExit(f"Ya existe {KEYSTORE}: no la toco (si la pierdes no se puede actualizar la app). "
                         f"Si falta {PROPS}, restáuralo de tu copia de seguridad.")
    if shutil.which(keytool) is None:
        raise SystemExit("No encuentro «keytool» (viene con Java). Instala un JDK (por ejemplo `sudo pacman -S jdk17-openjdk`) y repite.")
    password = secrets.token_urlsafe(18)
    cmd = [keytool, "-genkeypair", "-keystore", str(KEYSTORE), "-alias", ALIAS, "-keyalg", "RSA", "-keysize", "2048", "-validity", "36500",
           "-storetype", "PKCS12", "-storepass", password, "-keypass", password, "-dname", "CN=Nova, OU=Nova, O=Nova, C=ES"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not KEYSTORE.exists():
        raise SystemExit("keytool falló: " + (r.stderr or r.stdout).strip())
    os.chmod(KEYSTORE, 0o600)
    PROPS.write_text(f"storePassword={password}\nkeyPassword={password}\nkeyAlias={ALIAS}\nstoreFile={KEYSTORE.name}\n", encoding="utf-8")
    os.chmod(PROPS, 0o600)
    return password


def read_props():
    props = {}
    if PROPS.exists():
        for line in PROPS.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                props[k.strip()] = v.strip()
    return props


def secrets_for_github():
    p = read_props()
    if not KEYSTORE.exists() or not p.get("storePassword"):
        raise SystemExit("Aún no hay llave de firma: ejecuta primero  python3 tools/setup_signing.py")
    return {"ANDROID_KEYSTORE_BASE64": base64.b64encode(KEYSTORE.read_bytes()).decode("ascii"),
            "ANDROID_KEYSTORE_PASSWORD": p["storePassword"], "ANDROID_KEY_ALIAS": p.get("keyAlias", ALIAS)}


def show_secrets():
    s = secrets_for_github()
    print("\nGuárdalos en GitHub: tu repositorio → Settings → Secrets and variables → Actions → «New repository secret» (uno por cada línea):\n")
    for k, v in s.items():
        print(f"  {k}\n    {v if k != 'ANDROID_KEYSTORE_BASE64' else v[:40] + '…  (es largo: usa el comando de abajo para copiarlo entero)'}\n")
    print("Con la herramienta `gh` (si la tienes) es más rápido, desde esta carpeta:")
    print("  base64 -w0 android/app/nova-release.jks | gh secret set ANDROID_KEYSTORE_BASE64")
    print(f"  gh secret set ANDROID_KEYSTORE_PASSWORD --body '{s['ANDROID_KEYSTORE_PASSWORD']}'")
    print(f"  gh secret set ANDROID_KEY_ALIAS --body '{s['ANDROID_KEY_ALIAS']}'")
    print("\nSin `gh`: copia el valor largo con  base64 -w0 android/app/nova-release.jks | wl-copy  (o xclip) y pégalo en GitHub.")


def main(argv):
    gradle = next((g for g in GRADLE_FILES if g.is_file()), None)
    if gradle is None:
        sys.exit("No encuentro android/app/build.gradle(.kts): ejecútalo dentro de la carpeta del proyecto (nova_phone).")
    if "--secrets" in argv:
        return show_secrets()
    old = gradle.read_text(encoding="utf-8")
    new = patch_gradle(old, gradle.suffix == ".kts")
    if new != old:
        gradle.write_text(new, encoding="utf-8")
        print(f"✔ {gradle}: ahora firma con tu llave cuando existe (y con la de depuración si no).")
    added = ensure_ignored()
    root = git_root()
    if root and root.resolve() != Path.cwd().resolve():  # el proyecto vive dentro de otro repositorio (p. ej. Nova): se protege también allí
        added += ensure_ignored(root, ROOT_IGNORE)
    if added:
        print(f"✔ .gitignore: añadí {', '.join(added)} (la llave nunca se sube a git).")
    if KEYSTORE.exists() and PROPS.exists():
        print("✔ Ya tenías la llave de firma: no la he tocado.")
    else:
        make_keystore()
        print(f"✔ Llave creada: {KEYSTORE}  (+ {PROPS})")
    print("\n" + "!" * 70)
    print("COPIA DE SEGURIDAD: guarda android/app/nova-release.jks y las contraseñas de android/key.properties")
    print("FUERA de este ordenador. Sin esa llave no podrás publicar actualizaciones de la app.")
    print("!" * 70)
    show_secrets()


if __name__ == "__main__":
    main(sys.argv[1:])
