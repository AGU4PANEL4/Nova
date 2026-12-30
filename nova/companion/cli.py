"""Comandos de terminal para la conexión con el celular:
  ./run.sh --companion            arranca SOLO el servidor (sin abrir Nova) y enseña el QR: para probar
  ./run.sh --pair                 un QR nuevo para vincular un celular (Nova, o --companion, tiene que estar en marcha)
  ./run.sh --devices              los celulares vinculados
  ./run.sh --revoke ID            quita uno (ya no podrá conectarse)
  ./run.sh --send-to-phone FILE…  manda uno o varios archivos al celular: aparecen solos en la app (pestaña Archivos)
  ./run.sh --send-menu on|off     «Abrir con → Enviar al celular (Nova)» en el gestor de archivos
"""
import os
import sys
import time
from pathlib import Path

from nova.companion import files, server, store
from nova.core import config


def _running(port=None):
    return server.is_running(port)


def firewall_hint(port):
    return (f"Si el celular no llega a conectar, abre el puerto {port}:\n"
            f"    ufw:       sudo ufw allow {port}/tcp\n"
            f"    firewalld: sudo firewall-cmd --permanent --add-port={port}/tcp && sudo firewall-cmd --reload")


def show_pairing():
    p = server.pairing()
    print(f"\n📱 Vincular un celular (vale {config.COMPANION_PAIR_MINUTES} min y solo una vez)")
    print(f"   1. Pon el celular en la MISMA Wi-Fi que este PC.")
    print(f"   2. Escanea este QR con la cámara del celular (se abre en el navegador; acepta el aviso del certificado, es el de Nova):\n")
    try:
        from nova.notify import ntfylocal
        print(ntfylocal.qr_ascii(p["link"]))
    except Exception:  # noqa: BLE001 - sin el módulo qrcode se enseña solo el enlace
        print("   (instala «qrcode» para ver el QR aquí)")
    print(f"\n   Enlace: {p['link']}")
    print(f"   Huella del certificado (la app la comprueba): {p['fingerprint'][:16]}…")
    print("\n" + firewall_hint(p["port"]))
    return p


def run_pair():
    if not _running():
        print("✘ El servidor no está en marcha. Abre Nova con COMPANION=1 (o actívalo en Ajustes → Celular), o prueba con:  ./run.sh --companion")
        return 1
    show_pairing()
    return 0


def run_devices():
    devs = store.devices()
    if not devs:
        print("No hay celulares vinculados.")
        return 0
    for d in devs:
        seen = time.strftime("%d/%m %H:%M", time.localtime(d["last_seen"])) if d.get("last_seen") else "nunca"
        print(f"  {d['id']}  {d['name']:<24} visto {seen} desde {d.get('ip') or '—'}")
    print("Quitar uno:  ./run.sh --revoke ID")
    return 0


def run_revoke(device_id):
    if store.revoke(device_id):
        print(f"✔ Quité el celular {device_id}: ya no podrá conectarse.")
        return 0
    print(f"✘ No hay ningún celular con el id {device_id} (mira ./run.sh --devices).")
    return 1


