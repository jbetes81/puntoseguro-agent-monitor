"""Pruebas de las comprobaciones diarias catalogo, robots_app y version_mcp (aportadas por el script de Muse,
17/12/2026). Sirve en local copias de producción del 17/12 (tests/fixtures) y las estropea de una en una.
Uso: python tests/test_catalogo.py"""
import copy, http.server, json, os, sys, threading
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(RAIZ, "tests", "fixtures")
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), None)
BASE = "http://127.0.0.1:%d" % srv.server_address[1]
os.environ.update(MON_APP=BASE, MON_WWW=BASE + "/www", MON_ORIGEN_PUBLICO="https://app.puntoseguro.com")
sys.path.insert(0, RAIZ)
from monitor import checks, run

CAT = json.load(open(os.path.join(FIX, "ai-catalog.json"), encoding="utf-8"))
MCP = json.load(open(os.path.join(FIX, "server-card.json"), encoding="utf-8"))
CARD = json.load(open(os.path.join(FIX, "agent-card-min.json"), encoding="utf-8"))
ROBOTS = open(os.path.join(FIX, "robots-app.txt"), encoding="utf-8").read()
M = {"modo": ""}


def a2a(c):
    return next(e for e in c["entries"] if e["type"] == "application/a2a-agent-card+json")


def respuesta(ruta):
    m, cat, ard, mcp, robots = M["modo"], copy.deepcopy(CAT), copy.deepcopy(CAT), copy.deepcopy(MCP), ROBOTS
    if m == "ard_distinto": ard["host"]["displayName"] = "Otro"
    if m == "sin_fichas": a2a(cat)["metadata"]["listings"] = a2a(cat)["metadata"]["listings"][:1]; ard = copy.deepcopy(cat)
    if m == "a2a_mal": a2a(cat)["url"] = "https://www.puntoseguro.com/.well-known/agent-card.json"; ard = copy.deepcopy(cat)
    if m == "sin_mcp": cat["entries"] = [a2a(cat)]; ard = copy.deepcopy(cat)
    if m == "mcp_vieja": mcp["serverInfo"]["version"] = "3.19.0"
    if m == "robots_404" and ruta == "/robots.txt": return 404, "text/plain", b"no"
    if m == "robots_sin_grupo": robots = "User-agent: *\nAllow: /\n"
    if m == "robots_bloquea": robots = robots.replace("Allow: /a2a/schemas", "Disallow: /")
    if m == "robots_sin_tarjeta": robots = robots.replace("Allow: /.well-known/agent-card.json\n", "")
    if m == "robots_comentado": robots = robots.replace("User-agent: DoubleAgentBot", "# User-agent: DoubleAgentBot")
    if m == "catalogo_500" and ruta.endswith("ai-catalog.json"): return 500, "text/html", b"error"
    mapa = {"/www/.well-known/ai-catalog.json": cat, "/www/.well-known/ard.json": ard,
            "/www/.well-known/mcp/server-card.json": mcp, "/.well-known/agent-card.json": CARD}
    if ruta == "/robots.txt": return 200, "text/plain", robots.encode()
    if ruta in mapa: return 200, "application/json", json.dumps(mapa[ruta], ensure_ascii=False).encode()
    return 404, "text/plain", b"no"


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        st, ct, b = respuesta(self.path)
        self.send_response(st); self.send_header("Content-Type", ct); self.send_header("Content-Length", str(len(b)))
        if M["modo"] == "cache_hit": self.send_header("X-LiteSpeed-Cache", "hit")
        self.end_headers(); self.wfile.write(b)


srv.RequestHandlerClass = H
threading.Thread(target=srv.serve_forever, daemon=True).start()
ok = ko = 0
def t(nombre, cond, extra=""):
    global ok, ko
    if cond: ok += 1; print("  ok     " + nombre)
    else: ko += 1; print("  FALLO  " + nombre + ("  -> " + str(extra)[:260] if extra else ""))
