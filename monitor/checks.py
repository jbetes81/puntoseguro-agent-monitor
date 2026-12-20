"""Comprobaciones externas del agente A2A de PuntoSeguro. Solo lecturas y consultas de precio de prueba;
nunca crea solicitudes ni envía datos de personas. Cada comprobación devuelve un diccionario:
  {"id", "ok", "detalle", "ms", "evidencia": {"url", "http", "version", "cabeceras", "error"}}"""
import base64, json, os, time, urllib.error, urllib.request
from urllib.parse import urlparse

APP = os.environ.get("MON_APP", "https://app.puntoseguro.com").rstrip("/")
WWW = os.environ.get("MON_WWW", "https://www.puntoseguro.com").rstrip("/")
JWKS_FORZADO = os.environ.get("MON_JWKS_URL", "")          # solo para pruebas locales
ORIGEN_PUBLICO = os.environ.get("MON_ORIGEN_PUBLICO", "https://app.puntoseguro.com")
DA_URL = os.environ.get("MON_DOUBLEAGENT", "https://api.doubleagent.so/v1/directory/agents/app.puntoseguro.com")
REG_URL = os.environ.get("MON_A2AREGISTRY", "https://www.a2a-registry.org/agent/com.puntoseguro.puntoseguro")
UA = "puntoseguro-monitor/1.0 (+https://github.com/jbetes81/puntoseguro-agent-monitor)"
CLIENTE = "puntoseguro-monitor"
SKILLS = ["calculate_life_insurance_coverage", "get_life_insurance_prices_by_age", "list_health_insurance_quotes",
          "list_life_insurance_quotes", "get_life_insurance_quote_details"]
CAB_UTILES = ("etag", "cache-control", "x-litespeed-cache", "x-litespeed-cache-control", "age", "date", "content-type",
              "x-ratelimit-limit", "x-ratelimit-remaining", "x-ratelimit-reset", "x-ratelimit-remaining-day", "retry-after")
# Perfil ficticio y fijo para las consultas de precio (no es una persona).
VIDA = {"birth_year": 1986, "birth_month": 6, "birth_day": 15, "coverage_amount_eur": 100000}
# Última versión leída en la tarjeta de app (la usa run.py para detectar despliegues).
VISTO = {}


class Fallo(Exception):
    def __init__(self, msg, **evid):
        super().__init__(msg)
        self.evid = evid


DIAG_403 = []


def ip_publica():
    """IP con la que sale este runner (para buscarla en el cortafuegos del servidor)."""
    try:
        with urllib.request.urlopen("https://api.ipify.org", timeout=5) as r:
            return r.read().decode()[:45]
    except Exception:
        return ""


def http(url, metodo="GET", cuerpo=None, cabeceras=None, timeout=25):
    """Devuelve (codigo, cabeceras en minúsculas, cuerpo en bytes, ms). No lanza: código 0 si no hay respuesta."""
    h = {"User-Agent": UA, "Accept": "application/json, text/plain, */*"}
    h.update(cabeceras or {})
    data = json.dumps(cuerpo).encode() if cuerpo is not None else None
    if data is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method=metodo)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(), int((time.time() - t0) * 1000)
    except urllib.error.HTTPError as e:
        cab, cuerpo = {k.lower(): v for k, v in e.headers.items()}, e.read()
        if e.code == 403 and len(DIAG_403) < 3:  # 17/12: 403 intermitentes; ¿quién los da? (servidor, cuerpo)
            DIAG_403.append({"url": url, "server": cab.get("server", ""), "bytes": len(cuerpo),
                             "cuerpo": cuerpo[:160].decode("utf-8", "replace")})
        return e.code, cab, cuerpo, int((time.time() - t0) * 1000)
    except Exception as e:  # noqa: red, DNS, TLS, tiempo agotado
        return 0, {"x-error": "%s: %s" % (type(e).__name__, str(e)[:160])}, b"", int((time.time() - t0) * 1000)


def utiles(h):
    return {k: v for k, v in h.items() if k in CAB_UTILES or k == "x-error"}


