"""Ejecuta las comprobaciones que tocan, compara con el estado guardado y avisa por Slack solo cuando algo
se rompe (dos ejecuciones seguidas fallando) o se arregla. Guarda estado y registro en el directorio de datos.
  python -m monitor.run [--grupos rapido,skill,diario] [--datos DIR] [--sin-slack]
  python -m monitor.run --despliegue 3.20.0 [--datos DIR]   (puerta de despliegue, B2-04)
Sin --grupos decide por la hora: rápido siempre; una skill cada 15 minutos; diario una vez al día.
Si la versión de la tarjeta cambia, esa misma ejecución lo prueba todo y lo anota en despliegues/detectados.jsonl."""
import argparse, json, os, sys, time, urllib.request
from datetime import datetime, timezone

from . import checks

RUNBOOK = os.environ.get("MON_RUNBOOK", "https://github.com/jbetes81/puntoseguro-agent-monitor#qué-hacer-cuando-avisa")
FALLOS_PARA_AVISAR = 2
RECORDATORIO_H = 24
# A2A Registry relee la tarjeta cada 7 días: tras un despliegue es normal que vaya por detrás unas horas.
# Solo se avisa si sigue desactualizado 24 horas después (criterio de B2-04).
HORAS_ANTES_DE_AVISAR = {"dir_a2aregistry": 24}
DIARIAS = ("errores_protocolo", "dir_doubleagent", "dir_a2aregistry", "catalogo", "robots_app", "version_mcp")
NOMBRES = {
    "tarjeta_app": "Tarjeta del agente (app)", "tarjeta_www": "Tarjeta del agente (www)", "jwks": "Claves públicas (JWKS)",
    "firma_jcs": "Firma de la tarjeta (JSON servido)", "firma_sdk": "Firma de la tarjeta (SDK oficial)",
    "version": "Versión coherente", "esquemas": "Esquemas publicados", "auth_md": "auth.md",
    "errores_protocolo": "Errores de protocolo", "dir_doubleagent": "Directorio Double Agent",
    "dir_a2aregistry": "Directorio A2A Registry", "version_desplegada": "Versión desplegada",
    "catalogo": "ai-catalog.json y ard.json", "robots_app": "robots.txt de app (DoubleAgentBot)",
    "version_mcp": "Versión de la tarjeta MCP",
}
# En la puerta de despliegue todo cuenta salvo A2A Registry, que se refresca a mano o cada 7 días, y el catálogo y el
# robots.txt, que no dependen del servidor Node: deshacer el despliegue no los arreglaría. version_mcp sí bloquea,
# igual que auth_md: las dos salen de PS_AD_MCP_VERSION del plugin, que se sube antes de pasar la puerta.
NO_BLOQUEAN = ("dir_a2aregistry", "catalogo", "robots_app")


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
    elif diarias_pendientes(estado) and t.timestamp() - estado.get("_ts_diario", 0) >= 3600:
        g.append("repetir")         # las diarias que fallan (y A2A Registry tras un despliegue) se miran cada hora
    return g


def diarias_pendientes(estado):
    """Comprobaciones diarias que hay que repetir cada hora: las que fallan y, tras un despliegue, A2A Registry
    hasta que muestre la versión nueva."""
    p = [c for c in DIARIAS if isinstance(estado.get(c), dict) and estado[c].get("fallos")]
    if estado.get("_registro_pendiente") and "dir_a2aregistry" not in p:
        p.append("dir_a2aregistry")
    return p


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


def reintentar(resultados):
    """Un fallo aislado se repite a los 20 segundos dentro de la misma ejecución: filtra cortes de red de un instante."""
    if not any(not r["ok"] for r in resultados) or os.environ.get("MON_SIN_REINTENTO"):
        return resultados
    time.sleep(20)
    malos = {r["id"] for r in resultados if not r["ok"]}
    de_nuevo = []
    if malos & {x for x in NOMBRES if x not in DIARIAS and x != "version_desplegada"}:
        de_nuevo += checks.grupo_rapido()
    for m in sorted(x for x in malos if x.startswith("skill_")):
        de_nuevo += checks.grupo_skill(checks.SKILLS.index(m[6:]))
    diarias = tuple(x for x in malos if x in DIARIAS)
    if diarias:
        de_nuevo += checks.grupo_diario(solo=diarias)
    buenos = {r["id"] for r in de_nuevo if r["ok"]}
    return [dict(r, ok=True, detalle=r["detalle"] + " (al segundo intento)") if (not r["ok"] and r["id"] in buenos) else r
            for r in resultados]


def bateria_completa(ya=()):
    """Todo lo que se puede comprobar desde fuera: tarjeta, firmas, esquemas, las 5 skills, protocolo y directorios."""
    out = [] if "rapido" in ya else checks.grupo_rapido()
    for i, s in enumerate(checks.SKILLS):
        if "skill_" + s not in ya:
            out += checks.grupo_skill(i)
    return out + checks.grupo_diario()


def anotar(datos, fichero, linea):
    os.makedirs(os.path.join(datos, "despliegues"), exist_ok=True)
    with open(os.path.join(datos, "despliegues", fichero), "a", encoding="utf-8") as f:
        f.write(json.dumps(linea, ensure_ascii=False) + "\n")


