"""PDF → Word (.docx) y PowerPoint (.pptx) construidos aquí mismo, sin pasar por el importador de PDF de LibreOffice.

Ese importador deja el texto en marcos sueltos y algunos programas se cuelgan al abrir el resultado. Aquí se lee el PDF con `pdftohtml -xml`
(poppler: posición, tamaño, tipo de letra, negrita y cursiva de cada línea, más las imágenes) y, además, se mira la página dibujada
(pdfvision.py) para lo que el texto no cuenta. Se escribe un archivo normal con python-docx / python-pptx:

  · Texto: párrafos que se reajustan, títulos (con su tamaño, tipo de letra y color), listas, alineación centrada o a la derecha.
  · Tablas: las que tienen bordes se reconstruyen con su cuadrícula, celdas combinadas y colores de fondo; las que no, por columnas.
  · Imágenes: las fotos originales, sin recomprimir; las que tienen transparencia, están giradas o recortadas se recortan tal como se ven.
    Varias fotos en la misma fila se quedan en la misma fila, y las que están dentro de una celda, dentro de la celda.
  · Dibujos, logos, formas y gráficas se insertan como imagen (no son texto ni fotos): el texto que llevan dentro forma parte de la imagen.
  · PowerPoint: una diapositiva por página con cada cosa en su posición (incluidas las tablas, como tablas de PowerPoint).
  · Una página escaneada (solo una imagen, sin texto) se inserta como imagen: no hay OCR, así que no habrá texto que editar.
Se quitan los encabezados, pies y números de página que se repiten (en Word). Es una aproximación: el diseño no queda idéntico al PDF.

Todo es local: solo se ejecutan `pdftohtml`, `pdfimages` y `pdftoppm`.
"""
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from nova.system import pdfvision
from nova.system.convert import ConvertError

CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
BULLETS = set("•◦▪●○■□▫‣⁃·∙")
LIST_START = re.compile(r"^(\d{1,3}[\.\)]|[a-zA-Z][\.\)]|[•◦▪●○■□▫‣⁃·∙\-–—])\s+\S")
END_MARK = re.compile(r"[\.\:\;\!\?…»”\)]\s*$")
MAX_PAGES = 600


@dataclass
class Item:
    kind: str                      # "text" | "image"
    top: float
    left: float
    width: float
    height: float
    size: float = 11.0
    family: str = ""
    color: str = "#000000"
    runs: list = field(default_factory=list)   # [(texto, negrita, cursiva)]
    src: str = ""
    rot: bool = False                           # texto girado (pdftohtml lo da con ancho 0)
    anchor: tuple = None                        # (x, y) donde debe quedar el centro del texto girado (el centro de su celda)

    @property
    def text(self):
        return "".join(r[0] for r in self.runs)

    @property
    def right(self):
        return self.left + self.width

    @property
    def bottom(self):
        return self.top + self.height

    @property
    def box(self):
        """Dónde está de verdad el texto en la página dibujada (el texto girado ocupa alto, no ancho)."""
        if self.rot:
            n = max(1, len(self.text.strip()))
            return (self.left - self.size * 1.1, self.top - n * self.size * 0.65, self.left + 1, self.top + self.size * 0.5)  # el texto girado ocupa a la IZQUIERDA de `left`
        return (self.left, self.top, self.right, self.bottom)


@dataclass
class Page:
    number: int
    width: float
    height: float
    items: list = field(default_factory=list)

    def texts(self):
        return [i for i in self.items if i.kind == "text"]

    def images(self):
        return [i for i in self.items if i.kind == "image"]


@dataclass
class Row:
    items: list
    kind: str = "line"     # line | cells | marker
    marker: bool = False   # empieza con viñeta

    @property
    def top(self):
        return min(i.top for i in self.items)

    @property
    def bottom(self):
        return max(i.bottom for i in self.items)

    @property
    def left(self):
        return min(i.left for i in self.items)

    @property
    def right(self):
        return max(i.right for i in self.items)

    @property
    def size(self):
        main = max(self.items, key=lambda i: len(i.text.strip()))
        return main.size


# ───────────────────────── lectura del PDF ─────────────────────────
def _runs(el, bold=False, italic=False):
    out = []
    if el.text:
        out.append((el.text, bold, italic))
    for ch in el:
        out += _runs(ch, bold or ch.tag == "b", italic or ch.tag == "i")
        if ch.tail:
            out.append((ch.tail, bold, italic))
    return out


def _is_marker(text):
    t = text.strip()
    return len(t) == 1 and (t in BULLETS or "\ue000" <= t <= "\uf8ff" or t in "-–—")