IMUNIFY_403 = b"Imunify360 bot-protection"


def imunify_www(url, st, cuerpo):
    """18/12/2026: en www (y puntoseguro.com) el WebShield de Imunify pone una comprobación anti-robot a las IP de su
    lista gris, entre ellas muchas de AWS y Azure (los runners de GitHub). Es la protección deseada para la web; app
    está excluida (whitelist domain). Ese 403 concreto en www no es un fallo del agente."""
    return st == 403 and IMUNIFY_403 in (cuerpo or b"") and url.startswith(WWW + "/")


OMITIDA_IMUNIFY = "omitida: 403 de la protección anti-robot de Imunify en www (esperado; la tarjeta canónica es la de app)"


def leer_json(url, que, cache_prohibida=True, pre=None):
    st, h, b, ms = pre or http(url)
    ev = dict(url=url, http=st, cabeceras=utiles(h))
    if st != 200:
        raise Fallo("%s responde HTTP %s" % (que, st or "sin respuesta"), **ev)
    try:
        j = json.loads(b.decode("utf-8"))
    except Exception:
        raise Fallo("%s no es JSON válido" % que, **ev)
    if cache_prohibida and h.get("x-litespeed-cache", "").lower().startswith("hit"):
        raise Fallo("%s sale de la caché de LiteSpeed (X-LiteSpeed-Cache: hit)" % que, **ev)
    return j, h, ms


def b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def jcs(o):
    """RFC 8785 para lo que lleva la tarjeta (sin números con decimales)."""
    if isinstance(o, dict):
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + jcs(o[k])
                              for k in sorted(o, key=lambda s: s.encode("utf-16-be"))) + "}"
    if isinstance(o, list):
        return "[" + ",".join(jcs(x) for x in o) + "]"
    if isinstance(o, float):
        if o != int(o):
            raise Fallo("la tarjeta lleva un número con decimales: el monitor no sabe canonicalizarlo")
        o = int(o)
    return json.dumps(o, ensure_ascii=False)


def clave_publica(jwk):
    from cryptography.hazmat.primitives.asymmetric import ec
    x = int.from_bytes(b64d(jwk["x"]), "big"); y = int.from_bytes(b64d(jwk["y"]), "big")
    return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()


def es256_valida(protected, payload_b64, firma_b64, jwk):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
    raw = b64d(firma_b64)
    if len(raw) != 64:
        return False
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    try:
        clave_publica(jwk).verify(der, ("%s.%s" % (protected, payload_b64)).encode(), ec.ECDSA(hashes.SHA256()))
        return True
    except InvalidSignature:
        return False


def claves_jwks(card):
    """kid -> JWK para las firmas de una tarjeta, leyendo el jku de cada firma (o MON_JWKS_URL en pruebas)."""
    out = {}
    for i, s in enumerate(card.get("signatures") or []):
        hd = json.loads(b64d(s["protected"]))
        jku = hd.get("jku", "")
        if urlparse(jku).netloc != urlparse(ORIGEN_PUBLICO).netloc:
            raise Fallo("la firma %d apunta a un jku de otro origen: %s" % (i, jku[:80]))
        if hd.get("kid") in out:
            continue
        ks, h, _ = leer_json(JWKS_FORZADO or jku, "el JWKS")
        k = next((k for k in ks.get("keys", []) if k.get("kid") == hd.get("kid")), None)
        if not k:
            raise Fallo("el kid de la firma %d (%s…) no está en el JWKS" % (i, str(hd.get("kid"))[:12]),
                        url=jku, http=200, cabeceras=utiles(h))
        out[hd["kid"]] = k
    return out