def run_url():
    if os.environ.get("GITHUB_RUN_ID"):
        return "%s/%s/actions/runs/%s" % (os.environ.get("GITHUB_SERVER_URL", "https://github.com"),
                                         os.environ.get("GITHUB_REPOSITORY", ""), os.environ["GITHUB_RUN_ID"])
    return None


def puerta(version, datos, t, sin_slack=False):
    """Puerta de despliegue (B2-04). Solo escribe despliegues/puerta.jsonl: no toca estado ni registro, para poder
    correr a la vez que la ejecución periódica. Devuelve 0 si todo lo que bloquea está bien, 1 si no."""
    resultados = reintentar(bateria_completa())
    vista = checks.VISTO.get("version")
    resultados.append(dict(id="version_desplegada", ok=vista == version, ms=0, evidencia={"version": vista},
                           detalle="la tarjeta dice %s" % vista if vista == version
                           else "se esperaba %s y la tarjeta dice %s" % (version, vista)))
    bloquean = [r for r in resultados if not r["ok"] and r["id"] not in NO_BLOQUEAN]
    reg = next((r for r in resultados if r["id"] == "dir_a2aregistry"), None)
    da = next((r for r in resultados if r["id"] == "dir_doubleagent"), None)
    anotar(datos, "puerta.jsonl", {
        "t": iso(t), "version": version, "vista": vista, "ok": not bloquean, "run": run_url(),
        "correctas": sum(1 for r in resultados if r["ok"]), "total": len(resultados),
        "fallos": [{"id": r["id"], "d": r["detalle"][:200]} for r in resultados if not r["ok"]],
        "directorios": {"doubleagent": bool(da and da["ok"]), "a2aregistry": bool(reg and reg["ok"])}})
    for r in resultados:
        print("%s %-44s %5d ms  %s" % ("OK   " if r["ok"] else "FALLA", r["id"], r["ms"], r["detalle"][:150]))
    if bloquean:
        msg = [":rotating_light: *Puerta de despliegue · %s no pasa* (%d de %d comprobaciones bien)"
               % (version, len(resultados) - len(bloquean), len(resultados))]
        msg += ["• %s: %s" % (nombre(r["id"]), r["detalle"][:200]) for r in bloquean]
        msg.append("El servidor deshace el despliegue salvo excepción registrada. Ejecución: %s" % (run_url() or "local"))
        if not sin_slack:
            try:
                slack(["\n".join(msg)])
            except Exception as e:  # noqa
                print("ERROR al avisar por Slack: %s" % type(e).__name__)
        print("\nPUERTA: NO PASA (%d fallos que bloquean)" % len(bloquean))
        return 1
    print("\nPUERTA: PASA (%d de %d; A2A Registry %s)" % (len(resultados) - sum(1 for r in resultados if not r["ok"]),
          len(resultados), "al día" if reg and reg["ok"] else "pendiente de refresco"))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--grupos", default="")
    ap.add_argument("--datos", default=os.environ.get("MON_DATOS", "datos"))
    ap.add_argument("--silencios", default="silencios.json")
    ap.add_argument("--sin-slack", action="store_true")
    ap.add_argument("--aviso-prueba", action="store_true", help="envía un mensaje de prueba a Slack y termina")
    ap.add_argument("--despliegue", default="", help="puerta de despliegue: versión que debe estar publicada")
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
    if a.despliegue:
        return puerta(a.despliegue.strip(), a.datos, t, a.sin_slack)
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
    # Despliegue detectado: la tarjeta trae otra versión. Esta misma ejecución lo prueba todo (B2-04).
    vista, previa = checks.VISTO.get("version"), estado.get("_version")
    detectado = bool(vista and previa and vista != previa)
    if detectado:
        grupos = grupos + [g for g in ("despliegue",) if g not in grupos]
        resultados += bateria_completa(ya={r["id"] for r in resultados} | ({"rapido"} if "rapido" in grupos else set()))
        estado["_dia_diario"], estado["_ts_diario"] = t.strftime("%Y-%m-%d"), int(t.timestamp())
        estado["_registro_pendiente"] = {"version": vista, "desde": iso(t)}
    elif "diario" in grupos:
        resultados += checks.grupo_diario()
        estado["_dia_diario"], estado["_ts_diario"] = t.strftime("%Y-%m-%d"), int(t.timestamp())
    elif "repetir" in grupos:
        resultados += checks.grupo_diario(solo=tuple(diarias_pendientes(estado)))
        estado["_ts_diario"] = int(t.timestamp())
    if vista:
        estado["_version"] = vista

    resultados = reintentar(resultados)
    if detectado:
        anotar(a.datos, "detectados.jsonl", {
            "t": iso(t), "de": previa, "a": vista, "run": run_url(),
            "correctas": sum(1 for r in resultados if r["ok"]), "total": len(resultados),
            "fallos": [{"id": r["id"], "d": r["detalle"][:200]} for r in resultados if not r["ok"]]})
    reg = next((r for r in resultados if r["id"] == "dir_a2aregistry"), None)
    if reg and reg["ok"]:
        estado.pop("_registro_pendiente", None)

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
    if checks.DIAG_403:
        linea["diag403"] = {"ip": checks.ip_publica(), "muestras": checks.DIAG_403}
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
