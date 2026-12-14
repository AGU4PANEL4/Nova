"""Cuánto tarda Nova en cada turno: oír → pensar → empezar a hablar → terminar. Sirve para saber DÓNDE se pierde el tiempo (la voz, el modelo, una
herramienta lenta…) en vez de notarlo a ojo. Solo se guardan tiempos y de qué tipo fue el turno (modelo o respuesta local), NUNCA lo que dijiste.

Se guarda en ~/.local/share/asistente/latency.jsonl (los últimos MAX turnos) y se ve con `./run.sh --latency` o dentro del reporte (`--report`).
"""
import json
import os
import statistics
import threading
import time
from pathlib import Path

PATH = Path.home() / ".local/share/asistente/latency.jsonl"
MAX = 300
_lock = threading.Lock()
STAGES = (("stt", "oír y transcribir"), ("token", "primer token del modelo"), ("sentence", "primera frase lista para hablar"),
          ("audio", "empieza a sonar"), ("total", "turno completo"))


def record(kind, **stages):
    """Anota un turno. `kind`: «modelo» (pasó por el LLM) o «local» (resuelto sin modelo). Cada etapa va en segundos desde el inicio del turno (o None)."""
    row = {"t": int(time.time()), "kind": kind}
    row.update({k: round(float(v), 3) for k, v in stages.items() if isinstance(v, (int, float)) and v >= 0})
    try:
        with _lock:
            PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            _trim()
    except OSError:
        pass  # medir nunca debe romper el asistente


def _trim():
    try:
        if PATH.stat().st_size < MAX * 220:
            return
        lines = PATH.read_text(encoding="utf-8").splitlines()[-MAX:]
        tmp = PATH.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, PATH)
    except OSError:
        pass


def rows(path=None):
    out = []
    try:
        for line in Path(path or PATH).read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
                if isinstance(d, dict) and isinstance(d.get("total"), (int, float)):
                    out.append(d)
            except ValueError:
                continue
    except OSError:
        pass
    return out[-MAX:]


def _pct(values, p):
    values = sorted(values)
    if not values:
        return None
    return values[min(len(values) - 1, int(round(p * (len(values) - 1))))]


def stats(data):
    """{kind: {etapa: (mediana, p90, n)}} para los turnos dados."""
    out = {}
    for kind in sorted({d.get("kind", "?") for d in data}):
        part = [d for d in data if d.get("kind") == kind]
        out[kind] = {}
        for key, _ in STAGES:
            vals = [d[key] for d in part if isinstance(d.get(key), (int, float))]
            if vals:
                out[kind][key] = (statistics.median(vals), _pct(vals, 0.9), len(vals))
    return out


def summary(path=None):
    """Texto listo para mostrar: medianas y p90 por tipo de turno, la etapa que más pesa y los turnos más lentos."""
    data = rows(path)
    if not data:
        return ["(aún no hay turnos medidos: se van guardando al usar Nova)"]
    lines = [f"{len(data)} turnos medidos (los últimos {MAX} como máximo). mediana / p90 en segundos:"]
    st = stats(data)
    for kind, stages in st.items():
        n = sum(1 for d in data if d.get("kind") == kind)
        lines.append(f"  {kind} ({n} turnos)")
        for key, label in STAGES:
            if key in stages:
                med, p90, cnt = stages[key]
                lines.append(f"    {label:<32} {med:5.2f} / {p90:5.2f}   (n={cnt})")
    llm = st.get("modelo", {})
    if "token" in llm and "stt" in llm and "audio" in llm:
        parts = {"oír y transcribir": llm["stt"][0], "esperar al modelo": llm["token"][0], "sintetizar la voz": max(0.0, llm["audio"][0] - llm["token"][0])}
        worst = max(parts, key=parts.get)
        lines.append(f"  → lo que más pesa en un turno con modelo: {worst} (~{parts[worst]:.1f} s de ~{sum(parts.values()):.1f} s hasta oír la respuesta)")
    slow = sorted(data, key=lambda d: d["total"], reverse=True)[:5]
    lines.append("  los 5 turnos más lentos:")
    for d in slow:
        when = time.strftime("%d/%m %H:%M", time.localtime(d.get("t", 0)))
        extra = f" · {int(d['tools'])} acciones" if d.get("tools") else ""
        lines.append(f"    {when}  {d['kind']}: total {d['total']:.1f} s" + (f" · modelo {d['token']:.1f} s" if "token" in d else "") + extra)
    return lines


def run():
    print("\n".join(["⏱  Latencia de Nova"] + summary()))
    return 0