# ---------------------------------------------------------------- tarjeta, firmas, esquemas (cada 5 minutos)
def grupo_rapido():
    out = []
    ctx = {}

    def paso(cid, fn):
        t0 = time.time()
        try:
            det = fn() or ""
            out.append(dict(id=cid, ok=True, detalle=det, ms=int((time.time() - t0) * 1000), evidencia={}))
        except Fallo as e:
            ev = dict(e.evid); ev.setdefault("version", ctx.get("version"))
            out.append(dict(id=cid, ok=False, detalle=str(e), ms=int((time.time() - t0) * 1000), evidencia=ev))
        except Exception as e:  # noqa: un fallo del propio monitor también se enseña
            out.append(dict(id=cid, ok=False, detalle="error del monitor: %s: %s" % (type(e).__name__, str(e)[:200]),
                            ms=int((time.time() - t0) * 1000), evidencia={"version": ctx.get("version")}))

    url_app = APP + "/.well-known/agent-card.json"

    def tarjeta_app():
        c, h, _ = leer_json(url_app, "la tarjeta de app")
        ctx["card"], ctx["version"] = c, c.get("version")
        VISTO["version"] = c.get("version")
        ev = dict(url=url_app, http=200, cabeceras=utiles(h))
        if not h.get("etag"):
            raise Fallo("la tarjeta no lleva ETag", **ev)
        st, h2, _, _ = http(url_app, cabeceras={"If-None-Match": h["etag"]})
        if st != 304:
            raise Fallo("la revalidación con If-None-Match devuelve %s en vez de 304" % st, url=url_app, http=st, cabeceras=utiles(h2))
        if len(c.get("skills") or []) != 5:
            raise Fallo("la tarjeta anuncia %d skills en vez de 5" % len(c.get("skills") or []), **ev)
        return "versión %s, ETag y 304" % c.get("version")

    def tarjeta_www():
        """La tarjeta de www es una copia de la de app que la web guarda unos minutos. Las firmas ECDSA cambian en
        cada arranque de Node, así que tras un reinicio www puede llevar firmas distintas pero igual de válidas:
        se compara todo menos las firmas, y las firmas de www se verifican aparte (mismos kid que app, todos en el
        JWKS y al menos una firma válida por kid sobre el JSON de www)."""
        u = WWW + "/.well-known/agent-card.json"
        pre = http(u)
        if imunify_www(u, pre[0], pre[2]):
            return OMITIDA_IMUNIFY
        w, h, _ = leer_json(u, "la tarjeta de www", pre=pre)
        if "card" not in ctx:
            raise Fallo("no se pudo comparar: la tarjeta de app no se ha leído", url=u, http=200)
        app = ctx["card"]
        ev = dict(url=u, http=200, cabeceras=utiles(h), version=w.get("version"))
        sin = lambda c: {k: v for k, v in c.items() if k != "signatures"}
        if sin(w) != sin(app):
            dif = sorted(k for k in set(w) | set(app) if k != "signatures" and w.get(k) != app.get(k))
            raise Fallo("la tarjeta de www no es igual a la de app (campos distintos: %s; www dice versión %s)"
                        % (", ".join(dif)[:120], w.get("version")), **ev)
        if w.get("signatures") == app.get("signatures"):
            return "igual a la de app"
        kid = lambda s: json.loads(b64d(s["protected"])).get("kid")
        kw = sorted({kid(s) for s in w.get("signatures") or []})
        ka = sorted({kid(s) for s in app.get("signatures") or []})
        if kw != ka:
            raise Fallo("la tarjeta de www firma con otras claves que la de app (www %s, app %s): la web sirve "
                        "una copia antigua" % ([str(k)[:8] for k in kw], [str(k)[:8] for k in ka]), **ev)
        claves = claves_jwks(w)
        payload = base64.urlsafe_b64encode(jcs(sin(w)).encode("utf-8")).decode().rstrip("=")
        for k in kw:
            if not any(kid(s) == k and es256_valida(s["protected"], payload, s["signature"], claves[k])
                       for s in w["signatures"]):
                raise Fallo("la tarjeta de www no lleva ninguna firma válida con la clave %s…" % str(k)[:8], **ev)
        return "igual a la de app; firmas de otro arranque, válidas (%d claves)" % len(kw)

    def jwks():
        c = ctx.get("card")
        if not c:
            raise Fallo("sin tarjeta no se puede comprobar el JWKS")
        firmas = c.get("signatures") or []
        if not firmas:
            raise Fallo("la tarjeta no lleva firmas", url=url_app)
        ctx["claves"] = {}
        for i, s in enumerate(firmas):
            hd = json.loads(b64d(s["protected"]))
            jku = hd.get("jku", "")
            if urlparse(jku).netloc != urlparse(ORIGEN_PUBLICO).netloc:
                raise Fallo("la firma %d apunta a un jku de otro origen: %s" % (i, jku[:80]), url=url_app)
            ks, h, _ = leer_json(JWKS_FORZADO or jku, "el JWKS")
            k = next((k for k in ks.get("keys", []) if k.get("kid") == hd.get("kid")), None)
            if not k:
                raise Fallo("el kid de la firma %d (%s…) no está en el JWKS" % (i, str(hd.get("kid"))[:12]),
                            url=jku, http=200, cabeceras=utiles(h))
            ctx["claves"][i] = k
        return "%d firma(s), todos los kid están en el JWKS" % len(firmas)

    def firma_jcs():
        c = ctx.get("card")
        if not c or "claves" not in ctx:
            raise Fallo("sin tarjeta o sin claves no se puede verificar")
        crudo = {k: v for k, v in c.items() if k != "signatures"}
        payload = base64.urlsafe_b64encode(jcs(crudo).encode("utf-8")).decode().rstrip("=")
        ok = [i for i, s in enumerate(c["signatures"]) if i in ctx["claves"]
              and es256_valida(s["protected"], payload, s["signature"], ctx["claves"][i])]
        if not ok:
            raise Fallo("ninguna firma es válida sobre el JSON servido (JCS sin signatures)", url=url_app)
        return "válida signatures[%s]" % ",".join(map(str, ok))

    def firma_sdk():
        c = ctx.get("card")
        if not c or "claves" not in ctx:
            raise Fallo("sin tarjeta o sin claves no se puede verificar")
        try:
            from google.protobuf import json_format
            from jwt.api_jwk import PyJWK
            from a2a.types import AgentCard
            from a2a.utils.signing import create_signature_verifier
        except Exception as e:  # noqa
            raise Fallo("el monitor no tiene el SDK oficial instalado (%s)" % str(e)[:80])
        porkid = {k["kid"]: k for k in ctx["claves"].values()}
        try:
            card = json_format.ParseDict(c, AgentCard(), ignore_unknown_fields=True)
            create_signature_verifier(lambda kid, jku: PyJWK.from_dict(porkid[kid]).key, ["ES256"])(card)
        except Exception as e:  # noqa
            raise Fallo("el SDK oficial de A2A no da la firma por válida (%s)" % (type(e).__name__), url=url_app)
        return "válida con a2a-sdk"

    def version():
        c = ctx.get("card")
        if not c:
            raise Fallo("sin tarjeta no se puede comprobar la versión")
        ext = (c.get("capabilities", {}).get("extensions") or [{}])[0].get("params", {})
        idx, h, _ = leer_json(APP + "/a2a/schemas", "el índice de esquemas")
        ctx["idx"] = idx
        vs = {"tarjeta": c.get("version"), "extensión": ext.get("version"), "índice de esquemas": idx.get("version")}
        if len(set(vs.values())) != 1:
            raise Fallo("versiones distintas: " + ", ".join("%s %s" % kv for kv in vs.items()),
                        url=APP + "/a2a/schemas", http=200, cabeceras=utiles(h))
        return "todo en %s" % c.get("version")

    def esquemas():
        from jsonschema import Draft202012Validator
        idx = ctx.get("idx") or leer_json(APP + "/a2a/schemas", "el índice de esquemas")[0]
        n = 0
        for sid in SKILLS:
            ent = (idx.get("skills") or {}).get(sid)
            if not ent:
                raise Fallo("el índice de esquemas no trae la skill %s" % sid, url=APP + "/a2a/schemas")
            for tipo in ("input_schema", "output_schema"):
                u = ent[tipo].replace(ORIGEN_PUBLICO, APP)
                sch, h, _ = leer_json(u, "el esquema %s de %s" % (tipo.split("_")[0], sid))
                try:
                    Draft202012Validator.check_schema(sch)
                except Exception as e:  # noqa
                    raise Fallo("el esquema no es un JSON Schema válido: %s" % str(e)[:100], url=u, http=200, cabeceras=utiles(h))
                if not str(sch.get("$id", "")).endswith(urlparse(u).path):
                    raise Fallo("el $id del esquema no coincide con su dirección", url=u, http=200)
                n += 1
        return "índice y %d esquemas" % n

    def auth_md():
        u = WWW + "/auth.md"
        st, h, b, _ = http(u)
        if imunify_www(u, st, b):
            return OMITIDA_IMUNIFY
        if st != 200 or len(b) < 500:
            raise Fallo("auth.md responde HTTP %s con %d bytes" % (st or "sin respuesta", len(b)), url=u, http=st, cabeceras=utiles(h))
        v = ctx.get("version")
        if v and v.encode() not in b:
            raise Fallo("auth.md no menciona la versión vigente %s" % v, url=u, http=200, cabeceras=utiles(h))
        return "200, %d bytes" % len(b)

    paso("tarjeta_app", tarjeta_app)
    paso("tarjeta_www", tarjeta_www)
    paso("jwks", jwks)
    paso("firma_jcs", firma_jcs)
    paso("firma_sdk", firma_sdk)
    paso("version", version)
    paso("esquemas", esquemas)
    paso("auth_md", auth_md)
    return out