def read_pdf(pdf, workdir):
    exe = shutil.which("pdftohtml")
    if not exe:
        raise ConvertError("Para pasar un PDF a Word o PowerPoint falta poppler: sudo pacman -S poppler")
    try:
        r = subprocess.run([exe, "-xml", "-zoom", "1", "-noframes", "-q", "-enc", "UTF-8", str(pdf), "p"], cwd=str(workdir), capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise ConvertError("Leer ese PDF tardó demasiado y lo paré.")
    xml = Path(workdir) / "p.xml"
    if r.returncode != 0 or not xml.exists():
        raise ConvertError("No pude leer ese PDF (¿está dañado?).")
    data = CTRL.sub("", xml.read_text(encoding="utf-8", errors="replace")).encode("utf-8")
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise ConvertError("No pude interpretar el contenido de ese PDF.")
    pages = []
    for pg in root.iter("page"):
        if len(pages) >= MAX_PAGES:
            break
        page = Page(int(pg.get("number", len(pages) + 1)), float(pg.get("width", 612)), float(pg.get("height", 792)))
        fonts = {}
        for fs in pg.findall("fontspec"):
            fonts[fs.get("id")] = (float(fs.get("size", 11) or 11), fs.get("family", ""), fs.get("color", "#000000") or "#000000")
        for el in pg:
            try:
                top, left, w, h = (float(el.get(k, 0)) for k in ("top", "left", "width", "height"))
            except (TypeError, ValueError):
                continue
            if top + h <= 0 or top >= page.height or left + w <= 0 or left >= page.width:
                continue  # fuera de la página (hay PDFs con una copia del contenido fuera): no se ve, no se copia
            if el.tag == "image":
                src = Path(workdir) / (el.get("src") or "")
                if src.is_file() and w >= 6 and h >= 6:
                    page.items.append(Item("image", top, left, w, h, src=str(src)))
            elif el.tag == "text":
                runs = [(CTRL.sub("", t), b, i) for t, b, i in _runs(el) if t]
                if not runs or (not "".join(r[0] for r in runs).strip() and not _is_marker("".join(r[0] for r in runs))):
                    continue
                if len(runs) == 1 and len(runs[0][0].strip()) == 1 and "\ue000" <= runs[0][0].strip() <= "\uf8ff":
                    runs = [("•", runs[0][1], runs[0][2])]  # viñetas de fuentes de símbolos: sin esa fuente se verían vacías
                size, family, color = fonts.get(el.get("font"), (11.0, "", "#000000"))
                rot = w < 1.0
                if rot:
                    w = size * 0.8
                page.items.append(Item("text", top, left, max(w, 1), max(h, 1), size, family, color, runs, rot=rot))
        pages.append(page)
    if not pages:
        raise ConvertError("Ese PDF no tiene páginas que convertir.")
    return pages


def _body_size(pages):
    c = Counter()
    for pg in pages:
        for it in pg.texts():
            c[round(it.size)] += len(it.text.strip())
    return float(c.most_common(1)[0][0]) if c else 11.0


def _drop_page_furniture(pages):
    """Encabezados, pies y números de página que se repiten: no tienen sitio en un documento que se reajusta."""
    if len(pages) < 2:
        return
    seen = Counter()
    zone = []
    for pg in pages:
        for it in pg.texts():
            if it.top < pg.height * 0.07 or it.bottom > pg.height * 0.93:
                key = re.sub(r"\d+", "#", it.text.strip().lower())
                zone.append((pg, it, key))
                seen[(pg.number, key)] += 1
    per_key = Counter(k for (_, k) in seen)
    for pg, it, key in zone:
        if per_key[key] >= 2 or it.text.strip().isdigit():
            pg.items.remove(it)


# ───────────────────────── filas, párrafos y tablas ─────────────────────────
def _rows(items):
    rows = []
    for it in sorted(items, key=lambda i: (i.top + i.height / 2, i.left)):
        cy = it.top + it.height / 2
        for row in reversed(rows[-3:]):
            rcy = (row[0].top + row[0].bottom) / 2
            if abs(cy - rcy) <= 0.5 * min(it.height, row[0].height):
                row.append(it)
                break
        else:
            rows.append([it])
    out = []
    for r in rows:
        r.sort(key=lambda i: i.left)
        row = Row(r)
        if len(r) >= 2 and _is_marker(r[0].text) and (r[1].left - r[0].right) < 3 * r[0].size:
            row.marker = True
        elif len(r) >= 2 and any((b.left - a.right) > 1.6 * max(a.size, b.size) for a, b in zip(r, r[1:])):
            row.kind = "cells"
        out.append(row)
    return out


def _two_columns(page):
    texts = page.texts()
    rows = _rows(texts)
    wide = [r for r in rows if len(r.items) == 2 and all(len(i.text.strip()) >= 25 for i in r.items)]
    if len(wide) >= 6 and len(wide) >= 0.4 * len(rows):
        mid = page.width / 2
        return [i for i in page.items if i.left + i.width / 2 < mid], [i for i in page.items if i.left + i.width / 2 >= mid]
    return None


def _line_runs(row):
    """Los trozos de una línea con los espacios justos entre ellos."""
    runs = []
    prev = None
    for it in row.items:
        if prev is not None:
            gap = it.left - prev.right
            if gap > 0.15 * it.size and not runs[-1][0].endswith(" ") and not it.runs[0][0].startswith(" "):
                runs.append((" ", False, False))
        for t, b, i in it.runs:
            runs.append((t, b, i))
        prev = it
    return runs


def _plain(runs):
    return "".join(r[0] for r in runs)


def _join(par_runs, line_runs):
    """Une dos líneas de un mismo párrafo: «hola-» + «mundo» → «holamundo»; si no, un espacio."""
    prev = _plain(par_runs).rstrip()
    nxt = _plain(line_runs).lstrip()
    if prev.endswith("-") and len(prev) > 1 and prev[-2].isalpha() and nxt[:1].islower():
        t, b, i = par_runs[-1]
        par_runs[-1] = (t.rstrip()[:-1], b, i)
        return par_runs + _strip_left(line_runs)
    if not _plain(par_runs).endswith(" "):
        par_runs = par_runs + [(" ", False, False)]
    return par_runs + _strip_left(line_runs)


def _strip_left(runs):
    runs = list(runs)
    while runs and not runs[0][0].strip():
        runs.pop(0)
    if runs:
        t, b, i = runs[0]
        runs[0] = (t.lstrip(), b, i)
    return runs


def _align(left, right, ctx):
    """left / center / right según dónde está el párrafo respecto a los márgenes del texto de la página."""
    if not ctx:
        return "left"
    lm, rm = ctx["left"], ctx["right"]
    span = ctx.get("span", ctx["w"])
    cx = ctx.get("cx", ctx["w"] / 2)
    if abs((left + right) / 2 - cx) <= 0.03 * span and left - lm > 0.06 * span and rm - right > 0.06 * span:
        return "center"
    if rm - right < ctx.get("rtol", 0.02) * span and left - lm > 0.25 * span:
        return "right"
    return "left"


def _family(items):
    main = max(items, key=lambda i: len(i.text.strip()))
    name = re.sub(r"^[A-Z]{6}\+", "", main.family or "").split(",")[0].split("-")[0].strip()
    name = re.sub(r"(PSMT|MT|PS)$", "", name)
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).strip()


