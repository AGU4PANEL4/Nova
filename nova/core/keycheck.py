"""Comprobar que una clave de API sirve, y decirle al usuario con claridad qué pasa si no.

Lo usa el asistente de primer uso y ⚙ Ajustes: al pegar una clave se pregunta al proveedor «¿qué modelos ves?»; si responde, la clave es buena.
Aquí solo vive la parte que decide el resultado (para poder probarla sin red ni ventana): `clean`, `format_error`, `classify` y `run`.
"""
from dataclasses import dataclass

PROVIDERS = {
    "groq": {"name": "Groq", "prefix": "gsk_", "get": "https://console.groq.com/keys"},
    "gemini": {"name": "Gemini", "prefix": "AIza", "get": "https://aistudio.google.com/app/apikey"},
}
USABLE = ("ok", "ok_limited")  # estados en los que la clave se puede guardar y usar

WHY = {  # texto corto para el estado de cada clave
    "invalid": "esa clave no es válida",
    "region": "tu región no tiene el plan gratuito de este servicio (la clave es buena, pero no te servirá)",
    "offline": "no pude comprobarla (¿hay conexión?)",
    "unknown": "no pude comprobarla",
}


@dataclass
class KeyResult:
    status: str          # ok | ok_limited | invalid | region | offline | unknown | badformat
    models: int = 0
    detail: str = ""

    @property
    def usable(self):
        return self.status in USABLE


def clean(key):
    """Lo que se pegó, sin espacios, saltos de línea ni comillas (muy común al copiar de una consola o de un .env)."""
    k = str(key or "").strip().strip("\"'").strip()
    if k.lower().startswith("bearer "):
        k = k[7:].strip()
    return k


def format_error(provider, key):
    """Un fallo evidente de la clave, sin gastar una petición: p. ej. pegar la de Groq en el campo de Gemini. None si parece bien."""
    k = clean(key)
    if not k:
        return None
    if " " in k:
        return "La clave no puede llevar espacios: copia solo la clave."
    if provider == "groq" and not k.startswith(PROVIDERS["groq"]["prefix"]):
        return "Las claves de Groq empiezan por «gsk_»."
    if provider == "gemini" and k.startswith(PROVIDERS["groq"]["prefix"]):
        return "Esa parece una clave de Groq; la de Gemini suele empezar por «AIza»."
    if len(k) < 12:
        return "Esa clave es demasiado corta: ¿se copió completa?"
    return None


def classify(exc):
    """La excepción del cliente de la API → KeyResult. No importa openai: se reconoce por el código HTTP y el nombre de la clase."""
    name, msg = type(exc).__name__, str(exc)
    low = msg.lower()
    code = getattr(exc, "status_code", None)
    if code == 429 or name == "RateLimitError":
        return KeyResult("ok_limited", detail="la clave es buena, pero ahora mismo no tiene cupo")
    if code == 401 or "Authentication" in name or "401" in msg:
        return KeyResult("invalid", detail=msg[:160])
    if code == 403 or "PermissionDenied" in name:
        if any(w in low for w in ("location", "region", "not supported", "not available in your")):
            return KeyResult("region", detail=msg[:160])
        return KeyResult("invalid", detail="la clave no tiene permiso")
    if code in (400, 404) or "BadRequest" in name or "NotFound" in name:
        if any(w in low for w in ("api key", "api_key", "invalid", "not valid")):
            return KeyResult("invalid", detail=msg[:160])
        if any(w in low for w in ("location", "region", "not supported")):
            return KeyResult("region", detail=msg[:160])
        return KeyResult("unknown", detail=f"{name}: {msg[:120]}")
    if isinstance(exc, (OSError, TimeoutError)) or "Connection" in name or "Timeout" in name:
        return KeyResult("offline", detail=name)
    return KeyResult("unknown", detail=f"{name}: {msg[:120]}")


def run(check_fn, key):
    """check_fn(key) → nº de modelos (o lanza). Nunca lanza: devuelve siempre un KeyResult."""
    try:
        return KeyResult("ok", int(check_fn(clean(key))))
    except Exception as e:  # noqa: BLE001 - se traduce a un mensaje
        return classify(e)


def describe(provider, res):
    """La frase de estado de una clave: (texto, tipo) con tipo ok | err | wait, listo para pintar."""
    name = PROVIDERS[provider]["name"]
    if res.status == "ok":
        return (f"✔ Válida ({res.models} modelos)" if res.models else "✔ Válida"), "ok"
    if res.status == "ok_limited":
        return "✔ Válida (ahora mismo sin cupo; vuelve en un rato)", "ok"
    if res.status == "badformat":
        return f"✘ {res.detail}", "err"
    if res.status == "invalid":
        return "✘ Esa clave no es válida. Revisa que la copiaste completa.", "err"
    if res.status in ("region", "offline"):
        return f"⚠ {name}: {WHY[res.status]}", "wait"
    return f"⚠ {name}: {WHY['unknown']} ({res.detail})", "wait"