# ---------------------------------------------------------------- una skill por turno (cada 15 minutos)
def rpc(metodo, params, version="1.0"):
    h = {"A2A-Version": version} if version else {}
    st, hd, b, ms = http(APP + "/a2a", "POST", {"jsonrpc": "2.0", "id": "mon", "method": metodo, "params": params}, h, timeout=40)
    try:
        j = json.loads(b.decode("utf-8"))
    except Exception:
        j = None
    return st, hd, j, ms


def enviar(skill, entrada):
    msg = {"messageId": "mon-%d" % int(time.time()), "role": "ROLE_USER", "metadata": {"client": CLIENTE},
           "parts": [{"data": {"skill": skill, "input": entrada}}]}
    st, h, j, ms = rpc("SendMessage", {"message": msg})
    ev = dict(url=APP + "/a2a", http=st, cabeceras=utiles(h))
    if st == 429:
        raise Fallo("el agente responde 429 al monitor (límite de peticiones)", **ev)
    if st != 200 or not j or "result" not in j:
        err = (j or {}).get("error") or {}
        raise Fallo("la skill %s devuelve error (HTTP %s, código %s)" % (skill, st or "sin respuesta", err.get("code", "-")),
                    error=str(err.get("message", ""))[:160], **ev)
    partes = j["result"].get("message", {}).get("parts", [])
    datos = next((p["data"] for p in partes if isinstance(p, dict) and isinstance(p.get("data"), dict)), None)
    if not datos or datos.get("status") != "ok":
        raise Fallo("la skill %s no devuelve status ok (%s)" % (skill, (datos or {}).get("status")), **ev)
    return datos, h, ms, ev


