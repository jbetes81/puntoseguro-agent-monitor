"""Ejecuta las comprobaciones que tocan, compara con el estado guardado y avisa por Slack solo cuando algo
se rompe (dos ejecuciones seguidas fallando) o se arregla. Guarda estado y registro en el directorio de datos.
  python -m monitor.run [--grupos rapido,skill,diario] [--datos DIR] [--sin-slack]
Sin --grupos decide por la hora: rápido siempre; una skill cada 15 minutos; diario una vez al día."""
import argparse, json, os, sys, time, urllib.request
from datetime import datetime, timezone

from . import checks

RUNBOOK = os.environ.get("MON_RUNBOOK", "https://github.com/jbetes81/puntoseguro-agent-monitor#qué-hacer-cuando-avisa")
FALLOS_PARA_AVISAR = 2
RECORDATORIO_H = 24
# A2A Registry relee la tarjeta cada 7 días: tras un despliegue es normal que vaya por detrás unas horas.
# Solo se avisa si sigue desactualizado 24 horas después (criterio de B2-04).
HORAS_ANTES_DE_AVISAR = {"dir_a2aregistry": 24}
DIARIAS = ("errores_protocolo", "dir_doubleagent", "dir_a2aregistry")
NOMBRES = {
    "tarjeta_app": "Tarjeta del agente (app)", "tarjeta_www": "Tarjeta del agente (www)", "jwks": "Claves públicas (JWKS)",
    "firma_jcs": "Firma de la tarjeta (JSON servido)", "firma_sdk": "Firma de la tarjeta (SDK oficial)",
    "version": "Versión coherente", "esquemas": "Esquemas publicados", "auth_md": "auth.md",
    "errores_protocolo": "Errores de protocolo", "dir_doubleagent": "Directorio Double Agent",
    "dir_a2aregistry": "Directorio A2A Registry",
}


def ahora():
    return datetime.now(timezone.utc)


