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


MIN_TURNS = 5  # con menos turnos no se aconseja nada: sería adivinar


def suggestions(data, cfg=None):
    """Qué ajustar según los tiempos reales (no según lo que «suele» pasar). Cada consejo dice el dato en el que se apoya."""
    if cfg is None:
        from nova.core import config as cfg
    llm = [d for d in data if d.get("kind") == "modelo"]
    if len(llm) < MIN_TURNS:
        return [f"Aún hay pocos turnos con modelo ({len(llm)}): usa Nova unos días y vuelve a mirar (hacen falta al menos {MIN_TURNS})."]
    st = stats(llm)["modelo"]
    med = lambda k: st[k][0] if k in st else None
    p90 = lambda k: st[k][1] if k in st else None
    tips = []
    stt = med("stt")
    if stt is not None and stt >= 1.2:
        if getattr(cfg, "STT_BACKEND", "local") == "local":
            tips.append(f"Oír y transcribir tarda {stt:.1f} s (Whisper local «{cfg.WHISPER_MODEL}» en {cfg.WHISPER_DEVICE}). Prueba WHISPER_MODEL=tiny, o STT_BACKEND=groq para "
                        f"transcribir en la nube (suele ser más rápido).")
        else:
            tips.append(f"Transcribir en la nube tarda {stt:.1f} s: suele ser la conexión. Prueba STT_BACKEND=local si tu PC es rápido.")
        if getattr(cfg, "SILENCE_SECS", 0.7) >= 0.9:
            tips.append(f"SILENCE_SECS={cfg.SILENCE_SECS:g}: Nova espera ese silencio antes de contestar. Con 0.7 responde antes (si te corta, súbelo un poco).")
    tok = med("token")
    if tok is not None and tok >= 2.0:
        tips.append(f"El modelo tarda {tok:.1f} s en empezar a contestar. Prueba otro proveedor como principal (en Ajustes): elige el más rápido que tengas.")
    if tok is not None and p90("token") is not None and p90("token") > max(3.0, 2.5 * tok):
        tips.append(f"De vez en cuando el modelo tarda mucho (p90 {p90('token'):.1f} s frente a {tok:.1f} s normal): suele ser el cupo del proveedor o la red en ese momento.")
    sent, aud = med("sentence"), med("audio")
    if sent is not None and aud is not None and aud - sent >= 0.8:
        tips.append(f"Desde que la frase está lista hasta que suena pasan {aud - sent:.1f} s: la voz es lo lento. Prueba una voz más ligera (Ajustes → Voz).")
    total = med("total")
    if total is not None and total >= 12:
        tips.append(f"Un turno entero dura {total:.0f} s de mediana: casi todo es la propia respuesta hablada; una respuesta más corta ahorra más que cualquier ajuste.")
    return tips or ["Todo está en tiempos normales con estos datos: no hay nada que optimizar."]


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
    lines.append("  qué podrías cambiar:")
    lines += [f"    • {t}" for t in suggestions(data)]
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
