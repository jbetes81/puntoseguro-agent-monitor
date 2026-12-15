"""Resumen de disponibilidad y latencia de los últimos 7 días, a partir del registro. Se escribe una vez al día
en RESUMEN.md del directorio de datos (rama `datos` del repositorio)."""
import glob, json, os
from datetime import timedelta


def pct(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(round(p * (len(v) - 1))))] if v else 0


def escribir(datos, t, dias=7):
    desde = (t - timedelta(days=dias)).strftime("%Y-%m-%d")
    acc = {}
    for f in sorted(glob.glob(os.path.join(datos, "registro", "*.jsonl"))):
        if os.path.basename(f)[:10] < desde:
            continue
        for linea in open(f, encoding="utf-8"):
            try:
                for r in json.loads(linea)["r"]:
                    a = acc.setdefault(r["id"], {"n": 0, "ok": 0, "ms": []})
                    a["n"] += 1; a["ok"] += 1 if r["ok"] else 0
                    if r["ok"]:
                        a["ms"].append(r["ms"])
            except Exception:
                continue
    lin = ["# Monitor del agente A2A de PuntoSeguro · últimos %d días" % dias, "",
           "Actualizado el %s UTC. Tráfico del monitor, separado del tráfico comercial." % t.strftime("%Y-%m-%d %H:%M"), "",
           "| Comprobación | Ejecuciones | Correctas | Disponibilidad | p50 (ms) | p95 (ms) |", "|---|---:|---:|---:|---:|---:|"]
    for cid in sorted(acc):
        a = acc[cid]
        lin.append("| %s | %d | %d | %.2f %% | %d | %d |" % (cid, a["n"], a["ok"], 100.0 * a["ok"] / a["n"], pct(a["ms"], .5), pct(a["ms"], .95)))
    with open(os.path.join(datos, "RESUMEN.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lin) + "\n")