def _blocks(page_items, body, ctx=None, grids=(), tables=True):
    """Lista de bloques en orden de lectura:
    ("par", runs, size, bullet, color, family, align) · ("table", [[runs]]) · ("image", item) · ("grid", Table, celdas)."""
    blocks = []
    texts = [i for i in page_items if i.kind == "text"]
    images = sorted((i for i in page_items if i.kind == "image"), key=lambda i: i.top)
    rows = _rows(texts)
    if not tables:
        for r in rows:
            r.kind = "line"
    seq = sorted([(r.top, 0, r) for r in rows] + [(im.top, 1, im) for im in images] + [(g[0].top, 2, g) for g in grids], key=lambda x: (x[0], x[1]))
    par = None
    table = []

    def flush_par():
        nonlocal par
        if par:
            blocks.append(("par", par["runs"], par["size"], par["bullet"], par["color"], par["family"], _align(par["minleft"], par["right"], ctx)))
        par = None

    def flush_table():
        nonlocal table
        if len(table) >= 2:
            blocks.append(("table", _table_cells(table)))
        else:
            for row in table:
                blocks.append(("par", _tab_runs(row), row.size, False, row.items[0].color, _family(row.items), "left"))
        table = []

    for _, _, el in seq:
        if isinstance(el, tuple):
            flush_par()
            flush_table()
            blocks.append(("grid", el[0], el[1]))
            continue
        if isinstance(el, Item):
            flush_par()
            flush_table()
            blocks.append(("image", el))
            continue
        row = el
        if row.kind == "cells":
            flush_par()
            if table and row.top - table[-1].bottom > 2.2 * row.size:
                flush_table()
            table.append(row)
            continue
        flush_table()
        if row.marker:
            flush_par()
            rest = Row(row.items[1:])
            par = {"runs": _strip_left(_line_runs(rest)), "size": rest.size, "bullet": True, "color": row.items[1].color, "family": _family(rest.items),
                   "right": rest.right, "bottom": row.bottom, "left": row.left, "minleft": rest.left}
            continue
        runs = _line_runs(row)
        text = _plain(runs).strip()
        starts_list = bool(LIST_START.match(text))
        if par is not None:
            gap = row.top - par["bottom"]
            same = abs(row.size - par["size"]) <= 0.8
            near = gap <= 0.55 * par["size"] and abs(row.left - par["left"]) <= 3.5 * par["size"]
            short_end = par.get("last_right", par["right"]) < par["right"] - 4 * par["size"] and END_MARK.search(_plain(par["runs"]))
            if same and near and not starts_list and not short_end:
                par["runs"] = _join(par["runs"], runs)
                par["right"] = max(par["right"], row.right)
                par["minleft"] = min(par["minleft"], row.left)
                par["last_right"] = row.right
                par["bottom"] = row.bottom
                continue
            flush_par()
        par = {"runs": _strip_left(runs), "size": row.size, "bullet": False, "color": row.items[0].color, "family": _family(row.items),
               "right": row.right, "bottom": row.bottom, "left": row.left, "minleft": row.left}
    flush_par()
    flush_table()
    return _group_images(blocks)


def _group_images(blocks):
    """Las imágenes seguidas que están en la misma fila (se solapan en vertical) pasan a ser un solo bloque, de izquierda a derecha."""
    out = []
    for b in blocks:
        if b[0] == "image" and out and out[-1][0] == "images":
            prev = out[-1][1]
            top, bottom = max(i.top for i in prev), min(i.bottom for i in prev)
            if bottom - top >= 0.4 * min(b[1].height, min(i.height for i in prev)):
                prev.append(b[1])
                continue
        if b[0] == "image":
            out.append(("images", [b[1]]))
        else:
            out.append(b)
    return out


def _tab_runs(row):
    runs = []
    for k, it in enumerate(row.items):
        if k:
            runs.append(("\t", False, False))
        runs += it.runs
    return runs


