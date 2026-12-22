"""El certificado HTTPS propio de Nova (autofirmado). En una red doméstica no hay una autoridad que lo firme: en su lugar, el QR de vinculación
lleva la HUELLA (sha256) del certificado y la app del celular solo habla con quien tenga exactamente esa huella (certificate pinning).
Así, aunque alguien en la misma Wi-Fi se haga pasar por el PC, no puede leer ni cambiar nada."""
import datetime
import hashlib
import os
import socket
from pathlib import Path

from nova.companion import store

CERT = store.DIR / "cert.pem"
KEY = store.DIR / "key.pem"
DAYS = 3650


def _fingerprint_of(cert):
    from cryptography.hazmat.primitives import serialization
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


def fingerprint(path=None):
    """La huella sha256 del certificado (hex, minúsculas), o '' si no hay."""
    from cryptography import x509
    try:
        return _fingerprint_of(x509.load_pem_x509_certificate(Path(path or CERT).read_bytes()))
    except (OSError, ValueError):
        return ""


def _valid(path):
    from cryptography import x509
    try:
        cert = x509.load_pem_x509_certificate(Path(path).read_bytes())
        return cert.not_valid_after_utc > datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30)
    except (OSError, ValueError):
        return False


def ensure(extra_ips=()):
    """Crea el certificado la primera vez (o si caduca). → (cert.pem, key.pem, huella)."""
    if CERT.is_file() and KEY.is_file() and _valid(CERT):
        return CERT, KEY, fingerprint(CERT)
    import ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Nova")])
    sans = [x509.DNSName("localhost"), x509.DNSName(socket.gethostname() or "nova")]
    for ip in ("127.0.0.1", *extra_ips):
        try:
            sans.append(x509.IPAddress(ipaddress.ip_address(ip)))
        except ValueError:
            pass
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=DAYS))
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    store.DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(store.DIR, 0o700)
    except OSError:
        pass
    KEY.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    os.chmod(KEY, 0o600)
    CERT.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return CERT, KEY, _fingerprint_of(cert)
