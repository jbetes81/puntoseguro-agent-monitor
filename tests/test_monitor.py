"""Pruebas del monitor contra un agente local y el servidor que estropea respuestas (tests/falso.py).
Uso: MON_APP=http://127.0.0.1:P MON_WWW=http://127.0.0.1:P/www MON_JWKS_URL=... python tests/test_monitor.py FICHERO_MODO"""
import os, sys
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from monitor import checks, run

MODO = sys.argv[1]
ok = ko = 0
def t(nombre, cond, extra=""):
    global ok, ko
    if cond: ok += 1; print("  ok     " + nombre)
    else: ko += 1; print("  FALLO  " + nombre + ("  -> " + str(extra)[:260] if extra else ""))
def poner(m): open(MODO, "w").write(m)
def malos(rs): return sorted(r["id"] for r in rs if not r["ok"])

print("A. Todo bien")
poner("")
r = checks.grupo_rapido(); t("grupo rápido sin fallos (8 comprobaciones)", len(r) == 8 and not malos(r), [(x["id"], x["detalle"]) for x in r if not x["ok"]])
for i, s in enumerate(checks.SKILLS):
    r = checks.grupo_skill(i); t("skill %s" % s, r[0]["ok"] and r[0]["id"] == "skill_" + s, r[0]["detalle"])
r = checks.grupo_diario(); t("errores de protocolo", r[0]["ok"], r[0]["detalle"])

print("B. Cada fallo simulado se detecta (criterios de aceptación de B2-02)")
casos = [("firma_invalida", ["firma_jcs", "firma_sdk"]), ("sin_firmas", ["firma_jcs", "firma_sdk", "jwks"]), ("kid_ausente", ["firma_jcs", "firma_sdk", "jwks"]),
         ("esquema_invalido", ["esquemas"]), ("version_incoherente", ["version"]), ("cache_hit", None),
         ("www_distinta", ["tarjeta_www"]), ("sin_etag", ["tarjeta_app"]), ("auth_vieja", ["auth_md"])]
for m, esperado in casos:
    poner(m); r = checks.grupo_rapido(); f = malos(r)
    if esperado is None:
        t("%s -> tarjeta_app falla por la caché" % m, "tarjeta_app" in f and "LiteSpeed" in next(x["detalle"] for x in r if x["id"] == "tarjeta_app"), f)
    else:
        t("%s -> %s" % (m, ", ".join(esperado)), f == esperado, f)
poner("cache_hit"); r = checks.grupo_rapido(); x = next(x for x in r if x["id"] == "tarjeta_app")
t("el fallo trae URL, código HTTP y cabeceras", x["evidencia"].get("url") and x["evidencia"].get("http") == 200 and "x-litespeed-cache" in x["evidencia"].get("cabeceras", {}), x["evidencia"])
for m, trozo in [("skill_error", "devuelve error"), ("salida_no_valida", "no valida contra su esquema"), ("en_ingles", "español"), ("limite", "429")]:
    poner(m); r = checks.grupo_skill(2)
    t("%s -> la skill de salud falla (%s)" % (m, trozo), not r[0]["ok"] and trozo in r[0]["detalle"], r[0]["detalle"])
poner("")