def _table_cells(rows):
    starts = []
    for row in rows:
        for it in row.items:
            if not any(abs(it.left - s) <= 8 for s in starts):
                starts.append(it.left)
    starts.sort()
    grid = []
    for row in rows:
        cells = [[] for _ in starts]
        for it in row.items:
            col = max((k for k, s in enumerate(starts) if s <= it.left + 8), default=0)
            if cells[col]:
                cells[col].append((" ", False, False))
            cells[col] += it.runs
        grid.append(cells)
    return grid


def _headings(blocks_per_page, body):
    """tamaño de letra → nivel de título (1 = el más grande)."""
    sizes = set()

    def walk(blocks):
        for b in blocks:
            if b[0] == "par" and b[2] >= body * 1.18 and len(_plain(b[1])) <= 160:
                sizes.add(round(b[2]))
    for blocks in blocks_per_page:
        walk(blocks)
    return {s: min(k + 1, 3) for k, s in enumerate(sorted(sizes, reverse=True))}


def _rgb(color):
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", color or "")
    return tuple(int(m.group(1)[k:k + 2], 16) for k in (0, 2, 4)) if m else None


def _dark(color):
    c = _rgb(color)
    return c is None or max(c) < 70


# ───────────────────────── análisis de cada página ─────────────────────────
@dataclass
class Model:
    page: Page
    texts: list = field(default_factory=list)     # texto que se queda fuera de tablas y dibujos
    images: list = field(default_factory=list)    # fotos (originales o recortadas) y dibujos, fuera de tablas
    grids: list = field(default_factory=list)     # (Table, {(r0, c0): {"items": [...], "images": [...]}})
    scan: bool = False                            # sin nada que copiar: se pondrá la página como imagen


def _center(it):
    if it.rot:
        return it.left - it.size * 0.5, it.top + 2
    return it.left + it.width / 2, it.top + it.height / 2


def analyze(pdf, page, workdir, dims, dpi, mode="docx"):
    """Todo lo que hay en una página, ya ordenado en texto, imágenes, dibujos y tablas.
    mode "docx": los dibujos se llevan el texto que tienen dentro (si no, quedaría suelto, fuera de su sitio).
    mode "pptx": el texto sigue siendo texto encima del dibujo, que se recorta sin él."""
    model = Model(page)
    texts = list(page.texts())
    images = []
    for im in page.images():
        src = pdfvision.usable_image(im.src, im.width, im.height, page.number, dims, workdir)
        if src:
            im.src = str(src)
            images.append(im)
    tables, graphics = [], []
    absorbed = set()
    try:
        shot = pdfvision.render(pdf, page.number, dpi, workdir)
        if shot:
            rgb = np.asarray(Image.open(shot).convert("RGB"))
            sx, sy = rgb.shape[1] / page.width, rgb.shape[0] / page.height
            tables = [t for t in pdfvision.find_tables(rgb, sx, sy, [(i.left, i.top, i.right, i.bottom) for i in images]) if _is_real_table(t, texts, images)]
            text_boxes = [i.box for i in texts]
            clean = pdfvision.inpaint(rgb, text_boxes, sx, sy)  # sin texto: una banda con texto encima sigue siendo una sola pieza
            found = pdfvision.find_graphics(clean, sx, sy, page.width, page.height, [], [(i.left, i.top, i.right, i.bottom) for i in images],
                                            [(t.left, t.top, t.right, t.bottom) for t in tables])
            for g in found:
                ink_box = g["box"]
                cover = pdfvision.covered_by(ink_box, text_boxes)
                if mode == "docx" and cover > 0.35 and g["fill"] < 0.35:
                    continue  # un marco o un resaltado con texto dentro: en Word se queda el texto
                box, labels = _with_labels(ink_box, texts, page)
                inside = [i for i in texts if box[0] <= _center(i)[0] <= box[2] and box[1] <= _center(i)[1] <= box[3]]
                takes = inside if mode == "docx" else labels  # Word: todo el texto del dibujo; PowerPoint: solo las etiquetas pegadas
                res = pdfvision.crop_box(pdf, page.number, box, page.width, page.height, workdir)
                if res:
                    path, used = res
                    keep = [i.box for i in inside if i not in takes]
                    if keep:
                        pdfvision.inpaint_file(path, used, keep)
                    absorbed.update(id(i) for i in takes)
                    graphics.append((Item("image", used[1], used[0], used[2] - used[0], used[3] - used[1], src=str(path)), g))
            shot.unlink(missing_ok=True)
    except Exception:
        tables, graphics, absorbed = [], [], set()  # sin la vista de la página se sigue con el texto y las imágenes normales
    texts = [t for t in texts if id(t) not in absorbed]
    pics = images + [g[0] for g in graphics]
    for t in tables:
        cells = {}
        keep = []
        inside = []
        rot_pos = _rot_positions(t, texts)
        for it in texts:
            cx, cy = _center(it)
            if t.contains(cx, cy):
                cells.setdefault(rot_pos.get(id(it)) or t.locate(cx, cy), {"items": [], "images": []})["items"].append(it)
                inside.append(it)
            else:
                keep.append(it)
        too_narrow = min(b - a for a, b in zip(t.xs, t.xs[1:])) < 12  # columnas de 6 pt no caben en una tabla de PowerPoint (crecen y se solapan)
        if mode == "pptx" and (too_narrow or _complex_table(cells)):
            res = pdfvision.crop_box(pdf, page.number, (t.left, t.top, t.right, t.bottom), page.width, page.height, workdir)
            if res:
                path, used = res
                erase = [i.box for i in inside if not i.rot]
                for it in inside:
                    if it.rot:  # su caja exacta no es fiable: se borra el interior de su celda, sin tocar las líneas
                        r0, c0 = rot_pos.get(id(it)) or t.locate(*_center(it), nearest_col=True)
                        origin = next((m for m in t.origins() if m[0] == r0 and m[1] == c0), (r0, c0, r0, c0))
                        x0, y0, x1, y1 = t.rect(*origin)
                        it.anchor = ((x0 + x1) / 2, (y0 + y1) / 2)
                        erase.append((x0 + 1.5, y0 + 1.5, x1 - 1.5, y1 - 1.5))
                pdfvision.inpaint_file(path, used, erase)
                pics.append(Item("image", used[1], used[0], used[2] - used[0], used[3] - used[1], src=str(path)))
                continue  # el texto se queda donde estaba (en `texts`) y la tabla es el fondo sin texto
        texts = keep
        keep = []
        for im in pics:
            cx, cy = _center(im)
            if t.contains(cx, cy):
                cells.setdefault(t.locate(cx, cy), {"items": [], "images": []})["images"].append(im)
            else:
                keep.append(im)
        pics = keep
        model.grids.append((t, cells))
    model.texts, model.images = texts, pics
    model.scan = not (texts or pics or model.grids)
    return model


