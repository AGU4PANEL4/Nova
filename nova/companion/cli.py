"""Comandos de terminal para la conexión con el celular:
  ./run.sh --companion            arranca SOLO el servidor (sin abrir Nova) y enseña el QR: para probar
  ./run.sh --pair                 un QR nuevo para vincular un celular (Nova, o --companion, tiene que estar en marcha)
  ./run.sh --devices              los celulares vinculados
  ./run.sh --revoke ID            quita uno (ya no podrá conectarse)
  ./run.sh --send-to-phone FILE   deja un archivo en «Nova-para-el-celular» para bajarlo desde el celular
"""
import time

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


def run_send(path):
    try:
        dest = files.share(path)
    except ValueError as e:
        print(f"✘ {e}")
        return 1
    print(f"✔ Listo para bajar desde el celular: {dest.name}  (carpeta {dest.parent})")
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