def comprobar_sobre(skill, d, h, ev):
    from jsonschema import Draft202012Validator
    if d.get("language") != "es":
        raise Fallo("sin pedir idioma, la respuesta no llega en español (%s)" % d.get("language"), **ev)
    if d.get("currency") != "EUR" or not d.get("as_of"):
        raise Fallo("falta as_of o la moneda no es EUR", **ev)
    fuente, act = d.get("price_source"), d.get("prices_updated_at")
    if skill == "calculate_life_insurance_coverage":
        if act is not None:
            raise Fallo("la calculadora trae prices_updated_at y no debería", **ev)
    else:
        esperada = "rate_tables" if skill == "list_health_insurance_quotes" else "live_engine"
        if fuente != esperada or not act or act > d["as_of"]:
            raise Fallo("frescura incoherente: price_source %s, prices_updated_at %s, as_of %s" % (fuente, act, d["as_of"]), **ev)
        tope = d.get("max_price_age_seconds")
        if tope is not None:
            from datetime import datetime
            f = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
            edad = (f(d["as_of"]) - f(act)).total_seconds()
            if edad > float(tope) + 5:
                raise Fallo("precios con %d s de antigüedad; el máximo declarado es %s s" % (edad, tope), **ev)
    for c in ("x-ratelimit-limit", "x-ratelimit-remaining", "x-ratelimit-reset"):
        if c not in h:
            raise Fallo("falta la cabecera %s" % c, **ev)
    if not (0 <= int(h["x-ratelimit-remaining"]) < int(h["x-ratelimit-limit"])):
        raise Fallo("cabeceras de límite incoherentes", **ev)
    u = "%s/a2a/schemas/%s.output.json" % (APP, skill)
    sch, _, _ = leer_json(u, "el esquema de salida de %s" % skill)
    errores = sorted(Draft202012Validator(sch).iter_errors(d), key=lambda e: list(e.path))
    if errores:
        e = errores[0]
        raise Fallo("la respuesta no valida contra su esquema publicado: %s en /%s"
                    % (e.message[:100], "/".join(map(str, e.path))), url=u, http=200)