print("C. Cuándo se avisa")
T0 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
mal = lambda: [dict(id="firma_jcs", ok=False, detalle="ninguna firma es válida", ms=5, evidencia={"url": "https://x/card", "http": 200, "version": "3.19.0", "cabeceras": {"etag": "W/1"}})]
bien = lambda: [dict(id="firma_jcs", ok=True, detalle="válida", ms=5, evidencia={})]
e = {}
a1 = run.decidir(e, mal(), [], T0); t("primer fallo: no avisa", a1 == [])
a2 = run.decidir(e, mal(), [], T0 + timedelta(minutes=5)); t("segundo fallo seguido: un aviso de roto", [x[0] for x in a2] == ["roto"])
a3 = run.decidir(e, mal(), [], T0 + timedelta(minutes=10)); t("sigue fallando: no repite", a3 == [])
a4 = run.decidir(e, mal(), [], T0 + timedelta(hours=24, minutes=6)); t("a las 24 h: un recordatorio", [x[0] for x in a4] == ["sigue"])
a5 = run.decidir(e, bien(), [], T0 + timedelta(hours=25)); t("se arregla: un aviso de arreglado", [x[0] for x in a5] == ["arreglado"])
a6 = run.decidir(e, bien(), [], T0 + timedelta(hours=26)); t("sigue bien: silencio", a6 == [])
e = {}; run.decidir(e, mal(), [], T0); run.decidir(e, bien(), [], T0); a = run.decidir(e, mal(), [], T0)
t("fallo, bien, fallo: no avisa (no son seguidos)", a == [])
txt = run.texto("roto", mal()[0], {"desde": "2026-12-16T10:00:00Z"}, T0 + timedelta(minutes=5))
t("el aviso lleva URL, hora, versión, cabeceras y enlace al procedimiento", all(s in txt for s in ("https://x/card", "HTTP 200", "3.19.0", "etag", "2026-12-16 10:05:00", "Qué hacer")), txt)
S = [{"comprobacion": "firma_jcs", "hasta": "2026-12-16T12:00:00Z", "responsable": "juan", "motivo": "prueba"}]
e = {}; a = run.decidir(e, mal(), S, T0) + run.decidir(e, mal(), S, T0 + timedelta(minutes=5)); t("silencio vigente: no avisa", a == [])
otra = [dict(id="esquemas", ok=False, detalle="x", ms=1, evidencia={})]
e2 = {}; a = run.decidir(e2, otra, S, T0) + run.decidir(e2, otra, S, T0); t("el silencio no tapa otras comprobaciones", [x[0] for x in a] == ["roto"])
a = run.decidir(e, mal(), S, T0 + timedelta(hours=3)); t("silencio caducado: avisa", [x[0] for x in a] == ["roto"])
e = {}; S2 = [{"comprobacion": "firma_jcs", "hasta": "2027-01-01T00:00:00Z"}]
a = run.decidir(e, mal(), S2, T0) + run.decidir(e, mal(), S2, T0); t("silencio sin responsable: no vale", [x[0] for x in a] == ["roto"])
g = run.grupos_por_hora(T0, {}); t("por hora: rápido + skill + diario la primera vez", g == ["rapido", "skill", "diario"])
g = run.grupos_por_hora(T0 + timedelta(minutes=5), {"_turno_skill": int(T0.timestamp() // 900), "_dia_diario": "2026-12-16"}); t("5 minutos después: solo rápido", g == ["rapido"])
g = run.grupos_por_hora(T0 + timedelta(minutes=15), {"_turno_skill": int(T0.timestamp() // 900), "_dia_diario": "2026-12-16"}); t("15 minutos después: rápido + skill", g == ["rapido", "skill"])
reg = lambda ok: [dict(id="dir_a2aregistry", ok=ok, detalle="no muestra la versión", ms=1, evidencia={})]
e = {}; a = run.decidir(e, reg(False), [], T0) + run.decidir(e, reg(False), [], T0 + timedelta(hours=1)) + run.decidir(e, reg(False), [], T0 + timedelta(hours=23))
t("A2A Registry desactualizado menos de 24 h: no avisa", a == [])
a = run.decidir(e, reg(False), [], T0 + timedelta(hours=24, minutes=1)); t("A2A Registry desactualizado 24 h: avisa", [x[0] for x in a] == ["roto"])
E = {"_dia_diario": "2026-12-16", "_turno_skill": int((T0 + timedelta(minutes=5)).timestamp() // 900), "_ts_diario": int(T0.timestamp()), "dir_doubleagent": {"fallos": 1}}
t("diaria fallando: no se repite antes de una hora", run.grupos_por_hora(T0 + timedelta(minutes=5), E) == ["rapido"])
E["_turno_skill"] = int((T0 + timedelta(minutes=61)).timestamp() // 900)
t("diaria fallando: se repite a la hora (solo las que fallan)", run.grupos_por_hora(T0 + timedelta(minutes=61), E) == ["rapido", "repetir"])
E = {"skill_list_health_insurance_quotes": {"fallos": 1, "avisado": False}}
t("skill fallando sin avisar: se repite en la siguiente ejecución", run.skills_a_repetir(E, T0, set()) == [2])
t("pero no dos veces en la misma ejecución", run.skills_a_repetir(E, T0, {"skill_list_health_insurance_quotes"}) == [])
E = {"skill_list_health_insurance_quotes": {"fallos": 3, "avisado": True, "_ts": int(T0.timestamp())}}
t("skill ya avisada: no se repite a los 5 minutos", run.skills_a_repetir(E, T0 + timedelta(minutes=5), set()) == [])
t("skill ya avisada: se repite a los 15 minutos", run.skills_a_repetir(E, T0 + timedelta(minutes=15), set()) == [2])
import tempfile, json as _j
d = tempfile.mkdtemp(); os.makedirs(d + "/registro")
open(d + "/registro/2026-12-16.jsonl", "w").write("\n".join(_j.dumps({"t": "x", "r": [{"id": "skill_x", "ok": i != 3, "ms": 100 + i}]}) for i in range(10)) + "\n")
from monitor import resumen; resumen.escribir(d, T0)
txt = open(d + "/RESUMEN.md").read(); t("resumen semanal: disponibilidad y latencia por comprobación", "| skill_x | 10 | 9 | 90.00 % |" in txt, txt)
print("\nRESULTADO: %d correctas, %d fallos" % (ok, ko)); sys.exit(1 if ko else 0)