SEND_ENTRY = "nova-enviar.desktop"
SEND_MIMES = ("application/octet-stream;application/pdf;application/zip;application/msword;text/plain;text/csv;text/markdown;"
              "image/jpeg;image/png;image/gif;image/webp;image/svg+xml;video/mp4;video/x-matroska;video/webm;audio/mpeg;audio/ogg;audio/flac;audio/x-wav;"
              "application/vnd.oasis.opendocument.text;application/vnd.openxmlformats-officedocument.wordprocessingml.document;"
              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;application/vnd.openxmlformats-officedocument.presentationml.presentation;")


def _toast(text):
    """Un aviso de escritorio: lo usa --send-to-phone cuando se lanza desde el gestor de archivos (sin terminal donde mostrar el resultado)."""
    import shutil
    import subprocess
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(["notify-send", "-a", "Nova", "-i", "document-send", "Nova", text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass


def send_files(paths):
    """Deja archivos para el celular (aparecen solos en la app) y, si tienes avisos por ntfy, suena también en el celular. → (copias, errores)."""
    if isinstance(paths, (str, bytes, os.PathLike)):
        paths = [paths]
    ok, bad = [], []
    for p in paths:
        try:
            ok.append(files.share(p))
        except ValueError as e:
            bad.append(f"{p}: {e}")
    if ok:
        names = ", ".join(d.name for d in ok[:3]) + (f" y {len(ok) - 3} más" if len(ok) > 3 else "")
        try:
            from nova.companion import store
            from nova.notify import phone
            if not store.devices():  # con un celular vinculado avisa la propia app; ntfy queda para quien no la usa
                phone.notify("manual", "Nova te envió un archivo", f"{names}. Ábrelo en la app Nova → Archivos.", tags=("page_facing_up",))
        except Exception:  # noqa: BLE001 - el aviso por ntfy es un extra: si falla, el archivo ya está para el celular
            pass
    return ok, bad


def expand_outputs(dests, limit=50):
    """Lo que produce una conversión (archivos, o una carpeta de imágenes si un PDF se pasa a imágenes) → la lista de archivos que se pueden mandar."""
    out = []
    for d in dests:
        p = Path(d)
        if p.is_dir():
            out += sorted(f for f in p.iterdir() if f.is_file())
        elif p.is_file():
            out.append(p)
    return out[:limit]


def send_outputs(dests):
    """Manda al celular lo que acaba de crear una conversión. → (copias, errores)."""
    return send_files(expand_outputs(dests))


def run_send(paths):
    """Deja uno o varios archivos para el celular: aparecen solos en la app (pestaña Archivos → Recibidos del PC)."""
    ok, bad = send_files(paths)
    for d in ok:
        print(f"✔ Enviado al celular: {d.name}")
    for b in bad:
        print(f"✘ {b}")
    if ok:
        print("  Aparece solo en la app (pestaña Archivos). Si el celular no está en tu Wi-Fi, lo recibirá la próxima vez que lo esté.")
    if not sys.stdout.isatty():
        _toast((f"Enviado al celular: {', '.join(d.name for d in ok[:3])}" if ok else "") + ("\n" if ok and bad else "") + (f"No pude enviar: {bad[0]}" if bad else ""))
    return 0 if ok and not bad else 1


def run_send_menu(action):
    """«Abrir con → Enviar al celular (Nova)» en el gestor de archivos: crea o quita una entrada de escritorio (solo para tu usuario)."""
    import shutil
    import subprocess
    apps = Path.home() / ".local" / "share" / "applications"
    path = apps / SEND_ENTRY
    action = (action or "status").lower()
    if action == "status":
        print(f"Menú «Enviar al celular»: {'activado' if path.exists() else 'desactivado'}  (./run.sh --send-menu on | off)")
        return 0
    if action == "off":
        if path.exists():
            path.unlink()
        print("✔ Menú «Enviar al celular» quitado.")
    elif action == "on":
        run_sh = Path(__file__).resolve().parents[2] / "run.sh"
        apps.mkdir(parents=True, exist_ok=True)
        path.write_text("[Desktop Entry]\nType=Application\nName=Enviar al celular (Nova)\nComment=Manda el archivo a tu celular con Nova\n"
                        f'Exec="{run_sh}" --send-to-phone %F\nIcon=document-send\nTerminal=false\nNoDisplay=true\nCategories=Utility;\n'
                        f"MimeType={SEND_MIMES}\n", encoding="utf-8")
        print("✔ Listo: en el gestor de archivos, clic derecho en un archivo → «Abrir con» → «Enviar al celular (Nova)».")
    else:
        print("Uso:  ./run.sh --send-menu on | off")
        return 1
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(apps)], capture_output=True)
    return 0


def run_server():
    co = server.Companion(on_event=lambda t, p=None: print(f"  {t}", flush=True))
    ok, msg = co.start()
    print(("✔ " if ok else "✘ ") + msg)
    if not ok:
        return 1
    show_pairing()
    print("\nServidor en marcha. Ctrl+C para parar.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        co.stop()
        print("\nParado.")
    return 0
