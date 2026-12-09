"""Actualiza Nova desde un zip o una carpeta nueva SIN tocar tus datos.

    ./actualizar.sh                       (busca el asistente*.zip más reciente en Descargas)
    ./actualizar.sh ~/Descargas/asistente.zip
    ./actualizar.sh ~/otra/carpeta --dry-run      (solo muestra qué cambiaría)

Qué conserva: `.env`, `.venv/`, `voices/`, `models/`, `bin/` (y todo lo de ~/.config/asistente y ~/.local/share/asistente).
Qué reemplaza: el código (`nova/`, `tests/`, `scripts/`, `deploy/`, `ejemplos/`: ahí se borran los archivos que ya no existen) y los
archivos sueltos de la raíz. Antes hace una copia de seguridad del código en ~/.local/share/asistente/backups (las 5 últimas).
Si cambió requirements.txt, instala las dependencias nuevas con uv (como install.sh).
"""
import argparse
import filecmp
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKUPS = Path.home() / ".local/share/asistente/backups"
KEEP = {".env", ".venv", "voices", "models", "bin", "backups", ".git"}       # nunca se tocan en la raíz
CODE_DIRS = {"nova", "tests", "scripts", "deploy", "ejemplos", ".vscode"}     # se sincronizan exactamente (se borra lo obsoleto)
SKIP = {"__pycache__", ".pytest_cache"}
KEEP_BACKUPS = 5


def find_default_zip():
    cands = []
    for d in ("~/Descargas", "~/Downloads", "~"):
        base = Path(d).expanduser()
        if base.is_dir():
            cands += [p for p in base.glob("asistente*.zip") if p.is_file()]
    return max(cands, key=lambda p: p.stat().st_mtime) if cands else None


def locate_project(base):
    """La carpeta (dentro de `base`) que contiene main.py y nova/: sirve un zip con carpeta raíz o sin ella."""
    for cand in [base, *sorted(p for p in base.rglob("*") if p.is_dir())][:400]:
        if (cand / "main.py").is_file() and (cand / "nova").is_dir():
            return cand
    return None


def _files(root):
    """Rutas relativas de todos los archivos que Nova gestiona bajo `root`."""
    out = []
    for top in sorted(root.iterdir()):
        if top.name in KEEP or top.name in SKIP:
            continue
        if top.is_dir():
            for p in sorted(top.rglob("*")):
                if p.is_file() and not (SKIP & set(p.relative_to(root).parts)):
                    out.append(p.relative_to(root))
        elif top.is_file():
            out.append(top.relative_to(root))
    return out


def plan(new_root, old_root=None):
    old_root = old_root or ROOT
    """→ (añadidos, cambiados, borrados, sin_cambios) como listas de rutas relativas."""
    new = set(_files(new_root))
    old = set(_files(old_root))
    added = sorted(new - old)
    changed = sorted(p for p in new & old if not filecmp.cmp(new_root / p, old_root / p, shallow=False))
    # solo se borra lo obsoleto dentro de las carpetas de código; nunca archivos sueltos tuyos de la raíz
    removed = sorted(p for p in old - new if p.parts[0] in CODE_DIRS)
    same = len(new & old) - len(changed)
    return added, changed, removed, same


def backup(old_root=None, dest=None):
    old_root = old_root or ROOT
    dest = dest or BACKUPS
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / time.strftime("asistente-%Y%m%d-%H%M%S.tar.gz")
    with tarfile.open(path, "w:gz") as tar:
        for rel in _files(old_root):
            tar.add(old_root / rel, arcname=f"asistente/{rel}")
    olds = sorted(dest.glob("asistente-*.tar.gz"))
    for p in olds[:-KEEP_BACKUPS]:
        p.unlink(missing_ok=True)
    return path


def apply(new_root, old_root=None):
    old_root = old_root or ROOT
    added, changed, removed, _ = plan(new_root, old_root)
    for rel in added + changed:
        dst = old_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(new_root / rel, dst)
    for rel in removed:
        (old_root / rel).unlink(missing_ok=True)
    for c in CODE_DIRS:  # carpetas que quedaron vacías tras borrar lo obsoleto
        d = old_root / c
        for sub in sorted((p for p in d.rglob("*") if p.is_dir()), reverse=True) if d.is_dir() else []:
            try:
                sub.rmdir()
            except OSError:
                pass
    for sh in old_root.glob("*.sh"):
        sh.chmod(sh.stat().st_mode | 0o111)
    return added, changed, removed


def _env_keys(path):
    keys = set()
    if path.is_file():
        for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = ln.strip().lstrip("#").strip()
            k = ln.split("=", 1)[0].strip()
            if "=" in ln and k.isupper() and k.replace("_", "").isalnum():
                keys.add(k)
    return keys


def new_env_vars(before, old_root=None):
    """Opciones que la versión nueva añadió a `.env.example` (`before` = las que tenía antes). Todas tienen valor por defecto: es solo informativo."""
    old_root = old_root or ROOT
    return sorted(_env_keys(old_root / ".env.example") - set(before))


