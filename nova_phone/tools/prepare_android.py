#!/usr/bin/env python3
"""Deja el proyecto Android listo para la app (se puede ejecutar varias veces; solo añade lo que falta):
  · AndroidManifest.xml: internet, cámara (QR), alarmas exactas, arranque (para que las alarmas sobrevivan a un reinicio) y los receptores de alarmas.
  · android/app/build.gradle(.kts): «desugaring» (lo exige flutter_local_notifications) y compileSdk 37.
Uso (desde la carpeta del proyecto):  python3 tools/prepare_android.py"""
import re
import sys
from pathlib import Path

MANIFEST = Path("android/app/src/main/AndroidManifest.xml")
GRADLE_FILES = (Path("android/app/build.gradle.kts"), Path("android/app/build.gradle"))
COMPILE_SDK = 37
DESUGAR = "com.android.tools:desugar_jdk_libs:2.1.4"

PERMISSIONS = [
    '<uses-permission android:name="android.permission.REQUEST_INSTALL_PACKAGES"/>',
    '<uses-permission android:name="android.permission.INTERNET"/>',
    '<uses-permission android:name="android.permission.CAMERA"/>',
    '<uses-permission android:name="android.permission.RECEIVE_BOOT_COMPLETED"/>',
    # alarmas exactas sin pedir permiso al usuario: vale para apps que se instalan a mano (no pasa por Google Play)
    '<uses-permission android:name="android.permission.USE_EXACT_ALARM"/>',
    '<uses-feature android:name="android.hardware.camera" android:required="false"/>',
]
RECEIVERS = '''
        <receiver android:exported="false" android:name="com.dexterous.flutterlocalnotifications.ScheduledNotificationReceiver" />
        <receiver android:exported="false" android:name="com.dexterous.flutterlocalnotifications.ScheduledNotificationBootReceiver">
            <intent-filter>
                <action android:name="android.intent.action.BOOT_COMPLETED"/>
                <action android:name="android.intent.action.MY_PACKAGE_REPLACED"/>
                <action android:name="android.intent.action.QUICKBOOT_POWERON" />
                <action android:name="com.htc.intent.action.QUICKBOOT_POWERON"/>
            </intent-filter>
        </receiver>'''


def patch_manifest(text):
    out = text
    for line in PERMISSIONS:
        key = re.search(r'android:name="([^"]+)"', line).group(1)
        if f'"{key}"' in out:
            continue
        m = re.search(r"<manifest[^>]*>", out)
        if not m:
            raise SystemExit("no encuentro la etiqueta <manifest> en el AndroidManifest.xml")
        out = out[:m.end()] + "\n    " + line + out[m.end():]
    if "ScheduledNotificationReceiver" not in out:
        m = re.search(r"<application[^>]*[^/]>", out)
        if not m:
            raise SystemExit("no encuentro la etiqueta <application> en el AndroidManifest.xml")
        out = out[:m.end()] + RECEIVERS + out[m.end():]
    return out


def patch_gradle(text, kts):
    out = text
    # compileSdk: el plugin de notificaciones pide 37
    out = re.sub(r"compileSdk(?:Version)?\s*=?\s*flutter\.compileSdkVersion", f"compileSdk = {COMPILE_SDK}", out)
    flag = "isCoreLibraryDesugaringEnabled = true" if kts else "coreLibraryDesugaringEnabled true"
    if "ibraryDesugaringEnabled" not in out:
        m = re.search(r"compileOptions\s*\{", out)
        if m:
            out = out[:m.end()] + f"\n        {flag}" + out[m.end():]
        else:
            m = re.search(r"\bandroid\s*\{", out)
            if not m:
                raise SystemExit("no encuentro el bloque «android {» en el archivo de Gradle")
            block = ("\n    compileOptions {\n        " + flag + "\n        sourceCompatibility = JavaVersion.VERSION_17\n        targetCompatibility = JavaVersion.VERSION_17\n    }")
            out = out[:m.end()] + block + out[m.end():]
    if "coreLibraryDesugaring" not in re.sub(r"(isCoreLibraryDesugaringEnabled|coreLibraryDesugaringEnabled)", "", out):
        dep = f'coreLibraryDesugaring("{DESUGAR}")' if kts else f"coreLibraryDesugaring '{DESUGAR}'"
        m = re.search(r"^dependencies\s*\{", out, re.M)
        if m:
            out = out[:m.end()] + f"\n    {dep}" + out[m.end():]
        else:
            out = out.rstrip("\n") + f"\n\ndependencies {{\n    {dep}\n}}\n"
    return out


def main():
    if not MANIFEST.is_file():
        sys.exit(f"No encuentro {MANIFEST}: ejecútalo dentro de la carpeta del proyecto (nova_phone).")
    changed = []
    old = MANIFEST.read_text(encoding="utf-8")
    new = patch_manifest(old)
    if new != old:
        MANIFEST.write_text(new, encoding="utf-8")
        changed.append(str(MANIFEST))
    gradle = next((g for g in GRADLE_FILES if g.is_file()), None)
    if gradle is None:
        sys.exit("No encuentro android/app/build.gradle(.kts).")
    old = gradle.read_text(encoding="utf-8")
    new = patch_gradle(old, gradle.suffix == ".kts")
    if new != old:
        gradle.write_text(new, encoding="utf-8")
        changed.append(str(gradle))
    print("✔ Cambiado: " + ", ".join(changed) if changed else "✔ Ya estaba todo listo.")


if __name__ == "__main__":
    main()