NUEVAS = ("catalogo", "robots_app", "version_mcp")
def pasar(modo):
    M["modo"] = modo
    r = checks.grupo_diario(solo=NUEVAS)
    return {x["id"]: x for x in r}

print("A. Copias de producción del 17/12: todo bien")
r = pasar("")
t("salen las 3 comprobaciones, en orden", list(r) == list(NUEVAS), list(r))
for c in NUEVAS: t("%s bien" % c, r[c]["ok"], r[c]["detalle"])
r = pasar("cache_hit"); t("caché de LiteSpeed: vale en ai-catalog/ard, no en la tarjeta de app", r["catalogo"]["ok"] and not r["version_mcp"]["ok"] and "LiteSpeed" in r["version_mcp"]["detalle"],
                          [(k, v["detalle"]) for k, v in r.items()])

print("B. Cada fallo se detecta y solo falla su comprobación")
casos = [("ard_distinto", "catalogo", "no son iguales"), ("sin_fichas", "catalogo", "Double Agent"), ("a2a_mal", "catalogo", "apunta a"),
         ("sin_mcp", "catalogo", "servidor MCP"), ("catalogo_500", "catalogo", "HTTP 500"),
         ("mcp_vieja", "version_mcp", "3.19.0"), ("robots_404", "robots_app", "HTTP 404"),
         ("robots_sin_grupo", "robots_app", "no tiene un grupo"), ("robots_comentado", "robots_app", "no tiene un grupo"),
         ("robots_bloquea", "robots_app", "Disallow"), ("robots_sin_tarjeta", "robots_app", "no permite")]
for modo, cid, trozo in casos:
    r = pasar(modo); malos = [k for k, v in r.items() if not v["ok"]]
    t("%s -> falla %s (%s)" % (modo, cid, trozo), malos == [cid] and trozo in r[cid]["detalle"], (malos, r[cid]["detalle"]))
r = pasar("mcp_vieja"); ev = r["version_mcp"]["evidencia"]
t("el fallo de versión MCP trae URL, HTTP y versión A2A", ev.get("url", "").endswith("server-card.json") and ev.get("http") == 200 and ev.get("version"), ev)

print("C. Integración con run.py")
t("las 3 son diarias (se repiten cada hora si fallan)", all(c in run.DIARIAS for c in NUEVAS))
t("las 3 tienen nombre para Slack", all(c in run.NOMBRES for c in NUEVAS))
t("catálogo y robots no bloquean la puerta; versión MCP sí", "catalogo" in run.NO_BLOQUEAN and "robots_app" in run.NO_BLOQUEAN and "version_mcp" not in run.NO_BLOQUEAN)
llamadas = []
orig = (checks.grupo_rapido, checks.grupo_skill, checks.grupo_diario)
checks.grupo_rapido = lambda: llamadas.append("rapido") or []
checks.grupo_skill = lambda i=None: llamadas.append("skill") or []
checks.grupo_diario = lambda solo=None: llamadas.append(("diario", solo)) or [dict(id=c, ok=True, detalle="", ms=1, evidencia={}) for c in solo]
os.environ.pop("MON_SIN_REINTENTO", None); run.time.sleep = lambda s: None
run.reintentar([dict(id="robots_app", ok=False, detalle="x", ms=1, evidencia={})])
t("un fallo diario se reintenta solo, sin repetir el grupo rápido", llamadas == [("diario", ("robots_app",))], llamadas)
checks.grupo_rapido, checks.grupo_skill, checks.grupo_diario = orig
t("robots: grupos según RFC 9309 (varios User-agent seguidos comparten reglas)",
  checks.grupos_robots("User-agent: A\nUser-agent: DoubleAgentBot\nDisallow: /x\n\nUser-agent: *\nAllow: /\n")
  == [(["a", "doubleagentbot"], [("disallow", "/x")]), (["*"], [("allow", "/")])])

srv.shutdown()
print("\nRESULTADO: %d correctas, %d fallos" % (ok, ko)); sys.exit(1 if ko else 0)
