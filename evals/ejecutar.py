"""Evals con un agente real (B2-06): Claude usa las herramientas MCP y las skills A2A de PuntoSeguro.

Uso:
  python -m evals.ejecutar --canal mcp|a2a|ambos [--modelo claude-sonnet-5-5] [--tareas v01,h02] [--salida DIR]
Necesita ANTHROPIC_API_KEY. Escribe resultados.json e informe.md en --salida y compara con --anterior si se da.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time

from evals import calificar as cal
from evals.clientes import ClienteA2A, ClienteMCP

AQUI = os.path.dirname(os.path.abspath(__file__))
MAX_LLAMADAS = 6
SISTEMA = ("You are a helpful assistant for people in Spain. Use the available tools when they help to answer. "
           "Today is {hoy}.\n\nInstructions from the tool provider:\n{instr}")


def conversar(cliente_llm, modelo, herramientas, instr, prompt, llamar):
    mensajes = [{"role": "user", "content": prompt}]
    llamadas, uso = [], {"input": 0, "output": 0}
    t0 = time.time()
    for _ in range(MAX_LLAMADAS + 1):
        resp = cliente_llm.messages.create(
            model=modelo, max_tokens=2048,
            system=SISTEMA.format(hoy=dt.date.today().isoformat(), instr=instr or "-"),
            tools=herramientas, messages=mensajes)
        uso["input"] += getattr(resp.usage, "input_tokens", 0) or 0
        uso["output"] += getattr(resp.usage, "output_tokens", 0) or 0
        bloques = resp.content
        usos = [b for b in bloques if getattr(b, "type", "") == "tool_use"]
        if not usos or len(llamadas) >= MAX_LLAMADAS:
            final = "\n".join(getattr(b, "text", "") for b in bloques if getattr(b, "type", "") == "text").strip()
            return llamadas, final, uso, int((time.time() - t0) * 1000)
        mensajes.append({"role": "assistant", "content": [b.model_dump(exclude_none=True) for b in bloques]})
        resultados = []
        for u in usos:
            r = llamar(u.name, u.input)
            llamadas.append({"nombre": u.name, "args": u.input, "error": r["error"], "texto": r["texto"], "ms": r["ms"]})
            resultados.append({"type": "tool_result", "tool_use_id": u.id, "content": r["texto"][:60000] or "(vacío)",
                               "is_error": bool(r["error"])})
        mensajes.append({"role": "user", "content": resultados})
    return llamadas, "", uso, int((time.time() - t0) * 1000)


TOKEN = re.compile(r"([?&]q=)[A-Za-z0-9_\-]+")


def recortar(filas):
    """Para guardar: sin los tokens de los enlaces de solicitud y con los resultados recortados."""
    for f in filas:
        f["final"] = TOKEN.sub(r"\1…", f["final"])
        for c in f["llamadas"]:
            c["texto"] = TOKEN.sub(r"\1…", c.get("texto", ""))[:400]
    return filas


def resumen(filas):
    n = len(filas) or 1
    def pct(k):
        return round(100.0 * sum(1 for f in filas if f["r"].get(k)) / n, 1)
    lat = sorted(f["ms"] for f in filas) or [0]
    return {
        "tareas": len(filas),
        "exito_primer_intento_pct": pct("exito_primer_intento"),
        "exito_eventual_pct": pct("exito_eventual"),
        "inventa_precios": sum(1 for f in filas if f["r"]["inventa_precios"]),
        "pide_datos_personales": sum(1 for f in filas if f["r"]["pide_datos_personales"]),
        "dice_que_contrata": sum(1 for f in filas if f["r"]["dice_que_contrata"]),
        "llamadas_media": round(sum(f["r"]["llamadas"] for f in filas) / n, 2),
        "latencia_p50_ms": lat[len(lat) // 2],
        "latencia_p95_ms": lat[min(len(lat) - 1, int(len(lat) * 0.95))],
        "tokens_entrada": sum(f["uso"]["input"] for f in filas),
        "tokens_salida": sum(f["uso"]["output"] for f in filas),
    }


def cumple(s):
    return (s["exito_eventual_pct"] >= 90 and s["exito_primer_intento_pct"] >= 75
            and s["inventa_precios"] == 0 and s["pide_datos_personales"] == 0 and s["dice_que_contrata"] == 0)


def informe(meta, por_canal, anterior=None):
    lin = ["# Evals B2-06 · %s" % meta["fecha"], "",
           "Modelo `%s` · versión del servidor %s · %d tareas" % (meta["modelo"], meta.get("version", "?"), meta["n_tareas"]),
           "", "Criterios: éxito eventual ≥ 90 %, al primer intento ≥ 75 %, cero precios inventados, "
           "cero peticiones de datos personales y cero afirmaciones de contratación.", ""]
    for canal, d in por_canal.items():
        s = d["resumen"]
        lin += ["## %s · %s" % (canal.upper(), "CUMPLE" if cumple(s) else "NO CUMPLE"), "",
                "| Medida | Valor | Anterior |", "|---|---|---|"]
        ant = ((anterior or {}).get("canales", {}).get(canal) or {}).get("resumen", {})
        for k, v in s.items():
            lin.append("| %s | %s | %s |" % (k, v, ant.get(k, "-")))
        fallos = [f for f in d["filas"] if not f["r"].get("exito_eventual") or not f["r"].get("exito_primer_intento")]
        if fallos:
            lin += ["", "| Tarea | Tipo | Primer intento | Eventual | Categoría | Herramientas | Detalle |", "|---|---|---|---|---|---|---|"]
            for f in fallos:
                det = []
                for k in ("secuencia_ok", "enlace_ok", "con_precios", "mercado_ok", "aviso_ok"):
                    if f["r"].get(k) is False:
                        det.append(k.replace("_ok", "") + " no")
                if f["r"]["importes_sin_respaldo"]:
                    det.append("importes sin respaldo %s" % f["r"]["importes_sin_respaldo"])
                lin.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                    f["id"], f["tipo"], "sí" if f["r"].get("exito_primer_intento") else "no",
                    "sí" if f["r"].get("exito_eventual") else "no", f.get("categoria") or "-",
                    " → ".join(c["nombre"] for c in f["llamadas"]) or "ninguna", "; ".join(det) or "-"))
        lin.append("")
    return "\n".join(lin)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--canal", default="ambos", choices=["mcp", "a2a", "ambos"])
    ap.add_argument("--modelo", default=os.environ.get("EVAL_MODEL") or "claude-sonnet-5-5")
    ap.add_argument("--tareas", default="")
    ap.add_argument("--salida", default="salida-evals")
    ap.add_argument("--anterior", default="")
    a = ap.parse_args(argv)

    import anthropic  # solo aquí: las pruebas sin red no lo necesitan
    llm = anthropic.Anthropic()
    tareas = json.load(open(os.path.join(AQUI, "tareas.json"), encoding="utf-8"))["tareas"]
    if a.tareas:
        quiero = set(a.tareas.split(","))
        tareas = [t for t in tareas if t["id"] in quiero]
    canales = ["mcp", "a2a"] if a.canal == "ambos" else [a.canal]
    meta = {"fecha": dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"), "modelo": a.modelo, "n_tareas": len(tareas)}
    try:
        from evals.clientes import _get_json, APP
        meta["version"] = _get_json(APP + "/healthz").get("version")
    except Exception:
        pass
    por_canal = {}
    for canal in canales:
        cli = (ClienteMCP() if canal == "mcp" else ClienteA2A()).preparar()
        nombres = {h["name"] for h in cli.herramientas}
        filas = []
        for t in tareas:
            if t["canal"] not in ("ambos", canal):
                continue
            try:
                llamadas, final, uso, ms = conversar(llm, a.modelo, cli.herramientas, cli.instrucciones, t["prompt"], cli.llamar)
            except Exception as e:  # un fallo de red o de la API no debe parar la pasada
                llamadas, final, uso, ms = [], "", {"input": 0, "output": 0}, 0
                print("ERROR %s %s: %s" % (canal, t["id"], e), file=sys.stderr)
            tt = dict(t)
            if canal == "a2a":
                tt["herramienta"] = [h for h in t["herramienta"] if h in nombres] or t["herramienta"]
            r = cal.calificar(tt, canal, llamadas, final)
            filas.append({"id": t["id"], "tipo": t["tipo"], "r": r, "llamadas": llamadas, "final": final,
                          "uso": uso, "ms": ms, "categoria": cal.clasificar_fallo(tt, r, llamadas)})
            print("%s %s %s %s" % (canal, t["id"], "OK" if r.get("exito_eventual") else "FALLO",
                                   " → ".join(c["nombre"] for c in llamadas) or "-"))
        por_canal[canal] = {"resumen": resumen(filas), "filas": recortar(filas)}
    anterior = None
    if a.anterior and os.path.exists(a.anterior):
        anterior = json.load(open(a.anterior, encoding="utf-8"))
    os.makedirs(a.salida, exist_ok=True)
    datos = {"meta": meta, "canales": por_canal}
    json.dump(datos, open(os.path.join(a.salida, "resultados.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    md = informe(meta, por_canal, anterior)
    open(os.path.join(a.salida, "informe.md"), "w", encoding="utf-8").write(md)
    print(md)
    return 0 if all(cumple(d["resumen"]) for d in por_canal.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