def grupo_skill(indice=None):
    i = int(time.time() // 900) % len(SKILLS) if indice is None else indice % len(SKILLS)
    skill = SKILLS[i]
    cid = "skill_" + skill
    t0 = time.time()
    try:
        if skill == "calculate_life_insurance_coverage":
            d, h, ms, ev = enviar(skill, {"annual_net_income_eur": 30000, "outstanding_debts_eur": 120000})
            if d["result"].get("calculated_coverage_eur") != 270000:
                raise Fallo("la calculadora da %s en vez de 270000" % d["result"].get("calculated_coverage_eur"), **ev)
            det = "270.000 €"
        elif skill == "get_life_insurance_prices_by_age":
            d, h, ms, ev = enviar(skill, {"age": 40, "coverage_amount_eur": 100000})
            if not d["result"].get("quote_count"):
                raise Fallo("vida por edad no devuelve ningún precio", **ev)
            det = "%d precios" % d["result"]["quote_count"]
        elif skill == "list_health_insurance_quotes":
            d, h, ms, ev = enviar(skill, {"insured_ages": [38, 36, 4], "province": "Madrid", "limit": 5})
            if not d["result"].get("offer_count"):
                raise Fallo("salud no devuelve ninguna oferta", **ev)
            det = "%d ofertas" % d["result"]["offer_count"]
        elif skill == "list_life_insurance_quotes":
            d, h, ms, ev = enviar(skill, VIDA)
            q = d["result"].get("quotes") or []
            if not q:
                raise Fallo("vida por fecha no devuelve ninguna oferta", **ev)
            if any(v == 0 for x in q for k, v in x.items() if k.endswith("_premium_eur")):
                raise Fallo("hay primas a 0 en vida", **ev)
            det = "%d ofertas" % len(q)
        else:
            d0, _, _, ev0 = enviar("list_life_insurance_quotes", VIDA)
            q = d0["result"].get("quotes") or []
            qid = next((x.get("quote_id") for x in q if x.get("quote_id")), None)
            if not qid:
                raise Fallo("ninguna oferta de vida trae quote_id", **ev0)
            d, h, ms, ev = enviar(skill, {"quote_id": qid})
            r = d["result"]
            if not (r.get("quote", {}).get("selected_annual_premium_eur") or 0) > 0:
                raise Fallo("el detalle con quote_id no trae prima", **ev)
            det = "detalle con quote_id, sin fecha de nacimiento, variante %s%s" % (
                r.get("coverage_variant"), " (alternativa)" if r.get("coverage_variant_fallback") else "")
        comprobar_sobre(skill, d, h, ev)
        return [dict(id=cid, ok=True, detalle=det, ms=ms, evidencia={})]
    except Fallo as e:
        return [dict(id=cid, ok=False, detalle=str(e), ms=int((time.time() - t0) * 1000), evidencia=dict(e.evid))]
    except Exception as e:  # noqa
        return [dict(id=cid, ok=False, detalle="error del monitor: %s: %s" % (type(e).__name__, str(e)[:200]),
                     ms=int((time.time() - t0) * 1000), evidencia={})]


def grupos_robots(texto):
    """Agrupa un robots.txt en [(agentes en minúsculas, [(directiva, valor)])] según RFC 9309."""
    grupos, agentes, reglas = [], [], None
    for linea in texto.splitlines():
        linea = linea.split("#", 1)[0].strip()
        if ":" not in linea:
            continue
        k, v = (x.strip() for x in linea.split(":", 1))
        k = k.lower()
        if k == "user-agent":
            if reglas is not None:
                grupos.append((agentes, reglas)); agentes, reglas = [], None
            agentes.append(v.lower())
        elif k in ("allow", "disallow") and agentes:
            reglas = (reglas or []) + [(k, v)]
    if agentes:
        grupos.append((agentes, reglas or []))
    return grupos


# ---------------------------------------------------------------- errores de protocolo y directorios (una vez al día)
def grupo_diario(solo=None):
    """solo: tupla de ids para pasar solo esas comprobaciones (p. ej. el seguimiento horario de A2A Registry)."""
    out = []

    def paso(cid, fn):
        if solo is not None and cid not in solo:
            return
        t0 = time.time()
        try:
            out.append(dict(id=cid, ok=True, detalle=fn() or "", ms=int((time.time() - t0) * 1000), evidencia={}))
        except Fallo as e:
            out.append(dict(id=cid, ok=False, detalle=str(e), ms=int((time.time() - t0) * 1000), evidencia=dict(e.evid)))
        except Exception as e:  # noqa
            out.append(dict(id=cid, ok=False, detalle="error del monitor: %s: %s" % (type(e).__name__, str(e)[:200]),
                            ms=int((time.time() - t0) * 1000), evidencia={}))

    def errores():
        casos = [("tarea inexistente", "GetTask", {"id": "no-existe"}, "1.0", -32001),
                 ("streaming", "SendStreamingMessage", {"message": {"messageId": "m", "role": "ROLE_USER", "parts": [{"text": "x"}]}}, "1.0", -32004),
                 ("avisos push", "CreateTaskPushNotificationConfig", {}, "1.0", -32003),
                 ("tarjeta ampliada (1.0)", "GetExtendedAgentCard", {}, "1.0", -32004),
                 ("tarjeta ampliada (0.3)", "agent/getAuthenticatedExtendedCard", {}, None, -32007),
                 ("versión no admitida", "SendMessage", {}, "9.9", -32009)]
        for nombre, metodo, params, ver, codigo in casos:
            st, h, j, _ = rpc(metodo, params, ver)
            visto = ((j or {}).get("error") or {}).get("code")
            if visto != codigo:
                raise Fallo("%s: se esperaba el código %s y llega %s (HTTP %s)" % (nombre, codigo, visto, st),
                            url=APP + "/a2a", http=st, cabeceras=utiles(h))
        return "%d errores de protocolo con su código" % len(casos)

    def doubleagent():
        j, h, _ = leer_json(DA_URL, "la ficha de Double Agent")
        reg = (j.get("registrations") or [{}])[0]
        if j.get("status") != "live" or reg.get("signature") != "valid":
            raise Fallo("Double Agent: estado %s, firma %s" % (j.get("status"), reg.get("signature")),
                        url=DA_URL, http=200, error=str(reg.get("last_error"))[:120])
        return "listado (live) y firma válida"

    def a2aregistry():
        st, h, b, _ = http(REG_URL, cabeceras={"Accept": "text/html"})
        if st != 200:
            raise Fallo("la ficha de A2A Registry responde HTTP %s" % (st or "sin respuesta"), url=REG_URL, http=st)
        c, _, _ = leer_json(APP + "/.well-known/agent-card.json", "la tarjeta de app")
        v = c.get("version", "")
        if ('"version": "%s"' % v).encode() not in b and ('"version":"%s"' % v).encode() not in b and v.encode() not in b:
            raise Fallo("A2A Registry no muestra la versión vigente %s (se refresca sola cada 7 días; se fuerza en "
                        "https://www.a2a-registry.org/console/agents: desplegar la fila del agente y refrescar)" % v,
                        url=REG_URL, http=200, version=v)
        return "muestra la %s" % v

    def catalogo():
        u1, u2 = WWW + "/.well-known/ai-catalog.json", WWW + "/.well-known/ard.json"
        cat, h, _ = leer_json(u1, "ai-catalog.json", cache_prohibida=False)
        ard, _, _ = leer_json(u2, "ard.json", cache_prohibida=False)
        if cat != ard:
            raise Fallo("ai-catalog.json y ard.json no son iguales", url=u2, http=200)
        ent = cat.get("entries") or []
        a2a = next((e for e in ent if e.get("type") == "application/a2a-agent-card+json"), None)
        if not a2a:
            raise Fallo("ai-catalog.json no trae la entrada del agente A2A", url=u1, http=200, cabeceras=utiles(h))
        if a2a.get("url") != ORIGEN_PUBLICO + "/.well-known/agent-card.json":
            raise Fallo("la entrada A2A de ai-catalog.json apunta a %s" % str(a2a.get("url"))[:100], url=u1, http=200)
        if not any(e.get("type") == "application/mcp-server-card+json" for e in ent):
            raise Fallo("ai-catalog.json no trae la entrada del servidor MCP", url=u1, http=200)
        fichas = {l.get("name"): l.get("url", "") for l in (a2a.get("metadata") or {}).get("listings") or []}
        faltan = [n for n in ("A2A Registry", "Double Agent") if not str(fichas.get(n, "")).startswith("https://")]
        if faltan:
            raise Fallo("la entrada A2A de ai-catalog.json no enlaza la ficha de %s" % " ni la de ".join(faltan), url=u1, http=200)
        return "igual a ard.json, entradas A2A y MCP, fichas de A2A Registry y Double Agent"

    def robots():
        u = APP + "/robots.txt"
        st, h, b, _ = http(u, cabeceras={"Accept": "text/plain"})
        if st != 200:
            raise Fallo("robots.txt de app responde HTTP %s" % (st or "sin respuesta"), url=u, http=st, cabeceras=utiles(h))
        g = next((r for a, r in grupos_robots(b.decode("utf-8", "replace")) if "doubleagentbot" in a), None)
        if g is None:
            raise Fallo("robots.txt de app no tiene un grupo para DoubleAgentBot", url=u, http=200)
        if ("disallow", "/") in g:
            raise Fallo("robots.txt de app bloquea a DoubleAgentBot (Disallow: /)", url=u, http=200)
        if ("allow", "/.well-known/agent-card.json") not in g and ("allow", "/") not in g:
            raise Fallo("robots.txt de app no permite a DoubleAgentBot leer la tarjeta", url=u, http=200)
        return "DoubleAgentBot permitido explícitamente"

    def version_mcp():
        u = WWW + "/.well-known/mcp/server-card.json"
        m, h, _ = leer_json(u, "la tarjeta MCP", cache_prohibida=False)
        c, _, _ = leer_json(APP + "/.well-known/agent-card.json", "la tarjeta de app")
        vm, va = (m.get("serverInfo") or {}).get("version"), c.get("version")
        if vm != va:
            raise Fallo("la tarjeta MCP dice %s y la tarjeta A2A %s (la MCP sale de PS_AD_MCP_VERSION del plugin "
                        "ps-agent-discovery)" % (vm, va), url=u, http=200, version=va, cabeceras=utiles(h))
        return "MCP y A2A en %s" % va

    paso("errores_protocolo", errores)
    paso("dir_doubleagent", doubleagent)
    paso("dir_a2aregistry", a2aregistry)
    paso("catalogo", catalogo)
    paso("robots_app", robots)
    paso("version_mcp", version_mcp)
    return out
