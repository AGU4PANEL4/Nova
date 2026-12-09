"""Lee y escribe el archivo .env desde la ventana de ajustes, sin tocar el resto del archivo (comentarios incluidos)."""
import os
import re
import shutil
from pathlib import Path

from nova.core import config

PATH = config.BASE / ".env"
HEADER = "# --- Ajustes guardados desde la ventana"
_KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _fmt(value):
    s = str(value)
    return f'"{s}"' if re.search(r"""[\s#"']""", s) else s


def read(path=None):
    """{CLAVE: valor} de las líneas activas del archivo (las comentadas no cuentan)."""
    out = {}
    try:
        lines = Path(path or PATH).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for ln in lines:
        m = re.match(r"^\s*([A-Z][A-Z0-9_]*)\s*=\s*(.*?)\s*$", ln)
        if m:
            v = m.group(2)
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            out[m.group(1)] = v
    return out


def set_values(values, path=None):
    """Guarda {CLAVE: valor}. Reemplaza la línea activa de cada clave o la añade al final. Deja una copia en .env.bak
    y permisos 600 (el archivo guarda tus claves). También actualiza os.environ para lo que se lea sin reiniciar."""
    path = Path(path or PATH)
    for k, v in values.items():
        if not _KEY.match(k):
            raise ValueError(f"clave de ajuste no válida: {k}")
        if "\n" in str(v) or "\r" in str(v):
            raise ValueError(f"el valor de {k} no puede tener saltos de línea")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    if path.exists():
        shutil.copyfile(path, path.with_name(path.name + ".bak"))
    for k, v in values.items():
        new = f"{k}={_fmt(v)}"
        idx = [i for i, ln in enumerate(lines) if re.match(rf"^\s*{re.escape(k)}\s*=", ln)]
        if idx:
            lines[idx[-1]] = new
        else:
            if HEADER not in lines:
                lines += ["", HEADER]
            lines.append(new)
        os.environ[k] = str(v)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
