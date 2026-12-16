"""Pruebas de B2-04 sin servidor: puerta de despliegue, detección de versión nueva y seguimiento de A2A Registry.
Sustituye las comprobaciones por resultados simulados. Uso: python tests/test_despliegue.py"""
import json, os, sys, tempfile
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["MON_SIN_REINTENTO"] = "1"
os.environ.pop("SLACK_WEBHOOK_URL", None)
from monitor import checks, run

ok = ko = 0
def t(nombre, cond, extra=""):
    global ok, ko
    if cond: ok += 1; print("  ok     " + nombre)
    else: ko += 1; print("  FALLO  " + nombre + ("  -> " + str(extra)[:300] if extra else ""))

R = lambda cid, bien=True: dict(id=cid, ok=bien, detalle="bien" if bien else "mal", ms=1, evidencia={})
SIM = {"version": "3.20.0", "malos": set(), "llamadas": []}

def rapido():
    SIM["llamadas"].append("rapido"); checks.VISTO["version"] = SIM["version"]
    return [R(c, c not in SIM["malos"]) for c in ("tarjeta_app", "tarjeta_www", "jwks", "firma_jcs", "firma_sdk", "version", "esquemas", "auth_md")]
def skill(i=None):
    s = checks.SKILLS[0 if i is None else i]; SIM["llamadas"].append("skill_" + s)
    return [R("skill_" + s, "skill_" + s not in SIM["malos"])]
def diario(solo=None):
    ids = [c for c in ("errores_protocolo", "dir_doubleagent", "dir_a2aregistry") if solo is None or c in solo]
    SIM["llamadas"].extend(ids)
    return [R(c, c not in SIM["malos"]) for c in ids]
checks.grupo_rapido, checks.grupo_skill, checks.grupo_diario = rapido, skill, diario

def leer_lineas(ruta):
    try: return [json.loads(x) for x in open(ruta, encoding="utf-8") if x.strip()]
    except FileNotFoundError: return []

T0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)

print("A. Puerta de despliegue")
d = tempfile.mkdtemp()
SIM.update(version="3.20.0", malos={"dir_a2aregistry"}, llamadas=[])
rc = run.puerta("3.20.0", d, T0, sin_slack=True)
t("todo bien salvo A2A Registry: pasa (A2A Registry no bloquea)", rc == 0)
t("prueba las 5 skills, protocolo y directorios", all(("skill_" + s) in SIM["llamadas"] for s in checks.SKILLS)
  and {"errores_protocolo", "dir_doubleagent", "dir_a2aregistry"} <= set(SIM["llamadas"]), SIM["llamadas"])
L = leer_lineas(d + "/despliegues/puerta.jsonl")
t("anota versión, resultado y directorios en despliegues/puerta.jsonl", len(L) == 1 and L[0]["ok"] and L[0]["version"] == "3.20.0"
  and L[0]["directorios"] == {"doubleagent": True, "a2aregistry": False}, L)
t("no escribe estado ni registro", not os.path.exists(d + "/estado.json") and not os.path.exists(d + "/registro"))
for malo in ("firma_sdk", "firma_jcs", "esquemas", "skill_list_life_insurance_quotes", "dir_doubleagent", "errores_protocolo"):
    SIM.update(malos={malo}); rc = run.puerta("3.20.0", d, T0, sin_slack=True)
    t("%s mal: no pasa" % malo, rc == 1)
SIM.update(version="3.19.0", malos=set()); rc = run.puerta("3.20.0", d, T0, sin_slack=True)
t("la tarjeta sirve otra versión (caché o despliegue a medias): no pasa", rc == 1)
L = leer_lineas(d + "/despliegues/puerta.jsonl")
t("el fallo de versión queda anotado con lo que se vio", not L[-1]["ok"] and L[-1]["vista"] == "3.19.0"
  and any(f["id"] == "version_desplegada" for f in L[-1]["fallos"]), L[-1])
t("main --despliegue devuelve el código de la puerta", run.main(["--despliegue", "3.20.0", "--datos", d, "--sin-slack"]) == 1)
SIM.update(version="3.20.0")
t("main --despliegue con todo bien devuelve 0", run.main(["--despliegue", "3.20.0", "--datos", d, "--sin-slack"]) == 0)