def install_deps(old_root=None):
    old_root = old_root or ROOT
    """Instala las dependencias de requirements.txt con uv (igual que install.sh, sin piper-tts, que se instala aparte)."""
    py = old_root / ".venv/bin/python"
    if not (shutil.which("uv") and py.exists()):
        return False, f"Instálalas a mano: uv pip install --python {py} -r requirements.txt"
    req = [ln for ln in (old_root / "requirements.txt").read_text().splitlines() if not ln.startswith("piper-tts")]
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write("\n".join(req) + "\n")
    try:
        r = subprocess.run(["uv", "pip", "install", "--python", str(py), "-r", f.name], capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    return r.returncode == 0, (r.stderr or r.stdout).strip()[-300:]


def nova_running():
    try:
        return subprocess.run(["pgrep", "-f", str(ROOT / "main.py")], capture_output=True).returncode == 0 or \
            subprocess.run(["pgrep", "-f", "python.* main.py"], capture_output=True).returncode == 0
    except OSError:
        return False


def main(argv=None):
    ap = argparse.ArgumentParser(description="Actualiza Nova desde un zip o carpeta nueva conservando tus datos.")
    ap.add_argument("origen", nargs="?", help="zip o carpeta con la versión nueva (sin esto, el asistente*.zip más reciente de Descargas)")
    ap.add_argument("--dry-run", action="store_true", help="solo muestra qué cambiaría")
    ap.add_argument("--yes", "-y", action="store_true", help="no pedir confirmación")
    ap.add_argument("--no-backup", action="store_true", help="no hacer copia de seguridad antes")
    ap.add_argument("--no-deps", action="store_true", help="no instalar dependencias aunque cambie requirements.txt")
    a = ap.parse_args(argv)

    src = Path(a.origen).expanduser() if a.origen else find_default_zip()
    if not src or not src.exists():
        print("No encontré qué instalar. Pasa la ruta: ./actualizar.sh ~/Descargas/asistente.zip", file=sys.stderr)
        return 2
    tmp = None
    try:
        if src.is_file():
            if not zipfile.is_zipfile(src):
                print(f"{src} no es un zip.", file=sys.stderr)
                return 2
            tmp = tempfile.TemporaryDirectory()
            with zipfile.ZipFile(src) as z:
                for m in z.namelist():  # un zip no debe poder escribir fuera de su carpeta
                    if Path(m).is_absolute() or ".." in Path(m).parts:
                        print(f"El zip trae una ruta peligrosa ({m}); no sigo.", file=sys.stderr)
                        return 2
                z.extractall(tmp.name)
            base = Path(tmp.name)
        else:
            base = src
        new_root = locate_project(base)
        if not new_root:
            print(f"En {src} no veo un proyecto de Nova (falta main.py y nova/).", file=sys.stderr)
            return 2
        if new_root.resolve() == ROOT:
            print("El origen es la propia carpeta de Nova: no hay nada que actualizar.", file=sys.stderr)
            return 2

        added, changed, removed, same = plan(new_root)
        print(f"Origen: {src}\nNueva: {len(added)} · Cambiadas: {len(changed)} · Obsoletas (se borran): {len(removed)} · Iguales: {same}")
        for tag, items in (("+", added), ("~", changed), ("-", removed)):
            for rel in items[:25]:
                print(f"  {tag} {rel}")
            if len(items) > 25:
                print(f"  {tag} … y {len(items) - 25} más")
        if not (added or changed or removed):
            print("Ya tienes esta versión.")
            return 0
        if a.dry_run:
            print("\n(--dry-run: no se tocó nada)")
            return 0
        if not a.yes and sys.stdin.isatty():
            if input("\n¿Aplicar? Tu .env, voces, modelos y entorno no se tocan [S/n] ").strip().lower() in ("n", "no"):
                print("Cancelado.")
                return 1
        env_before = _env_keys(ROOT / ".env.example")
        req_before = (ROOT / "requirements.txt").read_bytes() if (ROOT / "requirements.txt").exists() else b""
        if not a.no_backup:
            print("Copia de seguridad:", backup())
        apply(new_root)
        print("\nListo: código actualizado.")
        req_after = (ROOT / "requirements.txt").read_bytes() if (ROOT / "requirements.txt").exists() else b""
        if req_after != req_before and not a.no_deps:
            print("requirements.txt cambió: instalando dependencias…")
            ok, msg = install_deps()
            print("Dependencias:", "listas" if ok else f"NO se instalaron. {msg}")
        extra = new_env_vars(env_before)
        if extra:
            print("Opciones nuevas disponibles en .env.example (todas tienen valor por defecto): " + ", ".join(extra))
        if nova_running():
            print("Nova está abierta: ciérrala y vuelve a abrirla para usar la versión nueva.")
        print("Para comprobar que todo va bien: ./run.sh --doctor")
        return 0
    finally:
        if tmp:
            tmp.cleanup()


if __name__ == "__main__":
    sys.exit(main())
