"""Lo que el texto del PDF no cuenta y se ve en la página dibujada: líneas de tablas, colores de celdas, dibujos, logos con transparencia, fotos
giradas o recortadas. Lo usa pdfbuild.py para que el Word y el PowerPoint se parezcan al PDF.

Se dibuja la página con `pdftoppm` (poppler) y se analiza con numpy y Pillow, todo en tu equipo:
  · tablas con bordes: se buscan las líneas horizontales y verticales largas y se arma la cuadrícula (con celdas combinadas y colores de relleno);
  · dibujos y formas: lo que hay en la página fuera del texto, de las imágenes normales y de las tablas se recorta tal como se ve;
  · imágenes que `pdftohtml` extrae mal (con transparencia, giradas, recortadas o deformadas) se recortan de la página dibujada en lugar de usar el archivo.
Todas las coordenadas están en puntos del PDF (1 pt = 1/72 de pulgada), con el origen arriba a la izquierda.
"""
import itertools
import shutil
import subprocess
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

_names = itertools.count()
MAX_GRAPHICS = 40
MAX_CELLS = 600


# ───────────────────────── dibujar la página ─────────────────────────
def render(pdf, number, dpi, workdir, crop=None):
    """Una página (o un trozo: crop = x, y, ancho, alto en píxeles) como PNG. Devuelve la ruta o None."""
    exe = shutil.which("pdftoppm")
    if not exe:
        return None
    tag = f"vista{next(_names)}"
    cmd = [exe, "-png", "-r", str(dpi), "-f", str(number), "-l", str(number)]
    if crop:
        x, y, w, h = crop
        cmd += ["-x", str(x), "-y", str(y), "-W", str(w), "-H", str(h)]
    try:
        subprocess.run(cmd + [str(pdf), str(Path(workdir) / tag)], capture_output=True, timeout=180)
    except (subprocess.TimeoutExpired, OSError):
        return None
    found = sorted(Path(workdir).glob(f"{tag}-*.png"))
    return found[0] if found else None


def crop_box(pdf, number, box, page_w, page_h, workdir, dpi=200, margin=1.5):
    """Recorta de la página dibujada la caja (x0, y0, x1, y1) en puntos. PNG si es pequeño, JPG si es grande. Devuelve (ruta, caja usada) o None."""
    x0, y0, x1, y1 = max(0, box[0] - margin), max(0, box[1] - margin), min(page_w, box[2] + margin), min(page_h, box[3] + margin)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    k = dpi / 72.0
    px, py = int(x0 * k), int(y0 * k)
    pw, ph = max(2, int((x1 - x0) * k)), max(2, int((y1 - y0) * k))
    path = render(pdf, number, dpi, workdir, crop=(px, py, pw, ph))
    if path is None:
        return None
    if (x1 - x0) * (y1 - y0) >= 250 * 250:  # fotos y dibujos grandes: JPG para que no pese una barbaridad
        try:
            out = path.with_suffix(".jpg")
            Image.open(path).convert("RGB").save(out, "JPEG", quality=90)
            path = out
        except Exception:
            pass
    return path, (x0, y0, x1, y1)


def inpaint(rgb, boxes, sx, sy, ox=0.0, oy=0.0):
    """Copia de la imagen con cada caja (en puntos; ox, oy = esquina de la imagen en puntos) rellena con el color de lo que la rodea:
    el texto desaparece y el fondo (un color liso, un degradado de gris, una banda) sigue de una pieza."""
    out = rgb.copy()
    H, W = out.shape[:2]
    for x0, y0, x1, y1 in boxes:
        a, b = max(0, int((x0 - ox) * sx) - 1), max(0, int((y0 - oy) * sy) - 1)
        c, d = min(W, int((x1 - ox) * sx) + 2), min(H, int((y1 - oy) * sy) + 2)
        if c - a < 2 or d - b < 2:
            continue
        ring = [out[max(0, b - 2):b, a:c], out[d:min(H, d + 2), a:c], out[b:d, max(0, a - 2):a], out[b:d, c:min(W, c + 2)]]
        ring = np.concatenate([r.reshape(-1, 3) for r in ring if r.size])
        if ring.size:
            out[b:d, a:c] = np.median(ring, axis=0)
    return out