print("B. Despliegue detectado por la ejecución periódica")
d = tempfile.mkdtemp(); os.makedirs(d + "/registro")
json.dump({"_version": "3.19.0", "_turno_skill": int(T0.timestamp() // 900), "_dia_diario": "2026-12-20",
           "_ts_diario": int(T0.timestamp())}, open(d + "/estado.json", "w"))
SIM.update(version="3.20.0", malos={"dir_a2aregistry"}, llamadas=[])
run.main(["--datos", d, "--sin-slack", "--silencios", "/no/existe"])
E = json.load(open(d + "/estado.json"))
t("versión nueva: prueba las 5 skills y los directorios en esa misma ejecución",
  all(("skill_" + s) in SIM["llamadas"] for s in checks.SKILLS) and "dir_doubleagent" in SIM["llamadas"], SIM["llamadas"])
t("guarda la versión y deja A2A Registry pendiente", E.get("_version") == "3.20.0"
  and E.get("_registro_pendiente", {}).get("version") == "3.20.0", E)
L = leer_lineas(d + "/despliegues/detectados.jsonl")
t("anota de qué versión a cuál y el resultado en despliegues/detectados.jsonl", len(L) == 1 and L[0]["de"] == "3.19.0"
  and L[0]["a"] == "3.20.0" and L[0]["fallos"] == [{"id": "dir_a2aregistry", "d": "mal"}], L)
SIM.update(llamadas=[]); run.main(["--datos", d, "--sin-slack", "--silencios", "/no/existe"])
t("misma versión 5 minutos después: no repite la batería", not any(x.startswith("skill_") for x in SIM["llamadas"])
  and len(leer_lineas(d + "/despliegues/detectados.jsonl")) == 1, SIM["llamadas"])
E = json.load(open(d + "/estado.json"))
E.update(_ts_diario=int(T0.timestamp()), _dia_diario="2026-12-20")
E.pop("dir_a2aregistry", None)
t("A2A Registry pendiente: no se vuelve a mirar antes de una hora", run.grupos_por_hora(T0 + timedelta(minutes=30), dict(E, _turno_skill=int((T0 + timedelta(minutes=30)).timestamp() // 900))) == ["rapido"])
g = run.grupos_por_hora(T0 + timedelta(minutes=61), dict(E, _turno_skill=int((T0 + timedelta(minutes=61)).timestamp() // 900)))
t("A2A Registry pendiente: se mira a la hora", g == ["rapido", "repetir"] and run.diarias_pendientes(E) == ["dir_a2aregistry"], (g, run.diarias_pendientes(E)))
E2 = dict(E, dir_doubleagent={"fallos": 2})
t("con Double Agent fallando se repiten solo esas dos, no los errores de protocolo", run.diarias_pendientes(E2) == ["dir_doubleagent", "dir_a2aregistry"], run.diarias_pendientes(E2))
json.dump(dict(E, _ts_diario=0, _turno_skill=10**9, _dia_diario="9999-01-01"), open(d + "/estado.json", "w"))
SIM.update(malos=set(), llamadas=[]); run.main(["--datos", d, "--sin-slack", "--silencios", "/no/existe"])
E = json.load(open(d + "/estado.json"))
t("cuando A2A Registry ya muestra la versión, deja de estar pendiente", "_registro_pendiente" not in E and SIM["llamadas"].count("dir_a2aregistry") == 1, (E, SIM["llamadas"]))
d2 = tempfile.mkdtemp(); SIM.update(llamadas=[])
run.main(["--datos", d2, "--sin-slack", "--silencios", "/no/existe"])
t("primera ejecución sin versión guardada: no cuenta como despliegue", not os.path.exists(d2 + "/despliegues/detectados.jsonl")
  and json.load(open(d2 + "/estado.json")).get("_version") == "3.20.0")

print("\nRESULTADO: %d correctas, %d fallos" % (ok, ko)); sys.exit(1 if ko else 0)
