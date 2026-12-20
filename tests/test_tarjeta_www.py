"""Pruebas de tarjeta_www (18/12/2026): www puede llevar firmas de otro arranque de Node, válidas; solo falla si
cambia el contenido, firma con otras claves o lleva una firma que no valida. Firma en local con claves de prueba.
Uso: python tests/test_tarjeta_www.py"""
import base64, copy, http.server, json, os, sys, threading
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), None)
BASE = "http://127.0.0.1:%d" % srv.server_address[1]
os.environ.update(MON_APP=BASE, MON_WWW=BASE + "/www", MON_ORIGEN_PUBLICO=BASE)
sys.path.insert(0, RAIZ)
from monitor import checks

b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")
def nueva_clave(kid):
    k = ec.generate_private_key(ec.SECP256R1()); n = k.public_key().public_numbers()
    return k, {"kty": "EC", "crv": "P-256", "kid": kid, "x": b64(n.x.to_bytes(32, "big")), "y": b64(n.y.to_bytes(32, "big"))}
VIEJA, JV = nueva_clave("6WjWrLUDprueba"); NUEVA, JN = nueva_clave("W2CU4hiPprueba")
BASE_CARD = {"name": "PuntoSeguro", "version": "3.19.1", "skills": [{"id": "s%d" % i} for i in range(5)],
             "capabilities": {"extensions": [{"uri": "x", "params": {"version": "3.19.1"}}]}}
def firmar(card, claves):
    c = copy.deepcopy(card); c.pop("signatures", None)
    payload = b64(checks.jcs(c).encode())
    firmas = []
    for priv, jwk in claves:
        prot = b64(json.dumps({"alg": "ES256", "typ": "JOSE", "kid": jwk["kid"], "jku": BASE + "/a2a/jwks.json"}).encode())
        r, s = decode_dss_signature(priv.sign(("%s.%s" % (prot, payload)).encode(), ec.ECDSA(hashes.SHA256())))
        firmas.append({"protected": prot, "signature": b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))})
    c["signatures"] = firmas
    return c
M = {"app": None, "www": None, "jwks": [JV, JN], "www403": None}
IMU = b'{\n\t"message": "Access denied by Imunify360 bot-protection. IPs used for automation should be whitelisted"\n}'

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        p = self.path
        if p.startswith("/www/") and M["www403"] is not None:
            b = M["www403"]; self.send_response(403); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        o = {"/.well-known/agent-card.json": M["app"], "/www/.well-known/agent-card.json": M["www"],
             "/a2a/jwks.json": {"keys": M["jwks"]}}.get(p)
        b = json.dumps(o).encode() if o is not None else b"no"
        self.send_response(200 if o is not None else 404); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
srv.RequestHandlerClass = H
threading.Thread(target=srv.serve_forever, daemon=True).start()

ok = ko = 0
def t(nombre, cond, extra=""):
    global ok, ko
    if cond: ok += 1; print("  ok     " + nombre)
    else: ko += 1; print("  FALLO  " + nombre + ("  -> " + str(extra)[:260] if extra else ""))
def www():
    r = [x for x in checks.grupo_rapido() if x["id"] == "tarjeta_www"][0]
    return r

SOLAPE = [(VIEJA, JV), (NUEVA, JN)]
print("Solape (dos claves)")
M["app"] = firmar(BASE_CARD, SOLAPE); M["www"] = copy.deepcopy(M["app"])
r = www(); t("www idéntica a app", r["ok"] and r["detalle"] == "igual a la de app", r["detalle"])
M["www"] = firmar(BASE_CARD, SOLAPE)
r = www(); t("www con firmas de otro arranque, válidas -> bien", r["ok"] and "otro arranque" in r["detalle"], r["detalle"])
M["www"] = firmar(dict(BASE_CARD, description="cambiada"), SOLAPE)
r = www(); t("www con otro contenido -> falla y nombra el campo", not r["ok"] and "description" in r["detalle"], r["detalle"])
M["www"] = firmar(BASE_CARD, SOLAPE)
M["www"]["signatures"][1] = dict(M["www"]["signatures"][1], signature=M["www"]["signatures"][0]["signature"])
r = www(); t("www con la firma de una clave rota -> falla", not r["ok"] and "ninguna firma válida" in r["detalle"], r["detalle"])

print("Tras retirar la clave antigua")
M["app"] = firmar(BASE_CARD, [(NUEVA, JN)]); M["jwks"] = [JN]
M["www"] = firmar(BASE_CARD, SOLAPE)
r = www(); t("www sigue con las dos claves (copia antigua) -> falla", not r["ok"] and "otras claves" in r["detalle"], r["detalle"])
M["www"] = firmar(BASE_CARD, [(NUEVA, JN)])
r = www(); t("www con la clave nueva y firmas de otro arranque -> bien", r["ok"], r["detalle"])
M["www"] = firmar(BASE_CARD, [(VIEJA, JV)])
r = www(); t("www firmada solo con la antigua -> falla", not r["ok"], r["detalle"])

print("403 en www")
M["app"] = firmar(BASE_CARD, [(NUEVA, JN)]); M["www"] = firmar(BASE_CARD, [(NUEVA, JN)])
M["www403"] = IMU
rs = {x["id"]: x for x in checks.grupo_rapido()}
t("403 de Imunify en la tarjeta de www -> no falla, queda como omitida", rs["tarjeta_www"]["ok"] and rs["tarjeta_www"]["detalle"].startswith("omitida"), rs["tarjeta_www"]["detalle"])
t("403 de Imunify en auth.md -> no falla, queda como omitida", rs["auth_md"]["ok"] and rs["auth_md"]["detalle"].startswith("omitida"), rs["auth_md"]["detalle"])
t("la tarjeta de app se sigue comprobando, no se omite", "omitida" not in rs["tarjeta_app"]["detalle"] and "403" not in rs["tarjeta_app"]["detalle"], rs["tarjeta_app"]["detalle"])
M["www403"] = b'{"message": "Forbidden"}'
rs = {x["id"]: x for x in checks.grupo_rapido()}
t("otro 403 en www -> sí falla", not rs["tarjeta_www"]["ok"] and not rs["auth_md"]["ok"], (rs["tarjeta_www"]["detalle"], rs["auth_md"]["detalle"]))
M["www403"] = None
t("un 403 de Imunify en app no se omitiría (solo www)", not checks.imunify_www(BASE + "/.well-known/agent-card.json", 403, IMU) and checks.imunify_www(BASE + "/www/auth.md", 403, IMU))

srv.shutdown()
print("\nRESULTADO: %d correctas, %d fallos" % (ok, ko)); sys.exit(1 if ko else 0)