def inpaint_file(path, box, boxes, dpi=200):
    """Quita de un recorte (ya guardado) el texto de `boxes`; box = esquina y tamaño del recorte en puntos."""
    k = dpi / 72.0
    try:
        arr = np.asarray(Image.open(path).convert("RGB"))
        out = inpaint(arr, boxes, k, k, box[0], box[1])
        Image.fromarray(out).save(path, quality=90) if str(path).lower().endswith(".jpg") else Image.fromarray(out).save(path)
    except Exception:
        pass


# ───────────────────────── imágenes extraídas ─────────────────────────
def smask_dims(pdf):
    """{página: {(ancho, alto)}} de las imágenes con máscara de transparencia (pdftohtml las saca sin ella y quedan con fondo negro)."""
    exe = shutil.which("pdfimages")
    dims = defaultdict(set)
    if not exe:
        return dims
    try:
        out = subprocess.run([exe, "-list", str(pdf)], capture_output=True, text=True, timeout=120).stdout
    except (subprocess.TimeoutExpired, OSError):
        return dims
    for line in out.splitlines()[2:]:
        p = line.split()
        if len(p) > 5 and p[2] in ("smask", "mask"):
            try:
                dims[int(p[0])].add((int(p[3]), int(p[4])))
            except ValueError:
                pass
    return dims


def usable_image(path, box_w, box_h, number, dims, workdir):
    """La ruta de la imagen extraída si se puede usar tal cual, o None si hay que recortarla de la página dibujada."""
    try:
        with Image.open(path) as im:
            w, h = im.size
            mode = im.mode
            if (w, h) in dims.get(number, ()):
                return None  # tenía transparencia: el archivo extraído no la conserva
            if box_w <= 0 or box_h <= 0 or abs((w / h) / (box_w / box_h) - 1) > 0.05:
                return None  # girada, recortada o deformada
            if mode in ("RGB", "RGBA", "L", "P", "LA", "1"):
                return Path(path)
            out = Path(workdir) / f"norm{next(_names)}.jpg"  # CMYK y otros modos: Word y PowerPoint no los pintan bien
            im.convert("RGB").save(out, "JPEG", quality=92)
            return out
    except Exception:
        return None


# ───────────────────────── tablas con bordes ─────────────────────────
@dataclass
class Table:
    xs: list
    ys: list
    merges: list = field(default_factory=list)     # (r0, c0, r1, c1) de las celdas combinadas (incluida la de origen)
    fills: dict = field(default_factory=dict)      # (r, c) → "RRGGBB" de las celdas con color de fondo

    @property
    def rows(self):
        return len(self.ys) - 1

    @property
    def cols(self):
        return len(self.xs) - 1

    @property
    def left(self):
        return self.xs[0]

    @property
    def right(self):
        return self.xs[-1]

    @property
    def top(self):
        return self.ys[0]

    @property
    def bottom(self):
        return self.ys[-1]

    def rect(self, r0, c0, r1=None, c1=None):
        r1, c1 = r0 if r1 is None else r1, c0 if c1 is None else c1
        return self.xs[c0], self.ys[r0], self.xs[c1 + 1], self.ys[r1 + 1]

    def contains(self, cx, cy):
        return self.left - 1 <= cx <= self.right + 1 and self.top - 1 <= cy <= self.bottom + 1

    def locate(self, cx, cy, nearest_col=False):
        """(fila, columna) de la celda que contiene el punto, ya resuelta a la celda de origen si está combinada.
        Con nearest_col se elige la columna cuyo centro está más cerca (para texto girado, cuya posición exacta no es fiable)."""
        c = max(0, min(self.cols - 1, np.searchsorted(self.xs, cx, side="right") - 1))
        if nearest_col:
            c = min(range(self.cols), key=lambda k: abs((self.xs[k] + self.xs[k + 1]) / 2 - cx))
        r = max(0, min(self.rows - 1, np.searchsorted(self.ys, cy, side="right") - 1))
        for r0, c0, r1, c1 in self.merges:
            if r0 <= r <= r1 and c0 <= c <= c1:
                return r0, c0
        return int(r), int(c)

    def origins(self):
        """Todas las celdas visibles: (r0, c0, r1, c1) con las combinadas ya unidas."""
        merged = {}
        for m in self.merges:
            for r in range(m[0], m[2] + 1):
                for c in range(m[1], m[3] + 1):
                    merged[(r, c)] = m
        out, seen = [], set()
        for r in range(self.rows):
            for c in range(self.cols):
                m = merged.get((r, c), (r, c, r, c))
                if m not in seen:
                    seen.add(m)
                    out.append(m)
        return out


