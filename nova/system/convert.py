"""Convertir archivos y quitar contraseñas, todo en tu equipo.

Nada de lo que pasa por aquí sale de tu ordenador: no se importa ninguna librería de red (lo comprueba tests/test_convert.py) y los programas
que se usan (LibreOffice, poppler, Pillow, pypdf) trabajan en local. El resultado se guarda al lado del original, sin pisar nada.

Qué sabe hacer
  · Documentos (doc, docx, odt, rtf, txt), hojas (xls, xlsx, ods, csv) y presentaciones (ppt, pptx, odp) → PDF u otro formato del mismo tipo
  · PDF → docx, odt, pptx, txt, png, jpg (de un PDF escaneado no se saca texto: solo imágenes)
  · Imágenes (png, jpg, webp, bmp, gif, tiff) → otro formato o PDF (varias imágenes pueden unirse en un solo PDF)
  · Quitar la contraseña de PDF, Word, Excel y PowerPoint, SOLO si das la contraseña correcta. Nunca se intenta adivinar ni romper nada.

La contraseña nunca se guarda ni se escribe en ningún registro; la copia sin contraseña que se usa para convertir vive en una carpeta temporal
privada que se borra al terminar. PDF → Word, PowerPoint y odt los construye pdfbuild.py (no el importador de PDF de LibreOffice). Los archivos de LibreOffice (.odt, .ods, .odp) protegidos con contraseña no se pueden abrir aquí.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path

SOFFICE_TIMEOUT = 300
MAX_FILE_MB = 500

KINDS = {
    "documento": (".doc", ".docx", ".odt", ".rtf", ".txt"),
    "hoja": (".xls", ".xlsx", ".ods", ".csv"),
    "presentacion": (".ppt", ".pptx", ".odp"),
    "imagen": (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"),
    "pdf": (".pdf",),
}
# a qué se puede convertir cada tipo (sin contar él mismo)
TARGETS = {
    "documento": ("pdf", "docx", "odt", "rtf", "txt"),
    "hoja": ("pdf", "xlsx", "ods", "csv"),
    "presentacion": ("pdf", "pptx", "odp"),
    "imagen": ("pdf", "png", "jpg", "webp", "bmp", "gif", "tiff"),
    "pdf": ("docx", "odt", "pptx", "txt", "png", "jpg"),
}
SHORT = {"pdf": "PDF", "docx": "Word", "odt": "ODT", "rtf": "RTF", "txt": "Texto", "xlsx": "Excel", "ods": "ODS", "csv": "CSV", "pptx": "PowerPoint",
         "odp": "ODP", "png": "PNG", "jpg": "JPG", "webp": "WebP", "bmp": "BMP", "gif": "GIF", "tiff": "TIFF"}
KIND_NAMES = {"documento": "Documento", "hoja": "Hoja de cálculo", "presentacion": "Presentación", "imagen": "Imagen", "pdf": "PDF"}
UNLOCK = "sin-contrasena"  # «formato» especial: mismo archivo, sin contraseña
UNLOCK_LABEL = "Quitar la contraseña (mismo formato)"
OFFICE_EXT = (".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt")
ODF_EXT = (".odt", ".ods", ".odp")
ALIASES = {"jpeg": "jpg", "tif": "tiff", "word": "docx", "powerpoint": "pptx", "excel": "xlsx", "texto": "txt", "imagen": "png", "foto": "jpg"}

_LO_OUT = {"pdf": "pdf", "docx": "docx:MS Word 2007 XML", "odt": "odt", "rtf": "rtf", "txt": "txt:Text (encoded):UTF8",
           "xlsx": "xlsx:Calc MS Excel 2007 XML", "ods": "ods", "csv": "csv:Text - txt - csv (StarCalc):44,34,76,1",
           "pptx": "pptx:Impress MS PowerPoint 2007 XML", "odp": "odp"}


class ConvertError(Exception):
    """Mensaje listo para decirle al usuario."""


class NeedsPassword(ConvertError):
    """El archivo tiene contraseña y no se dio ninguna."""


class WrongPassword(ConvertError):
    """La contraseña no es la correcta."""


# ───────────────────────── qué hay instalado ─────────────────────────
def soffice():
    return shutil.which("soffice") or shutil.which("libreoffice")


def capabilities():
    """Qué piezas hay en este equipo (para el diagnóstico y para avisar bien de lo que falta)."""
    def has(mod):
        try:
            __import__(mod)
            return True
        except Exception:
            return False
    return {"libreoffice": bool(soffice()), "poppler": bool(shutil.which("pdftoppm")), "pillow": has("PIL"),
            "pypdf": has("pypdf"), "msoffcrypto": has("msoffcrypto"), "docx": has("docx"), "pptx": has("pptx")}


def _need_libreoffice():
    if not soffice():
        raise ConvertError("Para convertir documentos falta LibreOffice. Instálalo con: sudo pacman -S libreoffice-fresh (pesa bastante; solo hace falta para esto).")
    return soffice()


# ───────────────────────── tipos y formatos ─────────────────────────
def ext_of(path):
    return Path(path).suffix.lower()


def kind_of(path):
    e = ext_of(path)
    for kind, exts in KINDS.items():
        if e in exts:
            return kind
    return None


def norm_format(to):
    t = "".join(c for c in unicodedata.normalize("NFD", str(to or "").strip().lower()) if unicodedata.category(c) != "Mn").lstrip(".")
    t = re.sub(r"[\s_-]+", "", t)
    if t in ("sincontrasena", "unlock", "desbloquear", "quitarcontrasena", "sinclave"):
        return UNLOCK
    return ALIASES.get(t, t)


def targets_for(path, protected=None):
    """Formatos a los que se puede convertir este archivo (los textos de ALIASES se aceptan al pedirlos, aquí solo los canónicos)."""
    kind = kind_of(path)
    if not kind:
        return []
    own = "jpg" if ext_of(path) in (".jpg", ".jpeg") else ext_of(path).lstrip(".")
    own = ALIASES.get(own, own)
    out = [t for t in TARGETS[kind] if t != own]
    if protected is None:
        protected = is_protected(path)
    return ([UNLOCK] if protected and (ext_of(path) == ".pdf" or ext_of(path) in OFFICE_EXT) else []) + out


def common_targets(paths):
    """Formatos válidos para todos los archivos elegidos (en el orden del primero)."""
    lists = [targets_for(p) for p in paths]
    if not lists:
        return []
    return [t for t in lists[0] if all(t in other for other in lists[1:])]


# ───────────────────────── contraseñas ─────────────────────────
def is_protected(path):
    """¿Pide contraseña para abrirse? PDF y Office cifrados; también reconoce los de LibreOffice (aunque esos no se pueden abrir)."""
    p, e = Path(path), ext_of(path)
    try:
        if e == ".pdf":
            from pypdf import PdfReader
            return bool(PdfReader(str(p)).is_encrypted)
        if e in OFFICE_EXT:
            import msoffcrypto
            with open(p, "rb") as f:
                return bool(msoffcrypto.OfficeFile(f).is_encrypted())
        if e in ODF_EXT:
            import zipfile
            with zipfile.ZipFile(p) as z:
                return b"encryption-data" in z.read("META-INF/manifest.xml")
    except ImportError:
        return False
    except Exception:
        return False
    return False


def _decrypt(src, password, dest):
    """Escribe en `dest` una copia sin contraseña. WrongPassword si no es la correcta; nunca prueba otras."""
    e = ext_of(src)
    if e in ODF_EXT:
        raise ConvertError("Ese archivo de LibreOffice tiene contraseña y aquí no lo puedo abrir: quítasela desde LibreOffice (Archivo → Guardar como, sin marcar «Guardar con contraseña»).")
    if e == ".pdf":
        try:
            from pypdf import PdfReader, PdfWriter
        except ImportError:
            raise ConvertError("Falta pypdf: ejecuta ./install.sh para instalarlo.")
        reader = PdfReader(str(src))
        try:
            ok = reader.decrypt(password)
        except Exception as exc:
            if "cryptography" in str(exc).lower() or "pycryptodome" in str(exc).lower():
                raise ConvertError("Falta la librería «cryptography» para este PDF: ejecuta ./install.sh para instalarla.")
            raise ConvertError("No pude leer ese PDF cifrado.")
        if not ok:
            raise WrongPassword("La contraseña no es correcta.")
        writer = PdfWriter(clone_from=reader)
        with open(dest, "wb") as out:
            writer.write(out)
        return
    if e in OFFICE_EXT:
        try:
            import msoffcrypto
            from msoffcrypto.exceptions import InvalidKeyError
        except ImportError:
            raise ConvertError("Falta msoffcrypto-tool: ejecuta ./install.sh para instalarlo.")
        try:
            with open(src, "rb") as f:
                office = msoffcrypto.OfficeFile(f)
                office.load_key(password=password)
                with open(dest, "wb") as out:
                    office.decrypt(out)
        except InvalidKeyError:
            Path(dest).unlink(missing_ok=True)
            raise WrongPassword("La contraseña no es correcta.")
        except ConvertError:
            raise
        except Exception:
            Path(dest).unlink(missing_ok=True)
            raise ConvertError("Ese archivo usa un tipo de cifrado que no puedo quitar (o no es la contraseña correcta).")
        return
    raise ConvertError("De ese tipo de archivo no sé quitar la contraseña (puedo con PDF, Word, Excel y PowerPoint).")


# ───────────────────────── utilidades ─────────────────────────
def _private_tmp():
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    return str(base if base.is_dir() and os.access(base, os.W_OK) else tempfile.gettempdir())


def free_name(folder, stem, ext):
    """Nombre que no pisa nada: informe.docx, informe (1).docx, informe (2).docx…"""
    folder = Path(folder)
    stem = re.sub(r"[\\/\x00]", "_", stem) or "archivo"
    cand = folder / f"{stem}.{ext}" if ext else folder / stem
    n = 1
    while cand.exists():
        cand = folder / (f"{stem} ({n}).{ext}" if ext else f"{stem} ({n})")
        n += 1
    return cand


def default_name(path, to=None):
    """Nombre (sin extensión) que tendría el resultado si no lo cambias."""
    stem = Path(path).stem
    return f"{stem} (sin contraseña)" if norm_format(to) == UNLOCK else stem


def clean_name(name, to=None):
    """Lo que escribe el usuario como nombre → un nombre de archivo seguro y sin la extensión repetida; vacío si no queda nada."""
    n = re.sub(r"[\\/\x00-\x1f]", " ", str(name or "")).strip().strip(".")
    ext = norm_format(to)
    if ext and ext != UNLOCK and n.lower().endswith("." + ext):
        n = n[: -len(ext) - 1].rstrip()
    return re.sub(r"\s+", " ", n)[:150]


def _check_source(path):
    src = Path(path).expanduser()
    if not src.is_file():
        raise ConvertError(f"No encuentro el archivo {src.name or src}.")
    if src.stat().st_size > MAX_FILE_MB * 1024 * 1024:
        raise ConvertError(f"{src.name} pesa más de {MAX_FILE_MB} MB; es demasiado para convertirlo aquí.")
    if not kind_of(src):
        raise ConvertError(f"No sé convertir archivos «{src.suffix or 'sin extensión'}».")
    return src.resolve()


def _check_out_dir(folder):
    folder = Path(folder)
    if not folder.is_dir() or not os.access(folder, os.W_OK):
        raise ConvertError(f"No puedo guardar en {folder}: la carpeta no existe o no tengo permiso.")
    return folder


def _run(cmd, timeout):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ConvertError("La conversión tardó demasiado y la paré.")
    except OSError as e:
        raise ConvertError(f"No pude ejecutar {Path(cmd[0]).name}: {e}")


# ───────────────────────── conversiones ─────────────────────────
def _via_libreoffice(src, to, workdir):
    """LibreOffice sin ventana. Perfil propio para no chocar con un LibreOffice que tengas abierto. Devuelve la ruta creada dentro de workdir."""
    exe = _need_libreoffice()
    profile = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "asistente" / "libreoffice-perfil"
    profile.mkdir(parents=True, exist_ok=True)
    cmd = [exe, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore", "--nolockcheck", "--nodefault", "--nologo"]
    out_spec = _LO_OUT[to]
    outdir = Path(workdir) / "lo"
    outdir.mkdir()
    r = _run(cmd + ["--convert-to", out_spec, "--outdir", str(outdir), str(src)], SOFFICE_TIMEOUT)
    made = sorted(outdir.iterdir()) if outdir.is_dir() else []
    if r.returncode != 0 or not made:
        raise ConvertError("LibreOffice no pudo convertir ese archivo (¿está dañado?).")
    return made[0]


def _pdf_text(src, workdir):
    exe = shutil.which("pdftotext")
    if not exe:
        raise ConvertError("Para sacar el texto de un PDF falta poppler: sudo pacman -S poppler")
    out = Path(workdir) / "texto.txt"
    r = _run([exe, "-layout", "-enc", "UTF-8", str(src), str(out)], 120)
    if r.returncode != 0 or not out.exists():
        raise ConvertError("No pude sacar el texto de ese PDF.")
    if not out.read_text(encoding="utf-8", errors="ignore").strip():
        raise ConvertError("Ese PDF no tiene texto que se pueda copiar (parece un escaneo, o sea, imágenes).")
    return out


def _pdf_images(src, to, workdir, dpi=150):
    exe = shutil.which("pdftoppm")
    if not exe:
        raise ConvertError("Para pasar un PDF a imágenes falta poppler: sudo pacman -S poppler")
    prefix = Path(workdir) / "pag"
    flag = "-png" if to == "png" else "-jpeg"
    r = _run([exe, flag, "-r", str(dpi), str(src), str(prefix)], 300)
    pages = sorted(Path(workdir).glob(f"pag-*.{'png' if to == 'png' else 'jpg'}"), key=lambda p: int(re.search(r"-(\d+)\.", p.name).group(1)))
    if r.returncode != 0 or not pages:
        raise ConvertError("No pude pasar ese PDF a imágenes.")
    return pages


def _flat_rgb(im):
    """Sin transparencia (JPG y PDF no la tienen): se aplana sobre blanco."""
    from PIL import Image
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        return bg
    return im.convert("RGB")


def _load_image(path):
    from PIL import Image, ImageOps
    try:
        im = Image.open(path)
        im.load()
    except Exception:
        raise ConvertError(f"No pude abrir la imagen {Path(path).name}.")
    return ImageOps.exif_transpose(im)


def _save_image(im, to, dest):
    from PIL import Image
    fmt = {"png": "PNG", "jpg": "JPEG", "webp": "WEBP", "bmp": "BMP", "gif": "GIF", "tiff": "TIFF", "pdf": "PDF"}[to]
    if to in ("jpg", "pdf", "bmp"):
        im = _flat_rgb(im)
    elif to == "gif" and im.mode not in ("P", "L"):
        im = im.convert("RGBA") if im.mode in ("RGBA", "LA") else im.convert("RGB")
    kw = {"quality": 92} if to in ("jpg", "webp") else {}
    if to == "pdf":
        kw = {"resolution": 150.0}
    try:
        im.save(dest, fmt, **kw)
    except Exception as e:
        raise ConvertError(f"No pude guardar la imagen como {to}: {e}")


def images_to_pdf(paths, out_dir=None, name=None):
    """Varias imágenes → un solo PDF, una por página y en el orden dado."""
    paths = [Path(p) for p in paths]
    if not paths:
        raise ConvertError("No hay imágenes que unir.")
    for p in paths:
        _check_source(p)
        if kind_of(p) != "imagen":
            raise ConvertError(f"{p.name} no es una imagen.")
    folder = _check_out_dir(out_dir or paths[0].parent)
    pages = [_flat_rgb(_load_image(p)) for p in paths]
    dest = free_name(folder, clean_name(name, "pdf") or (paths[0].stem + (" y otras" if len(paths) > 1 else "")), "pdf")
    try:
        pages[0].save(dest, "PDF", save_all=True, append_images=pages[1:], resolution=150.0)
    except Exception as e:
        dest.unlink(missing_ok=True)
        raise ConvertError(f"No pude crear el PDF: {e}")
    return dest


def convert(path, to, password=None, out_dir=None, name=None):
    """Convierte `path` a `to` y devuelve la ruta creada (un archivo, o una carpeta si un PDF de varias páginas se pasa a imágenes).
    `to` puede ser UNLOCK para quitar la contraseña. `name` es el nombre (sin extensión) del resultado; si falta, el del original. Lanza NeedsPassword / WrongPassword / ConvertError."""
    src = _check_source(path)
    to = norm_format(to)
    kind = kind_of(src)
    folder = _check_out_dir(out_dir or src.parent)
    stem = clean_name(name, to) or default_name(src, to)
    if to != UNLOCK and to not in targets_for(src, protected=False):
        raise ConvertError(f"No sé pasar un archivo {src.suffix} a {to}. Puedo: {', '.join(targets_for(src, protected=False))}.")
    protected = is_protected(src)
    if to == UNLOCK and not protected:
        raise ConvertError("Ese archivo no tiene contraseña.")
    if protected and not password:
        raise NeedsPassword("Ese archivo tiene contraseña: escríbela para poder abrirlo.")
    with tempfile.TemporaryDirectory(prefix="nova-convertir-", dir=_private_tmp()) as tmp:
        tmp = Path(tmp)
        os.chmod(tmp, 0o700)
        work = src
        if protected:
            (tmp / "abierto").mkdir()
            work = tmp / "abierto" / src.name
            _decrypt(src, password, work)
            if to == UNLOCK:
                dest = free_name(folder, stem, src.suffix.lstrip(".").lower())
                shutil.move(str(work), dest)
                return dest
        if kind == "imagen":
            dest = free_name(folder, stem, to)
            _save_image(_load_image(work), to, dest)
            return dest
        if kind == "pdf" and to in ("png", "jpg"):
            pages = _pdf_images(work, to, tmp)
            if len(pages) == 1:
                dest = free_name(folder, stem, to)
                shutil.move(str(pages[0]), dest)
                return dest
            outdir = free_name(folder, f"{stem} (imágenes)", "")
            outdir.mkdir()
            for i, pg in enumerate(pages, 1):
                shutil.move(str(pg), outdir / f"{stem}-{i}.{to}")
            return outdir
        if kind == "pdf" and to == "txt":
            made = _pdf_text(work, tmp)
        elif kind == "pdf" and to in ("docx", "pptx"):
            from nova.system import pdfbuild
            made = pdfbuild.build(work, to, tmp)
        elif kind == "pdf" and to == "odt":  # primero un Word normal y LibreOffice lo guarda como odt
            from nova.system import pdfbuild
            made = _via_libreoffice(pdfbuild.build(work, "docx", tmp), "odt", tmp)
        else:
            made = _via_libreoffice(work, to, tmp)
        dest = free_name(folder, stem, to)
        shutil.move(str(made), dest)
        return dest


def describe_targets(path):
    t = targets_for(path)
    return ", ".join("sin contraseña" if x == UNLOCK else x for x in t)