def iso(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def nombre(cid):
    return NOMBRES.get(cid) or ("Skill " + cid[6:] if cid.startswith("skill_") else cid)


def leer(ruta, defecto):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return defecto


def silenciada(cid, silencios, t):
    """Un silencio vale solo con comprobación, caducidad futura y responsable."""
    for s in silencios:
        try:
            hasta = datetime.fromisoformat(str(s["hasta"]).replace("Z", "+00:00"))
            if hasta.tzinfo is None:
                hasta = hasta.replace(tzinfo=timezone.utc)
            if s["comprobacion"] == cid and s.get("responsable") and hasta > t:
                return s
        except Exception:
            continue
    return None


def decidir(estado, resultados, silencios, t):
    """Actualiza `estado` y devuelve la lista de avisos: (tipo, resultado, info) con tipo roto|arreglado|sigue."""
    avisos = []
    for r in resultados:
        e = estado.setdefault(r["id"], {"fallos": 0, "avisado": False})
        if r["ok"]:
            if e.get("avisado"):
                avisos.append(("arreglado", r, dict(desde=e.get("desde"))))
            estado[r["id"]] = {"fallos": 0, "avisado": False}
            continue
        e["fallos"] = e.get("fallos", 0) + 1
        e.setdefault("desde", iso(t))
        e["ultimo"] = r["detalle"]
        if silenciada(r["id"], silencios, t):
            continue
        desde = datetime.fromisoformat(e["desde"].replace("Z", "+00:00"))
        espera = HORAS_ANTES_DE_AVISAR.get(r["id"], 0) * 3600
        if not e.get("avisado") and e["fallos"] >= FALLOS_PARA_AVISAR and (t - desde).total_seconds() >= espera:
            e["avisado"], e["avisado_a"] = True, iso(t)
            avisos.append(("roto", r, dict(desde=e["desde"])))
        elif e.get("avisado"):
            ult = datetime.fromisoformat(e.get("avisado_a", iso(t)).replace("Z", "+00:00"))
            if (t - ult).total_seconds() >= RECORDATORIO_H * 3600:
                e["avisado_a"] = iso(t)
                avisos.append(("sigue", r, dict(desde=e["desde"])))
    return avisos


def texto(tipo, r, info, t):
    ev = r.get("evidencia") or {}
    if tipo == "arreglado":
        return ":white_check_mark: *Arreglado · %s*\nVuelve a ir bien (%s). Fallaba desde %s UTC." % (
            nombre(r["id"]), r["detalle"] or "correcto", (info.get("desde") or "?").replace("T", " ").replace("Z", ""))
    cab = ":red_circle: *Fallo · %s*" if tipo == "roto" else ":large_orange_circle: *Sigue fallando · %s*"
    lin = [cab % nombre(r["id"]), r["detalle"]]
    if ev.get("url"):
        lin.append("URL: %s%s" % (ev["url"], " · HTTP %s" % ev["http"] if ev.get("http") is not None else ""))
    if ev.get("version"):
        lin.append("Versión observada: %s" % ev["version"])
    if ev.get("error"):
        lin.append("Error: %s" % ev["error"])
    if ev.get("cabeceras"):
        lin.append("Cabeceras: `%s`" % "; ".join("%s: %s" % kv for kv in sorted(ev["cabeceras"].items()))[:600])
    lin.append("Hora: %s UTC · falla desde %s UTC" % (iso(t).replace("T", " ").replace("Z", ""),
                                                      (info.get("desde") or "?").replace("T", " ").replace("Z", "")))
    lin.append("Qué hacer: %s" % RUNBOOK)
    return "\n".join(lin)


def slack(mensajes):
    url = os.environ.get("SLACK_WEBHOOK_URL", "")
    if not url or not mensajes:
        return False
    cuerpo = json.dumps({"text": "\n\n".join(mensajes)}).encode()
    req = urllib.request.Request(url, data=cuerpo, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.status == 200


def grupos_por_hora(t, estado):
    g = ["rapido"]
    turno = int(t.timestamp() // 900)
    if estado.get("_turno_skill") != turno:
        g.append("skill")
    if estado.get("_dia_diario") != t.strftime("%Y-%m-%d") and t.hour >= 6:
        g.append("diario")
    elif any(isinstance(estado.get(c), dict) and estado[c].get("fallos") for c in DIARIAS) \
            and t.timestamp() - estado.get("_ts_diario", 0) >= 3600:
        g.append("diario")          # una comprobación diaria que falla se repite cada hora, no cada 5 minutos
    return g


def skills_a_repetir(estado, t, ya):
    """Una skill que falla no espera a su turno (75 minutos): se repite en la siguiente ejecución hasta avisar,
    y después cada 15 minutos, para enterarse pronto de que se ha arreglado sin gastar el límite de peticiones."""
    out = []
    for i, s in enumerate(checks.SKILLS):
        e = estado.get("skill_" + s)
        if not isinstance(e, dict) or not e.get("fallos") or ("skill_" + s) in ya:
            continue
        if not e.get("avisado") or t.timestamp() - e.get("_ts", 0) >= 900:
            out.append(i)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--grupos", default="")
    ap.add_argument("--datos", default=os.environ.get("MON_DATOS", "datos"))
    ap.add_argument("--silencios", default="silencios.json")
    ap.add_argument("--sin-slack", action="store_true")
    ap.add_argument("--aviso-prueba", action="store_true", help="envía un mensaje de prueba a Slack y termina")
    a = ap.parse_args(argv)
    t = ahora()
    if a.aviso_prueba:
        if not os.environ.get("SLACK_WEBHOOK_URL"):
            print("PRUEBA: falta el secreto SLACK_WEBHOOK_URL; no se ha enviado nada")
            return 1
        ej = dict(id="firma_jcs", ok=False, detalle="ESTO ES UNA PRUEBA: así llega un aviso cuando algo falla. No hay ningún fallo.",
                  ms=0, evidencia={"url": checks.APP + "/.well-known/agent-card.json", "http": 200, "version": "prueba",
                                   "cabeceras": {"etag": "W/\"ejemplo\""}})
        ok = slack([":test_tube: *Prueba del monitor de agentes*\nSi lees esto, los avisos llegan a este canal.",
                    texto("roto", ej, {"desde": iso(t)}, t)])
        print("PRUEBA: mensaje enviado a Slack" if ok else "PRUEBA: Slack no ha aceptado el mensaje")
        return 0 if ok else 1
    os.makedirs(os.path.join(a.datos, "registro"), exist_ok=True)
    ruta_estado = os.path.join(a.datos, "estado.json")
    estado = leer(ruta_estado, {})
    silencios = leer(a.silencios, [])
    grupos = [g for g in a.grupos.split(",") if g] or grupos_por_hora(t, estado)

    resultados = []
    if "rapido" in grupos:
        resultados += checks.grupo_rapido()
    if "skill" in grupos:
        resultados += checks.grupo_skill()
        estado["_turno_skill"] = int(t.timestamp() // 900)
    if not a.grupos:
        for i in skills_a_repetir(estado, t, {r["id"] for r in resultados}):
            resultados += checks.grupo_skill(i)
    if "diario" in grupos:
        resultados += checks.grupo_diario()
        estado["_dia_diario"], estado["_ts_diario"] = t.strftime("%Y-%m-%d"), int(t.timestamp())

    # Un fallo aislado se repite a los 20 segundos dentro de la misma ejecución: filtra cortes de red de un instante.
    if any(not r["ok"] for r in resultados) and not os.environ.get("MON_SIN_REINTENTO"):
        time.sleep(20)
        malos = {r["id"] for r in resultados if not r["ok"]}
        de_nuevo = []
        if malos & {x for x in NOMBRES if not x.startswith("dir_") and x != "errores_protocolo"}:
            de_nuevo += checks.grupo_rapido()
        if any(m.startswith("skill_") for m in malos):
            i = checks.SKILLS.index(next(m for m in malos if m.startswith("skill_"))[6:])
            de_nuevo += checks.grupo_skill(i)
        buenos = {r["id"] for r in de_nuevo if r["ok"]}
        resultados = [dict(r, ok=True, detalle=r["detalle"] + " (al segundo intento)") if (not r["ok"] and r["id"] in buenos) else r
                      for r in resultados]

    avisos = decidir(estado, resultados, silencios, t)
    for r in resultados:
        if r["id"].startswith("skill_") and not r["ok"]:
            estado[r["id"]]["_ts"] = int(t.timestamp())
    mensajes = [texto(tipo, r, info, t) for tipo, r, info in avisos]
    enviado = False
    if mensajes and not a.sin_slack:
        try:
            enviado = slack(mensajes)
        except Exception as e:  # noqa: si Slack falla, la ejecución sale en rojo y el aviso se repite
            print("ERROR al avisar por Slack: %s" % type(e).__name__)
            for tipo, r, info in avisos:   # se deshace la marca para que la siguiente ejecución lo vuelva a intentar
                if tipo == "roto":
                    estado[r["id"]]["avisado"] = False
                elif tipo == "arreglado":
                    estado[r["id"]] = {"fallos": 0, "avisado": True, "desde": info.get("desde")}

    linea = {"t": iso(t), "grupos": grupos,
             "r": [{"id": r["id"], "ok": r["ok"], "ms": r["ms"], **({} if r["ok"] else {"d": r["detalle"][:200]})} for r in resultados]}
    with open(os.path.join(a.datos, "registro", t.strftime("%Y-%m-%d") + ".jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(linea, ensure_ascii=False) + "\n")
    with open(ruta_estado, "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False, indent=1, sort_keys=True)

    if "diario" in grupos:
        from . import resumen
        resumen.escribir(a.datos, t)

    for r in resultados:
        print("%s %-44s %5d ms  %s" % ("OK   " if r["ok"] else "FALLA", r["id"], r["ms"], r["detalle"][:150]))
    for m in mensajes:
        print("\n--- aviso%s ---\n%s" % (" (enviado a Slack)" if enviado else "", m))
    fallando = [k for k, v in estado.items() if isinstance(v, dict) and v.get("fallos")]
    print("\nFallando ahora: %s" % (", ".join(fallando) or "nada"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