def _line_segments(mask, minlen, maxthick):
    """Segmentos largos y finos en las filas de `mask`: (posición, inicio, fin) en píxeles. Las filas contiguas con el mismo trazo se unen."""
    open_, done = [], []
    for y in range(mask.shape[0]):
        row = mask[y]
        runs = []
        if row.any():
            d = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
            runs = [(int(a), int(b)) for a, b in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)) if b - a >= minlen]
        for a, b in runs:
            for seg in open_:
                if seg["last"] >= y - 2 and min(b, seg["x1"]) - max(a, seg["x0"]) >= 0.8 * max(b - a, seg["x1"] - seg["x0"]):
                    seg["x0"], seg["x1"], seg["last"] = min(a, seg["x0"]), max(b, seg["x1"]), y
                    seg["ys"].append(y)
                    break
            else:
                open_.append({"x0": a, "x1": b, "last": y, "ys": [y]})
        still = []
        for seg in open_:
            (still if seg["last"] >= y - 2 else done).append(seg)
        open_ = still
    done += open_
    return [((s["ys"][0] + s["ys"][-1]) / 2.0, s["x0"], s["x1"]) for s in done if s["ys"][-1] - s["ys"][0] + 1 <= maxthick]


def _cluster(vals, tol):
    vals = sorted(vals)
    groups = []
    for v in vals:
        if groups and v - groups[-1][-1] <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) / len(g) for g in groups]


