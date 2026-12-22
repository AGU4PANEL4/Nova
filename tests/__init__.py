"""Pruebas: `python -m unittest discover -s tests -t .` (o `scripts/tests.sh`)."""

# Seguridad: las pruebas NUNCA programan avisos de verdad en tu servidor ntfy (leen tu .env, que puede tener un tema real). Las que lo prueban
# lo encienden a mano contra un servidor falso en este mismo PC.
from nova.core import config as _config  # noqa: E402

_config.PHONE_SCHEDULE = False

# ...ni escriben el archivo del modo privado en tu carpeta real (el servicio del celular lo lee)
import tempfile as _tempfile  # noqa: E402
from pathlib import Path as _Path  # noqa: E402
from nova.core import private as _private  # noqa: E402

_private.FLAG = _Path(_tempfile.mkdtemp(prefix="nova-tests-")) / "private.flag"