def _with_labels(box, texts, page, reach=14.0, max_chars=14):
    """Amplía la caja de un dibujo con los textos cortos que tiene pegados (etiquetas, ejes, leyendas). Devuelve (caja, etiquetas)."""
    x0, y0, x1, y1 = box
    labels = []
    if (x1 - x0) * (y1 - y0) > 0.5 * page.width * page.height:
        return box, labels
    ex0, ey0, ex1, ey1 = x0 - reach, y0 - reach, x1 + reach, y1 + reach
    for it in texts:
        bx0, by0, bx1, by1 = it.box
        if len(it.text.strip()) <= max_chars and ex0 <= bx0 and bx1 <= ex1 and ey0 <= by0 and by1 <= ey1:
            labels.append(it)
            x0, y0, x1, y1 = min(x0, bx0), min(y0, by0), max(x1, bx1), max(y1, by1)
    return (x0, y0, x1, y1), labels


def _is_real_table(t, texts, images):
    """Una cuadrícula con la mayoría de las celdas vacías no es una tabla (suele ser una gráfica o un dibujo): se deja para recortarla como imagen."""
    origins = t.origins()
    filled = set()
    for it in list(texts) + list(images):
        cx, cy = _center(it)
        if t.contains(cx, cy):
            filled.add(t.locate(cx, cy))
    return len(filled) >= 0.5 * len(origins)


def _origin(t, r, c):
    for r0, c0, r1, c1 in t.merges:
        if r0 <= r <= r1 and c0 <= c <= c1:
            return r0, c0
    return r, c


def _rot_positions(t, texts):
    """Celda de cada texto girado de la tabla: de izquierda a derecha, una columna distinta cada uno (su posición exacta no es fiable)."""
    pos, by_row = {}, {}
    for it in texts:
        if it.rot:
            cx, cy = _center(it)
            if t.contains(cx, cy):
                by_row.setdefault(t.locate(cx, cy)[0], []).append(it)
    for r, items in by_row.items():
        prev = -1
        for it in sorted(items, key=lambda i: _center(i)[0]):
            cx = _center(it)[0]
            cols = [c for c in range(prev + 1, t.cols)] or [t.cols - 1]
            c = min(cols if prev < 0 else cols[:4], key=lambda k: abs((t.xs[k] + t.xs[k + 1]) / 2 - cx))  # el primero busca en toda la fila
            prev = c
            pos[id(it)] = _origin(t, r, c)
    return pos


def _complex_table(cells):
    """¿Hay celdas con texto colocado a mano (varios tamaños, columnas dentro de la celda, líneas sueltas)? Esas no caben en una tabla de PowerPoint."""
    for spec in cells.values():
        items = spec["items"]
        if not items:
            continue
        rows = _rows(items)
        if max(i.size for i in items) - min(i.size for i in items) > 4 and len(items) > 1:
            return True  # un título grande y letra pequeña en la misma celda: está colocado a mano
        if any(r.kind == "cells" for r in rows):
            return True
        if any(max(i.size for i in r.items) - min(i.size for i in r.items) > 4 for r in rows):
            return True
        lefts = [r.left for r in rows if not r.marker]
        if len(rows) >= 3 and max(lefts) - min(lefts) > 40:
            return True
        if len({round(i.size) for i in items}) > 2 and len(rows) > 2:
            return True
    return False


def _dpi_for(pages):
    first = pages[0]
    dpi = 144 if len(pages) <= 30 else 100
    return max(40, min(dpi, int(2400 * 72 / max(first.width, first.height, 1))))


def _models(pdf, pages, workdir, mode="docx"):
    dims = pdfvision.smask_dims(pdf)
    dpi = _dpi_for(pages)
    for pg in pages:
        yield analyze(pdf, pg, workdir, dims, dpi, mode)


def _render_page(pdf, number, workdir):
    return pdfvision.render(pdf, number, 110, workdir)