def find_tables(rgb, sx, sy, image_boxes=()):
    """Tablas con bordes visibles. `rgb` es la página dibujada (alto × ancho × 3) y sx, sy los píxeles por punto.
    Solo cuentan los trazos negros o grises (los bordes de tabla); el color de una foto o un dibujo no se confunde con una cuadrícula."""
    gray = rgb.mean(axis=2)
    mask = (gray < 190) & ((rgb.max(axis=2).astype(np.int16) - rgb.min(axis=2)) < 45)
    for x0, y0, x1, y1 in image_boxes:
        mask[max(0, int((y0 - 1) * sy)):int((y1 + 1) * sy) + 1, max(0, int((x0 - 1) * sx)):int((x1 + 1) * sx) + 1] = False
    hs = [(y / sy, x0 / sx, x1 / sx) for y, x0, x1 in _line_segments(mask, int(14 * sx), max(3, int(4 * sy)))]
    vs = [(x / sx, y0 / sy, y1 / sy) for x, y0, y1 in _line_segments(np.ascontiguousarray(mask.T), int(14 * sy), max(3, int(4 * sx)))]
    if len(hs) < 2 or len(vs) < 2:
        return []
    tol = 3.0
    parent = list(range(len(hs) + len(vs)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, (y, x0, x1) in enumerate(hs):
        for j, (x, y0, y1) in enumerate(vs):
            if x0 - tol <= x <= x1 + tol and y0 - tol <= y <= y1 + tol:
                parent[find(i)] = find(len(hs) + j)
    groups = defaultdict(lambda: ([], []))
    for i in range(len(hs)):
        groups[find(i)][0].append(hs[i])
    for j in range(len(vs)):
        groups[find(len(hs) + j)][1].append(vs[j])
    tables = []
    for hl, vl in groups.values():
        if len(hl) < 2 or len(vl) < 2:
            continue
        ys, xs = _cluster([h[0] for h in hl], tol), _cluster([v[0] for v in vl], tol)
        if len(ys) < 2 or len(xs) < 2 or (len(ys) - 1) * (len(xs) - 1) < 2 or (len(ys) - 1) * (len(xs) - 1) > MAX_CELLS:
            continue
        if min(b - a for a, b in zip(xs, xs[1:])) < 4 or min(b - a for a, b in zip(ys, ys[1:])) < 4:
            continue
        t = Table(xs, ys)
        t.merges = _merged_cells(t, hl, vl, tol)
        t.fills = _cell_fills(t, rgb, sx, sy)
        tables.append(t)
    # una tabla dentro de otra se queda como contenido de la celda de la grande
    tables.sort(key=lambda t: -(t.right - t.left) * (t.bottom - t.top))
    keep = []
    for t in tables:
        if not any(o.left - 2 <= t.left and t.right <= o.right + 2 and o.top - 2 <= t.top and t.bottom <= o.bottom + 2 for o in keep):
            keep.append(t)
    return keep


def _covered(lines, pos, a, b, tol):
    """Qué parte de [a, b] cubren las líneas que están en `pos`."""
    got = 0.0
    spans = sorted((max(a, s), min(b, e)) for p, s, e in lines if abs(p - pos) <= tol)
    cur = a
    for s, e in spans:
        if e <= cur:
            continue
        got += e - max(s, cur)
        cur = e
    return got / max(1e-6, b - a)


def _merged_cells(t, hl, vl, tol):
    R, C = t.rows, t.cols
    parent = {(r, c): (r, c) for r in range(R) for c in range(C)}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k
    for r in range(1, R):
        for c in range(C):
            if _covered(hl, t.ys[r], t.xs[c], t.xs[c + 1], tol + 1) < 0.6:
                parent[find((r - 1, c))] = find((r, c))
    for c in range(1, C):
        for r in range(R):
            if _covered([(x, y0, y1) for x, y0, y1 in vl], t.xs[c], t.ys[r], t.ys[r + 1], tol + 1) < 0.6:
                parent[find((r, c - 1))] = find((r, c))
    groups = defaultdict(list)
    for k in parent:
        groups[find(k)].append(k)
    merges = []
    for cells in groups.values():
        if len(cells) < 2:
            continue
        r0, r1 = min(r for r, _ in cells), max(r for r, _ in cells)
        c0, c1 = min(c for _, c in cells), max(c for _, c in cells)
        if (r1 - r0 + 1) * (c1 - c0 + 1) != len(cells):
            return []  # combinaciones raras: mejor una tabla simple que una rota
        merges.append((r0, c0, r1, c1))
    return merges


def _cell_fills(t, rgb, sx, sy):
    H, W = rgb.shape[:2]
    fills = {}
    for r0, c0, r1, c1 in t.origins():
        x0, y0, x1, y1 = t.rect(r0, c0, r1, c1)
        pts = [(x0 + 3, y0 + 3), (x1 - 3, y0 + 3), (x0 + 3, y1 - 3), (x1 - 3, y1 - 3)]
        samples = []
        for x, y in pts:
            px, py = int(x * sx), int(y * sy)
            if 0 <= px < W and 0 <= py < H:
                samples.append(rgb[py, px])
        if len(samples) >= 3:
            arr = np.array(samples, dtype=np.int16)
            med = np.median(arr, axis=0)
            if (arr.max(axis=0) - arr.min(axis=0)).max() <= 14 and med.min() < 238 and med.min() > 20:  # un color liso en los cuatro rincones
                fills[(r0, c0)] = "%02X%02X%02X" % tuple(int(v) for v in med)
    return fills


# ───────────────────────── dibujos y formas ─────────────────────────
def find_graphics(rgb, sx, sy, page_w, page_h, text_boxes, image_boxes, table_boxes):
    """Lo que hay dibujado fuera del texto, de las imágenes normales y de las tablas: logos, formas, gráficas, fotos raras…
    Devuelve [{"box": (x0, y0, x1, y1), "fill": porcentaje de tinta}] en puntos."""
    H, W = rgb.shape[:2]
    ink = rgb.min(axis=2) < 232

    def blank(box, m):
        x0, y0, x1, y1 = box
        ink[max(0, int((y0 - m) * sy)):min(H, int((y1 + m) * sy) + 1), max(0, int((x0 - m) * sx)):min(W, int((x1 + m) * sx) + 1)] = False
    for b in text_boxes:
        blank(b, 1.5)
    for b in image_boxes:
        blank(b, 1.5)
    for b in table_boxes:
        blank(b, 3.0)
    cell = 4
    h4, w4 = H // cell, W // cell
    if h4 < 3 or w4 < 3:
        return []
    coarse = ink[:h4 * cell, :w4 * cell].reshape(h4, cell, w4, cell).any(axis=(1, 3))
    grown = coarse.copy()
    r = 2  # junta lo que está a menos de ~4 pt
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            shifted = np.zeros_like(coarse)
            ys0, ys1 = max(0, dy), min(h4, h4 + dy)
            xs0, xs1 = max(0, dx), min(w4, w4 + dx)
            shifted[ys0:ys1, xs0:xs1] = coarse[ys0 - dy:ys1 - dy, xs0 - dx:xs1 - dx]
            grown |= shifted
    seen = np.zeros_like(grown)
    out = []
    page_area = page_w * page_h
    text_area_boxes = list(text_boxes)
    for y in range(h4):
        for x in range(w4):
            if not grown[y, x] or seen[y, x]:
                continue
            stack, ys_, xs_ = [(y, x)], [], []
            seen[y, x] = True
            while stack:
                cy, cx = stack.pop()
                ys_.append(cy)
                xs_.append(cx)
                for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                    if 0 <= ny < h4 and 0 <= nx < w4 and grown[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
            gx0, gx1 = min(xs_) * cell, (max(xs_) + 1) * cell
            gy0, gy1 = min(ys_) * cell, (max(ys_) + 1) * cell
            box = (gx0 / sx, gy0 / sy, gx1 / sx, gy1 / sy)
            bw, bh = box[2] - box[0], box[3] - box[1]
            if bw < 12 or bh < 12 or bw * bh > 0.85 * page_area:
                continue
            ink_px = int(ink[gy0:gy1, gx0:gx1].sum())
            ink_pt2 = ink_px / (sx * sy)
            if ink_pt2 < 50:
                continue
            fill = ink_pt2 / (bw * bh)
            covered = covered_by(box, text_area_boxes)
            if covered > 0.25 and fill < 0.35:
                continue  # el marco o el fondo de un texto: se queda el texto y no se recorta
            out.append({"box": box, "fill": fill})
            if len(out) >= MAX_GRAPHICS:
                return out
    return out


def covered_by(box, boxes):
    """Qué fracción de `box` tapan las cajas de texto (sin contar dos veces lo que se solapa)."""
    x0, y0, x1, y1 = box
    area = max(1e-6, (x1 - x0) * (y1 - y0))
    total = 0.0
    for a, b, c, d in boxes:
        w, h = min(x1, c) - max(x0, a), min(y1, d) - max(y0, b)
        if w > 0 and h > 0:
            total += w * h
    return min(1.0, total / area)