# ───────────────────────── Word ─────────────────────────
def to_docx(pdf, dest, workdir):
    try:
        import docx
        from docx.enum.table import WD_ROW_HEIGHT_RULE
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from docx.shared import Pt, RGBColor
    except ImportError:
        raise ConvertError("Falta python-docx: ejecuta ./install.sh para instalarlo.")
    pages = read_pdf(pdf, workdir)
    _drop_page_furniture(pages)
    body = _body_size(pages)
    doc = docx.Document()
    first = pages[0]
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Pt(first.width), Pt(first.height)
    margin = Pt(min(64, first.width * 0.11))
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = margin
    usable = first.width - 2 * margin.pt
    ALIGN = {"left": WD_ALIGN_PARAGRAPH.LEFT, "center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT}

    models = list(_models(pdf, pages, workdir, "docx"))
    per_page = []
    for m in models:
        xs = [i.left for i in m.texts] or [0]
        rs = [i.right for i in m.texts] or [m.page.width]
        ctx = {"w": m.page.width, "left": min(xs), "right": max(rs)}
        cols = _two_columns(m.page) if not m.grids else None
        if cols:
            blocks = sum((_blocks([i for i in c if i in m.texts or i in m.images], body, ctx) for c in cols), [])
        else:
            blocks = _blocks(m.texts + m.images, body, ctx, grids=m.grids)
        per_page.append((m, blocks, ctx))
    levels = _headings([b for _, b, _ in per_page], body)
    state = {"empty": True}
    m_page_w = [first.width]

    def style_run(r, size, color, family, bold, italic, heading=False):
        r.bold = bold or None
        r.italic = italic or None
        r.font.size = Pt(max(1, round(size * 2) / 2))
        if family:
            r.font.name = family
        rgb = _rgb(color)
        if heading:
            r.font.color.rgb = RGBColor(*(rgb or (0, 0, 0)))
        elif rgb and not _dark(color):
            r.font.color.rgb = RGBColor(*rgb)

    def add_runs(par, runs, size, color, family, heading=False):
        for text, bold, italic in runs:
            if not text:
                continue
            for k, part in enumerate(text.split("\t")):
                if k:
                    par.add_run().add_tab()
                if part:
                    style_run(par.add_run(part), size, color, family, bold, italic, heading)

    def write(container, blocks, avail, ctx, in_cell=False):
        for block in blocks:
            kind = block[0]
            if kind == "images":
                group = sorted(block[1], key=lambda i: i.left)
                gap_pt = [max(0.0, b.left - a.right) for a, b in zip(group, group[1:])]
                total = sum(i.width for i in group) + sum(gap_pt)
                k = min(1.0, avail / total) if total else 1.0
                par = container.add_paragraph()
                par.paragraph_format.space_after = Pt(2)
                if ctx and not in_cell:
                    cx = (group[0].left + group[-1].right) / 2
                    if abs(cx - ctx["w"] / 2) <= 0.06 * ctx["w"] and total < 0.9 * avail:
                        par.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    elif ctx["right"] - group[-1].right < 0.02 * ctx["w"] and group[0].left - ctx["left"] > 0.4 * ctx["w"]:
                        par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                for n, im in enumerate(group):
                    try:
                        par.add_run().add_picture(im.src, width=Pt(max(6, im.width * k)))
                        state["empty"] = False
                    except Exception:
                        continue
                    if n < len(gap_pt) and gap_pt[n] > 4:
                        par.add_run("\u2003" * min(14, max(1, round(gap_pt[n] * k / 11))))
            elif kind == "grid":
                write_grid(container, block[1], block[2], avail)
            elif kind == "table":
                grid = block[1]
                table = container.add_table(rows=len(grid), cols=len(grid[0]))
                table.style = "Table Grid"
                for r, cells in enumerate(grid):
                    for c, runs in enumerate(cells):
                        add_runs(table.cell(r, c).paragraphs[0], runs, body, "#000000", "")
                container.add_paragraph()
                state["empty"] = False
            else:
                _, runs, size, bullet, color, family, align = block
                if not _plain(runs).strip():
                    continue
                level = levels.get(round(size)) if len(_plain(runs)) <= 160 and size >= body * 1.18 and not in_cell else None
                if level:
                    par = container.add_paragraph(style=f"Heading {level}")
                    add_runs(par, [(t, False, i) for t, _, i in runs], size, color, family, True)
                else:
                    par = container.add_paragraph(style="List Bullet" if bullet and not in_cell else None)
                    add_runs(par, ([("• ", False, False)] if bullet and in_cell else []) + list(runs), size, color, family)
                par.alignment = ALIGN.get(align, WD_ALIGN_PARAGRAPH.LEFT)
                if in_cell:
                    par.paragraph_format.space_after = Pt(0)
                state["empty"] = False

    def write_grid(container, t, cells, avail):
        k = min(1.0, avail / max(1.0, t.right - t.left))
        table = container.add_table(rows=t.rows, cols=t.cols)
        table.style = "Table Grid"
        table.autofit = False
        margins = OxmlElement("w:tblCellMar")  # márgenes pequeños: con los de Word (5 pt) el texto de las columnas estrechas se parte letra a letra
        for side, twips in (("top", 0), ("left", 30), ("bottom", 0), ("right", 30)):
            el = OxmlElement(f"w:{side}")
            el.set(qn("w:w"), str(twips))
            el.set(qn("w:type"), "dxa")
            margins.append(el)
        look = table._tbl.tblPr.find(qn("w:tblLook"))
        if look is not None:
            look.addprevious(margins)
        else:
            table._tbl.tblPr.append(margins)
        for c in range(t.cols):
            w = Pt((t.xs[c + 1] - t.xs[c]) * k)
            table.columns[c].width = w
            for r in range(t.rows):
                table.cell(r, c).width = w
        for r in range(t.rows):
            table.rows[r].height = Pt(max(8, (t.ys[r + 1] - t.ys[r]) * 0.98))
            table.rows[r].height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
        for r0, c0, r1, c1 in t.merges:
            table.cell(r0, c0).merge(table.cell(r1, c1))
        for r0, c0, r1, c1 in t.origins():
            cell = table.cell(r0, c0)
            fill = t.fills.get((r0, c0))
            if fill:
                tcPr = cell._tc.get_or_add_tcPr()
                shd = OxmlElement("w:shd")
                shd.set(qn("w:val"), "clear")
                shd.set(qn("w:color"), "auto")
                shd.set(qn("w:fill"), fill)
                tcPr.append(shd)
            content = cells.get((r0, c0))
            if content and content["items"] and all(i.rot for i in content["items"]):
                tcPr = cell._tc.get_or_add_tcPr()
                direction = OxmlElement("w:textDirection")
                direction.set(qn("w:val"), "btLr")  # el texto se lee de abajo arriba, como en el PDF
                tcPr.append(direction)
            if not content:
                continue
            x0, _, x1, _ = t.rect(r0, c0, r1, c1)
            cctx = {"w": m_page_w[0], "left": x0, "right": x1, "cx": (x0 + x1) / 2, "span": x1 - x0, "rtol": 0.14}
            blocks = _blocks(content["items"] + content["images"], body, cctx, tables=False)
            first_par = cell.paragraphs[0]
            write(cell, blocks, max(20.0, (x1 - x0) * k - 10), None, in_cell=True)
            if len(cell.paragraphs) > 1 and not first_par.text and not first_par._element.xpath(".//pic:pic"):
                first_par._element.getparent().remove(first_par._element)
        container.add_paragraph().paragraph_format.space_after = Pt(0)

    for m, blocks, ctx in per_page:
        m_page_w[0] = m.page.width
        if m.scan:
            img = _render_page(pdf, m.page.number, workdir)
            if img:
                doc.add_picture(str(img), width=Pt(min(usable, m.page.width)))
                state["empty"] = False
            continue
        write(doc, blocks, usable, ctx)
    if state["empty"]:
        raise ConvertError("No encontré nada que copiar en ese PDF.")
    doc.save(str(dest))
    return Path(dest)


# ───────────────────────── PowerPoint ─────────────────────────
NO_STYLE_GRID = "{5940675A-B579-460E-94D1-54222C63F5DA}"  # «Sin estilo, cuadrícula de tabla»: bordes finos y sin colores de tema


def to_pptx(pdf, dest, workdir):
    try:
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
        from pptx.oxml.ns import qn
        from pptx.oxml.xmlchemy import OxmlElement
        from pptx.util import Pt
    except ImportError:
        raise ConvertError("Falta python-pptx: ejecuta ./install.sh para instalarlo.")
    pages = read_pdf(pdf, workdir)
    first = pages[0]
    k = min(1.0, 4000.0 / max(first.width, first.height))  # PowerPoint no admite diapositivas de más de 56 pulgadas
    prs = Presentation()
    prs.slide_width, prs.slide_height = Pt(first.width * k), Pt(first.height * k)
    blank = prs.slide_layouts[6]

    def fmt_run(r, size, bold, italic, family, color):
        r.font.size = Pt(max(1, round(size * k * 2) / 2))
        r.font.bold = bold or None
        r.font.italic = italic or None
        if family:
            r.font.name = family
        rgb = _rgb(color)
        if rgb:
            r.font.color.rgb = RGBColor(*rgb)

    def set_borders(cell):
        """Borde negro fino en los cuatro lados (explícito: no todos los programas entienden el estilo de tabla)."""
        tcPr = cell._tc.get_or_add_tcPr()
        for pos, tag in enumerate(("a:lnL", "a:lnR", "a:lnT", "a:lnB")):
            ln = OxmlElement(tag)
            ln.set("w", "9525")
            ln.set("cap", "flat")
            ln.set("cmpd", "sng")
            ln.set("algn", "ctr")
            fill = OxmlElement("a:solidFill")
            clr = OxmlElement("a:srgbClr")
            clr.set("val", "000000")
            fill.append(clr)
            ln.append(fill)
            dash = OxmlElement("a:prstDash")
            dash.set("val", "solid")
            ln.append(dash)
            tcPr.insert(pos, ln)

    def add_table(slide, t, cells):
        gf = slide.shapes.add_table(t.rows, t.cols, Pt(t.left * k), Pt(t.top * k), Pt((t.right - t.left) * k), Pt((t.bottom - t.top) * k))
        table = gf.table
        table.first_row = False
        table.horz_banding = False
        style = gf._element.graphic.graphicData.tbl.tblPr.find(qn("a:tblStyleId"))
        if style is not None:
            style.text = NO_STYLE_GRID
        for c in range(t.cols):
            table.columns[c].width = Pt((t.xs[c + 1] - t.xs[c]) * k)
        for r in range(t.rows):
            table.rows[r].height = Pt((t.ys[r + 1] - t.ys[r]) * k)
        for r0, c0, r1, c1 in t.merges:
            table.cell(r0, c0).merge(table.cell(r1, c1))
        for r0, c0, r1, c1 in t.origins():
            cell = table.cell(r0, c0)
            narrow = (t.xs[c1 + 1] - t.xs[c0]) * k < 20  # en columnas estrechas los márgenes ensancharían la tabla
            cell.margin_left = cell.margin_right = Pt(0.5 if narrow else 3)
            cell.margin_top = cell.margin_bottom = Pt(0.5 if narrow else 1.5)
            spec = cells.get((r0, c0))
            if spec and spec["items"] and all(i.rot for i in spec["items"]):
                cell._tc.get_or_add_tcPr().set("vert", "vert270")
            cell.vertical_anchor = MSO_ANCHOR.TOP
            fill = t.fills.get((r0, c0))
            if fill:
                cell.fill.solid()
                cell.fill.fore_color.rgb = RGBColor.from_string(fill)
            else:
                cell.fill.background()  # sin relleno: si no, PowerPoint pinta las celdas con el color del tema
            set_borders(cell)
            content = cells.get((r0, c0))
            if not content:
                continue
            tf = cell.text_frame
            tf.word_wrap = True
            first_par = True
            x0, _, x1, _ = t.rect(r0, c0, r1, c1)
            cctx = {"w": x1, "left": x0, "right": x1, "cx": (x0 + x1) / 2, "span": x1 - x0, "rtol": 0.14}
            for block in _blocks(content["items"], body_size, cctx, tables=False):
                if block[0] != "par":
                    continue
                _, runs, size, bullet, color, family, align = block
                par = tf.paragraphs[0] if first_par else tf.add_paragraph()
                par.alignment = {"center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}.get(align, PP_ALIGN.LEFT)
                first_par = False
                for text, bold, italic in ([("• ", False, False)] if bullet else []) + list(runs):
                    if text:
                        r = par.add_run()
                        r.text = text.replace("\t", "    ")
                        fmt_run(r, size, bold, italic, family, color)

    body_size = _body_size(pages)
    for m in _models(pdf, pages, workdir, "pptx"):
        slide = prs.slides.add_slide(blank)
        if m.scan:
            scan = _render_page(pdf, m.page.number, workdir)
            if scan:
                slide.shapes.add_picture(str(scan), 0, 0, prs.slide_width, prs.slide_height)
            continue
        for im in sorted(m.images, key=lambda i: -i.width * i.height):  # las grandes al fondo
            try:
                slide.shapes.add_picture(im.src, Pt(im.left * k), Pt(im.top * k), Pt(im.width * k), Pt(im.height * k))
            except Exception:
                pass
        for t, cells in m.grids:
            add_table(slide, t, cells)
            for content in cells.values():  # las fotos dentro de una celda, encima de la tabla y en su sitio
                for im in content["images"]:
                    try:
                        slide.shapes.add_picture(im.src, Pt(im.left * k), Pt(im.top * k), Pt(im.width * k), Pt(im.height * k))
                    except Exception:
                        pass
        for it in [i for i in m.texts if i.rot]:
            text = it.text.strip()
            if not text:
                continue
            w, h = len(text) * it.size * 0.62 * k + 3, it.size * 1.3 * k
            cx, cy = it.anchor or (it.left - it.size * 0.5, it.top)
            tb = slide.shapes.add_textbox(Pt(cx * k - w / 2), Pt(cy * k - h / 2), Pt(w), Pt(h))
            tb.rotation = 270  # de abajo arriba, como en el PDF
            tf = tb.text_frame
            tf.word_wrap = False
            tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
            tf.vertical_anchor = MSO_ANCHOR.MIDDLE
            par = tf.paragraphs[0]
            par.alignment = PP_ALIGN.CENTER
            for txt, bold, italic in it.runs:
                if txt:
                    r = par.add_run()
                    r.text = txt
                    fmt_run(r, it.size, bold, italic, _family([it]), it.color)
        for row in _rows([i for i in m.texts if not i.rot]):
            segments, cur = [], [row.items[0]]
            for a, b in zip(row.items, row.items[1:]):
                if b.left - a.right > 1.6 * max(a.size, b.size) or abs(a.size - b.size) > 1.2 or a.family != b.family:
                    segments.append(cur)
                    cur = []
                cur.append(b)
            segments.append(cur)
            for seg in segments:
                runs = _line_runs(Row(seg))
                if not _plain(runs).strip():
                    continue
                left, top = seg[0].left * k, min(i.top for i in seg) * k
                width = (seg[-1].right - seg[0].left) * k
                height = max(i.height for i in seg) * k
                tb = slide.shapes.add_textbox(Pt(left), Pt(top), Pt(width * 1.1 + 4), Pt(height))
                tf = tb.text_frame
                tf.word_wrap = False
                tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
                tf.vertical_anchor = MSO_ANCHOR.TOP
                par = tf.paragraphs[0]
                main = max(seg, key=lambda i: len(i.text.strip()))
                family = _family(seg)
                for text, bold, italic in runs:
                    if text:
                        r = par.add_run()
                        r.text = text
                        fmt_run(r, main.size, bold, italic, family, main.color)
    prs.save(str(dest))
    return Path(dest)


def build(pdf, to, workdir):
    """PDF → docx o pptx dentro de `workdir`; devuelve la ruta creada."""
    dest = Path(workdir) / f"resultado.{to}"
    return (to_docx if to == "docx" else to_pptx)(pdf, dest, workdir)
